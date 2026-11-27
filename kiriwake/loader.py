"""資料フォルダを読む。Markdown・CSV・Excel(xlsx)・テキスト・設定ファイル・画像。

標準ライブラリだけで動かす（入れてから最初の結果までを短くするため）。
読むのは指定フォルダの中だけ。外へは何も送らない。
"""
from __future__ import annotations

import csv
import io
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional
from xml.etree import ElementTree as ET

TEXT_EXT = {".md", ".markdown", ".txt", ".cfg", ".conf", ".log", ".ios", ".text"}
TABLE_EXT = {".csv", ".tsv"}
XLSX_EXT = {".xlsx", ".xlsm"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".nosync"}
MAX_FILES = 400
MAX_BYTES = 2_000_000


@dataclass
class Table:
    source: str          # 相対パス
    line: int            # 表が始まる行（xlsx はシート内の行）
    heading: str         # 直前の見出し（xlsx はシート名）
    headers: List[str]
    rows: List[List[str]]


@dataclass
class Doc:
    path: str            # フォルダからの相対パス
    kind: str            # markdown / text / config / csv / xlsx / image
    text: str = ""
    tables: List[Table] = field(default_factory=list)
    note: str = ""       # 読めなかった理由など


def _clean(cell: str) -> str:
    cell = re.sub(r"<[^>]+>", "", cell)          # <input type=checkbox> など
    cell = cell.replace("**", "").replace("`", "")
    return cell.strip()


def parse_markdown_tables(text: str, source: str) -> List[Table]:
    tables: List[Table] = []
    stack: List[str] = []          # 見出しの階層（親から順）。表は " > " でつないだ見出しを持つ
    heading = ""
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        m = re.match(r"^(#{1,6})\s+(.*)", line)
        if m:
            level = len(m.group(1))
            stack = stack[:level - 1] + [""] * max(0, level - 1 - len(stack)) + [m.group(2).strip()]
            heading = " > ".join(h for h in stack[1:] if h) or stack[0]   # 文書の題（#1つ）は機器名探しに使わない
        if line.strip().startswith("|") and i + 1 < len(lines) and re.match(r"^\s*\|?\s*:?-{2,}", lines[i + 1]):
            headers = [_clean(c) for c in line.strip().strip("|").split("|")]
            rows: List[List[str]] = []
            j = i + 2
            while j < len(lines) and lines[j].strip().startswith("|"):
                cells = [_clean(c) for c in lines[j].strip().strip("|").split("|")]
                rows.append(cells)
                j += 1
            tables.append(Table(source, i + 1, heading, headers, rows))
            i = j
            continue
        i += 1
    return tables


def parse_csv(text: str, source: str, delim: str = ",") -> List[Table]:
    rows = [r for r in csv.reader(io.StringIO(text), delimiter=delim) if any(c.strip() for c in r)]
    if not rows:
        return []
    return [Table(source, 1, Path(source).stem, [c.strip() for c in rows[0]], [[c.strip() for c in r] for r in rows[1:]])]


_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def _col_index(ref: str) -> int:
    letters = re.match(r"[A-Z]+", ref).group(0)
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def parse_xlsx(data: bytes, source: str) -> List[Table]:
    tables: List[Table] = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        shared: List[str] = []
        if "xl/sharedStrings.xml" in z.namelist():
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root.findall("m:si", _NS):
                shared.append("".join(t.text or "" for t in si.iter("{%s}t" % _NS["m"])))
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        names = [s.get("name") for s in wb.findall("m:sheets/m:sheet", _NS)]
        sheet_files = sorted((n for n in z.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", n)),
                             key=lambda n: int(re.search(r"(\d+)\.xml$", n).group(1)))
        for idx, sf in enumerate(sheet_files):
            root = ET.fromstring(z.read(sf))
            grid: List[List[str]] = []
            for row in root.iter("{%s}row" % _NS["m"]):
                cells: Dict[int, str] = {}
                for c in row.findall("m:c", _NS):
                    v = c.find("m:v", _NS)
                    t = c.get("t")
                    if t == "inlineStr":
                        val = "".join(x.text or "" for x in c.iter("{%s}t" % _NS["m"]))
                    elif v is None:
                        continue
                    elif t == "s":
                        val = shared[int(v.text)]
                    else:
                        val = v.text or ""
                    cells[_col_index(c.get("r"))] = val.strip()
                if cells:
                    width = max(cells) + 1
                    grid.append([cells.get(k, "") for k in range(width)])
            if grid:
                width = max(len(r) for r in grid)
                grid = [r + [""] * (width - len(r)) for r in grid]
                name = names[idx] if idx < len(names) else Path(sf).stem
                tables.append(Table(source, 1, name, grid[0], grid[1:]))
    return tables


def looks_like_config(text: str) -> bool:
    return bool(re.search(r"^\s*hostname\s+\S+", text, re.M)) and bool(re.search(r"^\s*interface\s+\S+", text, re.M))


def load_folder(folder: str) -> List[Doc]:
    base = Path(folder).expanduser().resolve()
    if not base.is_dir():
        raise FileNotFoundError("フォルダが見つかりません: %s" % folder)
    docs: List[Doc] = []
    for p in sorted(base.rglob("*")):
        if len(docs) >= MAX_FILES:
            break
        if any(part in SKIP_DIRS or part.startswith("_live_backup") for part in p.relative_to(base).parts):
            continue
        if not p.is_file() or p.name.startswith("."):
            continue
        rel = str(p.relative_to(base))
        ext = p.suffix.lower()
        try:
            if p.stat().st_size > MAX_BYTES and ext not in IMAGE_EXT:
                docs.append(Doc(rel, "skipped", note="大きすぎるので読まない"))
                continue
            if ext in IMAGE_EXT:
                docs.append(Doc(rel, "image"))
            elif ext in XLSX_EXT:
                docs.append(Doc(rel, "xlsx", tables=parse_xlsx(p.read_bytes(), rel)))
            elif ext in TABLE_EXT:
                text = p.read_text(encoding="utf-8-sig", errors="replace")
                docs.append(Doc(rel, "csv", text=text, tables=parse_csv(text, rel, "\t" if ext == ".tsv" else ",")))
            elif ext in TEXT_EXT or ext == "":
                text = p.read_text(encoding="utf-8", errors="replace")
                if ext in {".md", ".markdown"}:
                    docs.append(Doc(rel, "markdown", text=text, tables=parse_markdown_tables(text, rel)))
                    # 文書の中のコードの囲みに設定（hostname と interface）があれば、それも設定として読む
                    for m in re.finditer(r"^```[^\n]*\n(.*?)^```", text, re.M | re.S):
                        block = m.group(1)
                        if looks_like_config(block):
                            line = text.count("\n", 0, m.start()) + 2
                            docs.append(Doc("%s#L%d" % (rel, line), "config", text=block))
                elif looks_like_config(text):
                    docs.append(Doc(rel, "config", text=text))
                else:
                    docs.append(Doc(rel, "text", text=text, tables=parse_markdown_tables(text, rel)))
        except Exception as e:  # 1ファイルの失敗で全体を止めない
            docs.append(Doc(rel, "skipped", note="読めなかった: %s" % type(e).__name__))
    return docs


def summary(docs: List[Doc]) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for d in docs:
        out[d.kind] = out.get(d.kind, 0) + 1
    return out


def image_paths(folder: str, docs: List[Doc]) -> List[Path]:
    base = Path(folder).expanduser().resolve()
    return [base / d.path for d in docs if d.kind == "image"]


def find_doc(docs: List[Doc], rel: str) -> Optional[Doc]:
    return next((d for d in docs if d.path == rel), None)
