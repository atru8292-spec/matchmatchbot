"""Опрос после ивента и отзывы (решения владелицы 2026-11-03): список Ане накануне в 18:00, опрос на следующий день в
12:00 только при включённом ключе и подтверждённом списке, не повторно и не тем, кому нельзя писать; ответы и отзывы —
заметка к лиду, срочное — алерт, остальное — сводка. Голосовые — mp3 16 кГц моно с подсказкой. БД и отправка —
заглушки."""
from __future__ import annotations

import shutil
from datetime import datetime, timedelta, timezone

import pytest

import encuesta
import servicio
import voice
from agenda import CDMX

FECHA = "2026-11-18"
GUEST = {"phone": "wa_5215500000001", "name": "Martin", "whatsapp_name": "Martin G", "funnel_stage": "event_attended",
         "do_not_contact": False}


class FakeDB:
    def __init__(self, settings=None, guests=None):
        self.settings = {"event_date": FECHA, "event_announced_at": "2026-10-20T17:45:22+00:00", **(settings or {})}
        self.guests = [dict(g) for g in (guests if guests is not None else [GUEST])]
        self.events: list[tuple] = []
        self.notes: list[tuple] = []

    async def get_settings(self, keys):
        return {k: v for k, v in self.settings.items() if k in keys}

    async def set_setting(self, k, v):
        self.settings[k] = v

    async def claim_setting(self, k, v):
        if self.settings.get(k) == v or k in self.settings:
            return False
        self.settings[k] = v
        return True

    async def event_guests(self):
        return [g for g in self.guests if not g.get("do_not_contact")]

    async def get_funnel_events(self, phone):
        return [{"to_stage": "event_attended", "meta": {"payment": "manual"},
                 "changed_at": datetime(2026, 10, 25, tzinfo=timezone.utc)}]

    async def get_lead_by_phone(self, phone):
        return next((g for g in self.guests if g["phone"] == phone), None)

    async def phones_with_event(self, kind, fecha):
        return {p for p, k, m, _ in self.events if k == kind and m.get("event_date") == fecha}

    async def log_event_meta(self, phone, kind, meta):
        self.events.append((phone, kind, meta, datetime.now(timezone.utc)))

    async def last_event_at(self, phone, kind):
        ts = [t for p, k, _, t in self.events if p == phone and k == kind]
        return max(ts) if ts else None

    async def events_since(self, kind, since):
        return [{"phone": p, "meta": m, "created_at": t, "name": "Martin", "whatsapp_name": "Martin G"}
                for p, k, m, t in self.events if k == kind and t > since]

    async def add_lead_note(self, phone, text):
        self.notes.append((phone, text))
        return {"id": 1, "text": text}


@pytest.fixture
def env(monkeypatch):
    fdb = FakeDB()
    sent, alerts = [], []
    monkeypatch.setattr(encuesta, "db", fdb)

    async def send(phone, msgs):
        sent.append((phone, msgs))
        return len(msgs)

    async def sleep(_):
        return None
    monkeypatch.setattr(encuesta.sender, "send", send)
    monkeypatch.setattr(encuesta.asyncio, "sleep", sleep)
    for name in ("notify_encuesta_lista", "notify_feedback", "notify_feedback_digest", "notify_error"):
        async def rec(*a, _n=name, **k):
            alerts.append((_n, a, k))
            return 1
        monkeypatch.setattr(encuesta.escalation, name, rec)
    return fdb, sent, alerts


def _cdmx(d, h):
    return datetime.fromisoformat(f"{d}T{h:02d}:10:00").replace(tzinfo=CDMX).astimezone(timezone.utc)


def test_template_in_servicio_her_style():
    assert encuesta.texto(GUEST) == ("Hola Martin! que tal te la pasaste en la Slavic-Latino Night? 😊 me encantaria "
                                     "saber que te gusto y que podriamos mejorar 🤍")
    assert encuesta.texto({"whatsapp_name": "🔥🔥"}).startswith("Hola! que tal")
    assert "¿" not in servicio.ENCUESTA_EVENTO and "¡" not in servicio.ENCUESTA_EVENTO


@pytest.mark.asyncio
async def test_disabled_by_default_nothing_happens(env):
    fdb, sent, alerts = env
    assert await encuesta.run(_cdmx("2026-11-17", 18)) == 0
    assert await encuesta.run(_cdmx("2026-11-19", 12)) == 0
    assert not sent and not [a for a in alerts if a[0] == "notify_encuesta_lista"]


@pytest.mark.asyncio
async def test_list_day_before_at_18_once(env):
    fdb, sent, alerts = env
    fdb.settings[encuesta.KEY] = "1"
    await encuesta.run(_cdmx("2026-11-17", 17))
    assert not [a for a in alerts if a[0] == "notify_encuesta_lista"]
    await encuesta.run(_cdmx("2026-11-17", 18))
    await encuesta.run(_cdmx("2026-11-17", 19))
    listas = [a for a in alerts if a[0] == "notify_encuesta_lista"]
    assert len(listas) == 1 and listas[0][1][0] == FECHA and listas[0][1][1][0]["phone"] == GUEST["phone"]


@pytest.mark.asyncio
async def test_not_sent_without_confirmation(env):
    fdb, sent, _ = env
    fdb.settings[encuesta.KEY] = "1"
    assert await encuesta.run(_cdmx("2026-11-19", 12)) == 0 and not sent


@pytest.mark.asyncio
async def test_sent_next_day_12_once_skips_excluded_and_blocked(env):
    fdb, sent, _ = env
    otro = {**GUEST, "phone": "wa_5215500000002", "name": "Pedro"}
    bloq = {**GUEST, "phone": "wa_5215500000003", "name": "Raul", "do_not_contact": True}
    fdb.guests += [otro, bloq]
    fdb.settings[encuesta.KEY] = "1"
    await encuesta.excluir(otro["phone"], FECHA)
    assert await encuesta.confirmar(FECHA) and not await encuesta.confirmar(FECHA)
    assert await encuesta.run(_cdmx("2026-11-19", 11)) == 0
    assert await encuesta.run(_cdmx("2026-11-19", 12)) == 1
    assert sent == [(GUEST["phone"], [encuesta.texto(GUEST)])]
    assert await encuesta.run(_cdmx("2026-11-19", 13)) == 0 and len(sent) == 1        # никому повторно
    assert await encuesta.run(_cdmx("2026-11-20", 12)) == 0


@pytest.mark.asyncio
async def test_guest_of_past_event_not_in_list(env, monkeypatch):
    fdb, _, _ = env

    async def old(phone):
        return [{"to_stage": "event_attended", "meta": {}, "changed_at": datetime(2026, 9, 1, tzinfo=timezone.utc)}]
    monkeypatch.setattr(fdb, "get_funnel_events", old)
    assert await encuesta.invitados(fdb.settings) == []


@pytest.mark.asyncio
async def test_reply_recorded_no_answer_digest_or_alert(env):
    fdb, sent, alerts = env
    await fdb.log_event_meta(GUEST["phone"], encuesta.K_ENVIADA, {"event_date": FECHA})
    assert await encuesta.tomar_opinion(GUEST["phone"], GUEST, "me la pasé increíble, gracias")
    assert fdb.notes and "ответ на опрос" in fdb.notes[-1][1] and not [a for a in alerts if a[0] == "notify_feedback"]
    assert await encuesta.tomar_opinion(GUEST["phone"], GUEST, "la música estuvo muy fuerte, cuándo es el próximo?")
    assert len([a for a in alerts if a[0] == "notify_feedback"]) == 1                  # вопрос или жалоба — сразу
    n = await encuesta.resumen_diario(datetime.now(timezone.utc) + timedelta(hours=21),
                                      (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat())
    assert n == 1 and [a for a in alerts if a[0] == "notify_feedback_digest"]
    assert not sent


@pytest.mark.asyncio
async def test_opinion_without_survey_alerts_now(env):
    fdb, _, alerts = env
    lead = {"phone": "wa_5215500000009", "funnel_stage": "new"}
    assert not await encuesta.tomar_opinion(lead["phone"], lead, "hola, cuánto cuesta?")
    assert await encuesta.tomar_opinion(lead["phone"], lead, "felicidades por tu evento, me la pasé increíble")
    assert [a for a in alerts if a[0] == "notify_feedback"] and fdb.notes


@pytest.mark.asyncio
async def test_survey_window_7_days(env):
    fdb, _, _ = env
    fdb.events.append((GUEST["phone"], encuesta.K_ENVIADA, {"event_date": FECHA},
                       datetime.now(timezone.utc) - timedelta(days=8)))
    assert not await encuesta.tomar_opinion(GUEST["phone"], GUEST, "hola, una pregunta del servicio")


@pytest.mark.asyncio
async def test_manual_test_script_only_dev_number(monkeypatch):
    from scripts import encuesta_prueba as s
    assert s.TELEFONO == "wa_79635708880"
    assert await s.main(["--otro"]) == 2


# ── Telegram: кнопки ──

def test_list_keyboard():
    import escalation
    kb = escalation.encuesta_kb(FECHA, [{"phone": GUEST["phone"], "nombre": "Martin"}])
    datas = [b["callback_data"] for row in kb["inline_keyboard"] for b in row]
    assert datas == [f"mb:enc_no:{GUEST['phone']}", f"mb:enc_ok:{FECHA}"] and all(len(x) <= 64 for x in datas)


@pytest.mark.asyncio
async def test_callbacks(monkeypatch, env):
    import manager_bot
    fdb, _, _ = env
    replies = []

    async def reply(chat, text, *a, **k):
        replies.append(text)

    async def answer(*a, **k):
        return None
    monkeypatch.setattr(manager_bot, "_reply", reply)
    monkeypatch.setattr(manager_bot, "_answer_callback", answer)
    monkeypatch.setattr(manager_bot.db, "get_settings", fdb.get_settings)
    await manager_bot._cb_encuesta_no(1, "c", GUEST["phone"])
    assert GUEST["phone"] in await fdb.phones_with_event(encuesta.K_EXCLUIDO, FECHA)
    await manager_bot._cb_encuesta_ok(1, "c", FECHA)
    assert fdb.settings.get(encuesta.OK_KEY.format(fecha=FECHA)) and "выключен" in replies[-1]
    await manager_bot._cb_encuesta_ok(1, "c", "2026-10-01")
    assert len(replies) == 2                                   # старый список — без подтверждения


# ── голосовые ──

@pytest.mark.asyncio
async def test_voice_request_mp3_prompt_language(monkeypatch):
    seen = {}

    async def conv(b):
        return b"MP3"

    class R:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {"text": "hola, soy Pedro"}

    class C:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, headers=None, files=None, data=None):
            seen.update(files=files, data=data)
            return R()
    monkeypatch.setattr(voice, "a_mp3", conv)
    monkeypatch.setattr(voice.httpx, "AsyncClient", C)
    assert await voice.transcribe(b"OGG") == "hola, soy Pedro"
    assert seen["files"]["file"] == ("voice.mp3", b"MP3", "audio/mpeg")
    assert seen["data"]["language"] == "es" and "Slavic-Latino Night" in seen["data"]["prompt"]
    with pytest.raises(ValueError):
        await voice.transcribe(b"x" * (voice.MAX_BYTES + 1))


@pytest.mark.asyncio
@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="нет ffmpeg")
async def test_ffmpeg_converts_ogg_to_16k_mono():
    import asyncio
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
        "-c:a", "libopus", "-f", "ogg", "pipe:1", stdout=asyncio.subprocess.PIPE)
    ogg, _ = await proc.communicate()
    mp3 = await voice.a_mp3(ogg)
    assert mp3 and mp3[:3] in (b"ID3", b"\xff\xfb", b"\xff\xf3", b"\xff\xf2") or (mp3 and mp3[0] == 0xFF)
    assert await voice.a_mp3(b"not audio") is None


# ── main: отзыв забирается до решений по тексту, лиду ничего ──

@pytest.mark.asyncio
async def test_main_feedback_taken_before_decide(monkeypatch):
    from unittest.mock import AsyncMock

    import db as realdb
    import main
    from tests.test_companion_question import PHONE, _msg
    monkeypatch.setattr(realdb, "mark_messages_processed", AsyncMock())
    monkeypatch.setattr(realdb, "get_lead_by_phone", AsyncMock(return_value={"phone": PHONE, "mode": "manual",
                                                                             "funnel_stage": "new"}))
    monkeypatch.setattr(realdb, "is_whitelisted", AsyncMock(return_value=False))
    monkeypatch.setattr(realdb, "bypass_phone_set", AsyncMock(return_value=frozenset()))
    monkeypatch.setattr(realdb, "get_settings", AsyncMock(return_value={"bot_paused": "0"}))
    monkeypatch.setattr(realdb, "get_unprocessed_inbound", AsyncMock(
        return_value=[_msg("f", "felicidades por tu evento, me la pasé increíble")]))
    tomar = AsyncMock(return_value=True)
    send = AsyncMock(return_value=1)
    monkeypatch.setattr(main.encuesta, "tomar_opinion", tomar)
    monkeypatch.setattr(main.sender, "send", send)
    await main._process_burst(PHONE)
    tomar.assert_awaited_once()
    send.assert_not_awaited()
    # на паузе (не тестовый номер) — как раньше, отзыв не перехватывается
    tomar.reset_mock()
    monkeypatch.setattr(realdb, "get_settings", AsyncMock(return_value={"bot_paused": "1"}))
    await main._process_burst(PHONE)
    tomar.assert_not_awaited()


@pytest.mark.asyncio
async def test_payment_in_survey_window_goes_normal_path(env):
    fdb, _, _ = env
    await fdb.log_event_meta(GUEST["phone"], encuesta.K_ENVIADA, {"event_date": FECHA})
    assert not await encuesta.tomar_opinion(GUEST["phone"], GUEST, "ya pagué el boleto del próximo")
    assert not await encuesta.tomar_opinion(GUEST["phone"], GUEST, "cuánto cuesta el siguiente?")


@pytest.mark.asyncio
async def test_list_not_marked_if_alert_failed(env, monkeypatch):
    fdb, _, _ = env
    fdb.settings[encuesta.KEY] = "1"

    async def falla(*a, **k):
        return 0
    monkeypatch.setattr(encuesta.escalation, "notify_encuesta_lista", falla)
    await encuesta.run(_cdmx("2026-11-17", 18))
    assert encuesta.LISTA_KEY.format(fecha=FECHA) not in fdb.settings


def test_voice_prompt_echo_is_empty():
    assert voice.eco_de_prompt(voice.PROMPT)
    assert not voice.eco_de_prompt("Hola Anna, cuánto cuesta el evento en Polanco?")
