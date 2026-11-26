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
import sender  # noqa: E402

MAX_USD = float(os.environ.get("REPLAY_MAX_USD", "0.5"))
# пауза между ходами: ключ OpenAI общий с рабочим ботом, без пауз стенд ловит 429 (2026-11-26)
PAUSA = float(os.environ.get("REPLAY_PAUSE_SEC", "8"))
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
                await asyncio.sleep(PAUSA)
                r = await rag.generate_reply(dict(lead), [], texto)
                total_usd += float((r.get("rag_meta") or {}).get("usd") or 0)
                # как уйдёт лиду: тот же лимит «один смайлик на ответ», что в sender.send
                bubbles = sender.un_emoji(await sender.render_bubbles(
                    [b for b in (r.get("messages") or []) + (r.get("after_media") or []) if isinstance(b, str)],
                    None, True))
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
                if ext.get("name"):
                    conv.setdefault("nombres", []).extend(str(ext["name"]).split())
                if "[фото одобрено]" in texto:
                    lead["photo_received"] = True
                if r.get("funnel_stage"):
                    lead["funnel_stage"] = r["funnel_stage"]
        finally:
            db.get_conversation_history = real_hist
        report["conversaciones"].append(conv)
    report["usd"] = round(total_usd, 3)
    return report


# ───────────────────────── отчёт для владелицы: маскировка, перевод, частые вопросы ─────────────────────────

FAQ = [  # частые вопросы и возражения лидов из переписок Ани (разбор 2026-11-26), как пишут лиды
    ("no vivo en cdmx, vivo en monterrey", "Не в CDMX"),
    ("no puedo el 9, voy a estar de viaje", "Не может в эту дату"),
    ("como funciona el evento?", "Как работает ивент"),
    ("cuando es el siguiente evento?", "Следующий ивент"),
    ("donde es exactamente?", "Где точно"),
    ("y tu eres soltera? vas a estar tu?", "Флирт с Аней"),
    ("cuanto cuesta?", "Цена"),
    ("como pago? aceptan tarjeta?", "Как оплатить"),
    ("eres un bot?", "Бот ли это"),
    ("de que edad son las mujeres?", "Возраст девушек"),
    ("para que quieren mis fotos?", "Зачем фото"),
    ("puedo ver fotos de las chicas antes?", "Фото девушек заранее"),
    ("que incluye el boleto?", "Что входит в билет"),
    ("esta muy caro", "Дорого"),
    ("es real esto? parece fake", "Не обман ли"),
    ("como funciona lo de la busqueda personalizada?", "Как работает подбор"),
]

# владелица 2026-11-26: «не скрывай данные» — имена и ники видны; номера и почты прячем (для оценки ответов не нужны)
_GASTO = {"traduccion": 0.0, "faq": 0.0}

_MASK = [(re.compile(r"\S+@\S+\.\w+"), "[email]"), (re.compile(r"\+?\d[\d\s\-()]{7,}\d"), "[номер]")]


def mask(text: str, names: set[str]) -> str:
    out = text or ""
    for rx, rep in _MASK:
        out = rx.sub(rep, out)
    for n in sorted(names, key=len, reverse=True):
        if n and len(n) >= 3:
            out = re.sub(rf"\b{re.escape(n)}\b", "[имя]", out, flags=re.IGNORECASE)
    return out


async def traducir(textos: list[str]) -> list[str]:
    """Испанский → русский (gpt-4.1-mini, JSON). Сбой — пустые строки."""
    if not textos:
        return []
    cost = rag.Cost()
    sistema = ("Traduce cada texto del español al ruso, natural y fiel, sin explicar nada. Conserva [номер], [email], "
               "los nombres, links y emojis tal cual. Responde JSON: {\"ru\": [\"...\", ...]} con el mismo "
               "número y orden de textos.")
    out: list[str] = []
    for i in range(0, len(textos), 40):
        lote = textos[i:i + 40]
        ru = []
        for intento in range(4):                       # лимит OpenAI (429) — подождать и повторить
            try:
                r = await rag._chat("gpt-4.1-mini", sistema, {"textos": lote}, cost, max_tokens=6000,
                                    temperature=0)
                ru = r.get("ru") or []
                break
            except Exception:
                await asyncio.sleep(15 * (intento + 1))
        out += [str(x) for x in ru] + [""] * (len(lote) - len(ru))
    _GASTO["traduccion"] += cost.usd
    return out


async def run_faq() -> list[dict]:
    """Каждый частый вопрос — отдельный новый лид после её приветствия №1 (как в жизни)."""
    from scripts.smoke_test import _SALUDO_1
    real_hist = db.get_conversation_history
    out = []
    for i, (q, tema) in enumerate(FAQ):
        phone = f"tg_92000{i:05d}"
        t0 = datetime.now(timezone.utc) - timedelta(minutes=30)
        hist = [{"id": 1, "direction": "inbound", "sender": "lead", "text": "Hola", "meta": {}, "processed": True,
                 "created_at": t0}]
        hist += [{"id": 2 + j, "direction": "outbound", "sender": "anna", "text": b.replace("en CDMX", "en Cancún"),
                  "meta": {}, "processed": True, "created_at": t0 + timedelta(seconds=10 + j)}
                 for j, b in enumerate(_SALUDO_1)]
        hist.append({"id": 9, "direction": "inbound", "sender": "lead", "text": q, "meta": {}, "processed": True,
                     "created_at": t0 + timedelta(minutes=1)})

        async def history(p, limit=30, _h=hist, _p=phone):
            return list(_h) if p == _p else await real_hist(p, limit)
        db.get_conversation_history = history
        await asyncio.sleep(PAUSA)                     # общий ключ с рабочим ботом — не упираться в лимит OpenAI
        try:
            r = await rag.generate_reply({"phone": phone, "funnel_stage": "new", "extra_data": {}}, [], q)
        finally:
            db.get_conversation_history = real_hist
        _GASTO["faq"] += float((r.get("rag_meta") or {}).get("usd") or 0)
        bubbles = sender.un_emoji(await sender.render_bubbles(
            [b for b in (r.get("messages") or []) + (r.get("after_media") or []) if isinstance(b, str)], None, True))
        silencio = r.get("action") != "respond" or not bubbles
        out.append({"tema": tema, "lead": q, "bot": bubbles,
                    "silencio": (r.get("silent_reason") or r.get("action") or "")[:200] if silencio else "",
                    "violaciones": [] if silencio else check_turn({}, bubbles, [], bool(r.get("agenda")))})
    return out


async def informe(rep: dict, faq: list[dict]) -> dict:
    """Маскировка и перевод для отчёта владелице."""
    names = set()
    for c in rep["conversaciones"]:
        names |= set(c.get("nombres") or [])
    items = []
    for c in rep["conversaciones"]:
        for t in c["turnos"]:
            t["lead"] = mask(t["lead"], set())
            t["bot"] = [mask(b, set()) for b in t.get("bot") or []]
            items.append(t)
    textos = [t["lead"] for t in items] + [b for t in items for b in t["bot"]] + \
             [f["lead"] for f in faq] + [b for f in faq for b in f["bot"]]
    ru = await traducir(textos)
    k = 0
    for t in items:
        t["lead_ru"] = ru[k]; k += 1
    for t in items:
        t["bot_ru"] = ru[k:k + len(t["bot"])]; k += len(t["bot"])
    for f in faq:
        f["lead_ru"] = ru[k]; k += 1
    for f in faq:
        f["bot_ru"] = ru[k:k + len(f["bot"])]; k += len(f["bot"])
    return {"resumen": resumen(rep), "metricas": {x: rep[x] for x in ("turnos", "burbujas", "palabras", "con_emoji",
                                                                       "silencios", "usd", "violaciones")},
            "conversaciones": rep["conversaciones"], "faq": faq}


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
    ap.add_argument("--informe", help="отчёт владелице: маскировка + перевод на русский + частые вопросы (JSON)")
    args = ap.parse_args()
    from scripts import test_budget
    # оценка: ~$0.015 за ход агента (+ частые вопросы и перевод для отчёта)
    estimate = args.convs * args.turns * 0.015 + (len(FAQ) * 0.02 + 0.05 if args.informe else 0)
    await db.init_pool()
    try:
        await test_budget.check(min(estimate, MAX_USD))
        rep, faq, inf = {"usd": 0}, [], None
        try:
            rep = await run(args.convs, args.turns, args.seed)
            faq = await run_faq() if args.informe else []
            inf = await informe(rep, faq) if args.informe else None
        finally:
            await test_budget.spend(float(rep.get("usd") or 0) + _GASTO["faq"] + _GASTO["traduccion"])
    finally:
        await db.close_pool()
    print(resumen(rep))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(rep, f, ensure_ascii=False, indent=1, default=str)
    if inf:
        with open(args.informe, "w", encoding="utf-8") as f:
            json.dump(inf, f, ensure_ascii=False, indent=1, default=str)
        print(f"отчёт: {args.informe}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
