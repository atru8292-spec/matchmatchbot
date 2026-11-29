"""Живой прогон агента (по умолчанию agency_mode='agent', как на проде) на одних и тех же придуманных диалогах для нескольких моделей.
Только по разрешению владелицы и в ее лимите. Всё, кроме модели и эмбеддингов, — в памяти (харнесс тестов):
БД не открывается, WhatsApp и Telegram не трогаются, календарь — заглушка.

Лимиты: LIVE_MAX_CALLS (генерации), LIVE_MAX_EMBED (вызовы эмбеддингов), LIVE_MAX_USD (проверка до каждого вызова
с запасом LIVE_MARGIN_USD), модели — LIVE_MODELS через запятую (по умолчанию gpt-4.1), отдельные диалоги — LIVE_ONLY
через запятую. На первой ошибке API (429 и любая другая) — стоп без повторов.

Ключ OpenAI — только из окружения процесса:
    OPENAI_API_KEY="$(ssh root@SERVER 'grep -E "^OPENAI_API_KEY=" /opt/matchmatch-bot/.env | cut -d= -f2-')" \\
        LIVE_MAX_CALLS=40 LIVE_MAX_USD=0.3 LIVE_MODELS=gpt-4.1,gpt-4.1-mini \\
        venv/bin/python -m scripts.live_agente_run > out.json
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from datetime import date, timedelta

sys.path.insert(0, ".")

from _pytest.monkeypatch import MonkeyPatch  # noqa: E402

import agente  # noqa: E402
import ai_conversation as rag  # noqa: E402
import knowledge  # noqa: E402
from config import settings  # noqa: E402
from tests import agenda_stub  # noqa: E402
from tests.test_agencia_modelo_2026_10_26 import VENTANAS  # noqa: E402
from tests.test_rag_e2e import SETTINGS, Dialog, all_text  # noqa: E402

MAX_CALLS, MAX_USD = int(os.environ.get("LIVE_MAX_CALLS", 20)), float(os.environ.get("LIVE_MAX_USD", 0.2))
MARGIN_USD = float(os.environ.get("LIVE_MARGIN_USD", 0.03))
MAX_EMBED = int(os.environ.get("LIVE_MAX_EMBED", 20))
ONLY = {x.strip() for x in os.environ.get("LIVE_ONLY", "").split(",") if x.strip()}
MODELS = [m.strip() for m in os.environ.get("LIVE_MODELS", "gpt-4.1").split(",") if m.strip()]
# $ за 1M токенов (вход, выход); для неизвестной модели — как gpt-4.1
PRICE = {"gpt-4.1": (2.0, 8.0), "gpt-4.1-mini": (0.4, 1.6), "gpt-4o": (2.5, 10.0), "gpt-4o-mini": (0.15, 0.6),
         "gpt-5": (1.25, 10.0), "gpt-5-mini": (0.25, 2.0)}
STATE = {"calls": 0, "usd": 0.0, "stopped": None, "embed_usd": 0.0, "embed_calls": 0}
# Режим как на проде (agency_mode='agent', agente_tools); LIVE_MODE=model — старый agente.py для сравнения.
# Дата ивента — через 2 недели от сегодня: в тестовых SETTINGS она прошлая (2026-11-18), и бот честно считал,
# что ивента нет (interes.evento_vigente смотрит на настоящую дату) — прогон 2026-11-27 это показал.
MODO = os.environ.get("LIVE_MODE", "agent")
EVENTO = (date.fromisoformat(knowledge.today_cdmx()) + timedelta(days=14)).isoformat()
AJUSTES = {**SETTINGS, **VENTANAS, "agency_mode": MODO, "event_date": EVENTO,
           "event_theme_phrase": "Esta vez es una noche de máscaras 🎭"}
REAL_LLAMAR = agente._llamar
REAL_EMBED = rag._embed_batch

# Придуманные диалоги (не тексты лидов). FOTO — одобренное фото (Vision — заглушка).
FOTO = "FOTO"
DIALOGOS = [
    ("agencia", None, ["Hola", "Quiero conocer mujeres rusas, busco pareja", "Soltero, 41, ingeniero en sistemas",
                       FOTO, "si\ncuanto cuesta?"]),
    ("evento", {"interest": "event"}, ["novia rusa", "¿cuándo es?", "Me llamo Iván, soy soltero", "mmm lo pienso",
                                       "¿y cómo pago?"]),
    ("tres_preguntas", None, ["Hola", "busco pareja eslava", "¿hablan español? ¿cuánto dura la llamada? ¿son religiosas?"]),
    ("sin_dato", None, ["Hola", "busco pareja", "¿tienen oficina en Monterrey?"]),
    ("foto_primero", None, [FOTO, "hola", "busco una pareja seria"]),
    ("frecuencia", {"interest": "event"}, ["novia rusa", "¿cada cuánto hacen eventos? esa fecha no puedo"]),
    # 2026-11-29: вопрос за вопросом без данных — бот возвращает к анкете (Б — звонок, А — вопрос по связке)
    ("embudo", None, ["Hola", "busco pareja", "¿de qué países son las chicas?", "¿hablan español?", "¿y es seguro?",
                      "¿tienen fotos de ellas?", "ok", "¿qué edades tienen?"]),
    # живой тест …8880 2026-10-28 (ветка агентства): вопросы до анкеты, потом согласие на звонок
    ("vivo_8880", None, ["Hola, quiero conocer mujeres rusas, busco pareja", "De qué países son las chicas?",
                         "Y dónde viven, aquí en México?", "Qué edades tienen?", "Soy de Argentina, igual se puede?",
                         "Si, hagamos la llamada"]),
]


class Stop(Exception):
    pass


async def contado(model, messages, tools, cost):
    if STATE["stopped"]:
        raise Stop(STATE["stopped"])
    if STATE["calls"] + 1 > MAX_CALLS or STATE["usd"] + MARGIN_USD > MAX_USD:
        STATE["stopped"] = "лимит прогона"
        raise Stop(STATE["stopped"])
    before = dict(cost.tokens)
    try:
        msg = await REAL_LLAMAR(model, messages, tools, cost)
    except Exception as e:
        STATE["stopped"] = f"ошибка API: {rag.motivo_tecnico(e)}"
        raise Stop(STATE["stopped"]) from None
    STATE["calls"] += 1
    din = cost.tokens.get("in", 0) - before.get("in", 0)
    dout = cost.tokens.get("out", 0) - before.get("out", 0)
    pin, pout = PRICE.get(model, PRICE["gpt-4.1"])
    STATE["usd"] += (din * pin + dout * pout) / 1e6
    return msg


async def embed(texts, cost=None):
    if STATE["stopped"]:
        raise Stop(STATE["stopped"])
    if STATE["embed_calls"] + 1 > MAX_EMBED:
        STATE["stopped"] = "лимит эмбеддингов"
        raise Stop(STATE["stopped"])
    STATE["embed_calls"] += 1
    c = rag.Cost()
    try:
        out = await REAL_EMBED(texts, c)
    except Exception as e:
        STATE["stopped"] = f"ошибка API эмбеддингов: {rag.motivo_tecnico(e)}"
        raise Stop(STATE["stopped"]) from None
    STATE["embed_usd"] += c.usd
    STATE["usd"] += c.usd
    return out


async def main() -> int:
    if not settings.openai_api_key:
        print("нет OPENAI_API_KEY в окружении", file=sys.stderr)
        return 2
    rows = []
    for modelo in MODELS:
        agente.MODELO = modelo
        for nombre, lead, turnos in DIALOGOS:
            if ONLY and nombre not in ONLY:
                continue
            mp = MonkeyPatch()
            d = Dialog(mp, lead={"whatsapp_name": "", **(lead or {})}, settings=AJUSTES)
            agenda_stub.Calendario(mp, d.lead, now=agenda_stub.NOW)
            mp.setattr(agente, "_llamar", contado)
            mp.setattr(rag, "_embed_batch", embed)
            knowledge._seed_embeddings.clear()
            for t in turnos:
                if STATE["stopped"]:
                    rows.append({"modelo": modelo, "d": nombre, "lead": t, "estado": f"не прогнано ({STATE['stopped']})"})
                    continue
                calls0, usd0 = STATE["calls"], STATE["usd"]
                r = await (d.say("", photo=True) if t == FOTO else d.say(t))
                rows.append({"modelo": modelo, "d": nombre, "lead": t, "msgs": all_text(r), "action": r["action"],
                             "silent_reason": r.get("silent_reason"), "sin_respuesta": r.get("sin_respuesta"),
                             "busquedas": (r.get("rag_meta") or {}).get("busquedas"),
                             "fuentes": (r.get("rag_meta") or {}).get("fuentes"),
                             "notas": (r.get("rag_meta") or {}).get("notas"),
                             "video": r.get("send_event_video"), "foto": r.get("send_event_photo"),
                             "agenda": (r.get("agenda") or {}).get("when"),
                             "llamadas": STATE["calls"] - calls0, "usd": round(STATE["usd"] - usd0, 5)})
                print(f"[{modelo}] {nombre} | {t!r} → {all_text(r)}", file=sys.stderr)
            mp.undo()
    print(json.dumps({"rows": rows, "state": STATE}, ensure_ascii=False, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
