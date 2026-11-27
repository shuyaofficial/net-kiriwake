"""資料から「事実の表」を組み立てる。判断モデルに渡す前の集計はすべてここ（決定論のコード）で行う。

- 設計の値（パラメータシート・ポート収容表・IP 表）と、実機の設定（show run）を分けて持つ。
- 同じポートについて資料同士が食い違っていれば、それも事実として記録する。
"""
from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from . import columns as colmod
from .loader import Doc, Table

IP_RE = re.compile(r"\b(\d{1,3}(?:\.\d{1,3}){3})(?:\s*/\s*(\d{1,2}))?\b")
HOST_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{1,40}$")


# ---------------------------------------------------------------- 名前の正規化
_IF_PREFIX = [
    (r"^(?:ten|te)(?:gigabitethernet|gige)?", "te"),
    (r"^(?:gigabitethernet|gi|ge|gig)", "gi"),
    (r"^(?:fastethernet|fa)", "fa"),
    (r"^(?:ethernet|eth|et|e)(?=\d)", "e"),
    (r"^(?:port-channel|portchannel|po)", "po"),
    (r"^(?:loopback|lo)", "lo"),
    (r"^(?:tunnel|tu)", "tu"),
    (r"^(?:vlan|svi\s*vlan|svi)", "vlan"),
]


def pick_ifname(raw: str) -> str:
    """'E0/3 (eth3)' と 'eth3 (E0/3)' のどちらも機器の名前（E0/3）を選ぶ。clab の ethN は控え。"""
    m = re.match(r"\s*([^()（）]+?)\s*[(（]\s*([^()（）]+?)\s*[)）]", raw)
    if m:
        a, b = m.group(1), m.group(2)
        if re.match(r"(?i)eth\d+$", a.strip()) and re.search(r"\d+/\d+", b):
            return b
        return a
    return raw


def norm_if(name: str) -> str:
    s = pick_ifname(name).strip().lower()
    s = re.sub(r"[(（].*?[)）]", "", s).strip()
    s = s.replace(" ", "")
    s = re.sub(r"^(vlan\d+)svi$", r"\1", s)       # "VLAN10 SVI"
    for pat, rep in _IF_PREFIX:
        m = re.match(pat, s)
        if m:
            rest = s[m.end():]
            if re.match(r"^\d", rest):
                return rep + rest
    return s


def norm_dev(name: str) -> str:
    return name.strip().lower()


def parse_vlans(text: str) -> Set[int]:
    """'10,20,901' 'VLAN 10,20' '10-12' → {10,20,901} など。"""
    out: Set[int] = set()
    t = re.sub(r"(?i)po\d+\s*メンバー", "", text)
    for a, b in re.findall(r"(\d{1,4})\s*-\s*(\d{1,4})", t):
        if int(b) - int(a) < 200:
            out.update(range(int(a), int(b) + 1))
    t = re.sub(r"(\d{1,4})\s*-\s*(\d{1,4})", "", t)
    for n in re.findall(r"\d{1,4}", t):
        v = int(n)
        if 1 <= v <= 4094:
            out.add(v)
    return out


def mode_of(text: str) -> str:
    t = text.lower()
    if "ルーテッド" in t or "routed" in t or "no switchport" in t:
        return "routed"
    if "トランク" in t or "trunk" in t:
        return "trunk"
    if "アクセス" in t or "access" in t:
        return "access"
    return ""


# ---------------------------------------------------------------- データの形
@dataclass
class Port:
    device: str
    ifname: str
    mode: str = ""                 # access / trunk / routed / svi / loopback / ""
    vlan: Optional[int] = None     # access の所属 VLAN
    allowed: Set[int] = field(default_factory=set)
    ip: str = ""                   # "10.0.0.1/30"
    desc: str = ""
    shutdown: Optional[bool] = None
    channel: str = ""              # Po のメンバーなら "po1"
    source: str = ""               # "file:line"
    extra: str = ""                # 行全体（WAN・BGP などの言葉を拾う）

    def key(self) -> Tuple[str, str]:
        return (self.device, self.ifname)


@dataclass
class Segment:
    name: str
    network: str                   # "10.10.10.0/24"
    vlan: Optional[int]
    gateway: str
    source: str


@dataclass
class Host:
    name: str
    device: str
    ifname: str
    vlan: Optional[int]
    ip: str
    source: str


@dataclass
class Fact:
    """コードが見つけた事実（判断モデルではなく集計で確定したもの）。"""
    kind: str                      # design_vs_config / doc_conflict / ip_outside_subnet / status_down
    device: str
    ifname: str
    layer: int
    text: str
    sources: List[str]


@dataclass
class Inventory:
    design: Dict[Tuple[str, str], Port] = field(default_factory=dict)
    config: Dict[Tuple[str, str], Port] = field(default_factory=dict)
    segments: List[Segment] = field(default_factory=list)
    hosts: List[Host] = field(default_factory=list)
    vlan_names: Dict[int, str] = field(default_factory=dict)
    devices: Set[str] = field(default_factory=set)
    config_devices: Set[str] = field(default_factory=set)
    facts: List[Fact] = field(default_factory=list)
    ospf: Dict[str, List[str]] = field(default_factory=dict)   # device → ["10.0.0.0/30 area 0"]
    hsrp: Dict[Tuple[str, int], str] = field(default_factory=dict)  # (device, vlan) → VIP（設定から）
    routes: Dict[str, List[str]] = field(default_factory=dict)       # device → ["0.0.0.0/0 via ..."]（設定の ip route）
    routing: Dict[str, Set[str]] = field(default_factory=dict)       # device → {"ospf","bgp",...}
    acl_present: bool = False
    _gateways: Set[str] = field(default_factory=set)
    image_devices: Set[str] = field(default_factory=set)
    read_report: List[Dict] = field(default_factory=list)     # 表ごとに「どの列を何として読んだか」
    _roles: Dict[int, Tuple[Dict[str, Optional[int]], str, Dict]] = field(default_factory=dict)
    _host_hints: List = field(default_factory=list)
    design_default: Dict[str, Tuple[str, str]] = field(default_factory=dict)  # device → (次の機器や IP の文, 出典)
    design_routes: List[Tuple[str, str, str, str]] = field(default_factory=list)  # (宛先ネットワーク, 機器, 文, 出典)

    def ports_of(self, device: str) -> List[Port]:
        seen = {}
        for k, p in list(self.design.items()) + list(self.config.items()):
            if k[0] == device and k not in seen:
                seen[k] = p
        return list(seen.values())

    def segment_for_ip(self, ip: str) -> Optional[Segment]:
        try:
            addr = ipaddress.ip_address(ip.split("/")[0])
        except ValueError:
            return None
        best = None
        for s in self.segments:
            try:
                net = ipaddress.ip_network(s.network, strict=False)
            except ValueError:
                continue
            if addr in net and (best is None or net.prefixlen > ipaddress.ip_network(best.network, strict=False).prefixlen):
                best = s
        return best

    def wan_devices(self) -> List[str]:
        """WAN・BGP・VPN・ISP 向けの口を持つ機器（拠点の出口）。"""
        out = set()
        for p in self.design.values():
            if re.search(r"(?i)\bWAN\b|BGP|ISP|インターネット|VPN|トンネル|tunnel", p.extra + " " + p.desc) and not re.match(r"(?i)isp", p.device):
                out.add(p.device)
        return sorted(out)

    def segment_for_vlan(self, vlan: int) -> Optional[Segment]:
        return next((s for s in self.segments if s.vlan == vlan), None)


# ---------------------------------------------------------------- 表の読み取り
_COLS = {
    "device": ["機器", "ホスト名", "装置", "スイッチ", "device", "hostname", "switch", "node"],
    "ifname": ["if", "インターフェース", "インタフェース", "ポート", "port", "interface", "cisco if"],
    "mode": ["モード", "mode", "種別"],
    "vlanip": ["ip / 所属vlan", "所属vlan / 許可vlan"],
    "vlan": ["所属vlan", "vlan", "vlan id", "access vlan"],
    "allowed": ["許可vlan", "allowed", "トランク許可vlan"],
    "ip": ["ip", "ipアドレス", "アドレス", "ip address"],
    "desc": ["説明", "description", "接続先", "接続端末", "接続機器", "端末", "備考", "用途", "収容", "役割"],
    "network": ["ネットワーク", "サブネット", "network", "subnet", "セグメント"],
    "cidr": ["cidr", "マスク", "prefix"],
    "gw": ["デフォルトgw", "gw", "ゲートウェイ", "default gateway", "gateway"],
    "name": ["名前", "セグメント名", "name", "vlan名"],
    "hostip": ["端末ip", "ホストip", "端末アドレス", "端末のip"],
}


def _col(headers: List[str], key: str) -> Optional[int]:
    hs = [h.strip().lower() for h in headers]
    for cand in _COLS[key]:
        for i, h in enumerate(hs):
            if h == cand:
                return i
    if key in ("vlanip", "hostip"):
        return None
    for cand in _COLS[key]:
        for i, h in enumerate(hs):
            if cand in h and not (key == "ip" and "vlan" in h) and not (key == "vlan" and ("許可" in h or "ip" in h)):
                return i
    return None


def _cell(row: List[str], i: Optional[int]) -> str:
    return row[i] if i is not None and i < len(row) else ""


def _heading_devices(heading: str) -> List[str]:
    """見出しの階層を深い方から見て、機器名が書かれている最初の見出しの機器を返す。"""
    for h in reversed(heading.split(" > ")):
        h = re.sub(r"[（(【\[].*?[）)】\]]", " ", h)
        h = re.sub(r"^\s*\d+(\.\d+)*\.?\s*", "", h)      # "1. new-core1"
        parts = [p.strip() for p in re.split(r"[／/、,・]|\s+", h) if p.strip()]
        devs = [p for p in parts if HOST_RE.match(p) and re.search(r"[a-z]", p, re.I) and re.search(r"\d|-", p)
                and not re.match(r"(?i)^(phase|p\d|vlan|l\d|ip|osi|ospf|bgp|hsrp|mst|stp|nat|acl|qos)", p)]
        if devs:
            return devs
    return []


def _port_from_row(dev: str, row: List[str], cols: Dict[str, Optional[int]], src: str) -> Optional[Port]:
    ifraw = _cell(row, cols["ifname"])
    if not ifraw or "未使用" in ifraw or "〜" in ifraw or "～" in ifraw or "," in ifraw or "、" in ifraw:
        return None
    ifn = norm_if(ifraw)
    if not re.search(r"\d", ifn):
        return None
    p = Port(device=norm_dev(dev), ifname=ifn, source=src)
    p.mode = mode_of(_cell(row, cols["mode"]))
    if not p.mode:
        # モードの列が無い表（「VLAN」の欄に "10" "trunk(10・99)" "routed" と書く形）は、VLAN の欄から決める
        vcell = _cell(row, cols["vlan"]) if cols["vlan"] is not None else _cell(row, cols["vlanip"])
        vm = mode_of(vcell)
        if vm:
            p.mode = vm
        elif re.fullmatch(r"\s*(?:vlan\s*)?\d{1,4}\s*", vcell or "", re.I):
            p.mode = "access"
    if ifn.startswith("vlan"):
        p.mode = "svi"
    elif ifn.startswith("lo"):
        p.mode = "loopback"
    vlanip = _cell(row, cols["vlanip"])
    vlan_txt = _cell(row, cols["vlan"]) if cols["vlanip"] is None else vlanip
    allowed_txt = _cell(row, cols["allowed"])
    ip_txt = _cell(row, cols["ip"]) if cols["ip"] is not None else vlanip
    m = IP_RE.search(ip_txt or "")
    if m:
        p.ip = m.group(1) + ("/" + m.group(2) if m.group(2) else "")
    if p.mode == "access":
        vs = parse_vlans(re.sub(IP_RE, "", vlan_txt))
        mode_cell = _cell(row, cols["mode"])
        if not vs and re.search(r"(?i)vlan", mode_cell):
            vs = parse_vlans(re.sub(r"(?i)^.*?vlan", "", mode_cell))
        if vs:
            p.vlan = sorted(vs)[0]
    if p.mode == "trunk":
        src_txt = allowed_txt if allowed_txt and allowed_txt not in ("—", "-") else vlan_txt
        p.allowed = parse_vlans(re.sub(IP_RE, "", src_txt))
        mode_cell = _cell(row, cols["mode"])
        if not p.allowed and re.search(r"(?i)vlan", mode_cell):
            p.allowed = parse_vlans(re.sub(r"(?i)^.*?vlan", "", mode_cell))
    p.extra = " ".join(row)
    if re.search(r"(?i)(?<!no )shutdown", p.extra):
        p.shutdown = True          # 「未使用・shutdown」「P1まで shutdown」など、止める予定が設計に書いてある
    if re.search(r"(?i)po\s*\d+\s*メンバー|po\d+\)", " ".join(row)):
        m2 = re.search(r"(?i)po\s*(\d+)", " ".join(row))
        if m2:
            p.channel = "po" + m2.group(1)
    p.desc = _cell(row, cols.get("peer")) or _cell(row, cols["desc"])
    if "shutdown" in p.desc.lower() and "no shutdown" not in p.desc.lower():
        p.shutdown = True
    return p


def _add_design(inv: Inventory, p: Port) -> None:
    k = p.key()
    old = inv.design.get(k)
    if old is None:
        inv.design[k] = p
        return
    # 同じポートが2つの資料に出てくる → 値を比べて食い違いを事実にする
    diffs = []
    if old.mode and p.mode and old.mode != p.mode:
        diffs.append("モード %s / %s" % (old.mode, p.mode))
    if old.vlan and p.vlan and old.vlan != p.vlan:
        diffs.append("所属VLAN %s / %s" % (old.vlan, p.vlan))
    if old.allowed and p.allowed and old.allowed != p.allowed:
        diffs.append("許可VLAN %s / %s" % (_fmt(old.allowed), _fmt(p.allowed)))
    if old.ip and p.ip and old.ip.split("/")[0] != p.ip.split("/")[0]:
        diffs.append("IP %s / %s" % (old.ip, p.ip))
    if diffs:
        inv.facts.append(Fact("doc_conflict", p.device, p.ifname, 2 if "VLAN" in " ".join(diffs) else 3,
                              "資料同士で %s %s の値が食い違う（%s）" % (p.device, p.ifname, "、".join(diffs)),
                              [old.source, p.source]))
    for attr in ("mode", "vlan", "ip", "desc", "channel"):
        if not getattr(old, attr) and getattr(p, attr):
            setattr(old, attr, getattr(p, attr))
    if not old.allowed and p.allowed:
        old.allowed = p.allowed


def _fmt(vs: Set[int]) -> str:
    return ",".join(str(v) for v in sorted(vs))


_ROLE_TO_COL = {"device": "device", "ifname": "ifname", "mode": "mode", "vlan": "vlan", "allowed": "allowed", "ip": "ip",
                "desc": "desc", "network": "network", "cidr": "cidr", "gw": "gw", "name": "name", "hostip": "hostip"}
KIND_JA = {"port": "ポート表", "segment": "セグメント表", "host": "端末表", "vlan": "VLAN 定義", "link": "リンク表", "unknown": "読まなかった"}


def resolve_tables(inv: Inventory, tables: List[Table], devices: Set[str], overrides: Optional[Dict] = None,
                   llm: Optional[Tuple[str, str]] = None, llm_budget: int = 5) -> None:
    """表ごとに列の役割と種類を決める（同義語＋中身の形 → 決まらなければ手元のモデル → 人の直し）。"""
    overrides = overrides or {}
    for t in tables:
        roles, kind, why = colmod.infer(t.headers, t.rows, devices)
        via = "規則"
        hs_low = " ".join(h.lower() for h in t.headers)
        if ("サブネット" in hs_low or "subnet" in hs_low) and re.search(r"[ab]側|端|end", hs_low, re.I):
            kind = "link"
        if kind == "unknown" and llm and llm_budget > 0 and len(t.headers) >= 2 and t.rows:
            percol = [colmod._shape_scores([r[i] if i < len(r) else "" for r in t.rows], devices) for i in range(len(t.headers))]
            netty = any(sc.get("ifname", 0) >= 2 or sc.get("ip", 0) >= 2 or sc.get("device", 0) >= 1 or sc.get("host", 0) >= 1 for sc in percol)
            if netty and len(t.rows) >= 2:
                llm_budget -= 1
                got = colmod.llm_roles(t.headers, t.rows, llm[0], llm[1])
                if got:
                    roles, kind, via = got, colmod.kind_of(got), "手元のモデル（%s）" % llm[1]
        key = "%s:%d" % (t.source, t.line)
        if key in overrides:
            ov = overrides[key]
            roles = {r: t.headers.index(h) for r, h in ov.get("roles", {}).items() if h in t.headers}
            kind = ov.get("kind") or colmod.kind_of(roles)
            via = "人が直した対応"
        cols: Dict[str, Optional[int]] = {k: None for k in _COLS}
        for r, i in roles.items():
            if r in _ROLE_TO_COL:
                cols[_ROLE_TO_COL[r]] = i
        if "peer" in roles:
            cols["peer"] = roles["peer"]
        elif "host" in roles and kind == "port":
            cols["peer"] = roles["host"]      # ポート表の「端末」の列は、接続先として読む
        if "host" in roles:
            cols["host"] = roles["host"]
        if cols["vlan"] is None and cols["ip"] is not None and "vlan" in t.headers[cols["ip"]].lower():
            cols["vlanip"] = cols["ip"]
        rep = {"source": t.source, "line": t.line, "heading": t.heading, "headers": t.headers, "kind": kind,
               "kind_ja": KIND_JA.get(kind, kind), "roles": {r: t.headers[i] for r, i in roles.items()}, "via": via,
               "rows": len(t.rows), "read": 0}
        inv.read_report.append(rep)
        inv._roles[id(t)] = (cols, kind, rep)

def read_tables(inv: Inventory, tables: List[Table]) -> None:
    for t in tables:
        cols, kind, rep = inv._roles[id(t)]
        src0 = t.source
        hs_low = " ".join(h.lower() for h in t.headers)
        # 1) セグメント表（ネットワーク列＋VLAN 列 or GW 列）
        net_h = t.headers[cols["network"]].lower() if cols["network"] is not None else ""
        if kind == "segment":
            for n, row in enumerate(t.rows):
                net = _cell(row, cols["network"])
                m = IP_RE.search(net)
                if not m:
                    continue
                prefix = m.group(2) or re.sub(r"\D", "", _cell(row, cols["cidr"])) or "24"
                vl = parse_vlans(_cell(row, cols["vlan"])) if cols["vlan"] is not None else set()
                gw = IP_RE.search(_cell(row, cols["gw"]))
                name = _cell(row, cols["name"]) or _cell(row, 0)
                try:
                    network = str(ipaddress.ip_network("%s/%s" % (m.group(1), prefix), strict=False))
                except ValueError:
                    continue
                inv.segments.append(Segment(name, network, sorted(vl)[0] if vl else None,
                                            gw.group(1) if gw else "", "%s:%d" % (src0, t.line + 2 + n)))
                rep["read"] += 1
                if vl and cols["name"] is not None and _cell(row, cols["name"]) and len(vl) == 1:
                    inv.vlan_names.setdefault(sorted(vl)[0], _cell(row, cols["name"]))
            continue
        # 2) VLAN 定義表
        if kind == "vlan":
            for row in t.rows:
                vs = parse_vlans(_cell(row, cols["vlan"]))
                if len(vs) == 1:
                    inv.vlan_names[vs.pop()] = _cell(row, cols["name"])
                    rep["read"] += 1
            continue
        # 3) P2P リンク表（"A側（IP）" "B側（IP）" とサブネット）→ サブネット外の IP を事実に
        if kind == "link":
            ci = next((i for i, h in enumerate(t.headers) if "サブネット" in h or "subnet" in h.lower()), None)
            for n, row in enumerate(t.rows):
                m = IP_RE.search(_cell(row, ci))
                if not m or not m.group(2):
                    continue
                net = ipaddress.ip_network("%s/%s" % (m.group(1), m.group(2)), strict=False)
                for j, c in enumerate(row):
                    if j == ci:
                        continue
                    for ip, _ in IP_RE.findall(c):
                        try:
                            if ipaddress.ip_address(ip) not in net:
                                devm = re.match(r"\s*([A-Za-z][\w-]*)\s*[:：]", c)
                                inv.facts.append(Fact("ip_outside_subnet", norm_dev(devm.group(1)) if devm else "", "", 3,
                                                      "%s はリンクのサブネット %s の外にある（表の行: %s）" % (ip, net, " | ".join(row)),
                                                      ["%s:%d" % (src0, t.line + 2 + n)]))
                        except ValueError:
                            pass
            continue
        # 4) ポート表
        if kind != "port":
            continue
        devs = _heading_devices(t.heading) if cols["device"] is None else []
        if cols["device"] is None and len(devs) != 1:
            continue
        last_dev = ""
        for n, row in enumerate(t.rows):
            dev = _cell(row, cols["device"]) if cols["device"] is not None else devs[0]
            if not dev and last_dev:
                dev = last_dev
            if not dev or not HOST_RE.match(dev.strip()) or re.match(r"(?i)^(loopback|vlan|ethernet|gigabit|fastethernet|port-channel|tunnel|svi|eth\d|e\d)", dev.strip()):
                continue
            last_dev = dev
            src = "%s:%d" % (src0, t.line + 2 + n)
            p = _port_from_row(dev, row, cols, src)
            if p is None:
                continue
            rep["read"] += 1
            inv.devices.add(p.device)
            _add_design(inv, p)
            inv._host_hints.append((p, src, _cell(row, cols["hostip"]) if cols["hostip"] is not None else ""))


_HOST_DESC = re.compile(r"^\s*([A-Za-z][A-Za-z0-9_.-]*)\s*(?:[(（]\s*(\d{1,3}(?:\.\d{1,3}){3})[^)）]*[)）])?\s*(?:収容|接続|eth\d+|$)")


def detect_hosts(inv: Inventory) -> None:
    """ポートの説明（"pc-sales収容" "PC-1 (10.10.10.1) 収容" "pc-a eth1"）から端末を拾う。機器名は除く。"""
    for p, src, hip in inv._host_hints:
        if p.mode in ("trunk", "loopback", "svi") or p.channel:
            continue
        m = _HOST_DESC.match(p.desc or "")
        if not m:
            continue
        name = m.group(1).lower()
        if name in inv.devices or re.match(r"(?i)^(vlan|po|port|eth|e\d|gi|fa|te|lo|lacp|p\d+|area)", name):
            continue
        ip = m.group(2) or (IP_RE.search(hip).group(1) if hip and IP_RE.search(hip) else "")
        inv.hosts.append(Host(name, p.device, p.ifname, p.vlan, ip, src))


def read_endpoint_tables(inv: Inventory, tables: List[Table]) -> None:
    """端末の表（"ホスト | IP" "機器名 | 接続先 (VLAN) | IP | GW" など）。列は推定した役割で読む。"""
    for t in tables:
        cols, kind, rep = inv._roles[id(t)]
        if kind != "host":
            continue
        ni = cols.get("host")
        if ni is None:
            ni = cols.get("device") if cols.get("device") is not None else (cols.get("name") if cols.get("name") is not None else cols.get("peer"))
        ii = cols.get("hostip") if cols.get("hostip") is not None else cols.get("ip")
        gi = cols.get("gw")
        ci = cols.get("peer") if cols.get("peer") is not None and cols.get("peer") != ni else None
        if ni is None or ii is None:
            continue
        for n, row in enumerate(t.rows):
            name = re.split(r"[\s(（]", _cell(row, ni).strip())[0].lower()
            m = IP_RE.search(_cell(row, ii))
            if not name or not m or name in inv.devices or not re.match(r"^[a-z][a-z0-9_.-]*$", name):
                continue
            rep["read"] += 1
            gw = IP_RE.search(_cell(row, gi)) if gi is not None else None
            sw, vlan = "", None
            if ci is not None:
                c = _cell(row, ci)
                dm = re.match(r"\s*([A-Za-z][A-Za-z0-9_.-]*)", c)
                if dm and norm_dev(dm.group(1)) in inv.devices:
                    sw = norm_dev(dm.group(1))
                vm = re.search(r"(?i)vlan\s*(\d{1,4})", c)
                vlan = int(vm.group(1)) if vm else None
            src = "%s:%d" % (t.source, t.line + 2 + n)
            h = next((x for x in inv.hosts if x.name == name), None)
            if gw:
                inv._gateways.add(gw.group(1))
            if h:
                h.ip = h.ip or m.group(1)
                h.vlan = h.vlan or vlan
                continue
            port = next((p for p in inv.design.values() if p.device == sw and p.mode == "access" and p.vlan == vlan), None) if sw else None
            inv.hosts.append(Host(name, sw, port.ifname if port else "", vlan, m.group(1), src))


def derive_segments(inv: Inventory) -> None:
    """IP 表に無い利用者セグメントを、機器の口の IP（/29 以下の広さ）から作る。ルーテッドアクセス向け。"""
    for p in list(inv.design.values()) + list(inv.config.values()):
        if not p.ip or "/" not in p.ip or p.mode in ("loopback",):
            continue
        try:
            iface = ipaddress.ip_interface(p.ip)
        except ValueError:
            continue
        if iface.network.prefixlen >= 30 or iface.network.prefixlen < 16:
            continue
        if any(ipaddress.ip_address(str(iface.ip)) in ipaddress.ip_network(s.network) for s in inv.segments if s.network):
            continue
        vlan = int(p.ifname[4:]) if p.ifname.startswith("vlan") and p.ifname[4:].isdigit() else None
        inv.segments.append(Segment("%s %s" % (p.device, p.ifname), str(iface.network), vlan, str(iface.ip), p.source))


# ---------------------------------------------------------------- 設定だけでも作れる事実（設計書が無くても動く）
_PEER_RE = re.compile(r"(?i)(?:to[_\s-]+|向け|->\s*)")


def _named_peers(desc: str, devices: Set[str]) -> List[str]:
    """説明欄に出てくる機器名（"Uplink_to_CORE01_Gi1/0/11" "to br-edge E0/2" "TO-core-n3a"）。"""
    low = desc.lower()
    out = []
    for d in sorted(devices, key=len, reverse=True):
        if re.search(r"(?<![a-z0-9])%s(?![a-z0-9])" % re.escape(d), low) and d not in out:
            out.append(d)
    return out


def config_hosts(inv: Inventory) -> None:
    """設定の説明欄から端末の場所を作る（"to hq-pc eth1 (VLAN10)" "web-01" "PC_sales-01"）。機器名は除く。"""
    known = {h.name for h in inv.hosts}
    for p in inv.config.values():
        if not p.desc or p.mode in ("trunk", "loopback", "svi") or p.shutdown and not p.ip:
            continue
        if _named_peers(p.desc, inv.devices) or re.search(r"(?i)mgmt|管理|uplink|downlink|wan|carrier|isp", p.desc):
            continue
        m = re.search(r"(?i)(?:^|to[_\s-]+|pc_|srv_|prn_)([a-z][a-z0-9_.-]*[a-z0-9])", p.desc)
        if not m:
            continue
        name = m.group(1).lower()
        if name in known or name in inv.devices or len(name) < 3:
            continue
        vm = re.search(r"(?i)vlan\s*(\d+)", p.desc)
        vlan = p.vlan or (int(vm.group(1)) if vm else None)
        ip = ""
        inv.hosts.append(Host(name, p.device, p.ifname, vlan, ip, p.source))
        known.add(name)


def config_facts(inv: Inventory) -> None:
    """設定同士の食い違い・異常。設計書が無くても出せる物だけ。"""
    ports = list(inv.config.values())
    # 1) IP か説明欄があるのに shutdown（設計書に載っていない口だけ。載っている口は compare_design_config が見る）
    for p in ports:
        if p.shutdown and (p.ip or (p.desc and not re.search(r"(?i)unused|未使用|reserve|予備", p.desc))) and p.key() not in inv.design:
            if p.ifname.startswith("vlan"):
                inv.facts.append(Fact("config_anomaly", p.device, p.ifname, 3, "%s %s（SVI・L3 の口。IP %s）が shutdown されている" % (p.device, p.ifname, p.ip or "なし"), [p.source]))
            else:
                inv.facts.append(Fact("config_anomaly", p.device, p.ifname, 1, "%s %s（%s）が shutdown されている" % (p.device, p.ifname, p.ip or p.desc[:30]), [p.source]))
    # 2) 説明欄で互いを名指ししているリンクの両端を突き合わせる
    for p in ports:
        if not p.desc:
            continue
        for peer in _named_peers(p.desc, inv.config_devices - {p.device}):
            back = [q for q in ports if q.device == peer and p.device in _named_peers(q.desc, inv.config_devices)]
            if not back:
                continue
            if p.mode == "routed" and p.ip and all(q.ip for q in back):
                try:
                    mine = ipaddress.ip_interface(p.ip).network
                    if not any(ipaddress.ip_interface(q.ip).network == mine for q in back):
                        inv.facts.append(Fact("config_mismatch", p.device, p.ifname, 3,
                                              "%s %s（%s）と相手 %s %s（%s）が別のサブネット。リンクの両端の IP の食い違い" % (p.device, p.ifname, p.ip, peer, back[0].ifname, back[0].ip),
                                              [p.source, back[0].source]))
                except ValueError:
                    pass
            if p.mode == "trunk" and p.allowed:
                for q in back:
                    if q.mode == "trunk" and q.allowed and (q.allowed - p.allowed):
                        miss = sorted(q.allowed - p.allowed)
                        inv.facts.append(Fact("config_mismatch", p.device, p.ifname, 2,
                                              "%s %s のトランクに VLAN %s が無い（相手 %s %s は %s を許可）。トランクの両端の食い違い" % (p.device, p.ifname, ",".join(map(str, miss)), peer, q.ifname, _fmt(q.allowed)),
                                              [p.source, q.source]))

    # 3) 既定経路の抜け: 上り（WAN・インターネット・上位への /30）がある L3 機器なのに、既定経路も経路制御も無い
    for dev in sorted(inv.config_devices):
        dp = [p for p in ports if p.device == dev]
        has_default = any(r.startswith("0.0.0.0/0") for r in inv.routes.get(dev, []))
        protos = inv.routing.get(dev, set())
        inet = [p for p in dp if p.ip and re.search(r"(?i)internet|isp|carrier|インターネット|プロバイダ", p.desc)]
        up = [p for p in dp if p.mode == "routed" and p.ip and "/" in p.ip and int(p.ip.split("/")[1]) >= 29
              and not re.search(r"(?i)mgmt|管理", p.desc)]
        users = [p for p in dp if p.ip and "/" in p.ip and int(p.ip.split("/")[1]) <= 28 and not re.search(r"(?i)mgmt|管理", p.desc)]
        if has_default:
            continue
        if dev in inv.design_default:
            want, src = inv.design_default[dev]
            inv.facts.append(Fact("design_vs_config", dev, "", 3, "%s の既定経路（ip route 0.0.0.0）が設定に無い。設計では「%s」へ向ける" % (dev, want),
                                  [src] + ([dp[0].source] if dp else [])))
            continue
        if inet and "bgp" not in protos:
            inv.facts.append(Fact("config_anomaly", dev, "", 3, "%s にインターネット向けの口（%s）があるのに、既定経路（ip route 0.0.0.0）が無い" % (dev, inet[0].ifname),
                                  [inet[0].source]))
        elif up and users and not protos and not inv.routes.get(dev):
            inv.facts.append(Fact("config_anomaly", dev, "", 3, "%s は利用者のセグメントと上りのリンク（%s）を持つのに、既定経路も経路制御（OSPF・BGP など）も無い" % (dev, up[0].ifname),
                                  [up[0].source]))


def read_host_tables(inv: Inventory, tables: List[Table]) -> None:
    """（read_endpoint_tables にまとめた。互換のため残す）"""
    return None

# ---------------------------------------------------------------- 設定ファイル（Cisco IOS）
class _Group:
    """interface range の複数ポートへ同じ設定を配る。"""

    def __init__(self, ports):
        object.__setattr__(self, "_ports", ports)

    def __getattr__(self, name):
        return getattr(self._ports[0], name)

    def __setattr__(self, name, value):
        for p in self._ports:
            setattr(p, name, value if not isinstance(value, set) else set(value))


def parse_config(inv: Inventory, doc: Doc) -> None:
    dev = ""
    cur: Optional[Port] = None
    section = ""
    for n, raw in enumerate(doc.text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("!"):
            continue
        m = re.match(r"hostname\s+(\S+)", line)
        if m:
            dev = norm_dev(m.group(1))
            inv.devices.add(dev)
            inv.config_devices.add(dev)
            continue
        m = re.match(r"interface\s+range\s+([A-Za-z-]+)(\d+/)(\d+)\s*-\s*(\d+)", line)
        if m:
            group = []
            for k in range(int(m.group(3)), int(m.group(4)) + 1):
                pp = Port(device=dev, ifname=norm_if("%s%s%d" % (m.group(1), m.group(2), k)), source="%s:%d" % (doc.path, n), shutdown=False)
                inv.config[pp.key()] = pp
                group.append(pp)
            cur = _Group(group)
            section = "if"
            continue
        m = re.match(r"interface\s+(\S+)", line)
        if m:
            cur = Port(device=dev, ifname=norm_if(m.group(1)), source="%s:%d" % (doc.path, n), shutdown=False)
            if cur.ifname.startswith("vlan"):
                cur.mode = "svi"
            elif cur.ifname.startswith("lo"):
                cur.mode = "loopback"
            inv.config[cur.key()] = cur
            section = "if"
            continue
        m = re.match(r"ip route (?!vrf)(\S+) (\S+) (\S+)", line)
        if m and dev:
            try:
                net = ipaddress.ip_network("%s/%s" % (m.group(1), m.group(2)), strict=False)
                inv.routes.setdefault(dev, []).append("%s via %s" % (net, m.group(3)))
            except ValueError:
                pass
        m = re.match(r"router\s+(ospf|bgp|eigrp|rip|isis)\b", line)
        if m and dev:
            inv.routing.setdefault(dev, set()).add(m.group(1))
        if re.match(r"router\s+ospf", line):
            section, cur = "ospf", None
            continue
        if re.match(r"(ip access-list|access-list)\s", line):
            inv.acl_present = True
        if re.match(r"(end|exit|vlan\s+\d+|line\s|router\s|ip\s+route|crypto|ip access-list|ip nat|spanning-tree|write)", line) and section == "if" and not line.startswith(("ip ", "spanning-tree portfast", "spanning-tree bpdu")):
            section, cur = "", None
        if section == "ospf":
            m = re.match(r"network\s+(\S+)\s+(\S+)\s+area\s+(\S+)", line)
            if m:
                inv.ospf.setdefault(dev, []).append("%s %s area %s" % m.groups())
            continue
        if section != "if" or cur is None:
            continue
        if line == "shutdown":
            cur.shutdown = True
        elif line == "no shutdown":
            cur.shutdown = False
        elif line == "no switchport":
            cur.mode = "routed"
        elif (m := re.match(r"switchport mode (access|trunk)", line)):
            cur.mode = m.group(1)
        elif (m := re.match(r"switchport access vlan (\d+)", line)):
            cur.vlan = int(m.group(1))
            cur.mode = cur.mode or "access"
        elif (m := re.match(r"switchport trunk allowed vlan add (.+)", line)):
            cur.allowed = cur.allowed | parse_vlans(m.group(1))
        elif (m := re.match(r"switchport trunk allowed vlan (.+)", line)):
            cur.allowed = parse_vlans(m.group(1))
        elif (m := re.match(r"ip address (\S+) (\S+)", line)):
            try:
                cur.ip = str(ipaddress.ip_interface("%s/%s" % m.groups()))
                if cur.mode in ("", "access"):
                    cur.mode = cur.mode or ("svi" if cur.ifname.startswith("vlan") else "routed")
            except ValueError:
                pass
        elif (m := re.match(r"description (.+)", line)):
            cur.desc = m.group(1)
        elif (m := re.match(r"channel-group (\d+)", line)):
            cur.channel = "po" + m.group(1)
        elif (m := re.match(r"standby (\d+) ip (\S+)", line)):
            if cur.ifname.startswith("vlan"):
                inv.hsrp[(dev, int(cur.ifname[4:]))] = m.group(2)


# ---------------------------------------------------------------- show コマンドの出力
def parse_show(inv: Inventory, doc: Doc) -> None:
    """show ip interface brief / show interfaces status の down を事実にする。"""
    dev = ""
    for n, raw in enumerate(doc.text.splitlines(), 1):
        m = re.match(r"^\s*([A-Za-z][\w-]*)[#>]\s*show", raw)
        if m:
            dev = norm_dev(m.group(1))
            continue
        m = re.match(r"^\s*((?:Gi|Fa|Te|Et|Ethernet|GigabitEthernet|FastEthernet|Vlan|Port-channel|Po)\S*)\s+.*\b(down|notconnect|err-disabled|administratively down)\b", raw, re.I)
        if m and dev:
            st = m.group(2).lower()
            ifn = norm_if(m.group(1))
            inv.facts.append(Fact("status_down", dev, ifn, 3 if ifn.startswith("vlan") else (1 if st in ("down", "notconnect") else 2),
                                  "%s %s の状態が %s（show の出力）" % (dev, ifn, st),
                                  ["%s:%d" % (doc.path, n)]))


# ---------------------------------------------------------------- 設計と設定の突き合わせ
def compare_design_config(inv: Inventory) -> None:
    for k, d in inv.design.items():
        if k[0] not in inv.config_devices:
            continue
        c = inv.config.get(k)
        if c is None:
            if d.mode in ("access", "trunk", "routed", "svi"):
                inv.facts.append(Fact("design_vs_config", d.device, d.ifname, 1 if d.mode != "svi" else 3,
                                      "設計にある %s %s の設定が、設定ファイルに見当たらない" % (d.device, d.ifname), [d.source]))
            continue
        srcs = [d.source, c.source]
        if c.shutdown and not d.shutdown:
            if d.ifname.startswith("vlan"):
                inv.facts.append(Fact("design_vs_config", d.device, d.ifname, 3, "%s %s（SVI・L3 の口）が shutdown されている（設計では使用中）" % (d.device, d.ifname), srcs))
            else:
                inv.facts.append(Fact("design_vs_config", d.device, d.ifname, 1, "%s %s が shutdown されている（設計では使用中）" % (d.device, d.ifname), srcs))
        if d.mode in ("access", "trunk", "routed") and c.mode and d.mode != c.mode:
            inv.facts.append(Fact("design_vs_config", d.device, d.ifname, 2, "%s %s のモードが設計 %s・設定 %s" % (d.device, d.ifname, d.mode, c.mode), srcs))
        if d.mode == "access" and d.vlan and c.vlan and d.vlan != c.vlan:
            inv.facts.append(Fact("design_vs_config", d.device, d.ifname, 2, "%s %s の所属VLANが設計 %d・設定 %d" % (d.device, d.ifname, d.vlan, c.vlan), srcs))
        if d.mode == "access" and d.vlan and c.mode == "access" and c.vlan is None:
            inv.facts.append(Fact("design_vs_config", d.device, d.ifname, 2, "%s %s に access vlan の指定が無い（設計は VLAN %d。既定の VLAN 1 に落ちる）" % (d.device, d.ifname, d.vlan), srcs))
        if d.mode == "trunk" and d.allowed and c.mode == "trunk" and c.allowed:
            miss = d.allowed - c.allowed
            if miss:
                inv.facts.append(Fact("design_vs_config", d.device, d.ifname, 2, "%s %s のトランクで VLAN %s が許可されていない（設計 %s・設定 %s）" % (d.device, d.ifname, _fmt(miss), _fmt(d.allowed), _fmt(c.allowed)), srcs))
        if d.ip and c.ip and d.ip.split("/")[0] != c.ip.split("/")[0]:
            inv.facts.append(Fact("design_vs_config", d.device, d.ifname, 3, "%s %s の IP が設計 %s・設定 %s" % (d.device, d.ifname, d.ip, c.ip), srcs))
        elif d.ip and c.ip and "/" in d.ip and d.ip != c.ip:
            inv.facts.append(Fact("design_vs_config", d.device, d.ifname, 3, "%s %s のマスクが設計 %s・設定 %s" % (d.device, d.ifname, d.ip, c.ip), srcs))


def check_segments(inv: Inventory) -> None:
    """セグメント表の GW と、SVI / HSRP の値を突き合わせる。"""
    # 設計に書かれた GW（セグメント表・端末の表）が、設定のどの口の IP にも HSRP の VIP にも無い（同じサブネットの口が設定にある時だけ）
    design_gws = sorted({sg.gateway for sg in inv.segments if sg.gateway} | set(inv._gateways))
    cfg_ports = [p for p in inv.config.values() if p.ip and "/" in p.ip]
    vips = set(inv.hsrp.values())
    for gw in design_gws:
        try:
            gip = ipaddress.ip_address(gw)
        except ValueError:
            continue
        same = [p for p in cfg_ports if gip in ipaddress.ip_interface(p.ip).network and ipaddress.ip_interface(p.ip).network.prefixlen <= 29]
        if not same or gw in vips or any(p.ip.split("/")[0] == gw for p in same):
            continue
        p = same[0]
        vip_here = sorted(v for (d, vl), v in inv.hsrp.items() if d == p.device and "vlan%d" % vl == p.ifname)
        inv.facts.append(Fact("config_mismatch", p.device, p.ifname, 3,
                              "設計の GW %s が、設定のどの口にも無い（%s %s は %s%s）" % (gw, p.device, p.ifname, p.ip, "・HSRP の VIP は " + ",".join(vip_here) if vip_here else ""),
                              [p.source]))
    for s in inv.segments:
        if not s.vlan or not s.gateway:
            continue
        svis = [p for k, p in inv.design.items() if p.ifname == "vlan%d" % s.vlan and p.ip]
        vips = [v for (d, vl), v in inv.hsrp.items() if vl == s.vlan]
        if svis and s.gateway not in [p.ip.split("/")[0] for p in svis] and s.gateway not in vips:
            try:
                net = ipaddress.ip_network(s.network)
                for p in svis:
                    if ipaddress.ip_address(p.ip.split("/")[0]) not in net:
                        inv.facts.append(Fact("doc_conflict", p.device, p.ifname, 3,
                                              "%s %s の IP %s が、IP 表の VLAN %d（%s）の範囲外" % (p.device, p.ifname, p.ip, s.vlan, s.network),
                                              [p.source, s.source]))
            except ValueError:
                pass


_OVERRIDES: Dict = {}   # engine が設定する: {"roles": {表の場所: {...}}, "llm": (ollama, model) or None}


def build(docs: List[Doc]) -> Inventory:
    inv = Inventory()
    all_tables = [t for d in docs if d.kind != "image-text" for t in d.tables]
    devices = {norm_dev(m) for d in docs if d.kind == "config" for m in re.findall(r"(?m)^\s*hostname\s+(\S+)", d.text)}
    for t in all_tables:
        devices.update(norm_dev(x) for x in _heading_devices(t.heading))
    resolve_tables(inv, all_tables, devices, overrides=_OVERRIDES.get("roles"), llm=_OVERRIDES.get("llm"))
    read_tables(inv, all_tables)
    detect_hosts(inv)
    read_endpoint_tables(inv, all_tables)
    read_host_tables(inv, all_tables)
    for d in docs:
        if d.kind == "config":
            parse_config(inv, d)
        elif d.kind in ("text",) and re.search(r"[#>]\s*show\s", d.text):
            parse_show(inv, d)
    for d in docs:
        if d.kind not in ("markdown", "text"):
            continue
        for n, line in enumerate(d.text.splitlines(), 1):
            m = re.search(r"([A-Za-z][A-Za-z0-9_.-]*)\s*の\s*(?:デフォルトルート|デフォルト経路|既定経路|default route)[^。\n]*?(?:は|を)\s*([^。\n]*?)(?:へ|に向け|宛|$)", line, re.I)
            if m:
                inv.design_default[norm_dev(m.group(1))] = (m.group(2).strip(" 　"), "%s:%d" % (d.path, n))
            # 「サーバ室（172.20.200.0/24）へは、osk-dist-01 から osk-rt-01（172.20.255.2）経由のスタティックルート」
            nm = re.search(r"(\d{1,3}(?:\.\d{1,3}){3}/\d{1,2})", line)
            if nm and re.search(r"経由|スタティック|静的経路|static", line, re.I):
                dm = re.search(r"([A-Za-z][A-Za-z0-9_.-]*)\s*から", line)
                inv.design_routes.append((nm.group(1), norm_dev(dm.group(1)) if dm else "", line.strip(" -・"), "%s:%d" % (d.path, n)))
    compare_design_config(inv)
    config_facts(inv)
    check_segments(inv)
    design_gateways = {sg.gateway for sg in inv.segments if sg.gateway} | set(inv._gateways)
    derive_segments(inv)
    config_hosts(inv)
    # GW とみなすのは、設計に書かれた GW と HSRP の VIP だけ（設定から作ったセグメントの代表の IP は含めない）
    inv._gateways = design_gateways | set(inv.hsrp.values())
    # 画像から読んだ表は確度が低いので、事実には入れない。機器名だけを拾い、表に無い機器を知らせる
    for d in docs:
        if d.kind != "image-text":
            continue
        for t in d.tables:
            for row in t.rows:
                m = re.match(r"\s*([A-Za-z][A-Za-z0-9_.-]*)", row[0] if row else "")
                if m and re.search(r"\d|-", m.group(1)):
                    inv.image_devices.add(norm_dev(m.group(1)))
    hosts = {}
    for h in inv.hosts:
        o = hosts.get(h.name)
        if o is None:
            hosts[h.name] = h
        else:
            o.vlan = o.vlan or h.vlan
            o.ip = o.ip or h.ip
    inv.hosts = [h for h in hosts.values() if h.name not in inv.devices]
    return inv
