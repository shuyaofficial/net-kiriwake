"""表の列の役割を決める（2段）。

(a) 決定的に: 列名の同義語の辞書 ＋ 列の中身の形（IP・ポート名・機器名・VLAN・モードの言葉）で点を付け、
    点の高い組から1列1役割で割り当てる。
(b) それでも表の種類を決められない表だけ、手元のモデル（Ollama・127.0.0.1）に「見出しと先頭3行」を渡して
    役割を選ばせる。API へは送らない。モデルが無ければ (a) だけ。

役割（role）: device ifname peer mode vlan allowed ip desc network cidr gw name host hostip
表の種類（kind）: port（ポート表）/ segment（セグメント表）/ host（端末表）/ vlan（VLAN 定義）/ link（リンク表）/ unknown
"""
from __future__ import annotations

import json
import os
import re
import urllib.request
from typing import Dict, List, Optional, Set, Tuple

# 列名の同義語（小文字・空白なしで比べる）。先頭ほど強い
SYNONYMS: Dict[str, List[str]] = {
    "device": ["機器", "機器名", "スイッチ", "スイッチ名", "装置", "装置名", "ノード", "収容機器", "ホスト名(機器)", "device", "switch", "hostname", "node", "設置機器"],
    "ifname": ["if", "if名", "ifname", "インターフェース", "インタフェース", "ポート", "ポート番号", "ポート名", "port", "interface", "interfaces", "cisco if", "ifclab"],
    "peer": ["接続先", "つなぐ相手", "対向", "対向機器", "接続相手", "相手", "接続端末", "接続機器", "接続", "教室・端末", "用途・接続先", "peer", "neighbor", "connected to", "remote"],
    "mode": ["種別", "モード", "ポート種別", "タイプ", "mode", "type", "ポートモード"],
    "vlan": ["vlan", "vlan id", "vlanid", "vlan番号", "所属vlan", "access vlan", "vlan-id", "vlan no"],
    "allowed": ["許可vlan", "トランク許可vlan", "allowed", "allowed vlan", "許可"],
    "ip": ["ip", "ipアドレス", "アドレス", "ip address", "ip設計値", "ip / 所属vlan", "ip / モード", "address"],
    "desc": ["説明", "description", "備考", "用途", "役割", "メモ", "remarks", "note", "notes", "収容"],
    "network": ["ネットワーク", "セグメント", "サブネット", "network", "subnet", "segment", "ネットワークアドレス"],
    "cidr": ["cidr", "マスク", "マスク長", "prefix", "プレフィックス"],
    "gw": ["gw", "デフォルトgw", "ゲートウェイ", "デフォルトゲートウェイ", "default gateway", "gateway", "gw(vip)"],
    "name": ["名前", "セグメント名", "vlan名", "用途", "部署", "区分", "name", "label"],
    "host": ["ホスト", "端末", "端末名", "ホスト名", "host", "hostname", "pc", "サーバ", "クライアント"],
    "hostip": ["端末ip", "ホストip", "端末アドレス", "端末のip"],
}

IF_RE = re.compile(r"(?i)^\s*(?:gi|gig|gigabitethernet|fa|fastethernet|te|ten|tengigabitethernet|e|et|eth|ethernet|po|port-channel|vlan|svi\s*vlan|lo|loopback|tu|tunnel|xe|ge|ae)[\s-]?\d+(?:/\d+)*")
IP_FULL = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}(?:\s*/\s*\d{1,2})?\b")
NET_RE = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\s*/\s*\d{1,2}\b|\b\d{1,3}\.\d{1,3}\.\d{1,3}\.0\b")
VLAN_RE = re.compile(r"^\s*(?:vlan\s*)?\d{1,4}(?:\s*[,、・]\s*\d{1,4})*\s*$", re.I)
MODE_RE = re.compile(r"(?i)アクセス|トランク|ルーテッド|access|trunk|routed|l3|p2p|wan")
HOSTLIKE = re.compile(r"(?i)^[a-z][a-z0-9_.-]*(?:pc|sv|srv|prn|ap|cam|phone|tel|host|client|server|plc)[a-z0-9_.-]*$|^(?:pc|sv|srv|prn|ap)[-_]?[a-z0-9-]*$")


def _norm(h: str) -> str:
    return re.sub(r"\s+", "", h.strip().lower()).replace("（", "(").replace("）", ")")


def _header_score(h: str, role: str) -> float:
    hn = _norm(h)
    best = 0.0
    for i, syn in enumerate(SYNONYMS[role]):
        sn = _norm(syn)
        if hn == sn:
            best = max(best, 10.0 - i * 0.05)
        elif sn and len(sn) >= 2 and sn in hn:
            best = max(best, 6.0 - i * 0.05)
    return best


def _shape_scores(cells: List[str], devices: Set[str]) -> Dict[str, float]:
    vals = [c.strip() for c in cells if c and c.strip() not in ("", "-", "—", "－")]
    if not vals:
        return {}
    n = float(len(vals))
    frac = lambda pred: sum(1 for v in vals if pred(v)) / n  # noqa: E731
    out: Dict[str, float] = {}
    f_if = frac(lambda v: bool(IF_RE.match(v)) and len(v) < 30 and not re.search(r"[ぁ-んァ-ン一-龥]", v))
    f_ip = frac(lambda v: bool(IP_FULL.search(v)))
    f_net = frac(lambda v: bool(NET_RE.search(v)))
    f_vlan = frac(lambda v: bool(VLAN_RE.match(v)) and not re.search(r"[,、・]", v))
    f_vlist = frac(lambda v: bool(VLAN_RE.match(v)) and bool(re.search(r"[,、・]", v)))
    f_mode = frac(lambda v: bool(MODE_RE.search(v)))
    first = lambda v: re.split(r"[\s(（]", v.strip().lower())[0]  # noqa: E731
    f_dev = frac(lambda v: first(v) in devices) if devices else 0.0
    f_host = frac(lambda v: bool(HOSTLIKE.match(first(v))))
    f_namey = frac(lambda v: bool(re.match(r"^[A-Za-z][A-Za-z0-9_.-]{2,40}$", first(v))) and not IF_RE.match(v))
    f_jp = frac(lambda v: bool(re.search(r"[ぁ-んァ-ン一-龥]", v)))
    out["ifname"] = 8 * f_if
    out["ip"] = 6 * f_ip
    out["hostip"] = 4 * f_ip
    out["gw"] = 3 * f_ip
    out["network"] = 7 * f_net
    out["vlan"] = 6 * f_vlan + 2 * f_vlist
    out["allowed"] = 6 * f_vlist
    out["mode"] = 6 * f_mode + (2 * f_vlan if f_mode > 0.3 else 0)
    out["device"] = 7 * f_dev + 1.5 * f_namey * (1 - f_host)
    out["peer"] = 3 * f_dev + 3 * f_host + (2 * f_namey if f_if < 0.5 else 0)
    out["host"] = 6 * f_host + 1.5 * f_namey
    out["name"] = 3 * f_jp
    out["desc"] = 2 * f_jp
    return out


def infer(headers: List[str], rows: List[List[str]], devices: Set[str]) -> Tuple[Dict[str, int], str, List[str]]:
    """(役割 → 列番号, 表の種類, 決めた理由) を返す。"""
    ncol = len(headers)
    cols = [[r[i] if i < len(r) else "" for r in rows] for i in range(ncol)]
    pairs = []
    for i, h in enumerate(headers):
        shape = _shape_scores(cols[i], devices)
        for role in SYNONYMS:
            hs = _header_score(h, role)
            sc = hs + shape.get(role, 0.0)
            # 中身の形が強く否定する組は捨てる（"IP" という名前でも中身が IP でなければ IP ではない）
            if role in ("ip", "hostip", "gw") and shape and shape.get("ip", 0) < 1.5:
                sc = hs * 0.3
            if role == "network" and shape and shape.get("network", 0) < 1.5 and shape.get("ip", 0) < 1.5:
                sc = hs * 0.3
            if role == "ifname" and shape and shape.get("ifname", 0) < 2:
                sc = hs * 0.4
            if role == "ifname" and hs == 0 and shape.get("ifname", 0) < 6:
                sc = 0            # 列名の裏付けが無いなら、値の 75% 以上がポート名の形のときだけ
            # VLAN・許可VLAN・モードは数字や言葉だけでは決めない（最大MAC数・エリア・プロセスID を VLAN と読まない）
            if role in ("vlan", "allowed", "mode") and hs == 0 and not any(re.search(r"(?i)vlan|trunk|access|アクセス|トランク", c or "") for c in cols[i][:20]):
                sc = 0
            if role == "vlan" and "許可" in h:
                sc -= 4
            if sc >= 3.0:
                pairs.append((sc, i, role))
    pairs.sort(key=lambda x: -x[0])
    roles: Dict[str, int] = {}
    used: Set[int] = set()
    for sc, i, role in pairs:
        if role in roles or i in used:
            continue
        # 同じ列で ip と gw / host と device などが競合したら、点の高い方だけ
        roles[role] = i
        used.add(i)
    # 「IP / モード」「所属VLAN / 許可VLAN」: 列名が「/」でつながっていれば、それぞれの部分の役割も同じ列に足す
    for i, h in enumerate(headers):
        parts = [x for x in re.split(r"[/／]", h) if x.strip()]
        if len(parts) < 2 or i not in roles.values():
            continue
        for part in parts:
            best = max(((_header_score(part, r), r) for r in SYNONYMS), default=(0, ""))
            if best[0] >= 6 and best[1] not in roles:
                roles[best[1]] = i
    why = ["%s→%s" % (headers[i], r) for r, i in sorted(roles.items(), key=lambda x: x[1])]
    kind = kind_of(roles)
    # 「ホスト名 | ポート | 接続機器 | 種別」: ポート表に機器の列が無く端末の列があれば、それは機器（スイッチ）の列
    if kind == "port" and "device" not in roles and "host" in roles:
        roles["device"] = roles.pop("host")
    if kind == "port" and "ip" in roles and _header_score(headers[roles["ip"]], "ip") == 0:
        roles.pop("ip")       # ポート表の IP の列は列名の裏付けがあるときだけ（手順の表の "standby ip ..." を読まない）
        kind = kind_of(roles)
    if kind == "host":
        # 端末名の列は、列名の裏付けがあるときだけ（道具の名前の表などを端末表と読まない）
        ni = next((roles[k] for k in ("host", "device", "name", "peer") if k in roles), None)
        if ni is None or max(_header_score(headers[ni], k) for k in ("host", "device", "peer")) == 0:
            kind = "unknown"
    return roles, kind, why


def kind_of(roles: Dict[str, int]) -> str:
    r = set(roles)
    # 「ノード | IF | IP | GW」: GW の列がある表は端末の表（ポート表には GW の列が無い）
    if "gw" in r and r & {"host", "device", "name"} and r & {"ip", "hostip"} and "network" not in r:
        return "host"
    if "ifname" in r and (r & {"device", "mode", "vlan", "allowed", "ip", "peer"}):
        return "port"
    if "network" in r and (r & {"vlan", "gw"}):
        return "segment"
    if r & {"host", "device", "peer", "name"} and r & {"ip", "hostip"} and "ifname" not in r:
        return "host"
    if "vlan" in r and "name" in r:
        return "vlan"
    return "unknown"


# ---------------------------------------------------------------- (b) 手元のモデルに選ばせる
ROLE_LIST = list(SYNONYMS)


def llm_roles(headers: List[str], rows: List[List[str]], ollama: str, model: Optional[str]) -> Optional[Dict[str, int]]:
    """見出しと先頭3行だけを手元のモデルに渡し、列ごとの役割を JSON で返させる。失敗したら None。"""
    if not model:
        return None
    sample = [headers] + rows[:3]
    prompt = ("次の表は、ネットワークの設計資料の表です。各列の役割を、次の中から1つ選んでください: %s。"
              "どれでもなければ none。JSON だけを返す。形式: {\"列の見出し\": \"役割\", ...}\n表:\n%s"
              % (", ".join(ROLE_LIST), "\n".join(" | ".join(r) for r in sample)))
    body = json.dumps({"model": model, "prompt": prompt, "stream": False, "think": False, "format": "json",
                       "keep_alive": "30s", "options": {"temperature": 0, "num_predict": 300}}).encode()
    try:
        req = urllib.request.Request(ollama.rstrip("/") + "/api/generate", data=body, headers={"content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as r:
            ans = json.loads(json.loads(r.read().decode("utf-8")).get("response", "{}"))
    except Exception:
        return None
    out: Dict[str, int] = {}
    for i, h in enumerate(headers):
        role = str(ans.get(h, "")).strip().lower()
        if role not in ROLE_LIST or role in out:
            continue
        # モデルの答えは中身の形で確かめる（IP の形が無い列を IP・ネットワークにしない。VLAN の形なら VLAN に直す）
        shape = _shape_scores([r[i] if i < len(r) else "" for r in rows], set())
        if role in ("ip", "hostip", "gw", "network") and shape.get("ip", 0) < 1.5 and shape.get("network", 0) < 1.5:
            role = "vlan" if shape.get("vlan", 0) >= 3 else ("allowed" if shape.get("allowed", 0) >= 3 else "")
        if role and role not in out:
            out[role] = i
    return out or None
