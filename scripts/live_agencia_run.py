"""Живой прогон ветки агентства с настоящей моделью (разовые разрешения Арины 2026-10-24).

Всё, кроме модели, — в памяти: переписка и лид в словаре (харнесс tests.test_rag_e2e.Dialog),
пул БД не открывается, отправка в WhatsApp и алерты в Telegram подменены печатью в консоль.
Эмбеддинги — настоящие (text-embedding-3-small, как у бота), считаются отдельно от лимита вызовов
модели; векторы записей считаются по seed (БД не читается).

Лимиты: считаются только успешные вызовы модели; потолок MAX_CALLS и MAX_USD. На ПЕРВОЙ ошибке
API (429, квота, любая другая) прогон останавливается без повторов: следующие ходы помечаются
«не прогнано».

Ключ OpenAI берётся из окружения процесса (OPENAI_API_KEY), в коде и выводе его нет:
    OPENAI_API_KEY="$(ssh root@SERVER 'grep -E "^OPENAI_API_KEY=" /opt/matchmatch-bot/.env | cut -d= -f2-')" \\
        venv/bin/python -m scripts.live_agencia_run > out.json
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys

sys.path.insert(0, ".")

from _pytest.monkeypatch import MonkeyPatch  # noqa: E402

import ai_conversation as rag  # noqa: E402
import escalation  # noqa: E402
import filters  # noqa: E402
import knowledge  # noqa: E402
import memory  # noqa: E402
import main as bot_main  # noqa: E402
import sender  # noqa: E402
import servicio  # noqa: E402
from config import settings  # noqa: E402
from tests.test_rag_e2e import Dialog  # noqa: E402

MAX_CALLS, MAX_USD = int(os.environ.get("LIVE_MAX_CALLS", 25)), float(os.environ.get("LIVE_MAX_USD", 0.30))
PRICE = {"gpt-4.1": (2.0, 8.0), "gpt-4.1-mini": (0.4, 1.6), "gpt-4o": (2.5, 10.0), "gpt-4o-mini": (0.15, 0.6)}
STATE = {"calls": 0, "usd": 0.0, "tok_in": 0, "tok_out": 0, "stopped": None, "db_calls": 0,
         "embed_calls": 0, "embed_usd": 0.0}
REAL_CHAT = rag._chat
REAL_EMBED = rag._embed_batch


async def real_embed(texts, cost=None):
    c = rag.Cost()
    try:
        out = await REAL_EMBED(texts, c)
    except Exception as e:
        STATE["stopped"] = f"ошибка API эмбеддингов: {rag.motivo_tecnico(e)}"
        raise Stop(STATE["stopped"]) from None
    STATE["embed_calls"] += 1
    STATE["embed_usd"] += c.usd
    return out


class Stop(Exception):
    """Лимит или первая ошибка API — дальше модель не зовём."""


async def counted_chat(model, system, user, cost, **kw):
    if STATE["stopped"]:
        raise Stop(STATE["stopped"])
    if STATE["calls"] >= MAX_CALLS or STATE["usd"] >= MAX_USD:
        STATE["stopped"] = "лимит прогона"
        raise Stop(STATE["stopped"])
    if model == rag.MODEL and isinstance(user, dict):
        STATE["last_invite"] = user.get("invite_allowed")
    before_in, before_out = cost.tokens.get("in", 0), cost.tokens.get("out", 0)
    kw.pop("retries", None)
    try:
        out = await REAL_CHAT(model, system, user, cost, retries=0, **kw)
    except Exception as e:
        # первая ошибка API (429, квота, 5xx, разбор) — стоп без повторов
        STATE["stopped"] = f"ошибка API: {rag.motivo_tecnico(e)}"
        raise Stop(STATE["stopped"]) from None
    STATE["calls"] += 1
    din, dout = cost.tokens.get("in", 0) - before_in, cost.tokens.get("out", 0) - before_out
    pin, pout = PRICE.get(model, (2.0, 8.0))
    STATE["tok_in"] += din
    STATE["tok_out"] += dout
    STATE["usd"] += (din * pin + dout * pout) / 1e6
    return out


def new_dialog(lead=None):
    mp = MonkeyPatch()
    d = Dialog(mp, lead=lead)
    mp.setattr(rag, "_chat", counted_chat)
    mp.setattr(rag, "_embed_batch", real_embed)
    mp.setattr(rag, "load_prompt", lambda: open("anna_prompt_conversation.md", encoding="utf-8").read())
    rag._prompt_cache = None
    rag._prompt_agencia_cache = None
    knowledge._seed_embeddings.clear()

    async def fake_send(phone, msgs, **kw):
        print(f"    [WhatsApp не отправлено] {msgs}", file=sys.stderr)
        return len(msgs)

    async def fake_tg(token, chat, text, kb=None):
        print(f"    [Telegram не отправлено] {text[:300]!r}", file=sys.stderr)
        STATE.setdefault("alerts", []).append(text)
    mp.setattr(escalation, "alert_recipients", lambda phone=None: ["(чат Ани, не отправлено)"])

    def no_db():
        STATE["db_calls"] += 1
        raise RuntimeError("прогон: БД запрещена")
    async def fake_manual(phone):
        print(f"    [ручной режим, в БД не записано] {phone}", file=sys.stderr)
        d.lead["mode"] = "manual"
        return True
    mp.setattr("db.set_manual", fake_manual)
    mp.setattr(sender, "send", fake_send)
    mp.setattr(escalation, "_send_telegram", fake_tg)
    mp.setattr("db._get_pool", no_db)
    return mp, d


ROWS: list[dict] = []
REPORT = os.environ.get("LIVE_REPORT")         # файл отчёта: каждый ход дописывается сразу (JSONL)


def _row(row: dict) -> None:
    ROWS.append(row)
    if REPORT:
        with open(REPORT, "a", encoding="utf-8") as f:
            f.write(json.dumps({**row, "calls_total": STATE["calls"], "usd_total": round(STATE["usd"], 5)},
                               ensure_ascii=False, default=str) + "\n")


def _new_alerts(n0: int) -> list[str]:
    return STATE.get("alerts", [])[n0:]


async def say(d, text, photo=False, dialog=""):
    if STATE["stopped"]:
        _row({"d": dialog, "lead": text or "[фото одобрено]", "who": f"не прогнано ({STATE['stopped']})"})
        return None
    calls0 = STATE["calls"]
    alerts0 = len(STATE.get("alerts", []))
    STATE["last_invite"] = None
    if text and not photo:
        # как main: детерминированные фильтры до модели (английский — тишина, ручной режим, алерт)
        dec = filters.decide(d.lead, False, text, d.lead["phone"])
        if dec.action == "silent_language":
            d._add("lead", text)
            await bot_main._hand_off_english(d.lead["phone"], d.lead, text)
            print(f"    [ход] {dialog} | {text!r} | тишина (код, фильтр языка)", file=sys.stderr)
            _row({"d": dialog, "lead": text, "who": "тишина (код, фильтр языка)", "msgs": [],
                  "silent_reason": dec.reason, "model_calls": 0, "mode": d.lead.get("mode"),
                  "alerts": _new_alerts(alerts0)})
            return None
    r = await d.say(text, photo=photo)
    used = STATE["calls"] - calls0
    ruta = memory.ruta(d.lead, text or "")
    meta = r.get("rag_meta") or {}
    msgs = list(r.get("messages") or []) + list(r.get("after_media") or [])
    if STATE["stopped"] and r["action"] == "silent" and "техническ" in (r.get("silent_reason") or ""):
        who = f"не прогнано ({STATE['stopped']})"
    elif r["action"] == "silent":
        who = "тишина (модель)" if used else "тишина (код)"
    else:
        who = "модель" if used else "код"
    print(f"    [ход] {dialog} | {text!r} | {who} | {msgs}", file=sys.stderr)
    _row({
        "d": dialog, "lead": text or "[фото одобрено]", "who": who, "msgs": msgs,
        "alerts": _new_alerts(alerts0), "mode": d.lead.get("mode"),
        "silent_reason": r.get("silent_reason"), "notas": meta.get("notas"), "fuentes": meta.get("fuentes"),
        "model_calls": used, "emoji": rag.emoji_count(msgs),
        "ends_question": bool(msgs) and msgs[-1].rstrip().endswith("?"),
        "invite_allowed": STATE.get("last_invite"),
        "has_invite": any(servicio.es_invitacion(m) or rag._CALL_RE.search(m) for m in msgs),
        "llamada_lista": r.get("llamada_lista"),
        "sin_respuesta": r.get("sin_respuesta"),
        "idioma": (r.get("rag_estado") or {}).get("idioma"),
        "interest": d.lead.get("interest"), "ruta": ruta,
        "agencia": rag.es_agencia(d.lead, {"ruta": ruta}),
        "agenda": r.get("agenda"), "action": r.get("action"),
    })
    return r


async def main() -> int:
    if not settings.openai_api_key:
        print("нет OPENAI_API_KEY в окружении", file=sys.stderr)
        return 2
    prep = [("Hola, busco conocer una mujer eslava para algo serio", 0), ("Luis, 35, abogado, soltero", 0), ("", 1)]
    # раунд «только испанский» (2026-10-24)
    solo = os.environ.get("LIVE_ONLY")          # «3,4,5» — только эти диалоги
    if os.environ.get("LIVE_SET") == "model":
        await dialogos_modelo(solo)
        print(json.dumps({"rows": ROWS, "state": STATE}, ensure_ascii=False, indent=1, default=str))
        return 0
    if os.environ.get("LIVE_SET") in ("route", "route2"):
        await dialogos_ruta(solo)
        if os.environ.get("LIVE_SET") == "route2":
            await dialogos_regresion(solo)
        print(json.dumps({"rows": ROWS, "state": STATE}, ensure_ascii=False, indent=1, default=str))
        return 0
    if os.environ.get("LIVE_SET") == "pitched":
        await dialogos_pitched()
        print(json.dumps({"rows": ROWS, "state": STATE}, ensure_ascii=False, indent=1, default=str))
        return 0
    if not solo:
        await dialogos_1_2(prep)
    for i, t in enumerate(["Hi, I'm looking for a serious relationship with a Slavic woman",
                           "Hi! I saw novia rusa on Instagram", "Hola, soy John"], 3):
        if solo and str(i) not in solo.split(","):
            continue
        mp, d = new_dialog(lead={"phone": f"wa_52155000000{i:02d}", "whatsapp_name": "John"})
        await say(d, t, False, str(i))
        mp.undo()
    print(json.dumps({"rows": ROWS, "state": STATE}, ensure_ascii=False, indent=1, default=str))
    return 0


async def dialogos_1_2(prep):
    # по важности: при остановке по лимиту не прогоняются последние
    for nombre, turnos in (("1·es real", [("¿es real? ¿no es estafa?", 0), ("¿es real? ¿no es estafa?", 0)]),
                           ("2·4 вопроса", [("¿cómo eligen? ¿dónde viven? ¿hablan español? ¿cuánto tiempo toma?", 0)]),
                           ("1·hola/ok", [("hola", 0), ("hola", 0), ("hola", 0), ("ok", 0), ("ok", 0)])):
        mp, d = new_dialog()
        for t, ph in prep:
            await say(d, t, bool(ph), nombre + "·подготовка")
        for t, ph in turnos:
            await say(d, t, bool(ph), nombre)
        mp.undo()


async def dialogos_pitched():
    """Прогон 2026-10-24: подготовка кодом, без вызовов модели (лид дал данные, фото принято,
    бот поблагодарил и позвал на звонок — тексты Ани из servicio), дальше живые ходы."""
    from tests.test_agencia_anya_2026_10_24 import lead_ready, pitched
    for nombre, turnos in (("4 вопроса", ["¿cómo eligen? ¿dónde viven? ¿hablan español? ¿cuánto tiempo toma?"]),
                           ("hola×3", ["hola", "hola", "hola"]),
                           ("gracias", ["gracias"]),
                           ("ok×2", ["ok", "ok"])):
        mp, d = new_dialog(lead={**lead_ready(), "name": "Luis", "whatsapp_name": "Luis"})
        d._add("lead", "Hola, busco conocer una mujer eslava para algo serio")
        d._add("anna", servicio.BIENVENIDA)
        d._add("anna", servicio.ANKETA)
        d._add("lead", "Luis, 35, abogado, soltero")
        pitched(d)
        for t in turnos:
            await say(d, t, False, nombre)
        mp.undo()


# Смена интереса посреди переписки (диагностика 2026-10-26). ANKETA — ответ на вопрос бота:
# фото, если просит фото, иначе данные лида; до трёх раз, пока бот спрашивает анкету.
ANKETA = "ANKETA"
DATOS = "Carlos, soltero, 38, ingeniero"
RUTAS = (
    ("1·агентство→ивент", ["Busco una mujer eslava", ANKETA, "y hay algún evento?", "me interesa el evento"]),
    ("2·ивент→агентство", ["Vi el evento", ANKETA, "no puedo ir en esa fecha, tienen algo más personal?",
                           "sí, platícame del servicio", "sí", "SI_OFERTA"]),
    ("3·оба сразу", ["Me interesa el evento y también el servicio", "cómo funciona el servicio?"]),
    ("4·кодовое слово в агентстве", ["Busco una mujer eslava para algo serio", ANKETA, "vi novia rusa en instagram"]),
    ("5·novia rusa→услуга", ["novia rusa", ANKETA, "mejor quiero el servicio personalizado, cuánto cuesta?"]),
    ("6·общее→агентство", ["Hola, quiero una novia", "la agencia", ANKETA, "sí", "SI_OFERTA"]),
    ("7·ивент дорого→услуга", ["Hola, me interesa el evento", ANKETA, "es muy caro",
                               "y el servicio personalizado cuánto cuesta?"]),
)
_PIDE_FOTO = re.compile(r"\bfoto", re.IGNORECASE)
_PIDE_DATOS = re.compile(r"soltero|edad|a[nñ]os|dedicas|nombre|llamas|platicame de ti", re.IGNORECASE)


def _ultimo_bot(d) -> str:
    out = []
    for m in reversed(d.history):
        if m["sender"] != "anna":
            break
        out.append(m["text"] or "")
    return "\n".join(reversed(out))


async def _anketa(d, nombre):
    dado = False
    for _ in range(3):
        last = _ultimo_bot(d)
        if _PIDE_FOTO.search(last) and not d.lead.get("photo_received"):
            await say(d, "", True, nombre)
        elif _PIDE_DATOS.search(last) and "?" in last:
            await say(d, DATOS if not dado else "ya te dije: soltero, 38, ingeniero", False, nombre)
            dado = True
        else:
            return


async def dialogos_ruta(solo=None):
    from tests import agenda_stub
    for nombre, turnos in RUTAS:
        if solo and nombre.split("·")[0] not in solo.split(","):
            continue
        mp, d = new_dialog()
        agenda_stub.Calendario(mp, d.lead)
        if os.environ.get("LIVE_FAKE"):
            # бесплатный предпросмотр: модель — заглушка (сколько ходов уйдёт в модель)
            from tests.test_rag_e2e import model as fake_model

            async def fake_chat(model_name, system, user, cost, **kw):
                STATE["calls"] += 1
                if model_name == rag.CHECK_MODEL:
                    return {"afirmaciones": []}
                return fake_model(["[ответ модели]"])
            mp.setattr(rag, "_chat", fake_chat)

            async def fake_embed(texts, cost=None):
                return [[1.0, float(len(t) % 7)] for t in texts]
            mp.setattr(rag, "_embed_batch", fake_embed)
        for t in turnos:
            if t == ANKETA:
                await _anketa(d, nombre)
            elif t == "SI_OFERTA":
                if "Estas disponible" in _ultimo_bot(d) or "te queda" in _ultimo_bot(d):
                    await say(d, "sí", False, nombre)
            else:
                await say(d, t, False, nombre)
        mp.undo()


# Регрессия 2026-10-26 (после маршрута по интересу): подготовка кодом, как LIVE_SET=pitched.
REGRESION = (
    # по стоимости и важности: без модели — первыми, при лимите не прогонятся последние
    ("R·english", None, ["Hi, I'm looking for a serious relationship with a Slavic woman"]),
    ("R·ok×2", "pitched", ["ok", "ok"]),
    ("R·4 вопроса", "pitched", ["¿cómo eligen? ¿dónde viven? ¿hablan español? ¿cuánto tiempo toma?"]),
    ("R·es real", "pitched", ["¿es real? ¿no es estafa?", "¿es real? ¿no es estafa?"]),
    ("R·hola×3", "pitched", ["hola", "hola", "hola"]),
    ("R·gracias", "pitched", ["gracias"]),
)


async def dialogos_regresion(solo=None):
    from tests import agenda_stub
    from tests.test_agencia_anya_2026_10_24 import lead_ready, pitched
    for nombre, prep, turnos in REGRESION:
        if solo and nombre.split("·")[0] not in solo.split(","):
            continue
        if prep:
            mp, d = new_dialog(lead={**lead_ready(), "name": "Luis", "whatsapp_name": "Luis"})
            d._add("lead", "Hola, busco conocer una mujer eslava para algo serio")
            d._add("anna", servicio.BIENVENIDA)
            d._add("anna", servicio.ANKETA)
            d._add("lead", "Luis, 35, abogado, soltero")
            pitched(d)
        else:
            mp, d = new_dialog(lead={"phone": "wa_5215500000099", "whatsapp_name": "John"})
        agenda_stub.Calendario(mp, d.lead)
        for t in turnos:
            await say(d, t, False, nombre)
        mp.undo()


# Режим agency_mode='model' (решение владелицы 2026-10-26). Только для будущей проверки с её
# разрешением: LIVE_SET=model LIVE_MAX_CALLS=90 LIVE_MAX_USD=0.8 (оценка ~80 вызовов, ~$0.6).
# Каждый диалог с чистого лида, календарь — заглушка; «вечером в воскресенье» — подмена часов agenda.
MODELO = (
    ("M1·hola→rusas", None, ["Hola", "Quiero conocer mujeres rusas, busco pareja", ANKETA]),
    ("M2·hola→info", None, ["Hola", "información"]),
    ("M3·buenas→eslava", None, ["Buenas", "busco pareja eslava"]),
    ("M4·hola→evento", None, ["Hola", "hay algún evento?"]),
    ("M5·до звонка", None, ["Hola", "Quiero conocer mujeres rusas", ANKETA, "sí tengo tiempo", "SI_OFERTA_TARDE",
                           "sí", "Carlos Pérez, carlos.perez@gmail.com"]),
    ("M6·вопросы", "pitched", ["cómo funciona?", "de qué países son?", "cómo funciona?"]),
    ("M7·gracias", "pitched", ["gracias"]),
    ("M8·агентство→ивент", "pitched", ["y hay algún evento?", "me interesa el evento"]),
    ("M9·ивент→личное", "evento", ["no puedo ir en esa fecha, tienen algo más personal?", "sí"]),
    ("M10·нет факта", "pitched", ["¿las mujeres hablan francés?"]),
    ("M11·звонок вечером в воскресенье", "pitched_domingo", ["Ok, si tengo tiempo para una llamada", "SI_OFERTA"]),
)


async def dialogos_modelo(solo=None):
    from datetime import datetime as _dt
    import agenda
    from tests import agenda_stub
    from tests.test_agencia_anya_2026_10_24 import lead_ready, pitched, started
    ventanas = {f"assignee_{s}_{k}": v for s, end in (("anya", "16:00"), ("mila", "14:00"), ("rita", "14:00"))
                for k, v in (("tz", "America/Mexico_City"), ("start", "07:00"), ("end", end))}
    from tests.test_rag_e2e import SETTINGS as _S
    ajustes = {**_S, **ventanas, "agency_mode": "model"}
    for nombre, prep, turnos in MODELO:
        if solo and nombre.split("·")[0] not in solo.split(","):
            continue
        mp = MonkeyPatch()
        d = Dialog(mp, lead={"interest": "event", "name": "Carlos", "is_single": True, "age": 38,
                             "profession": "ingeniero", "photo_received": True} if prep == "evento" else
                   ({**lead_ready(), "name": "Carlos"} if prep and prep.startswith("pitched") else None),
                   settings=ajustes)
        mp.setattr(rag, "_chat", counted_chat)
        mp.setattr(rag, "_embed_batch", real_embed)
        mp.setattr(rag, "load_prompt", lambda: open("anna_prompt_conversation.md", encoding="utf-8").read())
        rag._prompt_cache = None
        rag._prompt_agencia_cache = None
        knowledge._seed_embeddings.clear()
        async def _no_send(*a, **k):
            return 0

        async def _tg(token, chat, text, kb=None):
            STATE.setdefault("alerts", []).append(text)
            return True
        mp.setattr(sender, "send", _no_send)
        mp.setattr(escalation, "_send_telegram", _tg)
        if prep and prep.startswith("pitched"):
            started(d)
            pitched(d)
        if prep == "evento":
            d._add("lead", "Vi el evento")
            d._add("anna", "Aquí puedes apartar tu lugar: [event_link]")
        now = _dt(2026, 10, 25, 21, 0, tzinfo=agenda.CDMX) if prep == "pitched_domingo" else agenda_stub.NOW
        agenda_stub.Calendario(mp, d.lead, now=now)
        for t in turnos:
            if t == ANKETA:
                await _anketa(d, nombre)
            elif t in ("SI_OFERTA", "SI_OFERTA_TARDE"):
                if "Estás disponible" in _ultimo_bot(d) or "Estas disponible" in _ultimo_bot(d):
                    await say(d, "mejor mañana en la tarde" if t == "SI_OFERTA_TARDE" else "sí", False, nombre)
            else:
                await say(d, t, False, nombre)
        mp.undo()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
