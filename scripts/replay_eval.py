"""Стенд: настоящие сообщения лидов → бот (новый агент) → автоматические проверки каждого ответа.

Этап 2 плана качества (2026-11-26). Берёт переписки, где лидам отвечала Аня руками, и отдаёт боту
сообщения лидов по очереди (подряд идущие — одним залпом, как debounce). История и профиль лида —
в памяти; ответы бота добавляются в историю, извлечённые данные — в профиль. Ничего не уходит лидам
и не пишется в лиды/календарь: Google Calendar и запись брони — заглушки, номера — фиктивные tg_91…

Реальные вызовы OpenAI (стоят денег): лимит REPLAY_MAX_USD (по умолчанию 1.5).

    venv/bin/python -m scripts.replay_eval --convs 10 --turns 6            # отчёт в консоль
    venv/bin/python -m scripts.replay_eval --convs 10 --json out.json      # + подробности в файл

Проверки (инварианты) каждого ответа:
  repregunta     — спросил то, что уже известно (холост/возраст/профессия/имя/фото)
  emoji_seguido  — смайлик в ответе модели два хода подряд
  pagina_sin_link— «página / link del boleto» без самой ссылки
  foto_temprana  — просит фото, пока не известны холост/возраст/профессия
  demasiadas_q   — больше двух вопросов за ход
  confirma_sin_reserva — «nos vemos / quedamos / te confirmo» про звонок без записи
  prohibido      — «perfil», «descuento» (предложение), «5,500», ¿ ¡ в начале
Плюс средние: слов на сообщение (у Ани медиана 5), доля сообщений со смайликом (у Ани ~1%).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import re
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, ".")

import agenda  # noqa: E402
import ai_conversation as rag  # noqa: E402
import antirepeticion  # noqa: E402
import db  # noqa: E402
import gcal  # noqa: E402

MAX_USD = float(os.environ.get("REPLAY_MAX_USD", "1.5"))
EMOJI_RE = re.compile("[\U0001F300-\U0001FAFF☀-➿]")
CONFIRMA_RE = re.compile(r"\bnos\s+(?:vemos|escuchamos|hablamos)\b|\bquedamos\b|\bte\s+confirmo\s+(?:la|tu)\s+llamada",
                         re.IGNORECASE)
LLAMADA_RE = re.compile(r"llamada|videollamada|zoom|meet", re.IGNORECASE)
PAGINA_RE = re.compile(r"\bp[aá]gina\b|\b(?:link|enlace)\s+del?\s+(?:boleto|evento)\b", re.IGNORECASE)
PROHIBIDO_RE = re.compile(r"\bperfil\b|\b5[,.]?500\b|te\s+(?:doy|hago|puedo\s+dar)\s+(?:un\s+)?descuento", re.IGNORECASE)
URL_RE = re.compile(r"https?://\S+")
SLOTS = ("is_single", "age", "profession", "name")


# ───────────────────────── заглушки: ничего не создаём во внешнем мире ─────────────────────────

def _stub_world() -> None:
    async def taken(start, end):
        return set()

    async def create(summary, start, *a, **k):
        return {"id": "replay-event", "hangoutLink": None}

    async def noop(*a, **k):
        return None

    async def true(*a, **k):
        return True

    gcal.slot_taken_names = taken
    gcal.create_event = create
    gcal.patch_event = noop
    gcal.add_attendee = noop
    gcal.event_active = true
    agenda.invitar_lead = noop
    db.set_videocall_booking = noop


# ───────────────────────── данные ─────────────────────────

async def _load(n: int, seed: int) -> list[list[str]]:
    """Переписки, где Аня писала руками: залпы сообщений лида по порядку (подряд идущие — один залп)."""
    pool = db._get_pool()
    phones = [r["lead_phone"] for r in await pool.fetch(
        "SELECT DISTINCT lead_phone FROM messages WHERE direction='outbound' AND "
        "(meta->>'source'='echo' OR (meta->>'manual')::boolean)")]
    random.Random(seed).shuffle(phones)
    out = []
    for p in phones:
        rows = await pool.fetch("SELECT direction, text FROM messages WHERE lead_phone=$1 ORDER BY created_at", p)
        bursts, cur = [], []
        for r in rows:
            if r["direction"] == "inbound":
                cur.append(r["text"] or "")
            elif cur:
                bursts.append(cur)
                cur = []
        if cur:
            bursts.append(cur)
        bursts = [b for b in bursts if any(x.strip() for x in b)]
        if len(bursts) >= 2:
            out.append(bursts)
        if len(out) >= n:
            break
    return out


def _texto_lead(burst: list[str]) -> str:
    # фото лида в стенде — как одобренное (vision здесь не зовём)
    return "\n".join("[фото одобрено]" if "[photo" in x else x for x in burst if x.strip())


# ───────────────────────── проверки ─────────────────────────

def _preguntados(texts: list[str]) -> set[str]:
    out = set()
    for x in texts:
        out |= antirepeticion.slots_preguntados(x)
    return out


def check_turn(lead_before: dict, bubbles: list[str], prev_bot: list[str], reservado: bool,
               lead_after: dict | None = None) -> list[str]:
    v = []
    model = [b for b in bubbles if isinstance(b, str)]
    known = {s for s in SLOTS if (lead_before.get(s) is True if s == "is_single" else lead_before.get(s))}
    # для «фото рано» — с данными, которые он дал в этом же сообщении
    after = lead_after or lead_before
    known_after = {s for s in SLOTS if (after.get(s) is True if s == "is_single" else after.get(s))}
    if lead_before.get("photo_received"):
        known.add("photo")
    rep = _preguntados(model) & known
    if rep:
        v.append(f"repregunta:{','.join(sorted(rep))}")
    if any(EMOJI_RE.search(b) for b in model) and any(EMOJI_RE.search(b) for b in prev_bot):
        v.append("emoji_seguido")
    if any(PAGINA_RE.search(b) for b in model) and not any(URL_RE.search(b) for b in model):
        v.append("pagina_sin_link")
    faltan = [s for s in ("is_single", "age", "profession") if s not in known_after]
    if faltan and any(rag.pide_foto(b) for b in model):
        v.append("foto_temprana")
    if sum(1 for b in model if "?" in b) > 2:
        v.append("demasiadas_q")
    if not reservado and any(CONFIRMA_RE.search(b) and LLAMADA_RE.search(b) for b in model):
        v.append("confirma_sin_reserva")
    # «¿» в начале — не её стиль; «¡Hola!» — её одобренное приветствие №1, не считаем
    if any(PROHIBIDO_RE.search(b) or re.match(r"^\s*¿", b) for b in model):
        v.append("prohibido")
    return v


# ───────────────────────── прогон ─────────────────────────

async def run(convs: int, turns: int, seed: int) -> dict:
    _stub_world()
    data = await _load(convs, seed)
    real_hist = db.get_conversation_history
    total_usd, report = 0.0, {"conversaciones": [], "violaciones": {}, "turnos": 0, "burbujas": 0,
                              "palabras": 0, "con_emoji": 0, "silencios": 0, "usd": 0.0}
    for ci, bursts in enumerate(data):
        phone = f"tg_91000{ci:05d}"
        lead = {"phone": phone, "funnel_stage": "new", "mode": "auto", "extra_data": {}}
        hist: list[dict] = []
        t0 = datetime.now(timezone.utc) - timedelta(hours=2)

        def add(direction, text):
            hist.append({"id": len(hist) + 1, "direction": direction, "sender": "lead" if direction == "inbound" else "anna",
                         "text": text, "meta": {}, "processed": True,
                         "created_at": t0 + timedelta(seconds=30 * len(hist))})

        async def history(p, limit=30):
            return list(hist[-limit:]) if p == phone else await real_hist(p, limit)
        db.get_conversation_history = history
        conv = {"turnos": []}
        prev_bot: list[str] = []
        try:
            for burst in bursts[:turns]:
                if total_usd >= MAX_USD:
                    report["corte"] = f"лимит ${MAX_USD}"
                    break
                texto = _texto_lead(burst)
                add("inbound", texto)
                before = dict(lead)
                r = await rag.generate_reply(dict(lead), [], texto)
                total_usd += float((r.get("rag_meta") or {}).get("usd") or 0)
                bubbles = [b for b in (r.get("messages") or []) + (r.get("after_media") or []) if isinstance(b, str)]
                if r.get("action") != "respond" or not bubbles:
                    report["silencios"] += 1
                    conv["turnos"].append({"lead": texto[:200], "bot": [], "accion": r.get("action"),
                                           "motivo": (r.get("silent_reason") or "")[:200]})
                    break                       # бот замолчал (Аня ответит сама) — дальше этот диалог не ведём
                ext0 = r.get("extracted") or {}
                after = {**before, **{k: v for k, v in ext0.items() if k in SLOTS and v not in (None, "")}}
                viol = check_turn(before, bubbles, prev_bot, bool(r.get("agenda")), after)
                for x in viol:
                    report["violaciones"][x.split(":")[0]] = report["violaciones"].get(x.split(":")[0], 0) + 1
                report["turnos"] += 1
                report["burbujas"] += len(bubbles)
                report["palabras"] += sum(len(b.split()) for b in bubbles)
                report["con_emoji"] += sum(1 for b in bubbles if EMOJI_RE.search(b))
                conv["turnos"].append({"lead": texto[:200], "bot": bubbles, "violaciones": viol})
                for b in bubbles:
                    add("outbound", b)
                prev_bot = bubbles
                ext = r.get("extracted") or {}
                lead.update({k: v for k, v in ext.items() if k in SLOTS + ("email", "interest") and v not in (None, "")})
                if "[фото одобрено]" in texto:
                    lead["photo_received"] = True
                if r.get("funnel_stage"):
                    lead["funnel_stage"] = r["funnel_stage"]
        finally:
            db.get_conversation_history = real_hist
        report["conversaciones"].append(conv)
    report["usd"] = round(total_usd, 3)
    return report


def resumen(rep: dict) -> str:
    b = max(rep["burbujas"], 1)
    lines = [f"ходов: {rep['turnos']}, сообщений бота: {rep['burbujas']}, бот замолчал (передал Ане): {rep['silencios']}",
             f"слов на сообщение: {rep['palabras'] / b:.1f} (у Ани медиана 5)",
             f"сообщений со смайликом: {100 * rep['con_emoji'] / b:.0f}% (у Ани ~1%)",
             f"стоимость: ${rep['usd']}" + (f" — {rep['corte']}" if rep.get("corte") else "")]
    if rep["violaciones"]:
        lines.append("нарушения: " + ", ".join(f"{k}={v}" for k, v in sorted(rep["violaciones"].items())))
    else:
        lines.append("нарушений нет")
    return "\n".join(lines)


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--convs", type=int, default=10)
    ap.add_argument("--turns", type=int, default=6)
    ap.add_argument("--seed", type=int, default=26)
    ap.add_argument("--json", help="подробности (тексты лидов!) — только локальный файл на сервере")
    args = ap.parse_args()
    await db.init_pool()
    try:
        rep = await run(args.convs, args.turns, args.seed)
    finally:
        await db.close_pool()
    print(resumen(rep))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(rep, f, ensure_ascii=False, indent=1, default=str)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
