"""構成図の画像を、手元の画像モデル（Ollama）で文字の表に直す。

Jev・Clef は画像を受け取れない（2026-11-27 実測: 色の当てっこ 6問中 0問。どちらも "other" を返す）。
そこで画像は手元の Qwen3-VL などで Markdown の表に直し、その表を他の資料と同じく読む。
画像を外へ送る経路は作らない。読んだ表は「画像から読んだ（確度は低い）」と印を付ける。
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import urllib.request
from pathlib import Path
from typing import List, Optional, Tuple

from .judge import OLLAMA, is_loopback
from .loader import Doc, parse_markdown_tables

VISION_PREFIXES = ("qwen3-vl:4b-instruct", "qwen3-vl:8b-instruct", "qwen2.5vl", "qwen2.5vl", "gemma3", "llama3.2-vision", "minicpm-v", "granite3.2-vision", "llava")
CACHE = Path(os.environ.get("KIRIWAKE_CACHE", Path.home() / ".cache" / "net-kiriwake"))
PROMPT = (
    "This image is a network diagram. Transcribe ONLY what is written in it. "
    "Output one Markdown table with columns: | 機器 | IF | 接続先 | IP | VLAN |. "
    "One row per link end or labeled interface. Use the exact device names and IPs shown. "
    "Leave a cell empty when not written. Do not guess. No text outside the table."
)


def find_model() -> Optional[str]:
    want = os.environ.get("KIRIWAKE_VISION_MODEL")
    try:
        with urllib.request.urlopen(OLLAMA.rstrip("/") + "/api/tags", timeout=3) as r:
            names = [m.get("name", "") for m in json.loads(r.read().decode("utf-8")).get("models", [])]
    except Exception:
        return None
    if want:
        return want if any(n.startswith(want) for n in names) else None
    for pre in VISION_PREFIXES:
        for n in names:
            if n.startswith(pre):
                return n
    return None


def read_images(paths: List[Path], base: Path, enabled: bool = True) -> Tuple[List[Doc], str]:
    if not paths:
        return [], ""
    if not enabled:
        return [], "画像 %d 枚は読んでいない（画像の読み取りを切っている）" % len(paths)
    if not is_loopback(OLLAMA):
        return [], "画像 %d 枚は読んでいない（KIRIWAKE_OLLAMA がこの PC の外を指している。画像は外へ送らない）" % len(paths)
    model = find_model()
    if not model:
        return [], "画像 %d 枚は読んでいない（手元に画像モデルが無い。例: ollama pull qwen3-vl:4b）" % len(paths)
    docs: List[Doc] = []
    CACHE.mkdir(parents=True, exist_ok=True)
    for p in paths[:5]:
        data = p.read_bytes()
        key = hashlib.sha256(data + model.encode()).hexdigest()[:24]
        cf = CACHE / ("%s.md" % key)
        if cf.exists():
            text = cf.read_text(encoding="utf-8")
        else:
            body = json.dumps({"model": model, "prompt": PROMPT, "images": [base64.b64encode(data).decode()],
                               "stream": False, "think": False, "keep_alive": "30s", "options": {"temperature": 0, "num_predict": 1500}}).encode()
            req = urllib.request.Request(OLLAMA.rstrip("/") + "/api/generate", data=body, headers={"content-type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=240) as r:
                    text = json.loads(r.read().decode("utf-8")).get("response", "")
            except Exception as e:
                docs.append(Doc(str(p.relative_to(base)), "image", note="画像モデルの呼び出しに失敗: %s" % type(e).__name__))
                continue
            cf.write_text(text, encoding="utf-8")
        rel = str(p.relative_to(base)) + "（画像から読んだ）"
        docs.append(Doc(rel, "image-text", text=text, tables=parse_markdown_tables(text, rel)))
    return docs, "画像 %d 枚を手元の %s で表に直した（確度は低い。設計書の表と食い違うときは表を優先）" % (min(len(paths), 5), model)
