"""デモ用のポート収容表（xlsx）を標準ライブラリだけで作る。python3 -I tools/make_sample_xlsx.py"""
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

ROWS = [
    ["機器", "ポート", "モード", "VLAN", "接続先", "端末IP"],
    ["floor-sw01", "Gi1/0/5", "アクセス", "10", "pc-101", "10.30.10.101"],
    ["floor-sw01", "Gi1/0/6", "アクセス", "10", "pc-102", "10.30.10.102"],
    ["floor-sw01", "Gi1/0/48", "トランク", "10,99", "core-sw01 向け", ""],
    ["srv-sw01", "Gi1/0/3", "アクセス", "20", "fs01", "10.30.20.10"],
    ["srv-sw01", "Gi1/0/4", "アクセス", "20", "web01", "10.30.20.11"],
    ["srv-sw01", "Gi1/0/48", "トランク", "20,99", "core-sw01 向け", ""],
]
OUT = Path(__file__).resolve().parents[1] / "kiriwake" / "samples" / "demo-campus" / "02_ポート収容表.xlsx"


def col(i):
    return chr(65 + i)


def main():
    rows = "".join(
        '<row r="%d">%s</row>' % (r + 1, "".join('<c r="%s%d" t="inlineStr"><is><t>%s</t></is></c>' % (col(c), r + 1, escape(v)) for c, v in enumerate(row) if v))
        for r, row in enumerate(ROWS))
    files = {
        "[Content_Types].xml": '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>',
        "_rels/.rels": '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        "xl/workbook.xml": '<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="ポート収容表" sheetId="1" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>',
        "xl/worksheets/sheet1.xml": '<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>%s</sheetData></worksheet>' % rows,
    }
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    print("wrote", OUT)


if __name__ == "__main__":
    main()
