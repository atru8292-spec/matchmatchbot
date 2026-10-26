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
import pago_recibo  # noqa: E402
import main as bot_main  # noqa: E402
import sender  # noqa: E402
import servicio  # noqa: E402
from config import settings  # noqa: E402
from tests.test_rag_e2e import Dialog  # noqa: E402

MAX_CALLS, MAX_USD = int(os.environ.get("LIVE_MAX_CALLS", 25)), float(os.environ.get("LIVE_MAX_USD", 0.30))
# Запас на один вызов: лимит проверяется ДО вызова, и следующий вызов не должен вывести за сумму
# (прошлый прогон выходил за черту на $0.01–0.02).
MARGIN_USD = float(os.environ.get("LIVE_MARGIN_USD", 0.04))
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
    if STATE["calls"] + 1 > MAX_CALLS or STATE["usd"] + MARGIN_USD > MAX_USD:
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


async def _ruteo_main(d, text, photo, dialog, alerts0) -> bool:
    """Решение filters.decide и то, что с ним делает main, без модели. True — ход обработан."""
    combined = "\n".join(x for x in (text, "[photo received]" if photo else "") if x)
    dec = filters.decide(d.lead, False, combined, d.lead["phone"], frozenset({d.lead["phone"]}))
    if dec.action == "needs_ai":
        return False
    d._add("lead", combined)
    msgs, who = [], f"тишина (код, {dec.action})"
    if dec.action == "payment_claim":
        msgs, who = [pago_recibo.ACK], "код (оплата: ответ и алерт Ане)"
        STATE.setdefault("alerts", []).append("💳 (алерт об оплате, не отправлено)")
        for b in msgs:
            d._add("anna", b)
    elif dec.action in ("companion_question", "call_request", "silent_language"):
        d.lead["mode"] = "manual"
        STATE.setdefault("alerts", []).append(f"(алерт Ане: {dec.reason}, не отправлено)")
    print(f"    [ход] {dialog} | {combined!r} | {who} | {msgs}", file=sys.stderr)
    _row({"d": dialog, "lead": combined, "who": who, "msgs": msgs, "silent_reason": dec.reason,
          "model_calls": 0, "mode": d.lead.get("mode"), "alerts": _new_alerts(alerts0),
          "perfil": {k: d.lead.get(k) for k in ("interest", "name", "age", "is_single", "profession",
                                                 "email", "photo_received") if d.lead.get(k) is not None}})
    return True


def _new_alerts(n0: int) -> list[str]:
    return STATE.get("alerts", [])[n0:]


async def say(d, text, photo=False, dialog="", ruteo=False):
    if STATE["stopped"]:
        _row({"d": dialog, "lead": text or "[фото одобрено]", "who": f"не прогнано ({STATE['stopped']})"})
        return None
    calls0 = STATE["calls"]
    alerts0 = len(STATE.get("alerts", []))
    STATE["last_invite"] = None
    if ruteo:
        # как main._process_burst_impl: все решения filters.decide до модели (номер тестовый, как
        # …8880 в rag_test: пауза и «русский номер» его не касаются)
        hecho = await _ruteo_main(d, text, photo, dialog, alerts0)
        if hecho:
            return None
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
    if ruteo and (r.get("llamada_lista") or r.get("pasar_a_manual") or r.get("agenda_error")):
        d.lead["mode"] = "manual"            # как main: имя и почта, «Suerte!», сбой записи → Аня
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
        "regen": any("повторная генерация" in n or "проверка перед отправкой" in n for n in (meta.get("notas") or [])),
        "perfil": {k: d.lead.get(k) for k in ("interest", "name", "age", "is_single", "profession",
                                               "email", "photo_received", "funnel_stage") if d.lead.get(k) is not None},
        "agenda": r.get("agenda"), "agenda_alerta": r.get("agenda_alerta"), "action": r.get("action"),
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


# Режим agency_mode='model', живая проверка 2026-10-26 (разрешение владелицы на этот запуск).
# 8 полных цепочек, лид как живой человек. Порядок — приоритет при лимите: А, В, Ж, З, Д, Б, Г, Е.
# FOTO — одобренное фото (Vision — заглушка ok); ("ya pagué", True) — текст со скрином оплаты;
# SI_OFERTA — «si perfecto», если бот предложил время; RESET — Аня вернула лида боту (марафоны вопросов:
# после тишины и алерта лид иначе остался бы в ручном режиме, и следующие правила не проверились бы).
FOTO, RESET = "FOTO", "RESET"
MODELO = (
    ("А·агентство сговорчивый", None, ["Hola", "Quiero conocer mujeres rusas, busco pareja",
                                       "tengo 42 , soltero y soy ingeniero civil", FOTO,
                                       "Ok, si tengo tiempo para una llamada", "mañana en la tarde", "SI_OFERTA",
                                       "Carlos Pérez García, carlos.perez@gmail.com", "gracias"]),
    ("В·ивент до оплаты", None, ["novia rusa", "si me interesa?", "soy Jorge tengo 45 años soy medico y soltero",
                                FOTO, "ok como pago", "con tarjeta", ("ya pagué", True), "gracias 🙌"]),
    ("Ж·марафон агентства", "agencia3", ["cuántas parejas han formado?", "tienen oficina en Polanco?",
                                        "cuánto tiempo llevan?", "puedo ver fotos de las chicas?",
                                        "las chicas hablan español?", "de qué países son?", "son reales?",
                                        "cuántas chicas tienen?", "tienen instagram?", "cuanto cuesta?",
                                        "cuanto cuesta entonces?", RESET, "garantizan que encuentro pareja?", RESET,
                                        "qué pasa si no me gusta ninguna", RESET, "puedo pagar en pesos?", RESET,
                                        "eres un bot?"]),
    ("З·марафон ивента", "evento3", ["cuánto cuesta el boleto?", "dónde es?", "a qué hora?",
                                     "cuántas mujeres van?", "hablan español?", "puedo ir solo?",
                                     "hay descuento?", RESET, "puedo pagar en el evento?",
                                     "me devuelven el dinero si no voy?", RESET, "qué incluye?"]),
    ("Д·ивент→агентство", None, ["Vi el evento 🙂", "Carlos, 40, abogado, soltero", FOTO,
                                 "no puedo ir en esa fecha\ny algo más personal?", "si platícame",
                                 "si tengo tiempo", "SI_OFERTA", "Carlos Ruiz, cruiz@gmail.com"]),
    ("Б·агентство скептик", None, ["Hola, información", "es real esto?", "cuanto cuesta el sevicio?",
                                   "cómo funciona?", "39, soltero, contador", FOTO, "ahorita no tengo tiempo",
                                   "el jueves a las 10", "Luis Ramírez, luisr@hotmail.com"]),
    ("Г·ивент вопросы", None, ["hay algún evento?", "cuándo es y dónde", "y cuánto cuesta", "qué incluye?",
                              "hay dress code?", "no sé si es para mí", "lo pienso", "😅",
                              "puedo ir con un amigo?"]),
    ("Е·агентство→ивент", None, ["Hola", "busco pareja eslava", "soltero, 36, arquitecto",
                                 "y el evento cuándo es?", "me interesa ir al evento", "me llamo Andrés", FOTO,
                                 "como pago?", "tarjeta"]),
)


async def dialogos_modelo(solo=None):
    from tests import agenda_stub
    ventanas = {f"assignee_{s}_{k}": v for s, end in (("anya", "16:00"), ("mila", "14:00"), ("rita", "14:00"))
                for k, v in (("tz", "America/Mexico_City"), ("start", "07:00"), ("end", end))}
    from tests.test_rag_e2e import SETTINGS as _S
    ajustes = {**_S, **ventanas, "agency_mode": "model",
               "event_theme_phrase": "Esta vez es temática de Halloween 🎃"}
    orden = MODELO
    if solo:
        # порядок — как в LIVE_ONLY (приоритет владелицы), а не как в MODELO
        pos = {k: i for i, k in enumerate(solo.split(","))}
        orden = sorted((c for c in MODELO if c[0].split("·")[0] in pos), key=lambda c: pos[c[0].split("·")[0]])
    for nombre, prep, turnos in orden:
        mp = MonkeyPatch()
        d = Dialog(mp, lead={"phone": "wa_5215500000777", "whatsapp_name": "Carlos"}, settings=ajustes)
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
        if os.environ.get("LIVE_FAKE"):
            from tests.test_rag_e2e import model as fake_model

            async def fake_chat(model_name, system, user, cost, **kw):
                STATE["calls"] += 1
                if model_name == rag.CHECK_MODEL:
                    return {"afirmaciones": []}
                return fake_model(["[ответ модели]"])

            async def fake_embed(texts, cost=None):
                return [[1.0, float(len(t) % 7)] for t in texts]
            mp.setattr(rag, "_chat", fake_chat)
            mp.setattr(rag, "_embed_batch", fake_embed)
        agenda_stub.Calendario(mp, d.lead, now=agenda_stub.NOW)
        # подготовка без модели: первые шаги «как уже было» (марафоны)
        if prep == "agencia3":
            d.lead.update(interest="agency", is_single=True, age=41, profession="ingeniero", photo_received=True)
            d._add("lead", "Hola")
            d._add("anna", "¡Hola! 🤍 Soy Anna, fundadora de Match Match Agency. Cuéntame qué estás buscando.")
            d._add("lead", "busco pareja")
            d._add("anna", servicio.bienvenida_tras_saludo())
            d._add("anna", servicio.ANKETA)
            d._add("lead", "soltero, 41, ingeniero")
            d._add("anna", servicio.FOTOS)
            d._add("lead", "[photo received]")
            d._add("anna", servicio.INVITACION)
        if prep == "evento3":
            d.lead.update(interest="event", name="Miguel", is_single=True, age=37, profession="dentista",
                          photo_received=True)
            d._add("lead", "novia rusa")
            d._add("anna", "Hola, soy Anna, fundadora de Match Match Agency 🤍")
            d._add("lead", "Miguel, 37, dentista, soltero")
            d._add("anna", "¡Gracias, Miguel! Y por último, mándame 2 o 3 fotos tuyas, por favor 🤍")
            d._add("lead", "[photo received]")
            d._add("anna", rag.CTA_LINK.replace("[event_link]", _S["event_link"]))
        for t in turnos:
            if t == RESET:
                d.lead["mode"] = "auto"           # Аня вернула лида боту
                continue
            if isinstance(t, tuple):
                await say(d, t[0], t[1], nombre, ruteo=True)
            elif t == FOTO:
                await say(d, "", True, nombre, ruteo=True)
            elif t == "SI_OFERTA":
                if "disponible" in _ultimo_bot(d) or "te queda" in _ultimo_bot(d):
                    await say(d, "si perfecto", False, nombre, ruteo=True)
            else:
                await say(d, t, False, nombre, ruteo=True)
        mp.undo()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
