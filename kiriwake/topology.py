"""読んだ資料から、構成図の元（機器・リンク・端末・VLAN）を作る。画面が SVG で描く。

物理: 機器（devices）と機器どうしのリンク（links）、端末（hosts）と収容ポート。
論理: VLAN・セグメントと、その GW（SVI など）を持つ機器。
資料から決められなかった物は unknown に入れ、画面で「？」として出す。
"""
from __future__ import annotations

import re
from typing import Dict, List

from .model import IP_RE, Inventory, norm_if


def build(inv: Inventory) -> Dict:
    hostnames = {h.name for h in inv.hosts}
    devices = sorted(d for d in inv.devices if d not in hostnames)
    ports = list(inv.design.values()) + list(inv.config.values())
    links: Dict[tuple, Dict] = {}
    for p in ports:
        if not p.desc or p.device not in devices:
            continue
        low = p.desc.lower()
        for d in devices:
            if d == p.device or not re.search(r"(?<![a-z0-9])%s(?![a-z0-9])" % re.escape(d), low):
                continue
            m = re.search(r"%s[\s_:]*([A-Za-z]+[\d/]+)" % re.escape(d), low)
            key = tuple(sorted([p.device, d]))
            ln = links.setdefault(key, {"a": key[0], "b": key[1], "a_if": "", "b_if": "", "mode": p.mode, "vlans": []})
            if p.device == key[0]:
                ln["a_if"] = ln["a_if"] or p.ifname
                if m and not ln["b_if"]:
                    ln["b_if"] = norm_if(m.group(1))
            else:
                ln["b_if"] = ln["b_if"] or p.ifname
                if m and not ln["a_if"]:
                    ln["a_if"] = norm_if(m.group(1))
            if p.allowed:
                ln["vlans"] = sorted(set(ln["vlans"]) | p.allowed)
            break
    # 機器の階層: SVI・ルーテッドの口が多い機器を上に
    def l3_score(d: str) -> int:
        return sum(1 for p in ports if p.device == d and (p.ifname.startswith("vlan") or p.mode == "routed"))
    roles = {d: ("l3" if l3_score(d) else "l2") for d in devices}
    hosts = []
    unknown = []
    for h in inv.hosts:
        if h.device and h.device in devices:
            hosts.append({"name": h.name, "device": h.device, "ifname": h.ifname, "vlan": h.vlan, "ip": h.ip})
        else:
            unknown.append({"what": "端末", "name": h.name, "why": "収容ポートを資料から決められなかった"})
    segs = []
    seen = set()
    for s in inv.segments:
        key = (s.vlan, s.network)
        if key in seen or (s.network.endswith("/30") or s.network.endswith("/31") or s.network.endswith("/32")):
            continue
        seen.add(key)
        gw_dev = ""
        for p in ports:
            if p.ip and s.gateway and p.ip.split("/")[0] == s.gateway:
                gw_dev = p.device
                break
            if s.vlan and p.ifname == "vlan%d" % s.vlan and p.ip:
                gw_dev = p.device
        segs.append({"vlan": s.vlan, "name": s.name if not s.name.startswith(gw_dev + " ") else "", "network": s.network,
                     "gw": s.gateway, "gw_device": gw_dev,
                     "hosts": [h["name"] for h in hosts if s.vlan and h["vlan"] == s.vlan]})
        if not gw_dev:
            unknown.append({"what": "GW", "name": "VLAN %s" % (s.vlan or "?"), "why": "GW を持つ機器を資料から決められなかった"})
    for d in devices:
        if not any(d in (l["a"], l["b"]) for l in links.values()) and len(devices) > 1:
            unknown.append({"what": "リンク", "name": d, "why": "つながる先を資料から決められなかった"})
    return {"devices": [{"name": d, "role": roles[d]} for d in devices], "links": list(links.values()),
            "hosts": hosts, "segments": segs, "unknown": unknown}
