"""生成器で作った取り置きを1回だけ回す。正解は生成時に機械的に決めた物（eval/generated/<seed>/cases.json）。

    python3 -I eval/run_generated.py --seed 20261127
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("KIRIWAKE_TABLE_LLM", "0")
from kiriwake import engine  # noqa: E402
sys.path.insert(0, str(ROOT / "eval"))
from run_eval import hit  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=20261127)
    a = ap.parse_args()
    base = ROOT / "eval" / "generated" / str(a.seed)
    cases = json.loads((base / "cases.json").read_text(encoding="utf-8"))
    rows, t1, t3 = [], 0, 0
    for c in cases:
        res = engine.analyze(str(base / c["id"]), c["symptom"], judge="off")
        cands = res["candidates"]
        h1 = bool(cands) and hit(cands[0], c["expect"])
        h3 = any(hit(x, c["expect"]) for x in cands[:3])
        t1 += h1
        t3 += h3
        rd = res["reading"]
        rows.append((c, h1, h3, cands[0] if cands else None, rd))
        print("%s %s | 1位: %s %s L%s | 端末%d・ポート%d・%s" % ("当たり" if h1 else "外れ  ", c["id"], cands[0]["device"], cands[0]["ifname"], cands[0]["layer"],
              rd["hosts"], rd["design_ports"] + rd["config_ports"], c.get("layout", "設計なし")), flush=True)
    n = len(cases)
    print("\n1位で当たり %d/%d、上位3つに入る %d/%d（seed %d）" % (t1, n, t3, n, a.seed))
    md = ["# 生成器の取り置き seed %d（%s）" % (a.seed, dt.datetime.now().strftime("%Y-%m-%d %H:%M")), "",
          "1位で当たり **%d/%d**、上位3つ **%d/%d**" % (t1, n, t3, n), "",
          "| 筋書き | 資料の形 | 列名 | ポート名 | 1位 | 上位3 | 1位に出た調査 | 読めた端末・ポート |", "|---|---|---|---|---|---|---|---|"]
    for c, h1, h3, top, rd in rows:
        cols = "・".join(c.get("columns", {}).values()) if c.get("columns") else "-"
        md.append("| %s | %s | %s | %s | %s | %s | %s %s L%s %s | %d・%d |" % (
            c["id"], c.get("layout", "設定だけ"), cols, c.get("port_style", "-"), "○" if h1 else "×", "○" if h3 else "×",
            top["device"], top["ifname"], top["layer"], top["title"][:30], rd["hosts"], rd["design_ports"] + rd["config_ports"]))
    (ROOT / "eval" / "results" / ("generated_%d.md" % a.seed)).write_text("\n".join(md) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
