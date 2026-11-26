"""Записи созвонов: расшифровка и разбор (CRM, решение владелицы 2026-11-26).

Менеджер загружает запись созвона (диктофон телефона, WhatsApp, Zoom, Meet) в карточку лида.
Дальше в фоне (process_call):
  1. ffmpeg → моно 16 кГц mp3 ~32 кбит/с (для речи хватает; 45 минут ≈ 10 МБ), ffprobe — длительность.
     Длиннее 3 часов — отказ с понятной причиной;
  2. куски по CHUNK_SEC → OpenAI /v1/audio/transcriptions (settings.openai_whisper_model). Язык НЕ задаём:
     созвоны в основном на испанском, но бывают на русском и английском. Тексты склеиваем по порядку;
  3. разбор одним вызовом основной модели (settings.openai_chat_model), строгий JSON по-русски: бриф, цель,
     что важно, возражения, договорённости, следующий шаг, предложенный итог, follow-up;
  4. сохраняем расшифровку, разбор и длительность (status done), алерт команде «Разбор созвона готов».
Аудио НИГДЕ не храним (решение владелицы: только текст) — временная папка удаляется в finally.
Любой сбой → status failed + короткая причина (видна в CRM) + алерт разработке (escalation.notify_error).
Расход (расшифровка $0.006/мин + токены разбора и брифа) копится в app_settings
counter:crm_call_cost_usd:<дата Мехико> (как counter:rag_cost_usd у режима rag).

Здесь же бриф перед созвоном (make_brief) и сериализация созвона для API (call_record).
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import subprocess
import tempfile
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

import ai
import db
import escalation
import funnel
from ai_conversation import Cost, chat_payload, motivo_tecnico
from config import settings

logger = logging.getLogger("matchmatch.calls")

CDMX = ZoneInfo("America/Mexico_City")

# ===== лимиты =====
MAX_UPLOAD_BYTES = 200 * 1024 * 1024      # больше не принимаем (nginx пропускает до 210 МБ)
MAX_DURATION_SEC = 3 * 3600               # запись длиннее 3 часов — отказ
# Кусок для расшифровки. Задача — не больше 10 минут; берём 5: gpt-4o-transcribe отдаёт за один запрос
# не больше ~2000 токенов текста, а 10 минут быстрой испанской речи к этому пределу подходят вплотную —
# хвост куска молча обрезался бы. 5 минут ≈ 700–900 слов, с запасом.
CHUNK_SEC = 300
MIN_TAIL_SEC = 30                         # хвост короче — приклеиваем к предыдущему куску
TRANSCRIBE_CONCURRENCY = 3                # сколько кусков расшифровываем одновременно
PROCESS_CONCURRENCY = 2                   # сколько записей обрабатываем одновременно (память, CPU)
_FFMPEG_TIMEOUT = 900                     # сек: перекодировать 3 часа аудио
_FFMPEG_CUT_TIMEOUT = 120                 # сек: вырезать один кусок (без перекодирования)

# Форматы записей: диктофон (m4a/aac/amr/3gp/wav), WhatsApp (ogg/opus), Zoom/Meet (mp4/m4a/webm), iPhone (mov).
SUPPORTED_EXTS = frozenset({
    "mp3", "m4a", "aac", "ogg", "oga", "opus", "wav", "webm", "mp4", "mov",
    "amr", "3gp", "flac", "mkv", "mpga", "mpeg",
})

# ===== итоги =====
OUTCOMES = ("bought", "not_bought", "thinking", "no_show", "rescheduled")
SUGGESTED_OUTCOMES = ("bought", "not_bought", "thinking")      # что может предложить разбор
OUTCOME_RU = {"bought": "купил", "not_bought": "не купил", "thinking": "думает",
              "no_show": "не пришёл", "rescheduled": "перенёс"}

# ===== OpenAI =====
_TRANSCRIBE_URL = "https://api.openai.com/v1/audio/transcriptions"
_CHAT_URL = "https://api.openai.com/v1/chat/completions"
_TRANSCRIBE_TIMEOUT = 180.0
_ANALYSIS_TIMEOUT = 180.0
TRANSCRIBE_USD_PER_MIN = 0.006            # gpt-4o-transcribe (и whisper-1) — $0.006 за минуту
ANALYSIS_MAX_TOKENS = 1500
BRIEF_MODEL = "gpt-4.1-mini"              # бриф — дешёвая модель
BRIEF_MAX_TOKENS = 800
BRIEF_MESSAGES = 60                       # сколько последних сообщений переписки берём в бриф
COST_COUNTER = "crm_call_cost_usd"
_sleep = asyncio.sleep                    # тесты подменяют, чтобы не ждать пауз между повторами

# Обрабатываем не больше PROCESS_CONCURRENCY записей разом (каждая — до 200 МБ в памяти + ffmpeg).
_process_slots = asyncio.Semaphore(PROCESS_CONCURRENCY)

ORPHANED_ERROR = "Сервер перезапустился во время обработки — загрузи запись ещё раз"


class CallProcessingError(Exception):
    """Понятная менеджеру причина сбоя (уходит в lead_calls.error как есть)."""


def _iso(value) -> str | None:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return None


def file_ext(filename: str | None) -> str:
    """Расширение файла в нижнем регистре без точки ('' если нет)."""
    name = (filename or "").strip().lower()
    return name.rsplit(".", 1)[-1] if "." in name else ""


def is_supported(filename: str | None, content_type: str | None) -> bool:
    """Похоже ли на аудио/видео: по расширению или по MIME (audio/*, video/*)."""
    ct = (content_type or "").lower()
    return file_ext(filename) in SUPPORTED_EXTS or ct.startswith("audio/") or ct.startswith("video/")


# ───────────────────────── аудио (ffmpeg, блокирующие вызовы — через asyncio.to_thread) ─────────────────────────

def chunk_plan(duration: float, chunk_sec: int = CHUNK_SEC,
               min_tail: int = MIN_TAIL_SEC) -> list[tuple[float, float]]:
    """Нарезка на куски [(начало, длина)] по chunk_sec. Короткий хвост (< min_tail) приклеиваем к
    предыдущему куску: отдельный запрос на 5 секунд тишины часто даёт мусор."""
    if duration <= 0:
        return []
    plan: list[tuple[float, float]] = []
    start = 0.0
    while start < duration:
        plan.append((start, min(float(chunk_sec), duration - start)))
        start += chunk_sec
    if len(plan) > 1 and plan[-1][1] < min_tail:
        _, tail = plan.pop()
        prev_start, prev_len = plan[-1]
        plan[-1] = (prev_start, prev_len + tail)
    return plan


def _run(cmd: list[str], timeout: int) -> None:
    """Запустить ffmpeg/ffprobe. Сбой → CallProcessingError с понятной причиной."""
    try:
        subprocess.run(cmd, capture_output=True, timeout=timeout, check=True)
    except FileNotFoundError:
        raise CallProcessingError("на сервере нет ffmpeg — запись не обработать")
    except subprocess.TimeoutExpired:
        raise CallProcessingError("запись обрабатывалась слишком долго (ffmpeg)")
    except subprocess.CalledProcessError as e:
        stderr = (e.stderr or b"").decode("utf-8", "ignore")[-400:]
        logger.error("ffmpeg упал: %s", stderr)
        raise CallProcessingError("не удалось прочитать звук из файла (битый файл или неизвестный формат)")


def probe_duration(path: Path) -> float:
    """Длительность в секундах (ffprobe). 0.0 — не удалось определить."""
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
            capture_output=True, timeout=60, check=True)
        return float(json.loads(out.stdout)["format"]["duration"])
    except Exception:
        logger.warning("ffprobe: не смог определить длительность %s", path.name)
        return 0.0


def _too_long_error(duration: float) -> CallProcessingError:
    return CallProcessingError(
        f"запись длиннее 3 часов ({duration / 3600:.1f} ч) — обрежь её и загрузи ещё раз")


def prepare_audio(raw: bytes | bytearray, filename: str, workdir: Path) -> tuple[float, list[Path]]:
    """Исходник → моно 16 кГц mp3 32 кбит/с → куски по CHUNK_SEC. Вернуть (длительность, пути кусков).

    Всё пишется только в workdir (его удаляет вызывающий). Исходник удаляем сразу после перекодирования."""
    ext = file_ext(filename)
    src = workdir / ("input." + ext if re.fullmatch(r"[a-z0-9]{1,5}", ext) else "input")
    src.write_bytes(raw)
    first = probe_duration(src)
    if first > MAX_DURATION_SEC:
        raise _too_long_error(first)
    full = workdir / "full.mp3"
    # -t: даже если ffprobe не понял длину исходника, дольше лимита (+1 c, чтобы поймать превышение) не кодируем
    _run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(src), "-vn",
          "-ac", "1", "-ar", "16000", "-b:a", "32k", "-t", str(MAX_DURATION_SEC + 1), str(full)],
         _FFMPEG_TIMEOUT)
    src.unlink(missing_ok=True)
    duration = probe_duration(full)
    if duration <= 0:
        raise CallProcessingError("в файле не нашлось звука — проверь запись")
    if duration > MAX_DURATION_SEC:
        raise _too_long_error(duration)
    chunks: list[Path] = []
    for i, (start, length) in enumerate(chunk_plan(duration)):
        out = workdir / f"chunk{i:03d}.mp3"
        _run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{start:.3f}",
              "-t", f"{length:.3f}", "-i", str(full), "-c", "copy", str(out)], _FFMPEG_CUT_TIMEOUT)
        chunks.append(out)
    full.unlink(missing_ok=True)
    return duration, chunks


# ───────────────────────── расшифровка ─────────────────────────

async def transcribe_chunk(path: Path) -> str:
    """Один кусок → текст. Повторы на 429/5xx/сеть (как voice.py и ai._openai_post); «нет денег» —
    сразу алерт и ошибка. После исчерпания повторов — исключение."""
    headers = {"Authorization": f"Bearer {settings.openai_api_key}"}
    audio = await asyncio.to_thread(path.read_bytes)
    files = {"file": (path.name, audio, "audio/mpeg")}
    data = {"model": settings.openai_whisper_model}     # без language: созвоны бывают es/ru/en
    retries = ai.OPENAI_MAX_RETRIES
    for attempt in range(retries + 1):
        try:
            async with httpx.AsyncClient(timeout=_TRANSCRIBE_TIMEOUT) as client:
                r = await client.post(_TRANSCRIBE_URL, headers=headers, files=files, data=data)
        except (httpx.TimeoutException, httpx.TransportError) as e:
            if attempt >= retries:
                raise
            logger.warning("расшифровка созвона: сеть %r — повтор %d/%d", e, attempt + 1, retries)
            await _sleep(ai._backoff(attempt))
            continue
        if ai.is_quota_error(r):
            logger.error("OpenAI: кончились деньги на счёте (insufficient_quota)")
            try:
                await escalation.notify_openai_quota()
            except Exception:
                logger.exception("алерт «кончились деньги» не ушёл")
            r.raise_for_status()
        if r.status_code in ai.OPENAI_RETRY_STATUSES and attempt < retries:
            delay = ai._retry_after(r) or ai._backoff(attempt)
            logger.warning("расшифровка созвона: OpenAI %d — повтор %d/%d", r.status_code, attempt + 1, retries)
            await _sleep(delay)
            continue
        r.raise_for_status()
        return (r.json().get("text") or "").strip()
    raise RuntimeError("расшифровка: повторы исчерпаны")   # недостижимо


async def transcribe_chunks(paths: list[Path]) -> str:
    """Все куски (до TRANSCRIBE_CONCURRENCY одновременно) → один текст в исходном порядке.
    Упал один кусок — остальные отменяем (не платим за расшифровку, которая уже не нужна, и не читаем
    файлы, которые вызывающий сейчас удалит)."""
    slots = asyncio.Semaphore(TRANSCRIBE_CONCURRENCY)

    async def one(p: Path) -> str:
        async with slots:
            return await transcribe_chunk(p)

    tasks = [asyncio.create_task(one(p)) for p in paths]
    try:
        texts = await asyncio.gather(*tasks)
    except BaseException:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise
    return "\n".join(t for t in texts if t)


# ───────────────────────── разбор ─────────────────────────

ANALYSIS_SCHEMA = {
    "type": "object",
    "properties": {
        "brief": {"type": "string"},
        "goal": {"type": "string"},
        "important": {"type": "array", "items": {"type": "string"}},
        "objections": {"type": "array", "items": {"type": "string"}},
        "agreements": {"type": "array", "items": {"type": "string"}},
        "next_step": {"type": "string"},
        "suggested_outcome": {"type": "string", "enum": list(SUGGESTED_OUTCOMES)},
        "follow_up": {"anyOf": [
            {"type": "object",
             "properties": {"text": {"type": "string"}, "in_days": {"type": "integer"}},
             "required": ["text", "in_days"], "additionalProperties": False},
            {"type": "null"},
        ]},
    },
    "required": ["brief", "goal", "important", "objections", "agreements", "next_step",
                 "suggested_outcome", "follow_up"],
    "additionalProperties": False,
}

ANALYSIS_PROMPT = """Ты разбираешь расшифровку продающего видеозвонка агентства знакомств MatchMatch (Мехико, CDMX).
На звонке менеджер агентства (Anna / Аня, Rita / Рита или Arina / Арина) и лид — мужчина, который ищет партнёршу.
Агентство продаёт персональный подбор (servicio personalizado: знакомства с девушками, подбор вручную, инверсия от
10 000 USD) и билеты на ивенты-знакомства (6 000 MXN).

Расшифровка автоматическая: говорящие НЕ подписаны — определи по смыслу, кто менеджер, а кто лид. Возможны ошибки
распознавания. Разговор обычно на испанском, бывает на русском или английском.

Верни JSON строго такого вида, все тексты — по-русски, коротко и по делу:
{"brief": "2–3 предложения: кто он и чем закончился разговор",
 "goal": "чего он хочет / зачем пришёл",
 "important": ["что для него важно в партнёрше и в процессе"],
 "objections": ["что его смущает: цена, сроки, недоверие…"],
 "agreements": ["о чём договорились"],
 "next_step": "следующий шаг",
 "suggested_outcome": "bought | not_bought | thinking",
 "follow_up": {"text": "что сделать менеджеру", "in_days": 2} или null}

Правила:
- Только то, что есть в расшифровке. Ничего не придумывай: нет данных — пустой список или пустая строка.
- suggested_outcome: bought — согласился купить или оплатил; not_bought — явно отказался; thinking — думает,
  не решил или итог неясен.
- follow_up — если есть понятное следующее действие менеджера (перезвонить, прислать договор, напомнить);
  in_days — через сколько дней (0 — сегодня). Нечего делать — null."""


def _clean_str(v) -> str:
    return v.strip() if isinstance(v, str) else ""


def _clean_list(v, key: str) -> list[str]:
    if v is None:
        return []
    if not isinstance(v, list):
        raise ValueError(f"разбор: {key} не список")
    return [s.strip() for s in v if isinstance(s, str) and s.strip()]


def parse_analysis(content: str) -> dict:
    """Ответ модели → проверенный разбор (snake_case, как храним в lead_calls.summary).
    Битый JSON, нет brief, неизвестный suggested_outcome → ValueError (созвон уйдёт в failed)."""
    try:
        data = json.loads(content)
    except (TypeError, ValueError) as e:
        raise ValueError("разбор: модель вернула не JSON") from e
    if not isinstance(data, dict):
        raise ValueError("разбор: ответ не объект JSON")
    brief = _clean_str(data.get("brief"))
    if not brief:
        raise ValueError("разбор: пустой brief")
    suggested = data.get("suggested_outcome")
    if suggested not in SUGGESTED_OUTCOMES:
        raise ValueError(f"разбор: неизвестный suggested_outcome {suggested!r}")
    follow_up = None
    fu = data.get("follow_up")
    if isinstance(fu, dict):
        text = _clean_str(fu.get("text"))
        days = fu.get("in_days")
        if text and isinstance(days, int) and not isinstance(days, bool) and 0 <= days <= 365:
            follow_up = {"text": text, "in_days": days}
    return {
        "brief": brief,
        "goal": _clean_str(data.get("goal")),
        "important": _clean_list(data.get("important"), "important"),
        "objections": _clean_list(data.get("objections"), "objections"),
        "agreements": _clean_list(data.get("agreements"), "agreements"),
        "next_step": _clean_str(data.get("next_step")),
        "suggested_outcome": suggested,
        "follow_up": follow_up,
    }


def _lead_label(lead: dict | None) -> str:
    lead = lead or {}
    return lead.get("name") or lead.get("whatsapp_name") or "лид"


async def analyze(transcript: str, lead: dict | None, manager: str | None, cost: Cost) -> dict:
    """Один вызов основной модели → разбор (строгий JSON по схеме). Бросает на сбое/битом ответе."""
    model = settings.openai_chat_model
    user = (f"Лид: {_lead_label(lead)}\n"
            f"Загрузил(а) запись: {manager or 'неизвестно'}\n\n"
            f"Расшифровка:\n{transcript}")
    payload = chat_payload(model, ANALYSIS_PROMPT, user, ANALYSIS_MAX_TOKENS, 0.2)
    payload["response_format"] = {"type": "json_schema", "json_schema": {
        "name": "call_analysis", "strict": True, "schema": ANALYSIS_SCHEMA}}
    r = await ai._openai_post(_CHAT_URL, payload, timeout=_ANALYSIS_TIMEOUT)
    data = r.json()
    cost.add(model, data.get("usage"))
    return parse_analysis(data["choices"][0]["message"]["content"])


# ───────────────────────── расход ─────────────────────────

async def record_cost(usd: float) -> None:
    """Прибавить расход к сегодняшнему счётчику (по Мехико). Сбой — только лог: расход не главное."""
    if usd <= 0:
        return
    try:
        total = await db.add_daily_amount(COST_COUNTER, usd)
        logger.info("созвоны: расход +$%.4f, за сегодня $%.2f", usd, total)
    except Exception:
        logger.exception("созвоны: не записала расход за сутки")


# ───────────────────────── обработка записи ─────────────────────────

def _failure_reason(e: BaseException) -> str:
    """Короткая причина сбоя по-русски (видна менеджеру в CRM)."""
    if isinstance(e, CallProcessingError):
        return str(e)
    if isinstance(e, ValueError) and str(e).startswith("разбор:"):
        return "разбор не получился: модель вернула неверный ответ"
    return motivo_tecnico(e)


async def notify_ready(lead: dict, summary: dict) -> None:
    """Алерт команде «Разбор созвона готов» (тестеры — только в чат разработки). Не бросает."""
    try:
        await escalation.notify_call_analysis(
            lead, summary.get("brief") or "", OUTCOME_RU.get(summary.get("suggested_outcome"), "?"))
    except Exception:
        logger.exception("алерт «разбор созвона готов» не ушёл")


async def process_call(call_id: int, raw: bytes | bytearray, filename: str) -> None:
    """Обработать запись созвона call_id: расшифровка → разбор → сохранить (status done).
    Любой сбой → status failed + причина + алерт. Аудио не сохраняется: временная папка — в finally."""
    cost = Cost()
    minutes = 0.0
    workdir: Path | None = None
    phone: str | None = None
    try:
        async with _process_slots:
            await db.update_lead_call(call_id, status="processing", error=None)
            call = await db.get_lead_call(call_id, with_transcript=False)
            if not call:
                logger.warning("созвон #%s пропал из базы — не обрабатываю", call_id)
                return
            phone = call["lead_phone"]
            lead = await db.get_lead_by_phone(phone) or {"phone": phone}
            workdir = Path(tempfile.mkdtemp(prefix="mm-call-"))
            duration, chunks = await asyncio.to_thread(prepare_audio, raw, filename, workdir)
            raw = b""                       # освобождаем память: дальше работаем с файлами
            minutes = duration / 60
            logger.info("созвон #%s: %.1f мин, %d кусков", call_id, minutes, len(chunks))
            transcript = await transcribe_chunks(chunks)
            if not transcript.strip():
                raise CallProcessingError("в записи не распознано ни слова — проверь, что там есть разговор")
            summary = await analyze(transcript, lead, call.get("created_by"), cost)
            await db.update_lead_call(call_id, status="done", duration_sec=int(round(duration)),
                                      transcript=transcript, summary=summary, error=None)
        logger.info("созвон #%s разобран: итог по разбору %s", call_id, summary["suggested_outcome"])
        await notify_ready(lead, summary)
    except Exception as e:
        reason = _failure_reason(e)
        logger.exception("созвон #%s: обработка упала (%s)", call_id, reason)
        try:
            await db.update_lead_call(call_id, status="failed", error=reason[:500])
        except Exception:
            logger.exception("созвон #%s: не смогла записать статус failed", call_id)
        await escalation.notify_error("calls.process", f"созвон #{call_id}: {reason}\n{e!r}"[:1500], phone)
    finally:
        if workdir is not None:
            shutil.rmtree(workdir, ignore_errors=True)
        await record_cost(minutes * TRANSCRIBE_USD_PER_MIN + cost.usd)


async def fail_orphaned() -> None:
    """На старте сервера: «в обработке» остались от прошлого процесса → failed (иначе висят вечно)."""
    if not db.is_ready():
        return
    try:
        n = await db.fail_orphaned_calls(ORPHANED_ERROR)
        if n:
            logger.warning("созвоны: %d записей «в обработке» от прошлого запуска → failed", n)
    except Exception as e:
        logger.exception("созвоны: не смогла закрыть осиротевшие записи")
        await escalation.notify_error("calls.fail_orphaned", repr(e))


# ───────────────────────── бриф перед созвоном ─────────────────────────

BRIEF_PROMPT = """Ты помогаешь менеджеру агентства знакомств MatchMatch (Мехико, CDMX) подготовиться к видеозвонку
с лидом — мужчиной, который ищет партнёршу. Агентство продаёт персональный подбор (инверсия от 10 000 USD) и билеты
на ивенты (6 000 MXN). В переписке «Бот (Anna)» — это бот, который пишет от имени Ани; «Лид» — сам мужчина;
остальные — менеджеры, писавшие вручную. Переписка обычно на испанском.

Напиши короткий бриф по-русски:
- кто он;
- что ищет;
- о чём спрашивал;
- что смущает;
- что уже сказали про цену и условия;
- на что обратить внимание на созвоне.

Формат: простой текст, каждая строка начинается с «- », до 12 строк. Без заголовков, без markdown и жирного.
Только факты из переписки, заметок и прошлых созвонов. Чего нет — так и пиши («про цену не говорили»), не придумывай."""


def _who(m: dict) -> str:
    """Кто написал сообщение — подпись для брифа."""
    if m.get("sender") == "lead":
        return "Лид"
    meta = m.get("meta") if isinstance(m.get("meta"), dict) else {}
    if meta.get("manual"):
        return f"{meta.get('by') or 'Менеджер'} (вручную)"
    return "Бот (Anna)"


def _fmt_time(v) -> str:
    return v.astimezone(CDMX).strftime("%d.%m %H:%M") if isinstance(v, datetime) else ""


def _marital(lead: dict) -> str | None:
    if lead.get("marital_status"):
        return str(lead["marital_status"])
    if lead.get("is_single") is True:
        return "soltero"
    if lead.get("is_single") is False:
        return "no soltero"
    return None


def brief_context(lead: dict, messages: list[dict], notes: list[dict], past_calls: list[dict]) -> str:
    """Текст для модели: факты лида, заметки, прошлые разборы, переписка (старые → новые)."""
    facts = {
        "Имя": lead.get("name") or lead.get("whatsapp_name"),
        "Возраст": lead.get("age"),
        "Профессия": lead.get("profession"),
        "Город": lead.get("city"),
        "Страна": lead.get("country"),
        "Семейное положение": _marital(lead),
        "Интерес": {"agency": "агентство (персональный подбор)", "event": "ивент",
                    "both": "ивент и агентство"}.get(lead.get("interest") or "", lead.get("interest")),
        "Стадия": funnel.stage_label(lead.get("funnel_stage")),
        "Созвон": _fmt_time(lead.get("videocall_at")) or None,
    }
    parts = ["Факты о лиде:"] + [f"{k}: {v}" for k, v in facts.items() if v not in (None, "")]
    if notes:
        parts.append("\nЗаметки команды:")
        parts += [f"[{_fmt_time(n.get('created_at'))}] {n.get('text')}" for n in notes[-20:]]
    done = [c for c in past_calls if isinstance(c.get("summary"), dict)][:3]
    if done:
        parts.append("\nПрошлые созвоны (разбор):")
        for c in done:
            s = c["summary"]
            line = f"[{_fmt_time(c.get('call_at'))}] {s.get('brief', '')}"
            if s.get("objections"):
                line += " Смущало: " + "; ".join(s["objections"])
            if s.get("agreements"):
                line += " Договорились: " + "; ".join(s["agreements"])
            if c.get("outcome"):
                line += f" Итог: {OUTCOME_RU.get(c['outcome'], c['outcome'])}."
            parts.append(line)
    parts.append("\nПереписка (старые → новые):")
    for m in messages:
        text = (m.get("text") or "").strip()
        if text:
            parts.append(f"[{_fmt_time(m.get('created_at'))}] {_who(m)}: {text[:600]}")
    return "\n".join(parts)


_MD_HEADER_RE = re.compile(r"^\s*#+\s*")


def _plain(text: str) -> str:
    """Страховка от markdown: строки-заголовки «# …» выкидываем, «**» убираем."""
    lines = [ln.replace("**", "").rstrip() for ln in (text or "").splitlines()
             if not _MD_HEADER_RE.match(ln)]
    return "\n".join(ln for ln in lines if ln.strip()).strip()


async def make_brief(lead: dict, messages: list[dict], notes: list[dict], past_calls: list[dict]) -> str:
    """Свежий бриф перед созвоном (дешёвая модель). Расход — в тот же суточный счётчик. Бросает на сбое."""
    if not messages and not notes and not any(isinstance(c.get("summary"), dict) for c in past_calls):
        return "- Переписки, заметок и прошлых созвонов пока нет — бриф не из чего собрать"
    payload = chat_payload(BRIEF_MODEL, BRIEF_PROMPT, brief_context(lead, messages, notes, past_calls),
                           BRIEF_MAX_TOKENS, 0.3)
    payload.pop("response_format", None)          # здесь простой текст, не JSON
    cost = Cost()
    try:
        r = await ai._openai_post(_CHAT_URL, payload, timeout=60)
        data = r.json()
        cost.add(BRIEF_MODEL, data.get("usage"))
        text = _plain(data["choices"][0]["message"]["content"] or "")
    finally:
        await record_cost(cost.usd)
    if not text:
        raise ValueError("бриф: модель вернула пустой ответ")
    return text


# ───────────────────────── сериализация для API ─────────────────────────

def serialize_summary(summary) -> dict | None:
    """Разбор из БД (snake_case) → camelCase для фронта. Нет разбора → None."""
    if not isinstance(summary, dict):
        return None
    fu = summary.get("follow_up")
    return {
        "brief": summary.get("brief") or "",
        "goal": summary.get("goal") or "",
        "important": list(summary.get("important") or []),
        "objections": list(summary.get("objections") or []),
        "agreements": list(summary.get("agreements") or []),
        "nextStep": summary.get("next_step") or "",
        "suggestedOutcome": summary.get("suggested_outcome"),
        "followUp": ({"text": fu.get("text"), "inDays": fu.get("in_days")} if isinstance(fu, dict) else None),
    }


def call_record(row: dict, with_transcript: bool = False) -> dict:
    """Строка lead_calls → CallRecord (camelCase). Расшифровка — только по запросу."""
    amount = row.get("amount")
    out = {
        "id": row.get("id"),
        "phone": row.get("lead_phone"),
        "callAt": _iso(row.get("call_at")),
        "status": row.get("status"),
        "durationSec": row.get("duration_sec"),
        "summary": serialize_summary(row.get("summary")),
        "error": row.get("error"),
        "outcome": row.get("outcome"),
        "outcomeReason": row.get("outcome_reason"),
        "amount": float(amount) if amount is not None else None,
        "currency": row.get("currency"),
        "createdBy": row.get("created_by"),
        "createdAt": _iso(row.get("created_at")),
    }
    if with_transcript:
        out["transcript"] = row.get("transcript")
    return out


def outcome_stage(outcome: str, interest: str | None) -> str | None:
    """Итог созвона → стадия воронки. bought: агентство (или интерес неизвестен) → client_agency,
    иначе (ивент) → event_attended; not_bought → lost; думает / не пришёл / перенёс — стадию не трогаем."""
    if outcome == "bought":
        return "client_agency" if interest in ("agency", "both", None, "") else "event_attended"
    if outcome == "not_bought":
        return "lost"
    return None
