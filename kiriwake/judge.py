"""判断の係（差し替え式）。コードが作った候補と質問の中から「どれを先にするか」を選ぶだけ。

モード:
  off    … 判断モデルを使わない（規則の順位のまま）。何も送らない。
  local  … 手元の Ollama（既定 clef-flash）。送り先は localhost だけ。資料は PC の外へ出ない。
  jev    … Command Code の Jev（API）。仮名化した要約が api.commandcode.ai へ送られる。
  clef   … Cloudflare Workers AI の Clef（API）。仮名化した要約が api.cloudflare.com へ送られる。

決め手はライセンスではなく「どこで処理されるか」。OSS のモデルでも、API で動かせば中身は外へ出る。
API モードは --allow-send（画面ではチェック）が無いと動かない。資料の本文は送らず、送る中身は画面に全文を出す。
"""
from __future__ import annotations

import json
import os
import re
import ssl
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

OLLAMA = os.environ.get("KIRIWAKE_OLLAMA", "http://127.0.0.1:11434")
LOCAL_MODEL = os.environ.get("KIRIWAKE_LOCAL_MODEL", "clef-flash")
# 手元のモデルをメモリに残す時間。12GB の clef-flash は 32GB の機体でも重く、残すとスワップが埋まる（2026-11-27 実測）
KEEP_ALIVE = os.environ.get("KIRIWAKE_KEEP_ALIVE", "1m")
JEV_URL = "https://api.commandcode.ai/provider/v1/systemone"
CF_URL = "https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/@cf/cloudflare/clef-flash"
# 判断の係が選んだ候補に足す点。2026-11-27 の筋書き 11本で、係に順位を動かさせると規則だけより悪くなった
# （規則 10/11 → Jev 9/11・clef-flash 9/11。どちらも拠点間の BGP の候補を下げた）。なので既定は 0 で、印だけ付ける。
JUDGE_BONUS = float(os.environ.get("KIRIWAKE_JUDGE_BONUS", "0"))


PRIVACY = {
    "off": {"mode": "off", "label": "規則だけ（外へ送らない）", "sends_out": False, "destination": "なし",
            "what": "何も送らない。PC の中のコードだけで順位を付ける。"},
    "local": {"mode": "local", "label": "手元のモデル（外へ送らない）", "sends_out": False, "destination": "",
              "what": "候補と質問の要約を、この PC の Ollama（localhost）に渡す。ネットワークの外へは出ない。"},
    "jev": {"mode": "jev", "label": "API: Jev（外へ送る）", "sends_out": True, "destination": "api.commandcode.ai（Command Code）",
            "what": "仮名化した要約（機器名・IP を記号に置き換えた候補の一覧と症状）を外部の API へ送る。資料の本文・ファイル名は送らない。Jev には『データを保持しない（ZDR）』の経路が無い（Command Code の資料）。"},
    "clef": {"mode": "clef", "label": "API: Clef（外へ送る）", "sends_out": True, "destination": "api.cloudflare.com（Workers AI）",
             "what": "仮名化した要約（機器名・IP を記号に置き換えた候補の一覧と症状）を外部の API へ送る。資料の本文・ファイル名は送らない。"},
}


def is_loopback(url: str) -> bool:
    return (urlparse(url).hostname or "") in ("127.0.0.1", "localhost", "::1")


def privacy_info(mode: str) -> Dict[str, Any]:
    info = dict(PRIVACY[mode])
    if mode == "local":
        host = urlparse(OLLAMA).hostname or ""
        info["destination"] = "%s（この PC の Ollama・%s）" % (OLLAMA, LOCAL_MODEL)
        if host not in ("127.0.0.1", "localhost", "::1"):
            # 手元と名乗れない。外のサーバーを指しているなら外へ送るのと同じ扱い
            info.update(sends_out=True, label="Ollama が別の機械を指している（外へ送る）", destination="%s（この PC の外）" % OLLAMA,
                        what="KIRIWAKE_OLLAMA が %s を指している。この PC の外で処理される。" % host)
    return info


# ---------------------------------------------------------------- 仮名化
class Masker:
    def __init__(self, enabled: bool):
        self.enabled = enabled
        self.map: Dict[str, str] = {}
        self.count: Dict[str, int] = {}

    def token(self, kind: str, value: str) -> str:
        if not self.enabled or not value:
            return value
        key = value.lower()
        if key not in self.map:
            self.count[kind] = self.count.get(kind, 0) + 1
            self.map[key] = "%s%d" % (kind, self.count[kind])
        return self.map[key]

    def text(self, s: str, names: List[str]) -> str:
        if not self.enabled:
            return s
        for n in sorted(names, key=len, reverse=True):
            if n:
                s = re.sub(re.escape(n), lambda m: self.token("N", n), s, flags=re.I)
        s = re.sub(r"\b\d{1,3}(?:\.\d{1,3}){3}(?:/\d{1,2})?\b", lambda m: self.token("IP", m.group(0)), s)
        return s


def build_state(result: Dict[str, Any], names: List[str], mask: bool) -> Tuple[Dict[str, Any], Dict[str, Any], Masker]:
    mk = Masker(mask)
    cands = result["candidates"][:6]
    qs = result["questions"][:5]
    flags = [k for k, v in result["symptom"]["flags"].items() if v]
    state = {
        "role": "You assist a network engineer doing first-response troubleshooting. Prefer checks that are backed by concrete evidence on the traffic path, then follow OSI bottom-up, and respect what the engineer already verified.",
        "symptom": mk.text(result["symptom"]["text"], names),
        "symptom_flags": flags,
        "path": [mk.text(d, names) for d in result["path"]],
        "candidates": [{"id": c["id"], "layer": c["layer_name"], "check": mk.text(c["title"], names),
                        "why": mk.text(c["why"], names), "evidence": "fact" if c["kind"] == "fact" else "procedure",
                        "rule_score": c["score"]} for c in cands],
    }
    labels = {c["id"]: "%s | %s" % (c["layer_name"], mk.text(c["title"], names)) for c in cands}
    qlabels = {q["id"]: mk.text(q["text"], names) for q in qs}
    questions: Dict[str, Any] = {
    }
    if len(labels) >= 2:
        questions["first"] = {"type": "choice", "instructions": "Which single check should the engineer run first to find the cause fastest?",
                              "criteria": labels}
    if len(qlabels) >= 2:       # choice は候補が2つ以上要る
        questions["ask"] = {"type": "choice", "instructions": "Which question to the engineer would most reduce uncertainty about the cause?",
                            "criteria": qlabels}
    questions["confidence"] = {"type": "score", "instructions": "How strongly do the facts point to one specific cause?",
                               "criteria": ["no evidence", "weak", "moderate", "strong"]}
    return state, questions, mk


# ---------------------------------------------------------------- 送り先ごとの呼び出し
def _post(url: str, body: Dict[str, Any], headers: Dict[str, str], timeout: float) -> Dict[str, Any]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST", headers={"content-type": "application/json", **headers})
    cafile = "/etc/ssl/cert.pem"
    ctx = ssl.create_default_context(cafile=cafile) if Path(cafile).exists() else ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=timeout, context=ctx if url.startswith("https") else None) as r:
        out = json.loads(r.read().decode("utf-8"))
    return out.get("result", out) if isinstance(out.get("result"), dict) else out


def _jev_key() -> str:
    k = os.environ.get("CMD_API_KEY")
    if k:
        return k
    p = Path.home() / ".commandcode" / "auth.json"
    return json.loads(p.read_text(encoding="utf-8"))["apiKey"]


def _cf() -> Tuple[str, str]:
    a, t = os.environ.get("CLOUDFLARE_ACCOUNT_ID"), os.environ.get("CLOUDFLARE_AUTH_TOKEN")
    if a and t:
        return a, t
    d = json.loads((Path.home() / ".cloudflare" / "workers-ai.json").read_text(encoding="utf-8"))
    return d["account_id"], d["token"]


def call(mode: str, state: Dict[str, Any], questions: Dict[str, Any], timeout: float = 180) -> Dict[str, Any]:
    if mode == "local":
        if not is_loopback(OLLAMA):
            raise ValueError("local mode refuses non-loopback host")
        return _post(OLLAMA.rstrip("/") + "/v1/systemone", {"model": LOCAL_MODEL, "state": state, "questions": questions,
                                                           "keep_alive": KEEP_ALIVE}, {}, timeout)   # 使い終わったら短い時間で降りる
    if mode == "jev":
        return _post(JEV_URL, {"model": "typesafe/jev", "state": state, "questions": questions},
                     {"Authorization": "Bearer " + _jev_key(), "User-Agent": "net-kiriwake/0.1"}, timeout)
    if mode == "clef":
        acc, tok = _cf()
        return _post(CF_URL.format(account=acc), {"state": state, "questions": questions},
                     {"Authorization": "Bearer " + tok}, timeout)
    raise ValueError(mode)


def loaded_models() -> List[str]:
    try:
        with urllib.request.urlopen(OLLAMA.rstrip("/") + "/api/ps", timeout=5) as r:
            return [m.get("name", "") for m in json.loads(r.read().decode("utf-8")).get("models", [])]
    except Exception:
        return []


def unload(models: List[str]) -> List[str]:
    """Ollama のモデルをメモリから降ろす（ollama stop）。手元（127.0.0.1）だけ。実際に降りた物を返す。"""
    import shutil
    import subprocess
    if not is_loopback(OLLAMA) or not shutil.which("ollama"):
        return []
    before = loaded_models()
    for m in models:
        if any(n.split(":")[0] == m.split(":")[0] for n in before):
            subprocess.run(["ollama", "stop", m], capture_output=True, timeout=60)
    after = loaded_models()
    return [n for n in before if n not in after]


def local_available() -> Tuple[bool, str]:
    try:
        with urllib.request.urlopen(OLLAMA.rstrip("/") + "/api/tags", timeout=3) as r:
            tags = json.loads(r.read().decode("utf-8"))
        names = [m.get("name", "") for m in tags.get("models", [])]
        if any(n.split(":")[0] == LOCAL_MODEL.split(":")[0] for n in names):
            return True, ""
        return False, "Ollama に %s が入っていない（ollama pull %s）" % (LOCAL_MODEL, LOCAL_MODEL)
    except Exception:
        return False, "Ollama が動いていない（%s）" % OLLAMA


def apply(result: Dict[str, Any], mode: str, allow_send: bool, names: List[str]) -> Dict[str, Any]:
    """result の candidates / questions を並べ直し、judge 情報を足す。元の result は変えずに新しい dict を返す。"""
    out = dict(result)
    info: Dict[str, Any] = {"mode": mode, "privacy": privacy_info(mode), "used": False, "note": "", "sent": None}
    if mode == "off" or not result["candidates"]:
        out["judge"] = info
        return out
    if PRIVACY[mode]["sends_out"] and not allow_send:
        info["note"] = "API モードは送信の許可（--allow-send／画面のチェック）が無いので使わなかった。規則の順位のまま。"
        info["privacy"] = privacy_info("off")
        out["judge"] = info
        return out
    if mode == "local" and not is_loopback(OLLAMA) and not allow_send:
        info["note"] = "KIRIWAKE_OLLAMA がこの PC の外（%s）を指しているので、手元モードとしては送らなかった。規則の順位のまま。" % urlparse(OLLAMA).hostname
        info["privacy"] = privacy_info("off")
        out["judge"] = info
        return out
    if mode == "local":
        ok, why = local_available()
        if not ok:
            info["note"] = why + "。API へは切り替えず、規則の順位のまま。"
            info["privacy"] = privacy_info("off")
            out["judge"] = info
            return out
    state, questions, mk = build_state(result, names, mask=PRIVACY[mode]["sends_out"])
    info["sent"] = {"state": state, "questions": questions} if PRIVACY[mode]["sends_out"] else None
    t0 = time.monotonic()
    try:
        ans = call(mode, state, questions).get("answers", {})
    except (urllib.error.URLError, OSError, KeyError, ValueError) as e:
        info["note"] = "判断の係の呼び出しに失敗（%s）。規則の順位のまま。" % type(e).__name__
        out["judge"] = info
        return out
    info["ms"] = int((time.monotonic() - t0) * 1000)
    info["used"] = True
    first = (ans.get("first") or {}).get("choice")
    ask = (ans.get("ask") or {}).get("choice")
    conf = (ans.get("confidence") or {}).get("score")
    info.update(first=first, ask=ask, confidence=conf)
    cands = [dict(c) for c in result["candidates"]]
    for c in cands:
        if c["id"] == first:
            c["score"] = round(c["score"] + JUDGE_BONUS, 1)
            c["judge_pick"] = True
    cands.sort(key=lambda c: (-c["score"], c["layer"]))
    qs = [dict(q) for q in result["questions"]]
    qs.sort(key=lambda q: (q["id"] != ask, -q["gain"]))
    for q in qs:
        q["judge_pick"] = q["id"] == ask
    out["candidates"], out["questions"], out["judge"] = cands, qs, info
    return out
