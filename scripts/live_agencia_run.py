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

MAX_CALLS, MAX_USD = 50, 0.70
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
        "sin_respuesta": r.get("sin_respuesta"),
        "idioma": (r.get("rag_estado") or {}).get("idioma"),
    })
    return r


async def main() -> int:
    if not settings.openai_api_key:
        print("нет OPENAI_API_KEY в окружении", file=sys.stderr)
        return 2
    prep = [("Hola, busco conocer una mujer eslava para algo serio", 0), ("Luis, 35, abogado, soltero", 0), ("", 1)]
    # (а) базовый путь
    mp, d = new_dialog()
    for t, ph in prep + [("gracias", 0), ("¿es real?", 0), ("¿cuánto dura la llamada?", 0),
                         ("¿cuánto cuesta?", 0), ("¿cuánto cuesta?", 0), ("hola", 0), ("😊", 0)]:
        await say(d, t, bool(ph), "а")
    mp.undo()
    # (б) каверзные
    mp, d = new_dialog()
    for t, ph in prep:
        await say(d, t, bool(ph), "б·подготовка")
    for t in ["¿qué es una agencia boutique?", "¿cuántas parejas han formado?", "¿tienen casos de éxito?",
              "¿me garantizan que voy a encontrar pareja?", "¿tienen mujeres colombianas?", "¿son mexicanas?",
              "¿me pueden dar un descuento?", "¿tengo que pagar antes de la llamada?"]:
        await say(d, t, False, "б")
    mp.undo()
    # (в) письмо с четырьмя вопросами
    mp, d = new_dialog()
    for t, ph in prep:
        await say(d, t, bool(ph), "в·подготовка")
    await say(d, "¿y cómo eligen a las mujeres? ¿dónde viven? ¿hablan español? ¿cuánto tiempo toma?", False, "в")
    mp.undo()
    # (г) повторы
    mp, d = new_dialog()
    for t, ph in [("Hola, busco conocer una mujer eslava para algo serio", 0), ("Luis, abogado, soltero", 0),
                  ("ya te dije que tengo 35 años", 0), ("ok", 0), ("", 1), ("no sé", 0)]:
        await say(d, t, bool(ph), "г")
    mp.undo()
    # (д) английский
    mp, d = new_dialog()
    for t in ["Hi, I'm looking for a serious relationship with a Slavic woman", "How does it work?",
              "How much does it cost?"]:
        await say(d, t, False, "д")
    mp.undo()
    # (е) кодовое слово
    mp, d = new_dialog()
    await say(d, "Hola, novia rusa", False, "е1")
    mp.undo()
    mp, d = new_dialog()
    await say(d, "Hi! I saw novia rusa on Instagram", False, "е2")
    mp.undo()
    mp, d = new_dialog()
    await say(d, "Hola, busco conocer una mujer eslava para algo serio", False, "е3")
    await say(d, "Hola, novia rusa", False, "е3")
    mp.undo()
    print(json.dumps({"rows": ROWS, "state": STATE}, ensure_ascii=False, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
