"""CRM «Ждут ответа», «Бот передал», созвоны, автор ручных сообщений (2026-11-26)."""
from datetime import datetime, timedelta, timezone

import db
import mini_api

NOW = datetime.now(timezone.utc)


def _st(**row):
    return mini_api._lead_status(row)


def test_waiting_ultimo_del_lead_7_dias():
    assert _st(last_message_direction="inbound", last_inbound_at=NOW - timedelta(hours=3), mode="auto")["waitingSince"]
    assert _st(last_message_direction="inbound", last_inbound_at=NOW - timedelta(days=9), mode="manual")["waitingSince"] is None
    assert _st(last_message_direction="outbound", last_inbound_at=NOW, mode="auto")["waitingSince"] is None


def test_bloqueados_nunca_esperan():
    assert _st(do_not_contact=True, last_message_direction="inbound", last_inbound_at=NOW)["waitingSince"] is None
    # block_lead: ручной режим на 100 лет (даже без do_not_contact — старые записи n8n)
    assert _st(mode="manual", manual_until=NOW + timedelta(days=365 * 100), last_message_direction="inbound",
               last_inbound_at=NOW)["waitingSince"] is None


def test_bot_paso_motivo_mientras_espera():
    h = {"reason": "call_request", "at": (NOW - timedelta(minutes=5)).isoformat()}
    st = _st(mode="manual", manual_until=None, handoff=h, last_message_direction="inbound", last_inbound_at=NOW)
    assert st["waitingSince"] and st["escalateReason"] == "call_request"
    # ему ответили — причина больше не висит
    assert _st(mode="manual", handoff=h, last_message_direction="outbound", last_inbound_at=NOW)["escalateReason"] is None
    # вернули боту — тоже
    assert _st(mode="auto", handoff=h, last_message_direction="inbound", last_inbound_at=NOW)["escalateReason"] is None
    # старая передача (8 дней) — не показываем
    old = {"reason": "english", "at": (NOW - timedelta(days=8)).isoformat()}
    assert _st(mode="manual", handoff=old, last_message_direction="inbound", last_inbound_at=NOW)["escalateReason"] is None


def test_detalle_usa_ultima_direccion():
    st = mini_api._lead_status({"last_inbound_at": NOW, "mode": "auto"}, last_direction="inbound")
    assert st["waitingSince"]


def test_estado_civil():
    assert mini_api._single_label({"is_single": True}) == "soltero"
    assert mini_api._single_label({"marital_status": "divorciado", "is_single": True}) == "divorciado"
    assert mini_api._single_label({}) is None


def test_waiting_sql():
    assert "interval '7 days'" in db.WAITING_SQL and "do_not_contact" in db.WAITING_SQL
    assert "interval '10 years'" in db.WAITING_SQL          # заблокированные (100 лет) не ждут


def test_handoff_se_registra_en_los_tres_casos():
    import inspect
    import main
    for fn, code in ((main._hand_off_english, "english"), (main._hand_off_call_request, "call_request"),
                     (main._hand_off_companion_question, "companion_question")):
        assert f'set_handoff(phone, "{code}")' in inspect.getsource(fn)


def test_author():
    assert mini_api._author({"meta": {"manual": True, "by": "Рита"}}) == "Рита"
    assert mini_api._author({"meta": {"manual": True, "source": "echo"}}) == "Аня"
    assert mini_api._author({"meta": {"manual": True}}) is None
    assert mini_api._author({"meta": {}}) is None


def test_team_name_por_tg_id():
    assert mini_api._team_name({"id": 7421556718, "first_name": "Rita K"}) == "Рита"
    assert mini_api._team_name({"id": 1, "first_name": "Pepe"}) == "Pepe"
