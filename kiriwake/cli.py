"""コマンドの入口。

    kiriwake ask  "<症状>" --docs <資料のフォルダ> [--judge off|local|jev|clef] [--allow-send] [--json]
    kiriwake demo                 同梱の架空の資料で1回動かす（最初の5分用）
    kiriwake serve [--port 8986]  画面を開く（127.0.0.1 だけで待つ）
    kiriwake mcp                  MCP サーバー（stdio）。Claude Code・Codex から呼ぶ
    kiriwake doctor               手元のモデルと送信モードの確認
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import engine, judge, vision

SAMPLE = Path(__file__).resolve().parent / "samples" / "demo-campus"
DEMO_SYMPTOM = "営業部の pc-101 から 10.30.20.10 のファイルサーバに届かない。pc-101 から GW 10.30.10.254 には ping が通る。昨日、サーバ側のスイッチで作業があった。"


def _default_judge() -> str:
    ok, _ = judge.local_available()
    return "local" if ok else "off"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="kiriwake", description="ネットワークの切り分け: 症状と設計資料から「まず何を調べるか」を返す")
    sub = ap.add_subparsers(dest="cmd")
    a = sub.add_parser("ask", help="症状を渡して切り分ける")
    a.add_argument("symptom")
    a.add_argument("--docs", required=True, help="設計資料のフォルダ")
    a.add_argument("--judge", choices=["auto", "off", "local", "jev", "clef"], default="auto",
                   help="判断の係。auto=手元のモデルがあれば local、無ければ off（API へは自動で切り替えない）")
    a.add_argument("--allow-send", action="store_true", help="API モードで、仮名化した要約を外へ送ることを許す")
    a.add_argument("--no-images", action="store_true", help="画像を読まない")
    a.add_argument("--dry-run", action="store_true", help="API モードで送る中身（仮名化した JSON）を表示するだけで、送らない")
    a.add_argument("--json", action="store_true")
    a.add_argument("--top", type=int, default=3)
    d = sub.add_parser("demo", help="同梱の架空の資料で試す")
    d.add_argument("--judge", choices=["auto", "off", "local", "jev", "clef"], default="auto")
    s = sub.add_parser("serve", help="画面を開く")
    s.add_argument("--port", type=int, default=8986)
    s.add_argument("--no-open", action="store_true")
    sub.add_parser("mcp", help="MCP サーバー（stdio）")
    sub.add_parser("doctor", help="手元のモデルと送信モードを確かめる")
    sub.add_parser("unload", help="手元のモデル（判断・画像）をメモリから降ろす")
    args = ap.parse_args(argv)

    if args.cmd == "ask" and args.dry_run:
        res = engine.analyze(args.docs, args.symptom, judge="off", images=not args.no_images)
        state, questions, _ = judge.build_state(res, res["inventory"]["mask_names"], mask=True)
        print("# API モード（jev / clef）で送る中身。これ以外は送らない。今回は送っていない。")
        print(json.dumps({"state": state, "questions": questions}, ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "ask":
        mode = _default_judge() if args.judge == "auto" else args.judge
        res = engine.analyze(args.docs, args.symptom, judge=mode, allow_send=args.allow_send, images=not args.no_images)
        print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else engine.render_text(res, args.top))
        return 0
    if args.cmd == "demo":
        mode = _default_judge() if args.judge == "auto" else args.judge
        print("架空の資料: 同梱のサンプル（@sample）\n症状: %s\n" % DEMO_SYMPTOM)
        print(engine.render_text(engine.analyze(str(SAMPLE), DEMO_SYMPTOM, judge=mode)))
        return 0
    if args.cmd == "serve":
        from . import server
        return server.serve(args.port, open_browser=not args.no_open)
    if args.cmd == "mcp":
        from . import mcp
        return mcp.main()
    if args.cmd == "unload":
        models = [judge.LOCAL_MODEL] + ([vision.find_model()] if vision.find_model() else [])
        print("降ろした: %s" % (", ".join(judge.unload(models)) or "なし（読み込まれていなかった）"))
        return 0
    if args.cmd == "doctor":
        ok, why = judge.local_available()
        print("手元の判断モデル（%s）: %s" % (judge.LOCAL_MODEL, "あり" if ok else "なし — " + why))
        print("手元の画像モデル: %s" % (vision.find_model() or "なし（ollama pull qwen3-vl:4b で入る）"))
        print("既定の送信モード: %s" % judge.privacy_info(_default_judge())["label"])
        print("API モード（jev / clef）は --allow-send を付けたときだけ動き、仮名化した要約を外へ送ります。")
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
