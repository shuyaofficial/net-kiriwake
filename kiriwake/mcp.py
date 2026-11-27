"""MCP サーバー（stdio・JSON-RPC 2.0・1行1メッセージ）。標準ライブラリだけ。

Claude Code:  claude mcp add kiriwake -- uvx net-kiriwake mcp
Codex:        ~/.codex/config.toml に [mcp_servers.kiriwake] command="uvx" args=["net-kiriwake","mcp"]

注意: MCP で呼ぶと、結果（資料から抜いた機器名・IP・根拠の行）は呼び出した AI に渡る。
呼び出し側がクラウドの AI なら、その時点で外へ出る。お客様の資料は、画面か CLI で手元のモードで使う。
"""
from __future__ import annotations

import json
import sys
from typing import Any, Dict

from . import engine

PROTOCOL = "2025-06-18"
TOOLS = [
    {
        "name": "triage_network_issue",
        "description": ("ネットワーク障害の切り分け。症状と設計資料のフォルダ（Excel・CSV・Markdown・設定ファイル・構成図の画像）を渡すと、"
                        "資料を根拠に『まず何を調べるか・なぜか・どのコマンドか』と『次に聞くべき質問』を返す。"
                        "注意: 結果には資料から抜いた機器名や IP が含まれ、呼び出した AI に渡る。お客様の資料には使わず、画面か CLI の手元モードを使うこと。"),
        "inputSchema": {
            "type": "object",
            "properties": {
                "symptom": {"type": "string", "description": "症状（例: 営業部の PC から GW へは ping が通るが、サーバに届かない）"},
                "docs_folder": {"type": "string", "description": "設計資料のフォルダの絶対パス"},
                "judge": {"type": "string", "enum": ["off", "local"], "default": "off",
                          "description": "判断の係。off=規則だけ、local=手元の Ollama。API モードは MCP からは選べない"},
                "top": {"type": "integer", "default": 3},
            },
            "required": ["symptom", "docs_folder"],
        },
    }
]


def _reply(id_: Any, result: Dict[str, Any] = None, error: Dict[str, Any] = None) -> None:
    msg: Dict[str, Any] = {"jsonrpc": "2.0", "id": id_}
    if error is not None:
        msg["error"] = error
    else:
        msg["result"] = result
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def handle(req: Dict[str, Any]) -> None:
    method, id_ = req.get("method"), req.get("id")
    if id_ is None:          # 通知には返さない
        return
    if method == "initialize":
        _reply(id_, {"protocolVersion": req.get("params", {}).get("protocolVersion", PROTOCOL),
                     "capabilities": {"tools": {}},
                     "serverInfo": {"name": "net-kiriwake", "version": engine.VERSION}})
    elif method == "tools/list":
        _reply(id_, {"tools": TOOLS})
    elif method == "tools/call":
        p = req.get("params", {})
        if p.get("name") != "triage_network_issue":
            _reply(id_, error={"code": -32602, "message": "unknown tool"})
            return
        a = p.get("arguments", {})
        try:
            judge = a.get("judge", "off") if a.get("judge") in ("off", "local") else "off"
            res = engine.analyze(a["docs_folder"], a["symptom"], judge=judge)
            text = engine.render_text(res, int(a.get("top", 3)))
            _reply(id_, {"content": [{"type": "text", "text": text}], "isError": False})
        except Exception as e:
            _reply(id_, {"content": [{"type": "text", "text": "失敗: %s" % e}], "isError": True})
    elif method == "ping":
        _reply(id_, {})
    else:
        _reply(id_, error={"code": -32601, "message": "method not found"})


def main() -> int:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            handle(json.loads(line))
        except json.JSONDecodeError:
            _reply(None, error={"code": -32700, "message": "parse error"})
    return 0
