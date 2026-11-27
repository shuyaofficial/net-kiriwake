"""取り置きの資料を作る生成器。列名・表の分け方・ポート名の略し方・設定の有無を毎回変え、障害を1つ仕込む。

    python3 -I eval/gen_holdout.py --seed 20261127 --n 12      # eval/generated/<seed>/ に作る（作った物は git に固定してから測る）
    python3 -I eval/run_generated.py --seed 20261127           # 1回だけ回す

手で書いた資料より、書き手の癖が入りにくい。列名には、読み取り側の辞書に無い言い方もわざと混ぜる。
正解は仕込んだ障害から機械的に決める（人が後から合わせない）。
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import random
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

POOLS = {
    "device": ["機器", "スイッチ", "SW名", "装置", "収容SW", "ホスト名", "収容機器"],
    "ifname": ["ポート", "IF", "インターフェース", "I/F", "ポート番号", "IF名"],
    "peer": ["接続先", "つなぐ相手", "対向", "相手先", "接続機器", "接続端末"],
    "mode": ["モード", "種別", "ポート区分", "タイプ"],
    "vlan": ["VLAN", "VLAN ID", "VLAN-No", "所属VLAN", "VID"],
    "memo": ["備考", "メモ", "用途"],
    "sname": ["名前", "部署", "用途", "区分"],
    "net": ["ネットワーク", "セグメント", "サブネット", "NW"],
    "gw": ["GW", "デフォルトGW", "ゲートウェイ"],
    "host": ["ホスト", "端末", "端末名", "PC名"],
    "ip": ["IP", "IPアドレス", "アドレス"],
}
MODE_WORDS = {"access": ["アクセス", "access", "AC"], "trunk": ["トランク", "trunk", "TR"]}
DEPTS = [("営業", "eigyo"), ("経理", "keiri"), ("開発", "dev"), ("総務", "soumu"), ("人事", "jinji"), ("製造", "seizo"), ("企画", "kikaku")]
SITES = ["fuk", "sdj", "ngo", "kbe", "hrs", "kgs", "ngt", "mts", "tkm", "oym"]
FAULTS = ["access_vlan", "trunk_vlan", "svi_shut", "uplink_shut", "default_route", "moved_design_only"]


def portname(style: str, a: int, b: int) -> str:
    return {"full": "GigabitEthernet%d/%d", "gi": "Gi%d/%d", "gig": "Gig%d/%d", "g": "G%d/%d"}[style] % (a, b)


def build_site(rng: random.Random):
    site = rng.choice(SITES)
    core = "%s-core-01" % site
    depts = rng.sample(DEPTS, 2)
    gw_last = rng.choice([1, 254])
    second = rng.randint(20, 200)
    segs = []
    for i, (ja, en) in enumerate(depts):
        vid = rng.choice(range(100, 500, 10)) + i
        net = "10.%d.%d.0/24" % (second, vid % 250)
        segs.append({"ja": ja, "en": en, "vlan": vid, "net": net, "gw": net.replace(".0/24", ".%d" % gw_last)})
    accs = []
    for i, sg in enumerate(segs):
        acc = "%s-acc-%02d" % (site, i + 1)
        style_host = rng.choice(["{en}-pc-{n:02d}", "pc-{en}-{n:02d}", "{en}{n:02d}"])
        hosts = []
        for n in range(1, 3):
            name = style_host.format(en=sg["en"], n=n + i * 10)
            ip = sg["net"].replace(".0/24", ".%d" % (20 + n))
            hosts.append({"name": name, "ip": ip, "port": (0, n), "vlan": sg["vlan"]})
        accs.append({"name": acc, "seg": sg, "hosts": hosts, "uplink": (0, 24), "core_port": (1, i + 1)})
    return {"site": site, "core": core, "segs": segs, "accs": accs, "wan_nh": "10.%d.255.1" % second,
            "wan_ip": "10.%d.255.2" % second}


def design_tables(rng, s, style, omit_host=None):
    pick = {k: rng.choice(v) for k, v in POOLS.items()}
    if pick["sname"] == pick["memo"]:
        pick["memo"] = "備考" if pick["sname"] != "備考" else "メモ"
    trunk_fmt = rng.choice(["{a},{b}", "{a}・{b}", "trunk({a}・{b})"])
    port_rows = []
    for acc in s["accs"]:
        for h in acc["hosts"]:
            port_rows.append([acc["name"], portname(style, *h["port"]), h["name"], rng.choice(MODE_WORDS["access"]), str(h["vlan"]), acc["seg"]["ja"]])
        port_rows.append([acc["name"], portname(style, *acc["uplink"]), "%s %s" % (s["core"], portname(style, *acc["core_port"])),
                          rng.choice(MODE_WORDS["trunk"]), trunk_fmt.format(a=acc["seg"]["vlan"], b=999), "上り"])
        port_rows.append([s["core"], portname(style, *acc["core_port"]), "%s %s" % (acc["name"], portname(style, *acc["uplink"])),
                          rng.choice(MODE_WORDS["trunk"]), trunk_fmt.format(a=acc["seg"]["vlan"], b=999), "下り"])
    port_head = [pick["device"], pick["ifname"], pick["peer"], pick["mode"], pick["vlan"], pick["memo"]]
    seg_head = [pick["sname"], pick["vlan"] if rng.random() < 0.5 else "VLAN", pick["net"], pick["gw"]]
    seg_rows = [[sg["ja"], str(sg["vlan"]), sg["net"], sg["gw"]] for sg in s["segs"]]
    host_head = [pick["host"], pick["ip"]]
    host_rows = [[h["name"], h["ip"]] for acc in s["accs"] for h in acc["hosts"]]
    return port_head, port_rows, seg_head, seg_rows, host_head, host_rows, pick


def md_table(head, rows):
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    out += ["| " + " | ".join(r) + " |" for r in rows]
    return "\n".join(out)


def write_design(rng, s, folder: Path, style: str):
    ph, pr, sh, sr, hh, hr, pick = design_tables(rng, s, style)
    layout = rng.choice(["one_md", "csv_split", "tsv_split", "md_split"])
    route_line = "- %s のデフォルトルートは %s（%s）へ向ける。" % (s["core"], "%s-rt-01" % s["site"], s["wan_nh"])
    if layout == "one_md":
        (folder / "設計.md").write_text("# %s 事務所（架空）\n\n## セグメント\n%s\n\n## ポート\n%s\n\n## 端末\n%s\n\n## 経路\n%s\n" % (
            s["site"], md_table(sh, sr), md_table(ph, pr), md_table(hh, hr), route_line), encoding="utf-8")
    else:
        sep = "\t" if layout == "tsv_split" else ","
        ext = ".tsv" if layout == "tsv_split" else ".csv"
        for name, head, rows in (("ポート", ph, pr), ("セグメント", sh, sr), ("端末", hh, hr)):
            if layout == "md_split":
                (folder / (name + ".md")).write_text("# %s\n\n%s\n" % (name, md_table(head, rows)), encoding="utf-8")
            else:
                buf = io.StringIO()
                csv.writer(buf, delimiter=sep).writerows([head] + rows)
                (folder / (name + ext)).write_text(buf.getvalue(), encoding="utf-8")
        (folder / "経路メモ.md").write_text("# 経路\n%s\n" % route_line, encoding="utf-8")
    return {"layout": layout, "columns": pick, "port_style": style}


def write_configs(s, folder: Path, fault: str):
    cfg = folder / rng_dir_name(s)
    cfg.mkdir(parents=True, exist_ok=True)
    tgt = s["accs"][0]
    for acc in s["accs"]:
        lines = ["hostname %s" % acc["name"], "!"]
        for h in acc["hosts"]:
            v = h["vlan"]
            if fault == "access_vlan" and acc is tgt and h is tgt["hosts"][0]:
                v = s["segs"][1]["vlan"]
            lines += ["interface GigabitEthernet%d/%d" % h["port"], " description %s" % h["name"], " switchport mode access", " switchport access vlan %d" % v, "!"]
        lines += ["interface GigabitEthernet%d/%d" % acc["uplink"], " description %s Gi%d/%d" % ((s["core"],) + acc["core_port"]),
                  " switchport mode trunk", " switchport trunk allowed vlan %d,999" % acc["seg"]["vlan"]]
        if fault == "uplink_shut" and acc is tgt:
            lines.append(" shutdown")
        lines += ["!", "end"]
        (cfg / (acc["name"] + ".cfg")).write_text("\n".join(lines) + "\n", encoding="utf-8")
    lines = ["hostname %s" % s["core"], "!", "ip routing", "!"]
    for acc in s["accs"]:
        allowed = "%d,999" % acc["seg"]["vlan"]
        if fault == "trunk_vlan" and acc is tgt:
            allowed = "999"
        lines += ["interface GigabitEthernet%d/%d" % acc["core_port"], " description %s Gi%d/%d" % ((acc["name"],) + acc["uplink"]),
                  " switchport mode trunk", " switchport trunk allowed vlan %s" % allowed, "!"]
    lines += ["interface GigabitEthernet1/48", " description %s-rt-01" % s["site"], " no switchport", " ip address %s 255.255.255.252" % s["wan_ip"], "!"]
    for sg in s["segs"]:
        lines += ["interface Vlan%d" % sg["vlan"], " ip address %s 255.255.255.0" % sg["gw"]]
        if fault == "svi_shut" and sg is tgt["seg"]:
            lines.append(" shutdown")
        lines.append("!")
    if fault != "default_route":
        lines.append("ip route 0.0.0.0 0.0.0.0 %s" % s["wan_nh"])
    lines.append("end")
    (cfg / (s["core"] + ".cfg")).write_text("\n".join(lines) + "\n", encoding="utf-8")


def rng_dir_name(s):
    return "configs"


def case(rng: random.Random, idx: int, out: Path):
    s = build_site(rng)
    fault = FAULTS[idx % len(FAULTS)]
    style = rng.choice(["full", "gi", "gig", "g"])
    folder = out / ("case%02d_%s" % (idx, fault))
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    with_design = fault in ("moved_design_only", "default_route") or rng.random() < 0.5
    meta = {"fault": fault, "with_design": with_design, "with_configs": fault != "moved_design_only"}
    if with_design:
        meta.update(write_design(rng, s, folder, style))
    if meta["with_configs"]:
        write_configs(s, folder, fault)
    tgt = s["accs"][0]
    other = s["accs"][1]
    h1, h2 = tgt["hosts"]
    core, acc = s["core"], tgt["name"]
    if fault == "access_vlan":
        sym = "%s だけつながらない。%s は平気。" % (h1["name"], h2["name"])
        exp = {"device": [acc], "layer": [2], "ifname": ["gi%d/%d" % h1["port"]]}
    elif fault == "trunk_vlan":
        sym = "%s と %s がどちらもつながらない。%s は平気。" % (h1["name"], h2["name"], other["hosts"][0]["name"])
        exp = {"device": [core, acc], "layer": [2], "ifname": ["gi%d/%d" % tgt["core_port"], "gi%d/%d" % tgt["uplink"]]}
    elif fault == "svi_shut":
        sym = "%s と %s が、GW %s にも ping が通らない。%s は平気。" % (h1["name"], h2["name"], tgt["seg"]["gw"], other["hosts"][0]["name"])
        exp = {"device": [core], "layer": [3], "ifname": ["vlan%d" % tgt["seg"]["vlan"]]}
    elif fault == "uplink_shut":
        sym = "%s と %s が同時につながらなくなった。%s は平気。" % (h1["name"], h2["name"], other["hosts"][0]["name"])
        exp = {"device": [acc, core], "layer": [1, 2], "ifname": ["gi%d/%d" % tgt["uplink"], "gi%d/%d" % tgt["core_port"]]}
    elif fault == "default_route":
        sym = "社内どうしは通るが、全員インターネットに出られない。"
        exp = {"device": [core], "layer": [3], "ifname": []}
    else:
        sym = "%s だけ、席を移してからつながらない。%s は平気。" % (h1["name"], h2["name"])
        exp = {"device": [acc], "layer": [1, 2], "ifname": ["gi%d/%d" % h1["port"]]}
    meta.update({"id": folder.name, "symptom": sym, "expect": exp, "site": s["site"]})
    (folder / ".case.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return meta


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=20261127)
    ap.add_argument("--n", type=int, default=12)
    a = ap.parse_args()
    rng = random.Random(a.seed)
    out = ROOT / "eval" / "generated" / str(a.seed)
    out.mkdir(parents=True, exist_ok=True)
    metas = [case(rng, i, out) for i in range(a.n)]
    (out / "cases.json").write_text(json.dumps(metas, ensure_ascii=False, indent=2), encoding="utf-8")
    print("作った: %d 件 → %s" % (len(metas), out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
