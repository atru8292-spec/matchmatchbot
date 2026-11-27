"""«Скачать в Excel» (2026-11-27): свой писатель .xlsx и выгрузки CRM."""
import io
import zipfile
from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import AsyncMock
from xml.etree import ElementTree as ET

import pytest
from fastapi.testclient import TestClient

import db
import xlsx_writer
from mini_auth import require_admin

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def read_xlsx(data: bytes) -> dict:
    """Разобрать наш .xlsx обратно: {лист: [[ячейки строки], ...]} + проверка, что каждый XML валиден."""
    z = zipfile.ZipFile(io.BytesIO(data))
    for name in z.namelist():
        if name.endswith(".xml") or name.endswith(".rels"):
            ET.fromstring(z.read(name))          # не падает → well-formed
    wb = ET.fromstring(z.read("xl/workbook.xml"))
    titles = [s.get("name") for s in wb.find("m:sheets", NS)]
    out = {}
    for i, t in enumerate(titles, start=1):
        sh = ET.fromstring(z.read(f"xl/worksheets/sheet{i}.xml"))
        rows = []
        for row in sh.find("m:sheetData", NS):
            cells: dict[int, object] = {}
            for c in row:   # пустые ячейки не пишутся — ставим по адресу (A1, C1…)
                col = 0
                for ch in "".join(x for x in c.get("r") if x.isalpha()):
                    col = col * 26 + (ord(ch) - 64)
                if c.get("t") == "inlineStr":
                    cells[col - 1] = c.find("m:is/m:t", NS).text or ""
                else:
                    v = c.find("m:v", NS)
                    cells[col - 1] = float(v.text) if v is not None else None
            rows.append([cells.get(i) for i in range(max(cells) + 1)] if cells else [])
        out[t] = rows
    return out


def test_xlsx_basico():
    data = xlsx_writer.build_xlsx([("Лиды", ["Имя", "Возраст", "Сумма"],
                                    [["Carlos <José> & \"Co\"", 42, Decimal("10000.5")], ["Ñandú\x07", None, 0]])])
    book = read_xlsx(data)
    assert list(book) == ["Лиды"]
    rows = book["Лиды"]
    assert rows[0] == ["Имя", "Возраст", "Сумма"]
    assert rows[1] == ['Carlos <José> & "Co"', 42.0, 10000.5]
    assert rows[2][0] == "Ñandú"          # управляющий символ выкинут — иначе Excel не откроет


def test_xlsx_varias_hojas_y_nombres_raros():
    data = xlsx_writer.build_xlsx([("a/b:c", ["x"], []), ("a b c", ["y"], [[1]]), ("Очень длинное название листа для отчёта", [], [])])
    names = list(read_xlsx(data))
    assert len(names) == 3 and len(set(n.lower() for n in names)) == 3
    assert all(len(n) <= 31 and not set(n) & set("[]:*?/\\") for n in names)


def test_xlsx_estructura_excel():
    z = zipfile.ZipFile(io.BytesIO(xlsx_writer.build_xlsx([("S", ["a", "b"], [[1, 2]])])))
    assert {"[Content_Types].xml", "_rels/.rels", "xl/workbook.xml", "xl/_rels/workbook.xml.rels",
            "xl/styles.xml", "xl/worksheets/sheet1.xml"} <= set(z.namelist())
    sheet = z.read("xl/worksheets/sheet1.xml").decode()
    # порядок элементов по схеме: sheetViews → cols → sheetData → autoFilter
    assert sheet.index("<sheetViews>") < sheet.index("<cols>") < sheet.index("<sheetData>") < sheet.index("<autoFilter")
    assert 'state="frozen"' in sheet and '<autoFilter ref="A1:B2"/>' in sheet
    assert "$A$1:$B$2" in z.read("xl/workbook.xml").decode()


@pytest.fixture
def client(monkeypatch):
    import main
    main.app.dependency_overrides[require_admin] = lambda: {"id": 1, "first_name": "Anna", "username": "anya"}
    monkeypatch.setattr(db, "is_ready", lambda: True)
    yield TestClient(main.app)
    main.app.dependency_overrides.clear()


def _check_xlsx(r):
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith(xlsx_writer.XLSX_MEDIA)
    assert ".xlsx" in r.headers["content-disposition"]
    return read_xlsx(r.content)


def test_export_leads_xlsx(client, monkeypatch):
    monkeypatch.setattr(db, "list_leads_for_export", AsyncMock(return_value=[
        {"phone": "wa_5215512345678", "name": "Carlos", "funnel_stage": "pitched", "interest": "event", "age": 41,
         "last_message_text": "hola", "last_message_created_at": datetime(2026, 11, 2, 18, 0, tzinfo=timezone.utc)},
        {"phone": "tg_42", "whatsapp_name": "Leo", "contact_phone": "+52 55 1111 2222"},
    ]))
    book = _check_xlsx(client.get("/api/mini/leads/export", params={"format": "xlsx"}))
    rows = book["Лиды"]
    assert rows[1][:2] == ["Carlos", "+5215512345678"] and rows[1][4] == 41.0
    assert rows[1][-1] == "2026-11-02 12:00"        # по Мехико
    assert rows[2][:2] == ["Leo", "+52 55 1111 2222"]   # TG-лид — номер, который дал
    # CSV остался как был
    assert client.get("/api/mini/leads/export").headers["content-type"].startswith("text/csv")


def test_export_guests(client, monkeypatch):
    monkeypatch.setattr(db, "get_settings", AsyncMock(return_value={"event_date": "2026-12-09"}))
    monkeypatch.setattr(db, "list_event_guests", AsyncMock(return_value=[
        {"phone": "wa_1", "name": "B", "guest": {"status": "maybe", "by": "Рита"}},
        {"phone": "tg_7", "name": "A", "tg_username": "a_mx", "guest": {"status": "paid", "note": "+1"}},
    ]))
    book = _check_xlsx(client.get("/api/mini/event/guests/export"))
    rows = book["Гости 2026-12-09"]
    assert [r[0] for r in rows[1:]] == ["A", "B"]          # оплатившие сверху
    assert rows[1][2] == "@a_mx" and rows[1][6] == "Оплатил" and rows[1][9] == "+1"


def test_export_past_calls(client, monkeypatch):
    monkeypatch.setattr(db, "list_past_calls", AsyncMock(return_value=([
        {"at": datetime(2026, 11, 20, 17, 0, tzinfo=timezone.utc), "name": "Leo", "phone": "wa_5215500000001",
         "videocall_assignee": "Аня", "outcome": "bought", "amount": Decimal("10000"), "duration_sec": 2460},
        {"at": None, "whatsapp_name": "Max", "phone": "wa_2", "outcome": None},
    ], False)))
    rows = _check_xlsx(client.get("/api/mini/calls/past/export"))["Прошедшие созвоны"]
    assert rows[1][0] == "2026-11-20 11:00" and rows[1][6] == "Купил" and rows[1][7] == 10000.0 and rows[1][9] == 41.0
    assert rows[2][6] == "не отмечен"


def test_export_clients_kind(client, monkeypatch):
    lst = AsyncMock(return_value=[{"phone": "wa_5215529468001", "reason": "personal_contact", "added_by": "wa_screens"}])
    monkeypatch.setattr(db, "list_whitelist_with_names", lst)
    rows = _check_xlsx(client.get("/api/mini/whitelist/export", params={"kind": "contacts"}))["Личные контакты Ани"]
    assert lst.call_args.kwargs["kind"] == "contacts"
    assert rows[1][1] == "+5215529468001" and rows[1][2] == "личный контакт"
    assert client.get("/api/mini/whitelist/export", params={"kind": "x"}).status_code == 422


def test_export_report(client, monkeypatch):
    monkeypatch.setattr(db, "report_month", AsyncMock(return_value={
        "leads": {"total": 10, "telegram": 4}, "reached": {"pitched": 5}, "bought": 2, "amount": 20000,
        "calls": {"bought": 2, "thinking": 1}, "reasons": [{"reason": "дорого", "n": 3}],
        "by_manager": [{"name": "Аня", "calls": 3, "bought": 2}], "days_to_buy": 4.0}))
    monkeypatch.setattr(db, "report_trend", AsyncMock(return_value=[{"month": "2026-11", "leads": 10, "bought": 2}]))
    monkeypatch.setattr(db, "report_deals", AsyncMock(return_value={
        "per": [{"product": "agency", "won": 1, "lost": 1, "open_now": 3, "won_new_leads": 1}],
        "value": [{"product": "agency", "currency": "USD", "amount": 10000}],
        "received": [{"product": "agency", "currency": "USD", "amount": 5000}],
        "speed": [{"product": "agency", "days_to_close": 12.0, "calls_to_close": 2.0}], "reasons": []}))
    book = _check_xlsx(client.get("/api/mini/reports/export", params={"month": "2026-11"}))
    assert list(book) == ["Сводка", "Воронка", "Итоги созвонов", "Почему не купили", "По менеджерам", "По месяцам", "Сделки"]
    assert book["Сделки"][1][:5] == ["Агентство", 1.0, 1.0, 50.0, 3.0] and book["Сделки"][1][6] == "5,000 USD"
    assert book["Сводка"][2] == ["Продажи, $", 20000.0]
    assert ["Купили", 2.0, 20.0] in book["Воронка"]
