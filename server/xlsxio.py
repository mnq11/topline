"""Minimal .xlsx reader/writer using only the standard library (zipfile + XML).

Writer: sheets of plain values with a few cell styles, column widths, frozen header row and auto-filter.
Reader: first worksheet (or the one named in `sheet`) as a list of row lists. Handles shared strings, inline strings and numbers."""
import io
import re
import zipfile
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

from db import ApiError

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
      "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}
MAX_UNZIPPED = 30 * 1024 * 1024

# style ids (see STYLES_XML): 0 normal, 1 header, 2 read-only grey, 3 input yellow, 4 input yellow money, 5 note text, 6 title
HEADER, READONLY, INPUT, MONEY, NOTE, TITLE = 1, 2, 3, 4, 5, 6

STYLES_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
<numFmts count="1"><numFmt numFmtId="164" formatCode="0.00"/></numFmts>
<fonts count="4">
<font><sz val="11"/><name val="Calibri"/></font>
<font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Calibri"/></font>
<font><i/><sz val="10"/><color rgb="FF5B6660"/><name val="Calibri"/></font>
<font><b/><sz val="14"/><color rgb="FF0B5D33"/><name val="Calibri"/></font>
</fonts>
<fills count="5">
<fill><patternFill patternType="none"/></fill>
<fill><patternFill patternType="gray125"/></fill>
<fill><patternFill patternType="solid"><fgColor rgb="FF0B5D33"/></patternFill></fill>
<fill><patternFill patternType="solid"><fgColor rgb="FFE9ECEA"/></patternFill></fill>
<fill><patternFill patternType="solid"><fgColor rgb="FFFFF6CC"/></patternFill></fill>
</fills>
<borders count="2"><border><left/><right/><top/><bottom/><diagonal/></border>
<border><left style="thin"><color rgb="FFD0D5D2"/></left><right style="thin"><color rgb="FFD0D5D2"/></right><top style="thin"><color rgb="FFD0D5D2"/></top><bottom style="thin"><color rgb="FFD0D5D2"/></bottom><diagonal/></border></borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="7">
<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
<xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment wrapText="1" vertical="center"/></xf>
<xf numFmtId="0" fontId="0" fillId="3" borderId="1" xfId="0" applyFill="1" applyBorder="1"/>
<xf numFmtId="0" fontId="0" fillId="4" borderId="1" xfId="0" applyFill="1" applyBorder="1"/>
<xf numFmtId="164" fontId="0" fillId="4" borderId="1" xfId="0" applyNumberFormat="1" applyFill="1" applyBorder="1"/>
<xf numFmtId="0" fontId="2" fillId="0" borderId="0" xfId="0" applyFont="1" applyAlignment="1"><alignment wrapText="1" vertical="top"/></xf>
<xf numFmtId="0" fontId="3" fillId="0" borderId="0" xfId="0" applyFont="1"/>
</cellXfs>
<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>
</styleSheet>"""


def col_letter(n):          # 1 -> A
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _cell(ref, value, style):
    st = ' s="%d"' % style if style else ""
    if value is None or value == "":
        return '<c r="%s"%s/>' % (ref, st) if style else ""
    if isinstance(value, bool):
        value = int(value)
    if isinstance(value, (int, float)):
        return '<c r="%s"%s><v>%s</v></c>' % (ref, st, repr(value) if isinstance(value, float) else value)
    return '<c r="%s"%s t="inlineStr"><is><t xml:space="preserve">%s</t></is></c>' % (ref, st, escape(str(value)))


def write_xlsx(sheets):
    """sheets: [{name, rows:[[value | (value, style)]], widths:[...], header:bool(freeze+filter first row)}] -> bytes"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                   '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
                   + "".join('<Override PartName="/xl/worksheets/sheet%d.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>' % (i + 1) for i in range(len(sheets)))
                   + "</Types>")
        z.writestr("_rels/.rels", '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        z.writestr("xl/workbook.xml", '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><workbook xmlns="%s" xmlns:r="%s"><sheets>%s</sheets></workbook>' % (
            NS["m"], NS["r"], "".join('<sheet name="%s" sheetId="%d" r:id="rId%d"/>' % (escape(s["name"][:31], {'"': "&quot;"}), i + 1, i + 1) for i, s in enumerate(sheets))))
        z.writestr("xl/_rels/workbook.xml.rels", '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   + "".join('<Relationship Id="rId%d" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet%d.xml"/>' % (i + 1, i + 1) for i in range(len(sheets)))
                   + '<Relationship Id="rId%d" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>' % (len(sheets) + 1))
        z.writestr("xl/styles.xml", STYLES_XML)
        for n, s in enumerate(sheets, 1):
            rows_xml, ncols = [], 0
            for r, row in enumerate(s["rows"], 1):
                cells = []
                for c, v in enumerate(row, 1):
                    val, st = v if isinstance(v, tuple) else (v, 0)
                    cells.append(_cell("%s%d" % (col_letter(c), r), val, st))
                ncols = max(ncols, len(row))
                rows_xml.append('<row r="%d"%s>%s</row>' % (r, ' ht="34" customHeight="1"' if s.get("header") and r == 1 else "", "".join(cells)))
            cols = "".join('<col min="%d" max="%d" width="%s" customWidth="1"/>' % (i + 1, i + 1, w) for i, w in enumerate(s.get("widths") or []))
            view = ('<sheetViews><sheetView workbookViewId="0"%s><pane ySplit="1" xSplit="2" topLeftCell="C2" activePane="bottomRight" state="frozen"/></sheetView></sheetViews>' % (' tabSelected="1"' if n == 1 else "")
                    if s.get("header") else '<sheetViews><sheetView workbookViewId="0"/></sheetViews>')
            auto = '<autoFilter ref="A1:%s%d"/>' % (col_letter(ncols), len(s["rows"])) if s.get("header") and s["rows"] else ""
            z.writestr("xl/worksheets/sheet%d.xml" % n,
                       '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><worksheet xmlns="%s">%s%s<sheetData>%s</sheetData>%s</worksheet>' % (
                           NS["m"], view, ("<cols>%s</cols>" % cols) if cols else "", "".join(rows_xml), auto))
    return buf.getvalue()


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _xml(z, name):
    data = z.read(name)
    if b"<!ENTITY" in data or b"<!DOCTYPE" in data:       # no entity tricks in uploaded files
        raise ApiError(400, "bad_file", "Unsupported spreadsheet content")
    return ET.fromstring(data)


def read_xlsx(data, sheet="Products"):
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ApiError(400, "bad_file", "This is not a valid .xlsx file")
    with z:
        if sum(i.file_size for i in z.infolist()) > MAX_UNZIPPED:
            raise ApiError(400, "bad_file", "Spreadsheet is too large")
        try:
            names = z.namelist()
            shared = []
            if "xl/sharedStrings.xml" in names:
                for si in _xml(z, "xl/sharedStrings.xml"):
                    shared.append("".join(t.text or "" for t in si.iter() if _local(t.tag) == "t"))
            wb = _xml(z, "xl/workbook.xml")
            rels = {r.get("Id"): r.get("Target") for r in _xml(z, "xl/_rels/workbook.xml.rels")}
            sheets = [(s.get("name"), rels.get(s.get("{%s}id" % NS["r"]))) for s in wb.iter() if _local(s.tag) == "sheet"]
            if not sheets:
                raise ApiError(400, "bad_file", "No worksheet found")
            target = next((t for n, t in sheets if n == sheet), sheets[0][1])
            path = target.lstrip("/") if target.startswith("/") else "xl/" + target
            out = []
            for row in _xml(z, path).iter():
                if _local(row.tag) != "row":
                    continue
                cells = {}
                for c in row:
                    if _local(c.tag) != "c":
                        continue
                    col = re.match(r"([A-Z]+)", c.get("r") or "")
                    if not col:
                        continue
                    idx = 0
                    for ch in col.group(1):
                        idx = idx * 26 + ord(ch) - 64
                    typ, val = c.get("t"), None
                    v = next((x for x in c if _local(x.tag) == "v"), None)
                    if typ == "inlineStr":
                        val = "".join(t.text or "" for t in c.iter() if _local(t.tag) == "t")
                    elif v is not None and v.text is not None:
                        if typ == "s":
                            val = shared[int(v.text)]
                        elif typ in ("str", "e"):
                            val = v.text
                        elif typ == "b":
                            val = int(v.text)
                        else:
                            f = float(v.text)
                            val = int(f) if f == int(f) and abs(f) < 1e15 else f
                    cells[idx] = val
                width = max(cells) if cells else 0
                out.append([cells.get(i) for i in range(1, width + 1)])
            return out
        except ApiError:
            raise
        except (KeyError, ET.ParseError, ValueError, IndexError):
            raise ApiError(400, "bad_file", "Could not read this spreadsheet")
