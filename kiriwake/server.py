"""画面のサーバー。127.0.0.1 だけで待つ（LAN には出さない）。標準ライブラリだけ。"""
from __future__ import annotations

import json
import mimetypes
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import engine, judge, loader, vision
from .cli import DEMO_SYMPTOM, SAMPLE

WEB = Path(__file__).resolve().parent / "web"


class Handler(BaseHTTPRequestHandler):
    server_version = "net-kiriwake"

    def log_message(self, fmt, *args):  # 症状の文をログに残さない
        return

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("content-type", ctype)
        self.send_header("cache-control", "no-store")
        self.send_header("x-content-type-options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def do_GET(self):
        u = urlparse(self.path)
        if u.path in ("/", "/index.html"):
            return self._send(200, (WEB / "index.html").read_bytes(), "text/html; charset=utf-8")
        if u.path in ("/app.css", "/app.js"):
            return self._send(200, (WEB / u.path[1:]).read_bytes(), mimetypes.guess_type(u.path)[0] + "; charset=utf-8")
        if u.path == "/api/status":
            ok, why = judge.local_available()
            return self._json({"version": engine.VERSION, "local_judge": ok, "local_note": why,
                               "vision_model": vision.find_model(), "sample": {"folder": engine.SAMPLE_TOKEN, "symptom": DEMO_SYMPTOM},
                               "privacy": {m: judge.privacy_info(m) for m in ("off", "local", "jev", "clef")}})
        if u.path == "/api/docs":
            q = parse_qs(u.query)
            try:
                docs = loader.load_folder(str(engine.resolve_folder(q.get("folder", [""])[0])))
                return self._json({"files": [{"path": d.path, "kind": d.kind, "tables": len(d.tables)} for d in docs]})
            except Exception as e:
                return self._json({"error": str(e)}, 400)
        if u.path == "/api/image":
            # 選んだフォルダの中の画像だけを返す（フォルダの外は読まない）
            q = parse_qs(u.query)
            base = engine.resolve_folder(q.get("folder", [""])[0])
            p = (base / q.get("path", [""])[0]).resolve()
            if base in p.parents and p.suffix.lower() in loader.IMAGE_EXT and p.is_file():
                return self._send(200, p.read_bytes(), mimetypes.guess_type(p.name)[0] or "application/octet-stream")
            return self._send(404, b"", "text/plain")
        return self._send(404, b"not found", "text/plain")

    def do_POST(self):
        u = urlparse(self.path)
        n = int(self.headers.get("content-length", "0") or 0)
        try:
            body = json.loads(self.rfile.read(min(n, 1_000_000)) or b"{}")
        except json.JSONDecodeError:
            return self._json({"error": "bad json"}, 400)
        if u.path == "/api/analyze":
            mode = body.get("judge", "off")
            if mode not in ("off", "local", "jev", "clef"):
                mode = "off"
            try:
                res = engine.analyze(body.get("folder", ""), body.get("symptom", ""), judge=mode,
                                     allow_send=bool(body.get("allow_send")), images=bool(body.get("images", True)))
                return self._json(res)
            except Exception as e:
                return self._json({"error": str(e)}, 400)
        if u.path == "/api/read":
            try:
                return self._json(engine.read_only(body.get("folder", ""), images=bool(body.get("images", True))))
            except Exception as e:
                return self._json({"error": str(e)}, 400)
        if u.path == "/api/roles":
            # 人が直した列の対応を、フォルダごとに覚える（~/.cache の中。資料のフォルダには書かない）
            try:
                engine.save_role_override(body.get("folder", ""), body["key"], body.get("roles", {}), body.get("kind", ""))
                return self._json({"ok": True})
            except Exception as e:
                return self._json({"error": str(e)}, 400)
        if u.path == "/api/preview":
            # API モードで「送る中身」を、送る前に全文見せる
            try:
                res = engine.analyze(body.get("folder", ""), body.get("symptom", ""), judge="off", images=bool(body.get("images", True)))
                names = res["inventory"]["mask_names"]
                state, questions, _ = judge.build_state(res, names, mask=True)
                return self._json({"state": state, "questions": questions})
            except Exception as e:
                return self._json({"error": str(e)}, 400)
        return self._send(404, b"not found", "text/plain")


def serve(port: int = 8986, open_browser: bool = True) -> int:
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = "http://127.0.0.1:%d/" % port
    print("切り分けの画面: %s （この PC の中だけで待っています。止めるときは Ctrl+C）" % url, flush=True)
    if open_browser:
        webbrowser.open(url + "?demo=1")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0
