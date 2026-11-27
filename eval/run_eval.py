"""外からの試しの筋書き（eval/scenarios.json）を回す。

    python3 -I eval/run_eval.py
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("KIRIWAKE_TABLE_LLM", "0")   # 採点は決定的に
from kiriwake import engine  # noqa: E402


def hit(c: dict, exp: dict) -> bool:
    if c["device"] not in exp["device"] or c["layer"] not in exp["layer"]:
        return False
    if exp.get("ifname"):
        return any(i in exp["ifname"] for i in c["ifname"].split(",")) or c["ifname"] == ""
    return True


def main() -> int:
    spec = json.loads((ROOT / "eval" / "scenarios.json").read_text(encoding="utf-8"))
    t1 = t3 = 0
    for sc in spec["scenarios"]:
        res = engine.analyze(str(ROOT / sc["fixture"]), sc["symptom"], judge="off")
        c = res["candidates"]
        h1 = bool(c) and hit(c[0], sc["expect"])
        h3 = any(hit(x, sc["expect"]) for x in c[:3])
        t1 += h1
        t3 += h3
        print("%s %s | 1位: %s %s L%s %s" % ("当たり" if h1 else "外れ  ", sc["id"], c[0]["device"], c[0]["ifname"], c[0]["layer"], c[0]["title"][:40]))
    n = len(spec["scenarios"])
    print("\n1位で当たり %d/%d、上位3つに入る %d/%d" % (t1, n, t3, n))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
