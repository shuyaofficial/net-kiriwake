"""読み込み → 事実の集計 → 切り分け → 判断の係、を1回の呼び出しにまとめる。CLI・画面・MCP の共通の入口。"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

import hashlib
import json
import os

from . import judge as judge_mod
from . import loader, model, topology, triage, vision

ROLES_DIR = Path(os.environ.get("KIRIWAKE_CACHE", Path.home() / ".cache" / "net-kiriwake")) / "roles"


def roles_file(folder: str) -> Path:
    return ROLES_DIR / (hashlib.sha256(str(Path(folder).expanduser().resolve()).encode()).hexdigest()[:20] + ".json")


def load_role_overrides(folder: str) -> dict:
    try:
        return json.loads(roles_file(folder).read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_role_override(folder: str, table_key: str, roles: dict, kind: str = "") -> None:
    """人が直した列の対応をフォルダごとに覚える（~/.cache の中だけ。資料のフォルダには書かない）。"""
    data = load_role_overrides(folder)
    data[table_key] = {"roles": {r: h for r, h in roles.items() if h}, "kind": kind}
    ROLES_DIR.mkdir(parents=True, exist_ok=True)
    roles_file(folder).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def reading_summary(inv) -> dict:
    tables = [r for r in inv.read_report]
    used = [r for r in tables if r["kind"] != "unknown" and r["read"] > 0]
    warn = ""
    if not inv.hosts and not inv.design and not inv.config:
        warn = "端末もポートも1つも読めませんでした。表の列を読み違えている可能性が高いので、下の「資料をこう読みました」を確かめてから使ってください。"
    elif not inv.hosts:
        warn = "端末を1台も読めませんでした（ポートは %d 口）。端末名の列か、設定の description を確かめてください。" % (len(inv.design) + len(inv.config))
    return {"warning": warn, "hosts": len(inv.hosts), "design_ports": len(inv.design), "config_ports": len(inv.config),
            "segments": len(inv.segments), "tables": tables, "used_tables": len(used), "unread_tables": len(tables) - len(used)}

VERSION = "0.1.0"


SAMPLE_TOKEN = "@sample"   # 同梱の架空の資料。画面やスクショに絶対パスを出さないための呼び名


def resolve_folder(folder: str) -> Path:
    if folder.strip() == SAMPLE_TOKEN:
        return Path(__file__).resolve().parent / "samples" / "demo-campus"
    return Path(folder).expanduser().resolve()


def analyze(folder: str, symptom: str, judge: str = "off", allow_send: bool = False, images: bool = True) -> Dict[str, Any]:
    base = resolve_folder(folder)
    docs = loader.load_folder(str(base))
    notes = []
    img_docs, note = vision.read_images(loader.image_paths(str(base), docs), base, enabled=images)
    if note:
        notes.append(note)
    docs = docs + img_docs
    llm = None
    if os.environ.get("KIRIWAKE_TABLE_LLM", "1") != "0" and judge_mod.is_loopback(judge_mod.OLLAMA):
        m = vision.find_model()
        llm = (judge_mod.OLLAMA, m) if m else None
    model._OVERRIDES.clear()
    model._OVERRIDES.update({"roles": load_role_overrides(str(base)), "llm": llm})
    inv = model.build(docs)
    res = triage.run(inv, symptom).as_dict()
    names = sorted(inv.devices | {h.name for h in inv.hosts} | {n for n in inv.vlan_names.values() if len(n) >= 2}
                   | {sg.name for sg in inv.segments if sg.name and len(sg.name) >= 2})
    res = judge_mod.apply(res, judge, allow_send, names)
    res["version"] = VERSION
    res["folder"] = SAMPLE_TOKEN if folder.strip() == SAMPLE_TOKEN else str(base)
    res["docs"] = {"count": len(docs), "by_kind": loader.summary(docs),
                   "files": [{"path": d.path, "kind": d.kind, "tables": len(d.tables), "note": d.note} for d in docs]}
    res["inventory"] = {"devices": len(inv.devices), "design_ports": len(inv.design), "config_ports": len(inv.config),
                        "segments": len(inv.segments), "hosts": [h.name for h in inv.hosts], "device_names": sorted(inv.devices), "mask_names": names,
                        "config_devices": sorted(inv.config_devices)}
    res["facts"] = [{"kind": f.kind, "device": f.device, "ifname": f.ifname, "layer": f.layer, "text": f.text, "sources": f.sources} for f in inv.facts]
    extra = sorted(inv.image_devices - inv.devices - {h.name for h in inv.hosts})
    if extra:
        notes.append("構成図の画像にあって表に無い名前: %s（画像の読み違いの可能性もある）" % ", ".join(extra[:10]))
    res["reading"] = reading_summary(inv)
    res["topology"] = topology.build(inv)
    res["notes"] = notes + ([res["judge"]["note"]] if res["judge"].get("note") else [])
    return res


def read_only(folder: str, images: bool = True) -> Dict[str, Any]:
    """症状の前に「資料をこう読みました」と構成図だけを返す（画面の②の段）。"""
    base = resolve_folder(folder)
    docs = loader.load_folder(str(base))
    img_docs, note = vision.read_images(loader.image_paths(str(base), docs), base, enabled=images)
    llm = None
    if os.environ.get("KIRIWAKE_TABLE_LLM", "1") != "0" and judge_mod.is_loopback(judge_mod.OLLAMA):
        m = vision.find_model()
        llm = (judge_mod.OLLAMA, m) if m else None
    model._OVERRIDES.clear()
    model._OVERRIDES.update({"roles": load_role_overrides(str(base)), "llm": llm})
    inv = model.build(docs + img_docs)
    examples = []
    hs = [h for h in inv.hosts if h.device]
    if hs:
        examples.append("%s だけつながらない。%s は平気。" % (hs[0].name, hs[1].name) if len(hs) > 1 else "%s だけつながらない。" % hs[0].name)
        sg = inv.segment_for_vlan(hs[0].vlan) if hs[0].vlan else None
        if sg and sg.gateway:
            examples.append("%s から GW %s に ping が通らない。" % (hs[0].name, sg.gateway))
    examples.append("社内どうしは通るが、全員インターネットに出られない。")
    return {"folder": SAMPLE_TOKEN if folder.strip() == SAMPLE_TOKEN else str(base), "reading": reading_summary(inv),
            "topology": topology.build(inv), "hosts": [h.name for h in inv.hosts][:30], "examples": examples,
            "docs": {"count": len(docs), "by_kind": loader.summary(docs)}, "notes": [note] if note else []}


def render_text(res: Dict[str, Any], top: int = 3) -> str:
    p = res["judge"]["privacy"]
    out = []
    rd = res.get("reading", {})
    if rd.get("warning"):
        out.append("！ %s" % rd["warning"])
    out.append("■ 送信モード: %s（送り先: %s）" % (p["label"], p["destination"]))
    out.append("  %s" % p["what"])
    out.append("■ 読んだ資料: %d 件 %s ／ 機器 %d 台・端末 %s" % (res["docs"]["count"], res["docs"]["by_kind"], res["inventory"]["devices"], ", ".join(res["inventory"]["hosts"]) or "なし"))
    if res.get("group"):
        out.append("■ 症状から読んだこと: %s が同時に落ちている（宛先は特定しない）" % "・".join(res["group"]))
    elif res["endpoints"]:
        out.append("■ 症状から読んだ通信: " + " → ".join(e["label"] for e in res["endpoints"]))
    out.append("")
    out.append("■ まず調べること" + ("（根拠になる食い違いは見つからなかった。1位も手順からの推測）" if res["candidates"] and res["candidates"][0]["basis"] == "推測" else ""))
    for i, c in enumerate(res["candidates"][:top], 1):
        mark = "（判断の係もこれを推した）" if c.get("judge_pick") else ""
        out.append("%d. [%s・%s] %s %s" % (i, c["basis"], c["layer_name"], c["title"], mark))
        out.append("   なぜ: %s" % c["why"])
        if c["commands"]:
            out.append("   コマンド: %s" % " ／ ".join(c["commands"]))
        if c["evidence"]:
            out.append("   根拠: %s" % ", ".join(c["evidence"]))
    out.append("")
    out.append("■ 次に聞きたいこと")
    for q in res["questions"][:3]:
        out.append("・%s%s" % (q["text"], "（判断の係が推した）" if q.get("judge_pick") else ""))
    out.append("")
    out.append("■ 資料をこう読みました（端末 %d 台・設計のポート %d 口・設定のポート %d 口・セグメント %d）" % (
        rd.get("hosts", 0), rd.get("design_ports", 0), rd.get("config_ports", 0), rd.get("segments", 0)))
    for t in [t for t in rd.get("tables", []) if t["kind"] != "unknown"][:12]:
        out.append("・%s:%d %s %d/%d 行（%s）%s" % (t["source"], t["line"], t["kind_ja"], t["read"], t["rows"],
                   "、".join("%s→%s" % (h, r) for r, h in t["roles"].items()), "" if t["via"] == "規則" else " ［%s］" % t["via"]))
    unread = [t for t in rd.get("tables", []) if t["kind"] == "unknown"]
    if unread:
        out.append("・読まなかった表 %d（例: %s）" % (len(unread), "、".join("%s:%d" % (t["source"], t["line"]) for t in unread[:3])))
    if res["notes"]:
        out.append("")
        out.extend("※ %s" % n for n in res["notes"])
    return "\n".join(out)
