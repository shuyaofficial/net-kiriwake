"""症状と事実の表から「まず何を調べるか・なぜか・次に何を聞くか」を組み立てる。

ここは決定論のコード。判断モデル（judge.py）は、ここで作った候補と質問の中から「選ぶ」だけ。
- 定番の手順: 経路の上の機器を、OSI の下の層から順に見る。
- ただし資料と設定の食い違いなど「事実」が経路の上にあれば、それを先に出す。
- 症状の言葉（GW へは通る・一部だけ・変更の後）で、層の重みを動かす。
"""
from __future__ import annotations

import ipaddress
import re
from dataclasses import asdict, dataclass, field
from typing import Dict, List, Optional, Set

from .model import IP_RE, Fact, Host, Inventory, Segment, norm_dev

LAYER_NAME = {1: "L1 物理", 2: "L2 VLAN・トランク", 3: "L3 経路・GW", 4: "L4 ACL・NAT", 7: "名前解決・アプリ"}


@dataclass
class Symptom:
    text: str
    group: List = field(default_factory=list)   # 同時に落ちている複数の端末（送信元だけで宛先が無い症状）
    unaffected: List[str] = field(default_factory=list)   # 否定の節（影響の無い側）
    gw_ips: List[str] = field(default_factory=list)  # 症状に書かれた GW の IP
    ips: List[str] = field(default_factory=list)
    hosts: List[str] = field(default_factory=list)
    devices: List[str] = field(default_factory=list)
    vlans: List[int] = field(default_factory=list)
    flags: Dict[str, bool] = field(default_factory=dict)


@dataclass
class Endpoint:
    label: str
    ip: str = ""
    host: Optional[str] = None
    device: str = ""
    ifname: str = ""
    vlan: Optional[int] = None
    segment: Optional[str] = None
    gateway: str = ""
    outside: bool = False          # 資料のどのセグメントにも入らない（社外・インターネットなど）


@dataclass
class Candidate:
    id: str
    layer: int
    device: str
    ifname: str
    title: str
    why: str
    commands: List[str]
    evidence: List[str]
    score: float
    kind: str                      # fact / path

    def as_dict(self) -> Dict:
        d = asdict(self)
        d["layer_name"] = LAYER_NAME.get(self.layer, "L%d" % self.layer) if self.layer else "情報が足りない"
        # 根拠: 資料・設定から集計した事実なら「事実」、定番の手順から並べただけなら「推測」
        d["basis"] = {"fact": "事実", "ask": "質問"}.get(self.kind, "推測")
        return d


@dataclass
class Question:
    id: str
    text: str
    why: str
    gain: float


FLAG_PATTERNS = {
    "reach_ng": r"通らない|届かない|疎通|つながらない|繋がらない|接続できない|ping|(?<![A-Za-z])NG(?![A-Za-z])|見えない|アクセスできない|開けない",
    "gw_ok": r"(GW|ゲートウェイ|デフォルトゲートウェイ)[^。、]{0,30}?(通る|届く|(?<![A-Za-z])OK(?![A-Za-z])|返る|返ってくる|成功)",
    "gw_ng": r"(GW|ゲートウェイ|デフォルトゲートウェイ)[^。、]{0,30}?(通らない|届かない|(?<![A-Za-z])NG(?![A-Za-z])|返らない|失敗)",
    "same_vlan_ok": r"同じ(VLAN|セグメント|フロア)[^。]{0,16}(通る|OK|届く|問題ない)",
    "partial": r"一部|特定|だけ|のみ|1台|一台",
    "wide": r"全部|全体|全員|全て|すべて|全拠点|全フロア|みんな",
    "slow": r"遅い|遅延|ロス|断続|切れる|不安定|途切れ|フラップ|flap",
    "change": r"変更|作業|見直|直後|更新|リプレース|入れ替え|作業の後|交換|追加|入れ替え|昨日から|今朝から|設定を入れ|移設|席替え|差し替え",
    "link": r"リンク|ランプ|LED|ケーブル|抜け|物理|光らない|link",
    "dns": r"DNS|名前解決|nslookup|ドメイン名|名前で|名前では|ホスト名で|FQDN|URL",
    "internet": r"インターネット|外部|社外|Web|ウェブ|8\.8\.8\.8|クラウド",
    "app": r"ポート\s*\d+|https?|ssh|SSH|RDP|ファイル共有|SMB|ポータル",
    "sudden": r"急に|突然|いきなり",
    "nowhere": r"どこにも|どこへも|何にも|全部の通信|すべての通信|ネットに出られない|何もできない",
    "routing": r"OSPF|BGP|EIGRP|RIP|経路|ルーティング|スタティック|static route|再配布",
}


def parse_symptom(text: str, inv: Inventory) -> Symptom:
    s = Symptom(text=text)
    s.ips = [m.group(1) for m in IP_RE.finditer(text)]
    low = text.lower()
    names = sorted({h.name for h in inv.hosts}, key=len, reverse=True)
    for n in names:
        if n in low and n not in s.hosts:
            s.hosts.append(n)
    for d in sorted(inv.devices, key=len, reverse=True):
        if re.search(r"(?<![\w-])%s(?![\w-])" % re.escape(d), low) and d not in s.hosts:
            s.devices.append(d)
    s.vlans = [int(v) for v in re.findall(r"(?i)vlan\s*(\d{1,4})", text)]
    # 部署名・セグメント名（「営業部」など）→ VLAN
    for vid, name in inv.vlan_names.items():
        if name and len(name) >= 2 and name in text and vid not in s.vlans:
            s.vlans.append(vid)
    for seg in inv.segments:
        short = re.sub(r"^[A-Za-z]棟\s*|本社\s*", "", seg.name)
        if seg.vlan and short and len(short) >= 2 and short in text and seg.vlan not in s.vlans:
            s.vlans.append(seg.vlan)
    for k, pat in FLAG_PATTERNS.items():
        s.flags[k] = bool(re.search(pat, text, re.I))
    # 否定の節（「経理は平気」「pc-a は問題ない」）に出てくる物は、影響の無い側。範囲に入れない
    s.unaffected = []
    for clause in re.split(r"[。、\n]", text):
        if re.search(r"平気|問題ない|問題なし|正常|使える|使えている|大丈夫|OK|ok|異常なし", clause) and not re.search(r"から|GW|ゲートウェイ|通らない|届かない|つながらない", clause):
            s.unaffected.append(clause)
            s.flags["others_ok_clause"] = True
    if s.unaffected:
        neg = " ".join(s.unaffected).lower()
        s.hosts = [h for h in s.hosts if h not in neg]
        s.devices = [d for d in s.devices if d not in neg]
        keep = []
        for v in s.vlans:
            nm = (inv.vlan_names.get(v) or "")
            segn = [re.sub(r"^[A-Za-z]棟\s*|本社\s*", "", sg.name) for sg in inv.segments if sg.vlan == v]
            words = [w for w in [nm] + segn if w and len(w) >= 2]
            in_neg = any(w in " ".join(s.unaffected) for w in words) or re.search(r"(?i)vlan\s*%d\b" % v, neg)
            in_pos = any(w in re.sub("|".join(map(re.escape, s.unaffected)), "", text) for w in words)
            if in_neg and not in_pos:
                continue
            keep.append(v)
        s.vlans = keep
    if s.flags["gw_ng"]:
        s.flags["gw_ok"] = False
    return s


def _endpoint_from_host(inv: Inventory, h: Host) -> Endpoint:
    seg = inv.segment_for_vlan(h.vlan) if h.vlan else (inv.segment_for_ip(h.ip) if h.ip else None)
    return Endpoint(h.name, h.ip, h.name, h.device, h.ifname, h.vlan or (seg.vlan if seg else None),
                    seg.name if seg else None, seg.gateway if seg else "")


def _endpoint_from_ip(inv: Inventory, ip: str) -> Endpoint:
    h = next((x for x in inv.hosts if x.ip == ip), None)
    if h:
        return _endpoint_from_host(inv, h)
    seg = inv.segment_for_ip(ip)
    if seg is None:
        # 機器の口の IP（Loopback など）か？
        for p in list(inv.design.values()) + list(inv.config.values()):
            if p.ip.split("/")[0] == ip:
                return Endpoint("%s（%s %s）" % (ip, p.device, p.ifname), ip, None, p.device, p.ifname)
        return Endpoint(ip, ip, outside=True)
    if seg.vlan:
        hosts = [x for x in inv.hosts if x.vlan == seg.vlan]
        if len(hosts) == 1:
            ep = _endpoint_from_host(inv, hosts[0])
            ep.label, ep.ip, ep.host = "%s（%s と同じ VLAN）" % (ip, hosts[0].name), ip, None
            return ep
    return Endpoint(ip, ip, None, "", "", seg.vlan, seg.name, seg.gateway)


def _endpoint_from_vlan(inv: Inventory, vlan: int) -> Endpoint:
    seg = inv.segment_for_vlan(vlan)
    hosts = [x for x in inv.hosts if x.vlan == vlan]
    if len(hosts) == 1:
        ep = _endpoint_from_host(inv, hosts[0])
        ep.label = "VLAN %d の端末（例: %s）" % (vlan, hosts[0].name)
        return ep
    return Endpoint("VLAN %d" % vlan, "", None, "", "", vlan, seg.name if seg else None, seg.gateway if seg else "")


def resolve_endpoints(inv: Inventory, s: Symptom) -> List[Endpoint]:
    eps: List[Endpoint] = []
    # 文中に出てきた順に並べる
    items = []
    low = s.text.lower()
    for h in s.hosts:
        items.append((low.find(h), "host", h))
    for m in IP_RE.finditer(s.text):
        items.append((m.start(), "ip", m.group(1)))
    for v in s.vlans:
        m = re.search(r"(?i)vlan\s*%d\b" % v, s.text)
        pos = m.start() if m else min([s.text.find(n) for n in (inv.vlan_names.get(v) or "?",) if s.text.find(n) >= 0] or [10_000])
        items.append((pos, "vlan", v))
    paren_ips: Set[str] = set()
    ok_ref = re.compile(r"^[^。、]{0,12}?(は|も)?(問題ない|平気|正常|通る|大丈夫|OK|ok)")
    for pos, kind, val in sorted(items, key=lambda x: x[0]):
        if kind in ("host", "ip") and eps and pos >= 0:
            tail = s.text[pos + len(str(val)):]
            if ok_ref.match(tail):
                continue        # 「pc-a は問題ない」は比べる相手で、通信の相手ではない
        if kind == "host":
            ep = _endpoint_from_host(inv, next(h for h in inv.hosts if h.name == val))
            # 「hq-pc1 (10.50.10.101)」: 名前の直後のかっこの IP はこの端末の IP（症状の方を優先）
            mm = re.match(r"\s*[（(]\s*(\d{1,3}(?:\.\d{1,3}){3})", s.text[pos + len(val):]) if pos >= 0 else None
            if mm:
                ep.ip = mm.group(1)
                paren_ips.add(mm.group(1))
        elif kind == "ip":
            if val in paren_ips:
                continue
            before = s.text[max(0, pos - 12):pos]
            if val in inv._gateways or re.search(r"(GW|ゲートウェイ)\s*[（(]?\s*$", before):
                s.gw_ips.append(val)
                continue        # 「GW 10.x.x.254 へは通る」の GW は通信の相手ではない
            ep = _endpoint_from_ip(inv, val)
        else:
            ep = _endpoint_from_vlan(inv, val)
        if ep.host and ep.vlan:
            same = [i for i, e in enumerate(eps) if not e.host and not e.ip and e.vlan == ep.vlan]
            if same:
                eps[same[0]] = ep
                continue
        if any((e.ip and e.ip == ep.ip) or (e.host and e.host == ep.host) or (not e.ip and not e.host and e.vlan == ep.vlan and ep.vlan) for e in eps):
            continue
        # 同じ端末を IP と名前の両方で書いた場合はまとめる
        if ep.host and any(e.host == ep.host for e in eps):
            continue
        # 「営業部の pc-101」: 部署（VLAN だけ）と端末が同じ VLAN なら端末に置き換える
        if ep.host and ep.vlan:
            same = [i for i, e in enumerate(eps) if not e.host and not e.ip and e.vlan == ep.vlan]
            if same:
                eps[same[0]] = ep
                continue
        if not ep.host and not ep.ip and ep.vlan and any(e.vlan == ep.vlan for e in eps):
            continue
        eps.append(ep)
    # 症状に GW の IP だけが書いてある: その IP を持つ口 → その VLAN の端末たち、として送信元にする
    if not eps and s.gw_ips:
        for p in list(inv.config.values()) + list(inv.design.values()):
            if p.ip.split("/")[0] == s.gw_ips[0]:
                vlan = int(p.ifname[4:]) if p.ifname.startswith("vlan") and p.ifname[4:].isdigit() else None
                seg = inv.segment_for_ip(s.gw_ips[0])
                eps.append(Endpoint("GW %s（%s %s）の配下の端末" % (s.gw_ips[0], p.device, p.ifname), "", None, "", "", vlan,
                                    seg.name if seg else None, s.gw_ips[0]))
                break
    if s.flags.get("internet") and not any(e.outside for e in eps):
        eps.append(Endpoint("インターネット（社外）", outside=True))
    return eps


def detect_group(s: Symptom, eps: List[Endpoint]) -> List[Endpoint]:
    """「pc-101 と pc-102 が、どこにもつながらない」: 同じ VLAN の複数台が同時に落ちている。
    並べ方（と・、・や）か「どこにも」があり、端末どうしの間に「から」が無いときだけ、まとめて送信元にする。"""
    hosts = [e for e in eps if e.host]
    if len(hosts) < 2:
        return []
    vlans = {e.vlan for e in hosts}
    if len(vlans) != 1 or None in vlans:
        return []
    low = s.text.lower()
    a, b = low.find(hosts[0].host), low.find(hosts[1].host)
    between = low[min(a, b):max(a, b)] if a >= 0 and b >= 0 else ""
    if "から" in between:
        return []
    joined = bool(re.search(r"(と|、|,|や|および|も)\s*$", between.replace(hosts[0].host, "").strip()))
    if joined or s.flags.get("nowhere"):
        return hosts
    return []


def _uplinks(inv: Inventory, device: str) -> List:
    return [p for p in inv.ports_of(device) if p.mode == "trunk"]


def _gw_devices(inv: Inventory, vlan: Optional[int], gateway: str = "") -> List[str]:
    devs: List[str] = []
    if vlan:
        devs = sorted({k[0] for k in list(inv.design) + list(inv.config) if k[1] == "vlan%d" % vlan})
    if not devs and gateway:
        devs = sorted({p.device for p in list(inv.design.values()) + list(inv.config.values()) if p.ip.split("/")[0] == gateway})
    return devs


def _gw_port(inv: Inventory, ep: "Endpoint") -> str:
    if ep.vlan:
        return "vlan%d" % ep.vlan
    for p in inv.design.values():
        if ep.gateway and p.ip.split("/")[0] == ep.gateway:
            return p.ifname
    return ""


def _subnet_devices(inv: Inventory, ip: str) -> List[str]:
    """ip と同じサブネットに口を持つ機器（設定の IP から）。"""
    seg = inv.segment_for_ip(ip) if ip else None
    if seg is None:
        return []
    net = ipaddress.ip_network(seg.network, strict=False)
    out = []
    for p in list(inv.design.values()) + list(inv.config.values()):
        try:
            if p.ip and ipaddress.ip_interface(p.ip).ip in net and p.device not in out:
                out.append(p.device)
        except ValueError:
            pass
    return out


def path_devices(inv: Inventory, eps: List[Endpoint], mentioned: Optional[List[str]] = None) -> List[str]:
    out: List[str] = []
    for ep in eps:
        if ep.device:
            out.append(ep.device)
        out.extend(_subnet_devices(inv, ep.ip))
        for g in _gw_devices(inv, ep.vlan, ep.gateway):
            out.append(g)
    # VLAN だけ分かっている送信元（GW から たどった場合など）: その VLAN を収容・中継する機器も経路に入れる
    for ep in eps:
        if ep.vlan and not ep.device:
            for p in list(inv.config.values()) + list(inv.design.values()):
                if (p.mode == "access" and p.vlan == ep.vlan) or (p.mode == "trunk" and ep.vlan in p.allowed):
                    out.append(p.device)
    out.extend(mentioned or [])
    seen: Set[str] = set()
    return [d for d in out if not (d in seen or seen.add(d))]


# ---------------------------------------------------------------- 候補づくり
def _cid(n: int) -> str:
    return "c%d" % n


def build_candidates(inv: Inventory, s: Symptom, eps: List[Endpoint]) -> List[Candidate]:
    cands: List[Candidate] = []
    path = path_devices(inv, eps, s.devices)
    path_set = set(path)
    vlans_on_path = {e.vlan for e in eps if e.vlan}
    f = s.flags
    local_ok = f.get("gw_ok")           # GW まで届く → 送信元の足元（L1・L2）はほぼ正常
    others_ok = f.get("same_vlan_ok")   # 同じ VLAN のほかの端末は平気 → この端末の足元が怪しい
    mentioned = set(s.devices)
    n = 0

    def add(layer, device, ifname, title, why, cmds, ev, score, kind="path"):
        nonlocal n
        n += 1
        cands.append(Candidate(_cid(n), layer, device, ifname, title, why, cmds, ev, round(score, 1), kind))

    # 1) 事実（食い違い・down）を経路の近さで採点
    for fact in inv.facts:
        on_path = fact.device in path_set
        related_vlan = any(re.search(r"VLAN\s*%d(?!\d)|vlan%d(?!\d)|(?<![\d.])%d(?![\d.])" % (v, v, v), fact.text) for v in vlans_on_path) if vlans_on_path else False
        base = 90 if on_path else (55 if related_vlan else 30)
        if not on_path and fact.kind in ("config_mismatch", "config_anomaly") and "見当たらない" not in fact.text:
            base = max(base, 66)  # 設定同士の異常は、症状から範囲を決められなくても上位に出す
        if on_path and related_vlan:
            base += 8
        if fact.kind == "ip_outside_subnet":
            base -= 10
        if "設定のどの口にも無い" in fact.text:
            base -= 6           # 口ごとの食い違いの方が具体的なので、同点なら口の方を先に
        if "見当たらない" in fact.text:
            base -= 35          # 設定が抜粋のときにも出るので弱い事実
        if "既定経路" in fact.text and (f.get("internet") or f.get("nowhere")):
            base += 20          # 「インターネットに出られない・社内は通る」は既定経路の定番
        if local_ok and fact.layer <= 2 and eps and fact.device == eps[0].device:
            base -= 25          # GW まで届くなら、送信元の足元の L1/L2 は可能性が下がる
        if f.get("change"):
            base += 5
        cmd = _commands_for_fact(fact)
        add(fact.layer, fact.device, fact.ifname, _title_for_fact(fact), fact.text, cmd, fact.sources, base, "fact")

    # 2) 経路に沿った定番の確認（OSI の下から）
    group = s.group
    src = eps[0] if eps else None
    dst = None if group else (eps[1] if len(eps) > 1 else None)
    layer_bias = {1: 0.0, 2: 0.0, 3: 0.0, 4: 0.0, 7: 0.0}
    if local_ok:
        layer_bias[1] -= 25
        layer_bias[2] -= 15
        layer_bias[3] += 15
    if f.get("gw_ng"):
        layer_bias[1] += 8
        layer_bias[2] += 12
    if f.get("link") or f.get("sudden"):
        layer_bias[1] += 15
    if f.get("change"):
        layer_bias[2] += 8
    if f.get("dns"):
        layer_bias[7] += 40
    if f.get("wide"):
        layer_bias[3] += 10
        layer_bias[1] -= 10
    if f.get("app"):
        layer_bias[4] += 10
    if others_ok:
        layer_bias[1] += 10
        layer_bias[2] += 10
        layer_bias[3] -= 10
    if f.get("routing"):
        layer_bias[3] += 10

    for ep, role in ((src, "送信元"), (dst, "宛先")):
        if ep is None or not ep.device or not ep.ifname:
            continue
        port = inv.design.get((ep.device, ep.ifname))
        vl = ep.vlan
        ev = [port.source] if port else []
        side = 0 if role == "送信元" else -3
        if local_ok:
            # GW まで届く: 送信元の足元はさらに下げ、宛先の足元を上げる（層の重みは送信元向けに付けてある）
            side = -10 if role == "送信元" else 25 + 15
        add(1, ep.device, ep.ifname, "%s %s のリンク状態（%s %s の収容ポート）" % (ep.device, ep.ifname, role, ep.label),
            "%s は資料上 %s %s に収容されている。リンクが落ちていれば上の層は全部止まる。%s" % (ep.label, ep.device, ep.ifname, "挿し直した・移設したなら、資料のポートと実際に挿したポートが同じかを先に見る。" if f.get("change") else ""),
            ["show interfaces %s status" % ep.ifname, "show interfaces %s | include line protocol|errors" % ep.ifname], ev, 50 + side + layer_bias[1])
        if vl:
            add(2, ep.device, ep.ifname, "%s %s の所属 VLAN が %d か" % (ep.device, ep.ifname, vl),
                "設計では %s %s は VLAN %d。違う VLAN に入っていると GW にも届かない。" % (ep.device, ep.ifname, vl),
                ["show interfaces %s switchport" % ep.ifname, "show vlan brief"], ev, 56 + side + layer_bias[2])
            add(2, ep.device, ep.ifname, "%s %s の err-disabled・ポートセキュリティ" % (ep.device, ep.ifname),
                "端末を替えた・増やした直後は、ポートセキュリティで止まることがある。",
                ["show port-security interface %s" % ep.ifname, "show interfaces status err-disabled"], ev, 42 + side + layer_bias[2] + (10 if f.get("change") else 0))
            for up in _uplinks(inv, ep.device):
                if up.allowed and vl not in up.allowed:
                    add(2, ep.device, up.ifname, "%s %s のトランクに VLAN %d が無い（資料の値）" % (ep.device, up.ifname, vl),
                        "資料の許可 VLAN %s に VLAN %d が入っていない。" % (",".join(map(str, sorted(up.allowed))), vl),
                        ["show interfaces trunk"], [up.source], 80)
            ups = [u for u in _uplinks(inv, ep.device) if not u.allowed or vl in u.allowed]
            if ups:
                add(2, ep.device, ",".join(u.ifname for u in ups[:2]), "%s の上り（%s）で VLAN %d が通っているか" % (ep.device, "・".join(u.ifname for u in ups[:2]), vl),
                    "上りのトランクで VLAN %d が許可・転送されていないと、GW まで届かない。" % vl,
                    ["show interfaces trunk", "show spanning-tree vlan %d" % vl], [u.source for u in ups[:2]], 48 + side + layer_bias[2])

    for ep, role in ((src, "送信元"), (dst, "宛先")):
        if ep is None or not (ep.vlan or ep.gateway):
            continue
        gws = _gw_devices(inv, ep.vlan, ep.gateway)
        if not gws:
            continue
        seg = inv.segment_for_vlan(ep.vlan) if ep.vlan else (inv.segment_for_ip(ep.ip) if ep.ip else None)
        side = 0 if role == "送信元" else 4
        gport = _gw_port(inv, ep)
        add(3, gws[0], gport, "%s の GW（%s）が %s で生きているか" % ("VLAN %d" % ep.vlan if ep.vlan else ep.label, ep.gateway or "SVI", "・".join(gws)),
            "%s の GW は %s。GW の口が down・HSRP が両方 Standby だと、セグメントの外へ出られない。" % (ep.label, ep.gateway or "資料の SVI"),
            (_svi_cmds(gport) if gport.startswith("vlan") else ["show ip interface brief | include %s" % (gport or "Ethernet"), "show interfaces %s" % gport]) + ["show standby brief"], [seg.source] if seg else [],
            46 + side + layer_bias[3] + (12 if f.get("gw_ng") else 0) + (8 if (role == "宛先" and local_ok) else 0))

    if f.get("routing"):
        gw_dst = _gw_devices(inv, dst.vlan, dst.gateway) if dst else []
        targets = [d for d in s.devices if d in inv.devices] or gw_dst or path[:1]
        for d in targets[:2]:
            add(3, d, "", "%s のルーティング（OSPF の隣接と経路の広告）" % d,
                "症状にルーティングの言葉がある。%s の隣接が張れていない・経路を広告していないと、宛先へ届かない。" % d,
                ["show ip ospf neighbor", "show ip protocols", "show ip route ospf"], [], 52 + layer_bias[3])
    # 宛先がどのセグメントにも無い: 送信元の GW の L3 機器に、宛先を含む経路（スタティック・既定）があるかを設定で見る
    if src and dst and dst.ip and not _subnet_devices(inv, dst.ip):
        try:
            dip = ipaddress.ip_address(dst.ip)
        except ValueError:
            dip = None
        for dev in _gw_devices(inv, src.vlan, src.gateway):
            if dip is None or dev not in inv.config_devices or inv.routing.get(dev):
                continue
            covering = [r for r in inv.routes.get(dev, []) if dip in ipaddress.ip_network(r.split()[0])]
            if covering:
                continue
            ev = [src_ for (net, ddev, txt, src_) in inv.design_routes if dip in ipaddress.ip_network(net, strict=False) and (not ddev or ddev == dev)]
            txt = next((t for (net, ddev, t, _s) in inv.design_routes if dip in ipaddress.ip_network(net, strict=False)), "")
            add(3, dev, "", "%s に宛先 %s への経路が無い" % (dev, dst.ip),
                "%s の設定に、%s を含む経路（スタティックも既定も）が無く、経路制御も動いていない。%s" % (dev, dst.ip, ("設計: 「%s」" % txt) if txt else ""),
                ["show ip route %s" % dst.ip, "show running-config | include ip route"], ev, 92 + (6 if ev else 0), "fact")
    # 拠点をまたぐ通信（出口が別の機器）なら、WAN の境目（BGP・VPN）を候補にする
    wan = inv.wan_devices()
    if src and dst and wan and (src.ip or src.vlan) and (dst.ip or dst.outside):
        same_site = bool(src.ip and dst.ip and src.ip.split(".")[:2] == dst.ip.split(".")[:2])
        if not same_site:
            for d in wan[:2]:
                add(3, d, "", "拠点の出口 %s の BGP・VPN（拠点間の経路の受け渡し）" % d,
                    "宛先は別の拠点・社外にある。拠点の中が平気で拠点間だけ通らないなら、出口の隣接と広告している経路を見る。",
                    ["show ip bgp summary", "show ip bgp", "show ip route %s" % (dst.ip or "0.0.0.0")], [],
                    50 + layer_bias[3] + (12 if re.search(r"拠点|支社|本社|WAN|VPN", s.text) else 0) + (10 if local_ok else 0))
    if src and dst and (src.vlan != dst.vlan or dst.outside or not dst.vlan):
        target = dst.ip or (inv.segment_for_vlan(dst.vlan).network if dst.vlan and inv.segment_for_vlan(dst.vlan) else dst.label)
        gw_src = _gw_devices(inv, src.vlan, src.gateway)
        dev = gw_src[0] if gw_src else (src.device or "")
        add(3, dev, "", "%s から宛先 %s への経路があるか" % (dev or "送信元の GW", target),
            "セグメントをまたぐ通信。送信元の GW が宛先の経路を持っていないと、GW までは届いても先へ行けない。",
            ["show ip route %s" % (dst.ip or target.split("/")[0]), "show ip ospf neighbor"], [], 44 + layer_bias[3] + (20 if local_ok else 0) + (8 if dst.outside else 0))
        if dst.outside:
            add(4, "", "", "出口の NAT・経路（インターネット向け）",
                "社外宛てだけ通らないなら、出口の既定経路と NAT を見る。",
                ["show ip route 0.0.0.0", "show ip nat translations"], [], 40 + layer_bias[4] + (15 if local_ok else 0))
    if inv.acl_present or f.get("app"):
        add(4, dst.device if dst else "", "", "経路上の ACL・フィルタ", "ping は通るのに特定のアプリだけ通らない場合は、ACL を疑う。",
            ["show access-lists", "show ip interface | include access list"], [], 30 + layer_bias[4] + (25 if f.get("app") and local_ok else 0))
    if f.get("dns"):
        add(7, "", "", "名前解決（DNS）", "IP では通るのに名前で通らないなら DNS。",
            ["nslookup <名前>", "端末の DNS サーバ設定"], [], 40 + layer_bias[7])
    if not eps:
        add(1, "", "", "影響範囲の確認（どの端末・どの VLAN か）", "症状の文から送信元と宛先を特定できなかった。範囲が決まると見る機器が絞れる。",
            ["影響のある端末の IP と収容ポートを聞く"], [], 35)
    if group:
        # 同じ VLAN の複数台が同時に落ちている → 共通の上位（上りのトランク・GW）を先に、1台分のポートは後に
        vl = group[0].vlan
        names = "・".join(e.host for e in group)
        own_ports = {(e.device, e.ifname) for e in group}
        for c in cands:
            if (c.device, c.ifname) in own_ports:
                c.score = round(c.score - 25, 1)
        devs = sorted({e.device for e in group if e.device})
        if len(devs) == 1:
            d = devs[0]
            ups = [u for u in _uplinks(inv, d) if not u.allowed or vl in u.allowed]
            if ups:
                add(2, d, ",".join(u.ifname for u in ups[:2]), "%s の上り（%s）で VLAN %d が通っているか（%s に共通）" % (d, "・".join(u.ifname for u in ups[:2]), vl, names),
                    "%s は同じ %s の同じ VLAN %d に収容されている。同時に落ちたなら、1台ずつのポートより共通の上り（トランク）を先に疑う。" % (names, d, vl),
                    ["show interfaces trunk", "show interfaces %s status" % ups[0].ifname, "show spanning-tree vlan %d" % vl], [u.source for u in ups[:2]],
                    74 + layer_bias[2])
            add(1, d, "", "%s 本体と上りのリンク（%s に共通）" % (d, names),
                "共通のスイッチが止まった・上りのケーブルが抜けた場合も、同じ VLAN の全台が同時に落ちる。",
                ["show interfaces status", "show logging | include LINK|UPDOWN"], [], 62 + layer_bias[1])
        gws = _gw_devices(inv, vl, group[0].gateway)
        for c in cands:
            if gws and c.device == gws[0] and c.layer == 3 and "GW" in c.title:
                c.score = round(c.score + 14, 1)
    # 「dist-a1 を保守で止めたら」: 止めた機器はきっかけ。切り替わった先（同じ VLAN の GW を持つ相方）を疑う
    stopped = {d for d in mentioned if re.search(r"%s\s*を?\s*(保守で|メンテで|試験で)?\s*(止め|停止|落と|切り離|再起動|シャットダウン)" % re.escape(d), s.text, re.I)}
    if stopped:
        peer_ports = {(k[0], k[1]) for k in list(inv.design) + list(inv.config)
                      if k[1].startswith("vlan") and k[0] not in stopped
                      and any((sd, k[1]) in inv.design or (sd, k[1]) in inv.config for sd in stopped)}
        for c in cands:
            if (c.device, c.ifname) in peer_ports:
                c.score = round(c.score + 12, 1)
    for c in cands:
        if c.device and c.device in mentioned and c.device not in stopped:
            c.score = round(c.score + (25 if f.get("change") else 8), 1)   # 直前に変更した機器から見る（定番の手順）
    cands.sort(key=lambda c: (-c.score, c.layer))
    return cands


def _title_for_fact(f: Fact) -> str:
    if f.kind == "design_vs_config":
        return "設計と設定の食い違い: %s %s" % (f.device, f.ifname)
    if f.kind == "doc_conflict":
        return "資料同士の食い違い: %s %s" % (f.device, f.ifname)
    if f.kind == "config_mismatch":
        return "設定同士の食い違い: %s %s" % (f.device, f.ifname)
    if f.kind == "config_anomaly":
        return "設定の異常: %s %s" % (f.device, f.ifname)
    if f.kind == "status_down":
        return "show で down: %s %s" % (f.device, f.ifname)
    return "資料の誤りの疑い: %s" % (f.device or "IP 表")


def _svi_cmds(ifname: str) -> List[str]:
    n = ifname[4:]
    return ["show ip interface brief | include Vlan%s" % n, "show interfaces vlan %s" % n]


def _commands_for_fact(f: Fact) -> List[str]:
    if f.ifname.startswith("vlan") and f.ifname[4:].isdigit():
        return _svi_cmds(f.ifname) + (["show standby brief"] if f.layer == 3 else [])
    if f.layer == 1:
        return ["show interfaces %s status" % (f.ifname or "")]
    if f.layer == 2:
        return ["show interfaces %s switchport" % (f.ifname or ""), "show interfaces trunk", "show vlan brief"]
    return ["show ip interface brief", "show ip route", "show running-config interface %s" % (f.ifname or "")]


# ---------------------------------------------------------------- 質問づくり
def build_questions(inv: Inventory, s: Symptom, eps: List[Endpoint], cands: List[Candidate]) -> List[Question]:
    qs: List[Question] = []
    f = s.flags
    src = eps[0] if eps else None
    dst = None if s.group else (eps[1] if len(eps) > 1 else None)

    def q(text, why, gain):
        qs.append(Question("q%d" % (len(qs) + 1), text, why, gain))

    if not src:
        q("症状が出ている端末の IP アドレスと、つないでいるスイッチ・ポートを教えてください。", "送信元が決まらないと、見る機器を絞れない。", 90)
    elif not src.device:
        q("%s はどのスイッチのどのポートに収容されていますか？" % src.label, "資料のポート表から収容ポートを特定できなかった。", 70)
    if src and not dst and not f.get("internet") and not (s.group or f.get("nowhere")):
        q("どこへの通信が通りませんか？（宛先の IP・サーバ名・インターネット）", "宛先によって、見る層が L2 か L3 かに分かれる。", 80)
    if src and src.gateway and not (f.get("gw_ok") or f.get("gw_ng")):
        q("%s からデフォルトゲートウェイ %s へ ping は通りますか？" % (src.label, src.gateway),
          "通るなら L1・L2 はほぼ正常で、L3 から先に絞れる。通らないなら足元（ポート・VLAN）に絞れる。", 85)
    if not (f.get("partial") or f.get("wide") or f.get("same_vlan_ok") or s.group):
        q("同じ VLAN のほかの端末も同じ症状ですか？（1台だけか、全体か）", "1台だけなら端末とポート、全体なら GW や上位の機器を疑う。", 75)
    if not f.get("change"):
        q("症状が出る前に、設定変更・機器交換・配線の変更はありましたか？", "直前の変更は、いちばん多い原因。変更した場所から見る。", 65)
    if src and src.device and src.device not in inv.config_devices:
        q("%s の show running-config（または show interfaces status）をフォルダに入れられますか？" % src.device,
          "設計書だけでは実機の状態が分からない。設定があれば設計との食い違いをコードで探せる。", 60)
    conflicts = [c for c in cands if c.kind == "fact" and c.title.startswith("資料同士")]
    if conflicts:
        q("資料で値が食い違っています（%s）。実機はどちらの資料に合わせて作りましたか？" % conflicts[0].device,
          conflicts[0].why, 55)
    if f.get("slow"):
        q("通らないのは常にですか、ときどき（断続的）ですか？ いつからですか？", "断続ならループ・二重化の切替・回線品質、常にならば設定を疑う。", 50)
    qs.sort(key=lambda x: -x.gain)
    return qs


@dataclass
class Result:
    symptom: Symptom
    endpoints: List[Endpoint]
    candidates: List[Candidate]
    questions: List[Question]
    path: List[str]

    def as_dict(self) -> Dict:
        return {
            "symptom": asdict(self.symptom),
            "endpoints": [asdict(e) for e in self.endpoints],
            "path": self.path,
            "group": [e.host for e in self.symptom.group],
            "candidates": [c.as_dict() for c in self.candidates],
            "questions": [asdict(q) for q in self.questions],
        }


def run(inv: Inventory, symptom_text: str) -> Result:
    s = parse_symptom(symptom_text, inv)
    eps = resolve_endpoints(inv, s)
    s.group = detect_group(s, eps)
    cands = build_candidates(inv, s, eps)
    qs = build_questions(inv, s, eps, cands)
    if not cands:
        # 空で返さない: 場所を決められなかったことと、まず答えてほしいことを返す
        first_q = qs[0].text if qs else "症状が出ている端末の IP アドレスと、つないでいるスイッチ・ポートを教えてください。"
        cands = [Candidate("c0", 0, "", "", "資料から場所を決められなかった。まずこれを教えてください",
                           "症状の端末・IP・機器が、読んだ資料のどこにも見つからなかった（またはセグメントを決められなかった）。" + first_q,
                           [], [], 0.0, "ask")]
    return Result(s, eps, cands, qs, path_devices(inv, eps, s.devices))
