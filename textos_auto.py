"""Тексты системных фоллоу апов и напоминаний, которые команда правит во вкладке CRM «Фоллоу апы»
(владелица 2026-12-02: «у всех возможность править»).

Исправленный текст лежит в app_settings «auto_texts» ({ключ: текст}); нет его — текст по умолчанию: из сценария
в базе (№36, №32, №59, №50, №47, №54, №23) или из кода. Сценарии в базе НЕ меняем: правка — поверх, «Вернуть как
было» просто убирает ее. Подстановки ([имя], [event_time], [event_address], [event_link], [hora], …) работают
как раньше: их заполняет тот же код, что и до правки.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re

import db
import funnel
import servicio

logger = logging.getLogger("matchmatch.textos_auto")

KEY = "auto_texts"
MAX_TEXT = 1500

# порядок = порядок во вкладке. kind: scenario (номер в базе) | const (текст в коде)
_CALL_MORNING = "buenos dias! tenemos una llamada hoy a las [hora]"
_REMIND_1D_UNPAID = ("Hola! 🤍 mañana es nuestro evento y empieza a las [event_time], todavía estás a tiempo de "
                     "sumarte.\n\nCada evento es diferente, con nuevas invitadas, y el cupo es limitado.\n\n"
                     "Si quieres alcanzar lugar, aquí lo reservas: [event_link]")
# ивент: был звонок, не оплатил — через 2 и 5 дней (tras_llamada, вариант «б» Арины 2026-12-07)
_TRAS_LLAMADA_2 = ("Hola [имя]! 🤍 ¿ya pudiste pensarlo? El evento es el [event_date] y el cupo es limitado.\n\n"
                   "Aquí apartas tu lugar: [event_link]")
_TRAS_LLAMADA_5 = ("Hola [имя]! ¿te animas a venir al evento del [event_date]? 🤍 todavía estás a tiempo.\n\n"
                   "Aquí lo reservas: [event_link]")
SYSTEM: list[dict] = [
    {"key": "fu_sin_datos", "scenario": 36},
    {"key": "fu_datos_agencia", "scenario": 32},
    {"key": "fu_datos_evento", "const": funnel.FU_DATOS_EVENTO},
    {"key": "fu_fotos", "const": funnel.FU_FOTOS},
    {"key": "fu_llamada", "const": funnel.FU_LLAMADA},
    {"key": "fu_llamada_evento", "const": funnel.FU_LLAMADA_EVENTO},
    {"key": "fu_precio_evento", "const": funnel.FU_PRECIO_EVENTO},
    {"key": "fu_precio_agencia", "scenario": 59},
    {"key": "fu_agencia", "const": "\n\n".join(servicio.DOGON)},
    {"key": "ev_dia_antes_pagado", "scenario": 50},
    {"key": "ev_dia_antes", "const": _REMIND_1D_UNPAID, "need": ["[event_link]"]},
    {"key": "ev_dia_pagado", "scenario": 47},
    {"key": "ev_dia", "scenario": 54, "need": ["[event_link]"]},
    {"key": "ev_despues", "scenario": 23},
    {"key": "llamada_manana", "const": _CALL_MORNING, "need": ["[hora]"]},
    {"key": "ev_tras_llamada_2", "const": _TRAS_LLAMADA_2, "need": ["[event_link]"]},
    {"key": "ev_tras_llamada_5", "const": _TRAS_LLAMADA_5, "need": ["[event_link]"]},
]
_BY_KEY = {x["key"]: x for x in SYSTEM}
_BY_SCENARIO = {x["scenario"]: x["key"] for x in SYSTEM if "scenario" in x}
_BY_CONST = {x["const"]: x["key"] for x in SYSTEM if "const" in x}


class Invalid(ValueError):
    pass


_LOCK = asyncio.Lock()   # правка читает и пишет весь словарь: две правки разом не теряются (процесс один)


async def _overrides() -> dict[str, str]:
    try:
        raw = await db.get_setting(KEY)
        d = json.loads(raw) if raw else {}
        return {k: v for k, v in d.items() if isinstance(v, str) and v.strip()} if isinstance(d, dict) else {}
    except Exception:
        logger.exception("auto_texts: не прочитались — беру тексты по умолчанию")
        return {}


async def default(key: str) -> str | None:
    item = _BY_KEY[key]
    if "const" in item:
        return item["const"]
    return await db.get_scenario_template(item["scenario"])


async def get(key: str) -> str | None:
    """Текст для отправки: исправленный или по умолчанию."""
    return (await _overrides()).get(key) or await default(key)


async def for_followup(choice: int | str) -> str | None:
    """Догон из funnel.followup_tg / followup_scenario_for: номер сценария или готовый текст → текст для отправки."""
    key = _BY_SCENARIO.get(choice) if isinstance(choice, int) else _BY_CONST.get(choice)
    if key:
        return await get(key)
    return choice if isinstance(choice, str) else await db.get_scenario_template(choice)


async def for_scenario(sid: int) -> str | None:
    key = _BY_SCENARIO.get(sid)
    return await get(key) if key else await db.get_scenario_template(sid)


async def listing() -> list[dict]:
    """Для вкладки: ключ, текущий текст, текст по умолчанию, исправлен ли."""
    over = await _overrides()
    out = []
    for item in SYSTEM:
        d = await default(item["key"])
        cur = over.get(item["key"]) or d
        out.append({"key": item["key"], "text": cur or "", "default": d or "", "edited": item["key"] in over,
                    "need": item.get("need", [])})
    return out


def _check(key: str, text: str) -> str:
    t = (text or "").replace("\r\n", "\n").strip()
    t = re.sub(r"\n[ \t]*\n", "\n\n", t)          # строка из пробелов = пустая (как предпросмотр делит на сообщения)
    if len(t) > MAX_TEXT:
        raise Invalid(f"text: max {MAX_TEXT} characters")
    for ph in _BY_KEY[key].get("need", []):
        if t and ph not in t:
            raise Invalid(f"keep {ph}")
    if re.search(r"\bperfil\b", t, re.IGNORECASE):
        raise Invalid("the bot never says «perfil»")
    return t


async def save(key: str, text: str) -> dict:
    """Сохранить правку. Пустой текст или равный тексту по умолчанию — «вернуть как было»."""
    if key not in _BY_KEY:
        raise KeyError(key)
    t = _check(key, text)
    d = (await default(key) or "").strip()
    async with _LOCK:
        return await _save_locked(key, t, d)


async def _save_locked(key: str, t: str, d: str) -> dict:
    raw = await db.get_setting(KEY)
    try:
        over = json.loads(raw) if raw else {}
    except ValueError:
        over = {}
    if not isinstance(over, dict):
        over = {}
    if not t or t == d:
        over.pop(key, None)
    else:
        over[key] = t
    await db.set_setting(KEY, json.dumps(over, ensure_ascii=False))
    return {"key": key, "text": t or d, "default": d, "edited": key in over, "need": _BY_KEY[key].get("need", [])}
