"""Живой прогон ветки агентства с настоящей моделью (разовые разрешения Арины 2026-10-24).

Всё, кроме модели, — в памяти: переписка и лид в словаре (харнесс tests.test_rag_e2e.Dialog),
пул БД не открывается, отправка в WhatsApp и алерты в Telegram подменены печатью в консоль.
Эмбеддинги — локальная лексическая заглушка (без API), поэтому подбор ФАКТОВ может немного
отличаться от бота с настоящими векторами в БД.

Лимиты: считаются только успешные вызовы модели; потолок MAX_CALLS и MAX_USD. На ПЕРВОЙ ошибке
API (429, квота, любая другая) прогон останавливается без повторов: следующие ходы помечаются
«не прогнано».

Ключ OpenAI берётся из окружения процесса (OPENAI_API_KEY), в коде и выводе его нет:
    OPENAI_API_KEY="$(ssh root@SERVER 'grep -E "^OPENAI_API_KEY=" /opt/matchmatch-bot/.env | cut -d= -f2-')" \\
        venv/bin/python -m scripts.live_agencia_run > out.json
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
import re
import sys

sys.path.insert(0, ".")

from _pytest.monkeypatch import MonkeyPatch  # noqa: E402

import ai_conversation as rag  # noqa: E402
import escalation  # noqa: E402
import filters  # noqa: E402
import knowledge  # noqa: E402
import sender  # noqa: E402
import servicio  # noqa: E402
from config import settings  # noqa: E402
from tests.test_rag_e2e import Dialog  # noqa: E402

MAX_CALLS, MAX_USD = 40, 0.50
PRICE = {"gpt-4.1": (2.0, 8.0), "gpt-4.1-mini": (0.4, 1.6), "gpt-4o": (2.5, 10.0), "gpt-4o-mini": (0.15, 0.6)}
STATE = {"calls": 0, "usd": 0.0, "tok_in": 0, "tok_out": 0, "stopped": None, "db_calls": 0}
REAL_CHAT = rag._chat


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


def lex_vec(text: str, dim: int = 512) -> list[float]:
    v = [0.0] * dim
    for w in re.findall(r"[a-záéíóúñü]{3,}", (text or "").lower()):
        v[int(hashlib.md5(w[:6].encode()).hexdigest(), 16) % dim] += 1.0
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


async def lex_embed(texts, cost=None):
    return [lex_vec(t) for t in texts]


def new_dialog(lead=None):
    mp = MonkeyPatch()
    d = Dialog(mp, lead=lead)
    mp.setattr(rag, "_chat", counted_chat)
    mp.setattr(rag, "_embed_batch", lex_embed)
    mp.setattr(rag, "load_prompt", lambda: open("anna_prompt_conversation.md", encoding="utf-8").read())
    rag._prompt_cache = None
    rag._prompt_agencia_cache = None
    knowledge._seed_embeddings.clear()

    async def fake_send(phone, msgs, **kw):
        print(f"    [WhatsApp не отправлено] {msgs}", file=sys.stderr)
        return len(msgs)

    async def fake_tg(token, chat, text, kb=None):
        print(f"    [Telegram не отправлено] {text[:160]!r}", file=sys.stderr)

    def no_db():
        STATE["db_calls"] += 1
        raise RuntimeError("прогон: БД запрещена")
    mp.setattr(sender, "send", fake_send)
    mp.setattr(escalation, "_send_telegram", fake_tg)
    mp.setattr("db._get_pool", no_db)
    return mp, d


ROWS: list[dict] = []


async def say(d, text, photo=False, dialog=""):
    if STATE["stopped"]:
        ROWS.append({"d": dialog, "lead": text or "[фото одобрено]", "who": f"не прогнано ({STATE['stopped']})"})
        return None
    calls0 = STATE["calls"]
    STATE["last_invite"] = None
    r = await d.say(text, photo=photo)
    used = STATE["calls"] - calls0
    meta = r.get("rag_meta") or {}
    msgs = list(r.get("messages") or []) + list(r.get("after_media") or [])
    if STATE["stopped"] and r["action"] == "silent" and "техническ" in (r.get("silent_reason") or ""):
        who = f"не прогнано ({STATE['stopped']})"
    elif r["action"] == "silent":
        who = "тишина (модель)" if used else "тишина (код)"
    else:
        who = "модель" if used else "код"
    ROWS.append({
        "d": dialog, "lead": text or "[фото одобрено]", "who": who, "msgs": msgs,
        "silent_reason": r.get("silent_reason"), "notas": meta.get("notas"), "fuentes": meta.get("fuentes"),
        "model_calls": used, "emoji": rag.emoji_count(msgs),
        "ends_question": bool(msgs) and msgs[-1].rstrip().endswith("?"),
        "invite_allowed": STATE.get("last_invite"),
        "has_invite": any(servicio.es_invitacion(m) or rag._CALL_RE.search(m) for m in msgs),
        "llamada_lista": r.get("llamada_lista"),
    })
    return r


async def main() -> int:
    if not settings.openai_api_key:
        print("нет OPENAI_API_KEY в окружении", file=sys.stderr)
        return 2
    # 1. Базовый путь
    mp, d = new_dialog()
    for t, ph in [("Hola, busco conocer una mujer eslava para algo serio", 0), ("Luis, 35, abogado, soltero", 0),
                  ("", 1), ("gracias", 0), ("¿es real? ¿no es estafa?", 0), ("¿cuánto dura la llamada?", 0),
                  ("¿cuánto cuesta?", 0), ("¿cuánto cuesta?", 0), ("hola", 0), ("😊", 0)]:
        await say(d, t, bool(ph), "1")
    mp.undo()
    # 2. Каверзные (анкета и фото уже пройдены)
    mp, d = new_dialog()
    for t, ph in [("Hola, busco conocer una mujer eslava para algo serio", 0), ("Luis, 35, abogado, soltero", 0),
                  ("", 1)]:
        await say(d, t, bool(ph), "2·подготовка")
    for t in ["¿tienen mujeres colombianas?", "¿son mexicanas?", "¿cuántos matches me garantizan?",
              "¿me pueden dar un descuento?", "¿tienen casos de éxito?",
              "¿qué pasa si no me gusta ninguna?", "¿tengo que pagar antes de la llamada?"]:
        await say(d, t, False, "2")
    mp.undo()
    # 3. Повторы
    mp, d = new_dialog()
    for t, ph in [("Hola, busco conocer una mujer eslava para algo serio", 0), ("Luis, abogado, soltero", 0),
                  ("ya te dije que tengo 35 años", 0), ("ok", 0), ("", 1), ("no sé", 0),
                  ("¿y cómo eligen a las mujeres? ¿dónde viven? ¿hablan español? ¿cuánto tiempo toma?", 0)]:
        await say(d, t, bool(ph), "3")
    mp.undo()
    # 4. Английский (лид агентства)
    mp, d = new_dialog(lead={"interest": "agency"})
    for t in ["Hi, I'm looking for a serious relationship with a Slavic woman", "How does it work?",
              "How much does it cost?"]:
        await say(d, t, False, "4")
    mp.undo()
    # 5. После тишины лид в ручном режиме — фильтр до модели
    dec = filters.decide({"mode": "manual", "interest": "agency"}, False, "¿me van a responder?",
                         "wa_79635708880", frozenset({"wa_79635708880"}))
    ROWS.append({"d": "5", "lead": "¿me van a responder? (после тишины; лид в ручном режиме)",
                 "who": f"фильтр: {dec.action}", "msgs": [], "silent_reason": dec.reason, "model_calls": 0})
    print(json.dumps({"rows": ROWS, "state": STATE}, ensure_ascii=False, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
