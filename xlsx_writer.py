"""Минимальный писатель .xlsx без зависимостей (CRM «Скачать в Excel», 2026-11-27).

Зачем свой: openpyxl нет ни локально, ни на сервере, а файл нужен простой — одна или несколько
таблиц: жирная шапка, закреплённая первая строка, фильтр, ширина колонок по содержимому.
Формат — zip с XML (Office Open XML). Строки пишем inlineStr (без общей таблицы строк),
числа — числами (в Excel их можно складывать), даты — текстом «ГГГГ-ММ-ДД ЧЧ:ММ» (готовит вызывающий).
Открывается в Excel, Google Таблицах, Numbers и LibreOffice.
"""
from __future__ import annotations

import io
import re
import zipfile
from decimal import Decimal
from xml.sax.saxutils import escape

# символы, которые XML 1.0 не допускает (кроме таба и переводов строк) — Excel падает на них
_BAD_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")
# в имени листа Excel запрещены []:*?/\ и длина до 31
_BAD_TITLE = re.compile(r"[\[\]:*?/\\]")

Sheet = tuple[str, list[str], list[list]]   # (название листа, шапка, строки)


def _col(n: int) -> str:
    """0 → A, 25 → Z, 26 → AA."""
    s = ""
    n += 1
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _title(raw: str, used: set[str]) -> str:
    t = _BAD_TITLE.sub(" ", raw or "Sheet").strip()[:31] or "Sheet"
    base, i = t, 2
    while t.lower() in used:
        suffix = f" {i}"
        t = base[:31 - len(suffix)] + suffix
        i += 1
    used.add(t.lower())
    return t


def _cell(ref: str, v, style: int = 0) -> str:
    s = f' s="{style}"' if style else ""
    if v is None or v == "":
        return f'<c r="{ref}"{s}/>' if style else ""
    if isinstance(v, bool):
        v = "да" if v else "нет"
    if isinstance(v, (int, float, Decimal)) and not isinstance(v, bool):
        return f'<c r="{ref}"{s}><v>{v}</v></c>'
    text = escape(_BAD_XML.sub("", str(v)))[:32000]   # предел ячейки Excel — 32767 символов
    return f'<c r="{ref}"{s} t="inlineStr"><is><t xml:space="preserve">{text}</t></is></c>'


def _width(values) -> float:
    longest = max((max((len(x) for x in str(v).split("\n")), default=0) for v in values if v not in (None, "")), default=0)
    return round(min(max(longest + 2, 8), 60), 1)


def _sheet_xml(headers: list[str], rows: list[list]) -> str:
    ncols = max([len(headers)] + [len(r) for r in rows]) or 1
    cols = "".join(
        f'<col min="{i + 1}" max="{i + 1}" width="{_width([headers[i] if i < len(headers) else ""] + [r[i] if i < len(r) else "" for r in rows[:500]])}" customWidth="1"/>'
        for i in range(ncols))
    out = ['<row r="1">' + "".join(_cell(f"{_col(i)}1", h, 1) for i, h in enumerate(headers)) + "</row>"]
    for n, r in enumerate(rows, start=2):
        out.append(f'<row r="{n}">' + "".join(_cell(f"{_col(i)}{n}", v) for i, v in enumerate(r)) + "</row>")
    last = f"{_col(ncols - 1)}{len(rows) + 1}"
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f'<dimension ref="A1:{last}"/>'
        '<sheetViews><sheetView workbookViewId="0">'
        '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
        '</sheetView></sheetViews>'
        '<sheetFormatPr defaultRowHeight="15"/>'
        f"<cols>{cols}</cols>"
        f'<sheetData>{"".join(out)}</sheetData>'
        f'<autoFilter ref="A1:{last}"/>'
        "</worksheet>"
    ), last


def build_xlsx(sheets: list[Sheet]) -> bytes:
    """Книга из одного или нескольких листов. Пустой список строк — только шапка."""
    if not sheets:
        sheets = [("Sheet", [], [])]
    used: set[str] = set()
    titles, xmls, refs = [], [], []
    for raw_title, headers, rows in sheets:
        titles.append(_title(raw_title, used))
        x, last = _sheet_xml(list(headers), [list(r) for r in rows])
        xmls.append(x)
        refs.append(last)

    sheet_entries = "".join(f'<sheet name="{escape(t, {chr(34): "&quot;"})}" sheetId="{i + 1}" r:id="rId{i + 1}"/>'
                            for i, t in enumerate(titles))
    # имя для фильтра (Excel создаёт его сам; без него некоторые версии сбрасывают фильтр)
    defined = "".join(
        f'<definedName name="_xlnm._FilterDatabase" localSheetId="{i}" hidden="1">'
        f"'{escape(t.replace(chr(39), chr(39) * 2))}'!$A$1:${re.sub(r'[0-9]', '', refs[i])}${re.sub(r'[A-Z]', '', refs[i])}</definedName>"
        for i, t in enumerate(titles))
    workbook = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f"<sheets>{sheet_entries}</sheets><definedNames>{defined}</definedNames></workbook>"
    )
    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + "".join(f'<Relationship Id="rId{i + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
                  f'Target="worksheets/sheet{i + 1}.xml"/>' for i in range(len(titles)))
        + f'<Relationship Id="rId{len(titles) + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
          'Target="styles.xml"/></Relationships>'
    )
    styles = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font>'
        '<font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
        '<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFF1F0EC"/><bgColor indexed="64"/></patternFill></fill></fills>'
        '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/></cellXfs>'
        '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
        "</styleSheet>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        + "".join(f'<Override PartName="/xl/worksheets/sheet{i + 1}.xml" '
                  'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                  for i in range(len(titles)))
        + "</Types>"
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="xl/workbook.xml"/></Relationships>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", root_rels)
        z.writestr("xl/workbook.xml", workbook)
        z.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        z.writestr("xl/styles.xml", styles)
        for i, x in enumerate(xmls):
            z.writestr(f"xl/worksheets/sheet{i + 1}.xml", x)
    return buf.getvalue()


XLSX_MEDIA = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
