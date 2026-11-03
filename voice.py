"""Транскрибация голосовых сообщений лида через OpenAI (модель — settings.openai_whisper_model).

Лиды иногда шлют голосовые вместо текста. Раньше бот всегда просил написать текстом
(сценарий №35). Теперь голосовое реально транскрибируется и обрабатывается как обычный
текст (RAG + генерация ответа). Если транскрибация не удалась — вызывающий откатывается
на плейсхолдер (сценарий №35 «me lo escribes?»), лид без ответа не остаётся.

Устойчивость: ретраи на 429/5xx/сеть; после исчерпания — пробрасываем (main ловит,
шлёт алерт и оставляет плейсхолдер).
"""
from __future__ import annotations

import asyncio
import logging

import httpx

from config import settings

logger = logging.getLogger("matchmatch.voice")

_TRANSCRIBE_URL = "https://api.openai.com/v1/audio/transcriptions"

# WhatsApp-голосовые — ogg/opus. Имя файла нужно Whisper для определения формата.
_DEFAULT_FILENAME = "voice.ogg"
_DEFAULT_MIME = "audio/ogg"

# Ретраи (как в ai._openai_post): временный сбой не должен сразу ронять транскрибацию.
_MAX_RETRIES = 3
_RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
_BACKOFF_BASE = 1.0  # сек; задержка attempt = base * 2**attempt (1, 2, 4)
_TIMEOUT = 60.0  # аудио может качаться/обрабатываться дольше текста


# Подсказка распознаванию — наши слова (решение владелицы 2026-11-03): имена и названия, которые иначе пишутся криво.
PROMPT = ("MatchMatch, Match Match Agency, Anna, Polanco, CDMX, Slavic-Latino Night, evento, llamada, boleto, "
          "soltero, videollamada.")
MAX_SEG = 180                       # до 3 минут: дальше обрезаем (цена и время)
MAX_BYTES = 12 * 1024 * 1024        # больше — не отправляем (WhatsApp-голосовые 3 мин ≈ 1–2 МБ)
_FFMPEG_TIMEOUT = 30.0


def _palabras(t: str) -> set[str]:
    import re
    import unicodedata
    t = "".join(c for c in unicodedata.normalize("NFD", (t or "").lower()) if unicodedata.category(c) != "Mn")
    return set(re.findall(r"[a-z0-9]+", t))


def eco_de_prompt(text: str) -> bool:
    """Расшифровка — это почти только слова подсказки."""
    w = _palabras(text)
    extra = len(w - _palabras(PROMPT))
    return bool(w) and (extra == 0 or (len(w) >= 5 and extra <= len(w) // 5))


async def a_mp3(audio_bytes: bytes) -> bytes | None:
    """ogg/opus (.oga) из WhatsApp → mp3 16 кГц моно, до MAX_SEG секунд (ffmpeg). Нет ffmpeg или сбой — None
    (тогда уходит исходный файл)."""
    try:
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-i", "pipe:0", "-t", str(MAX_SEG), "-vn",
            "-ac", "1", "-ar", "16000", "-b:a", "32k", "-f", "mp3", "pipe:1",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await asyncio.wait_for(proc.communicate(audio_bytes), timeout=_FFMPEG_TIMEOUT)
    except (FileNotFoundError, asyncio.TimeoutError, OSError) as e:
        logger.warning("ffmpeg не сконвертировал голосовое (%r) — отправляю как есть", e)
        return None
    if proc.returncode != 0 or not out:
        logger.warning("ffmpeg: код %s, %s — отправляю как есть", proc.returncode, (err or b"")[:200])
        return None
    return out


async def transcribe(audio_bytes: bytes, filename: str = _DEFAULT_FILENAME) -> str:
    """Транскрибировать голосовое. Вернуть распознанный текст (может быть пустым).

    Перед отправкой — mp3 16 кГц моно, до 3 минут (ffmpeg); модель — settings.openai_whisper_model, язык es, подсказка
    с нашими словами. Бросает при пустом или слишком большом аудио и после исчерпания ретраев (вызывающий попросит
    написать текстом).
    """
    if not audio_bytes:
        raise ValueError("пустое аудио — нечего транскрибировать")
    if len(audio_bytes) > MAX_BYTES:
        raise ValueError(f"голосовое слишком большое: {len(audio_bytes)} байт")

    headers = {"Authorization": f"Bearer {settings.openai_api_key}"}
    mp3 = await a_mp3(audio_bytes)
    files = {"file": ("voice.mp3", mp3, "audio/mpeg") if mp3 else (filename, audio_bytes, _DEFAULT_MIME)}
    # language='es' закрепляем явно: лиды пишут на испанском. Без подсказки Whisper
    # может неверно определить язык на коротком/шумном аудио и выдать НЕ пустой, а
    # мусорный текст — он обошёл бы проверку на пустоту и ушёл в AI как реальный ввод.
    data = {"model": settings.openai_whisper_model, "language": "es", "prompt": PROMPT}

    for attempt in range(_MAX_RETRIES + 1):
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                r = await client.post(_TRANSCRIBE_URL, headers=headers, files=files, data=data)
        except (httpx.TimeoutException, httpx.TransportError) as e:
            if attempt >= _MAX_RETRIES:
                raise
            logger.warning("Whisper сеть %r — ретрай %d/%d", e, attempt + 1, _MAX_RETRIES)
            await asyncio.sleep(_BACKOFF_BASE * (2 ** attempt))
            continue
        if r.status_code in _RETRY_STATUSES and attempt < _MAX_RETRIES:
            logger.warning("Whisper %d — ретрай %d/%d", r.status_code, attempt + 1, _MAX_RETRIES)
            await asyncio.sleep(_BACKOFF_BASE * (2 ** attempt))
            continue
        r.raise_for_status()
        text = (r.json().get("text") or "").strip()
        if eco_de_prompt(text):
            # на тишине и шуме модель иногда возвращает саму подсказку — это не слова лида (ревью 2026-11-03)
            logger.info("расшифровка = подсказка (тишина или шум) — считаю пустой")
            return ""
        logger.info("Whisper распознал %d символов", len(text))
        return text

    raise RuntimeError("Whisper: ретраи исчерпаны")  # недостижимо (loop выходит return/raise)
