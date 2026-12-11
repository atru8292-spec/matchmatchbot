"""Режим ответов rag: разговор по базе знаний с памятью лида (app_settings.reply_mode).

Управляемый конвейер, модель сама в базу не ходит:
  1. память лида (memory.build): окно 40 сообщений, сводка, ya_hecho, заметки, regreso, слоты;
  2. дословно без модели: сценарии VERBATIM_IDS (бот?, блоки) и base_script при совпадении
     ситуации (приветствия, pitch услуги после фото);
  3. поиск по knowledge (эмбеддинг последнего сообщения, top 5) → контекст → gpt-4.1, JSON;
  4. falta_dato + query_extra → один повторный поиск и повторный вызов; данных нет → silent;
  5. проверки кодом: 5,500, числа только из источников, ссылки, эмодзи, один вопрос, имя в
     начале, повторная презентация, зачины/фразы/сленг (conversation_rules), этап venta;
  6. сверка утверждений с источниками второй моделью (gpt-4.1-mini); без источника → silent;
  7. логи: режим, этап, слот, источники, длина памяти, токены, стоимость; расход за сутки
     копится в app_settings (counter:rag_cost_usd:<дата Мехико>) для /status.
silent = лиду ничего, ручной режим и алерт Ане (main._run_ai, ветка action='silent').
"""
from __future__ import annotations

import asyncio
import collections
import json
import logging
import re
from datetime import datetime
from pathlib import Path

import httpx

import agenda
import ai
import antirepeticion
import cobertura
import conversation_rules
import cuestionario
import db
import ejemplos_ana
import filters
import interes
import knowledge
import memory
import sender
import servicio
from filters import MAX_AGE, MIN_AGE

logger = logging.getLogger(__name__)

PROMPT_PATH = Path(__file__).resolve().parent / "anna_prompt_conversation.md"
MODEL = "gpt-4.1"
CHECK_MODEL = "gpt-4.1-mini"
# Технический сбой (таймаут, 5xx, лимит 429, битый JSON): до TECH_ATTEMPTS попыток основной
# моделью с паузами, потом запасная модель (решение Арины 2026-10-23: не молчать из-за ошибок).
FALLBACK_MODEL = "gpt-4o"
# GPT-5 (рассуждающая модель) — для сравнения в смоуке (решение Арины 2026-10-23: сравнить в
# прогоне, по умолчанию gpt-4.1). У неё нет temperature, длина — max_completion_tokens (туда же
# входит рассуждение), уровень рассуждения — reasoning_effort.
GPT5_REASONING_EFFORT = "low"
GPT5_MAX_COMPLETION_TOKENS = 4000
CHECK_FALLBACK_MODEL = "gpt-4o-mini"
TECH_ATTEMPTS = 3
FALLBACK_ATTEMPTS = 2
RETRY_PAUSES = (2.0, 5.0)        # пауза после 1-й и 2-й неудачи, сек
_sleep = asyncio.sleep           # тесты подменяют, чтобы не ждать
SUMMARY_MODEL = "gpt-4.1-mini"
EMBED_MODEL = "text-embedding-3-small"
TEMPERATURE = 0.3
MAX_BUBBLES = 4
TOP_K = 5
COST_COUNTER = "rag_cost_usd"
DAILY_COST_WARN_USD = 5.0
# Жёсткий лимит за сутки (app_settings.rag_daily_hard_limit_usd, по умолчанию 15): выше него
# режим rag OpenAI не зовёт — молчание, Аня отвечает сама, техалерт раз в сутки (ревью 2026-10-22).
HARD_LIMIT_KEY = "rag_daily_hard_limit_usd"
HARD_LIMIT_DEFAULT_USD = 15.0
_hard_limit_alerted: dict = {"day": None}

# Дословно без модели (решение владелицы): «ты бот?» и блоки.
VERBATIM_IDS = {40, 9, 12, 27, 28, 29, 7, 8}
# base_script, которые код отправляет сам при совпадении ситуации.
# service_pitch (шаг после фото в агентстве) — не здесь: его шлёт анкета услуги кодом со
# счётчиком приглашений на звонок (2026-10-24).
CODE_LITERAL_IDS = ("greeting_hola", "greeting_event", "greeting_service")

# Цена за 1M токенов, USD (OpenAI, 2026-10). cached — часть prompt из кэша.
PRICES = {
    "gpt-4.1": {"in": 2.00, "cached": 0.50, "out": 8.00},
    "gpt-4.1-mini": {"in": 0.40, "cached": 0.10, "out": 1.60},
    "text-embedding-3-small": {"in": 0.02, "cached": 0.02, "out": 0.0},
    "gpt-4o": {"in": 2.5, "cached": 1.25, "out": 10.0},
    "gpt-5": {"in": 1.25, "cached": 0.125, "out": 10.0},
    "gpt-5-mini": {"in": 0.25, "cached": 0.025, "out": 2.0},
    "gpt-4o-mini": {"in": 0.15, "cached": 0.075, "out": 0.6},
}

VIDEO_CAPTION = "Te dejo también un video con los detalles del evento."
# Запасной текст, если сценария №9 нет в БД (иначе лид без блока получил бы обычный ответ).
NOT_SINGLE_FALLBACK = ("Te entiendo, pero trabajamos solo con hombres solteros: las mujeres "
                       "buscan algo serio. Te deseo lo mejor 🤍")
PHOTO_CAPTION = "Así fue el evento pasado."

_prompt_cache: str | None = None


# ───────────────────────── стоимость ─────────────────────────

class Cost:
    """Токены и стоимость одного ответа."""

    def __init__(self) -> None:
        self.usd = 0.0
        self.tokens = {"in": 0, "cached": 0, "out": 0}
        self.calls: list[str] = []

    def add(self, model: str, usage: dict | None) -> None:
        usage = usage or {}
        p = PRICES.get(model, PRICES["gpt-4.1"])
        tin = int(usage.get("prompt_tokens") or 0)
        cached = int((usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0)
        tout = int(usage.get("completion_tokens") or 0)
        self.usd += ((tin - cached) * p["in"] + cached * p["cached"] + tout * p["out"]) / 1e6
        self.tokens["in"] += tin
        self.tokens["cached"] += cached
        self.tokens["out"] += tout
        self.calls.append(model)


async def _record_daily_cost(cost: Cost) -> None:
    if cost.usd <= 0:
        return
    try:
        total = await db.add_daily_amount(COST_COUNTER, cost.usd)
        if total >= DAILY_COST_WARN_USD and total - cost.usd < DAILY_COST_WARN_USD:
            import escalation
            await escalation.notify_error(
                "ai_conversation", f"расход OpenAI режима rag за сутки ${total:.2f} > "
                f"${DAILY_COST_WARN_USD:.0f}", None)
    except Exception:
        logger.exception("rag: не записала расход за сутки")


# ───────────────────────── OpenAI ─────────────────────────

PROMPT_AGENCIA_PATH = Path(__file__).resolve().parent / "anna_prompt_agencia.md"
# Технические разделы общего промпта (контекст и формат JSON) — к содержательному блоку агентства.
_SECCIONES_TECNICAS = ("## De dónde salen los datos", "## Memoria del lead", "## Regreso del lead",
                       "## Marcas del sistema", "## Fuera de tema", "## Salida")
_prompt_agencia_cache: str | None = None
# ФАКТЫ ветки агентства: эти записи базы знаний, если активны (решение Арины 2026-10-24; 2026-10-26 —
# все включённые записи агентства и общие: прогон по реальным вопросам, «¿qué edad tienen?» без ответа).
# Без записей только ивента (их ветка агентства видит отдельно, на вопрос об ивенте) и без
# service_women_location (владелица считает выключенной, 2026-10-26). Неподтверждённые записи
# (confirmado=false: service_women_ages, agency_clients_countries, agency_social_followers) бот не берёт
# ни в одной ветке (knowledge.is_usable) — в списке они есть и заработают после подтверждения Ани.
AGENCY_FACT_IDS = frozenset({
    "service_what", "service_origin", "tariff_service", "agency_instagram", "agency_site",
    "anya_instagram", "agency_about", "agency_call_duration", "agency_years",
    "greeting_service",            # «a partir de 6 meses» из её первого сообщения
    "service_couples", "service_courses", "service_women_ages", "agency_social_followers",
    "agency_women_origin", "agency_women_location", "agency_clients_main",   # факты владелицы 2026-10-26
    "agency_women_language",       # язык: подберём и по языку (решение владелицы 2026-11-03)
    "obj_no_interest", "obj_no_photo",
    "event_frequency",             # ивенты примерно раз в месяц — общий факт для обеих веток (2026-10-26)
    "policy_age", "policy_single", "policy_companion", "policy_discount", "policy_cash_transfer",
    "policy_refund", "policy_unknown_fact", "policy_bot_question", "policy_off_topic",
    "policy_reschedule_call", "policy_anya_promise", "policy_blocks",
    "policy_low_income", "policy_voice", "policy_bad_photo",
})


_CHARLA_RE = re.compile(r"^\W*(?:hola+|holi|buenas|ok+|okay|va|vale|sale|gracias|muchas\s+gracias|mil\s+gracias|"
                        r"jaja\w*|no\s+s[eé]|s[ií]|bueno|perfecto|claro|thanks?|thank\s+you|hi|hello|cool)\W*$",
                        re.IGNORECASE)


def es_charla(text: str | None) -> bool:
    """Короткая реплика без вопроса: «hola», «ok», «gracias», «😊», «no sé»."""
    t = re.sub(r"\[[^\]]*\]", " ", text or "").strip()
    if not t or "?" in t:
        return not t
    sin_emoji = re.sub("[\U0001F300-\U0001FAFF☀-➿\uFE0F]", "", t).strip()
    return not sin_emoji or bool(_CHARLA_RE.match(sin_emoji))


def quitar_nombre(text: str, nombre: str) -> str:
    """«Gracias a ti, Luis 😊» → «Gracias a ti 😊»; «Hola Luis!» → «Hola!»; «Luis, te cuento…» → «Te cuento…»."""
    n = re.escape(nombre)
    t = re.sub(rf",?\s+{n}\b(?=\s*[!?.,😊🙂🤍]|\s*$)", "", text)
    t = re.sub(rf"^\W*{n}\s*,\s*", "", t)
    t = re.sub(rf"\s+{n}\b", "", t) if re.search(rf"\b{n}\b", t) else t
    t = re.sub(r"\s{2,}", " ", t).strip()
    return _capitalize(t) if t else t


AGENCY_ONLY_IDS = frozenset({"agency_site", "anya_instagram", "agency_about", "agency_call_duration",
                             "agency_languages", "agency_women_language", "agency_years"})


PROMPT_MODELO_PATH = Path(__file__).resolve().parent / "anna_prompt_agencia_modelo_v1.md"   # режим model_v1
HISTORIAL_MODELO = 20      # режим model: модели — 20 последних сообщений (как n8n)


def modo_agencia(settings: dict) -> str:
    """app_settings.agency_mode:
    - 'model' — агент (agente.py, решение владелицы 2026-10-26): весь разговор пишет модель по своду правил
      (docs/ANNA_RULES.md) с поиском по базе знаний; код только страхует. Здесь возвращается «agente»;
    - 'model_v1' — прежний режим model (модель по образцам Ани и проверки кодом поверх, до 2026-10-26);
      здесь «model»;
    - 'agent' — агент с инструментами как в n8n (agente_tools.py, решение владелицы 2026-10-31); здесь «agent»;
    - иначе 'templates' — шаблоны Ани кодом, как в eceb870.
    Откат: UPDATE app_settings SET value='templates' WHERE key='agency_mode' (или 'model_v1')."""
    v = (settings.get("agency_mode") or "").strip().lower()
    return {"model": "agente", "model_v1": "model", "agent": "agent"}.get(v, "templates")


def load_prompt_agencia_modelo() -> str:
    """Режим model: промпт агентства + правила «прочти историю» из n8n-версии и формат меток."""
    return load_prompt_agencia().rstrip() + "\n\n" + PROMPT_MODELO_PATH.read_text(encoding="utf-8")


# Проверка перед отправкой в режиме model (решение владелицы 2026-10-26).
_FECHA_MES_RE = re.compile(r"\b\d{1,2}\s+de\s+(?:enero|febrero|marzo|abril|mayo|junio|julio|agosto|"
                           r"septiembre|octubre|noviembre|diciembre)\b", re.IGNORECASE)
_SALUDO_INICIO_RE = re.compile(r"^\W*(?:hola|buen[oa]s(?:\s+(?:d[ií]as|tardes|noches))?|"
                               r"muchas\s+gracias\s+por\s+tu\s+mensaje)\b", re.IGNORECASE)
_SOY_ANNA_RE = re.compile(r"\bsoy\s+an+a\b", re.IGNORECASE)
# Откладывание звонка: после согласия всегда конкретный слот (оба режима, живой тест 2026-10-26).
_APLAZA_RE = re.compile(r"av[ií]same|me\s+avisas|en\s+cuanto\s+(?:tengas|puedas)|"
                        r"cuando\s+(?:tengas|puedas)\s+(?:un\s+)?(?:momento|tiempo|chance|rato|oportunidad)|"
                        r"me\s+dices\s+cu[aá]ndo|dime\s+cu[aá]ndo\s+(?:puedes|te\s+queda)|cuando\s+gustes",
                        re.IGNORECASE)
def _aplaza_llamada(b: str) -> bool:
    """Откладывание именно звонка («me avisas y agendamos la llamada»), а не «avísame si tienes dudas»."""
    return bool(_APLAZA_RE.search(b)) and bool(_CALL_RE.search(b) or re.search(r"agend", b, re.IGNORECASE))


def _slot_permitido(lead: dict, mem: dict) -> bool:
    """Предлагать слот вместо «avísame» можно, если лид от звонка не отказывался и ещё не записан."""
    return not lead_rechazo_llamada(mem) and agenda.reservado(lead, agenda.ahora()) is None


_PREGUNTA_INTERES_RE = re.compile(r"qu[eé]\s+(?:est[aá]s\s+buscando|buscas|te\s+interesa)", re.IGNORECASE)


_FRASES_DOSLOVNO = (servicio.PRECIO, servicio.INVITACION, servicio.INVITACION_CORTA, servicio.FOTOS)

# Данные лида в режиме model (решение 2026-10-26, как в n8n): модель возвращает в extracted то, что
# лид сказал в этом сообщении, код проверяет разумность и пишет в профиль; разбор анкеты кодом —
# запасной, если модель поле не вернула (живой прогон: «soltero, 36, arquitecto» не записалось).
_EMAIL_OK_RE = re.compile(r"^[^@\s,;]+@[^@\s,;]+\.[a-z]{2,}$", re.IGNORECASE)
_EDAD_ANOS_RE = re.compile(r"\b[2-9]\d\s*a[ñn]os\b", re.IGNORECASE)
_PROFESION_DICHA_RE = re.compile(r"\b(?:me\s+dedico\s+a|trabajo\s+como|soy\s+(?:un\s+)?[a-záéíóúñ]+(?:o|a|or|ista|e)\b|"
                                 # «soy de sistemas», «trabajo en ventas», «tengo mi negocio», «por mi cuenta»
                                 rf"(?:soy|trabajo)\s+(?:en|de|del?\s+[aá]rea\s+de)\s+(?:la\s+|el\s+)?(?:{cuestionario._CAMPO})\b)|"
                                 + cuestionario._PROF_NEGOCIO_RE.pattern + "|" + cuestionario._PROF_CUENTA_RE.pattern,
                                 re.IGNORECASE)
_NO_PROFESION_RE = re.compile(r"lunes|martes|mi[eé]rcoles|jueves|viernes|s[aá]bado|domingo|semana|hora|"
                              r"casa|tiempo|ma[nñ]ana|tarde|noche", re.IGNORECASE)
_SOLTERO_DICHO_RE = re.compile(r"\b(?:soy|estoy)\s+(?:solter|divorciad|separad|viud)", re.IGNORECASE)


def datos_validos(ex: dict) -> dict:
    """Поля модели, которые можно писать в профиль: возраст — число (младше 18 оставляем: это блок по
    возрасту, как раньше), холост — да или нет, email — по формату, имя и профессия — короткий текст
    без цифр и вопросов. Остальные ключи extracted — как были."""
    out = dict(ex or {})
    if "age" in out and not (isinstance(out["age"], int) and 10 <= out["age"] <= 99):
        out.pop("age")
    if "is_single" in out and not isinstance(out["is_single"], bool):
        out.pop("is_single")
    if "email" in out:
        e = str(out["email"] or "").strip().lower()
        if _EMAIL_OK_RE.match(e):
            out["email"] = e
        else:
            out.pop("email")
    for k, palabras in (("name", 3), ("profession", 6)):
        if k not in out:
            continue
        v = str(out[k] or "").strip(" .,!¡")
        if not v or len(v) > 60 or len(v.split()) > palabras or re.search(r"[\d?¿@]", v):
            out.pop(k)
        else:
            out[k] = v
    return out


def datos_de_texto(user_text: str, mem: dict) -> dict:
    """Запасной разбор кодом (cuestionario.analizar). Ответ на её вопрос о данных (в последних двух
    ответах бота) — всё, что разобрал; иначе только сказанное явно («tengo 36», «me llamo Luis»,
    «trabajo en…», «soy soltero»): «busco una doctora» — не профессия лида."""
    text = re.sub(r"\[фото[^\]]*\]", " ", user_text or "")
    if not text.strip():
        return {}
    # её вопрос — в двух последних сообщениях бота или в ходе перед короткой вежливостью («gracias!» на номер)
    ultimos = _salientes(mem, 2) + memory.turno_preguntado(mem)
    preguntas = set().union(*[antirepeticion.slots_preguntados(t) for t in ultimos] or [set()])
    pregunto = bool(preguntas & {"age", "profession", "is_single", "name"}) or any(
        cuestionario.es_compuesta(t) for t in ultimos)
    r = cuestionario.analizar(text, pregunto)
    out: dict = {}
    # возраст кодом — только в рамках 28–76 (блок по возрасту решает модель: «tengo 20 minutos» —
    # не возраст) и без её вопроса — только «N años»
    if r.get("age") and MIN_AGE <= r["age"] <= MAX_AGE and (pregunto or _EDAD_ANOS_RE.search(text)):
        out["age"] = r["age"]
    # холост — по слову (soltero, divorciado…), не по «Sí» в начале; без её вопроса — «soy soltero»
    if r.get("is_single") is True and (cuestionario._SINGLE_YES_RE.search(text)
                                       or cuestionario._SINGLE_NEG_RE.search(text)) \
            and (pregunto or _SOLTERO_DICHO_RE.search(text)):
        out["is_single"] = True              # «нет» кодом не ставим: блок решает модель или Аня
    prof = r.get("profession")
    if prof and not _NO_PROFESION_RE.search(prof) and (pregunto or _PROFESION_DICHA_RE.search(text)):
        out["profession"] = prof
    m = re.search(r"(?i:me\s+llamo|mi\s+nombre\s+es)\s+([A-Za-zÁÉÍÓÚÑáéíóúñ]+)", text)
    if r.get("name") and m:
        out["name"] = r["name"]              # имя кодом — только «me llamo / mi nombre es»
    _, email = servicio.nombre_y_email(text)
    if email:
        out["email"] = email
    return datos_validos(out)


def con_datos(extracted: dict | None, mem: dict) -> dict:
    """extracted модели (проверенный) + недостающее из разбора кодом."""
    modelo = datos_validos(extracted or {})
    return {**{k: v for k, v in (mem.get("datos_turno") or {}).items() if k not in modelo}, **modelo}


# Стандартные хвосты («Si tienes alguna otra duda… dime 😊») — звучат как робот (решение 2026-10-26).
_COLA_PLANTILLA_RE = re.compile(
    r"\bsi\s+tienes\s+(?:alguna\s+|cualquier\s+|m[aá]s\s+)?(?:otra\s+)?(?:duda|pregunta)|"
    r"\bcualquier\s+(?:cosa|duda|pregunta)\b|\bestoy\s+(?:aqu[ií]\s+)?(?:para\s+lo\s+que\s+necesites|"
    r"para\s+ayudarte|a\s+tus\s+[oó]rdenes)|\baqu[ií]\s+estoy\s+(?:para|si|por)\b|\bquedo\s+(?:atent[oa]|"
    r"pendiente|a\s+tus\s+[oó]rdenes)|\bno\s+dudes\s+en\b|\blo\s+que\s+necesites\b|\bcon\s+gusto\s+te\s+ayudo\b",
    re.IGNORECASE)
COLA_PROBLEMA = "termina con una frase de plantilla («si tienes dudas…», «cualquier cosa…»): quítala"


def _cola(x: str) -> bool:
    return bool(_COLA_PLANTILLA_RE.search(x))


_GRACIAS_INI_RE = re.compile(r"^\W*(?:muchas\s+|mil\s+)?gracias\b", re.IGNORECASE)


def sin_doble_gracias(msgs: list[str]) -> list[str]:
    """Две благодарности подряд («Gracias! 😊» и её «Muchas gracias! Y por último…»): первая уходит —
    пузырь целиком, если в нём только спасибо, иначе только предложение со спасибо."""
    out: list[str] = []
    for b in msgs:
        if out and _GRACIAS_INI_RE.search(b):
            prev = _drop_sentences(out[-1], lambda x: bool(_GRACIAS_INI_RE.search(x)))
            prev = "" if re.fullmatch(r"[\W_]*", prev) else prev
            out[-1:] = [prev] if prev else []
        out.append(b)
    return out


# Канцелярские связки («Tomo nota», «seguir con el proceso») — как робот (решение 2026-10-26).
_CANCILLERIA_RE = re.compile(
    r"\b(?:tomo|voy\s+a\s+tomar|ya\s+tom[eé])\s+nota\b|^\W*anotad[oa]\W*$|"
    r"\b(?:seguir|continuar|avanzar|proceder)\s+con\s+(?:el|tu|este)\s+proceso\b|"
    r"\bel\s+siguiente\s+paso\s+(?:del|en\s+el)\s+proceso\b|"
    r"\bprocedemos\b|\ba\s+la\s+brevedad\b|\ble\s+informo\b|\bcon\s+el\s+fin\s+de\b|"
    r"\bgracias\s+por\s+la\s+informaci[oó]n\b|\bdime\W*$|\bme\s+dices\W*$", re.IGNORECASE)
CANCILLERIA_PROBLEMA = "frase de oficina o de robot («tomo nota», «seguir con el proceso», «dime»): escríbelo como Anna"

# Одинокая связка из одного-двух слов («Va», «Ok», «Listo») отдельным пузырём рядом с другим
# текстом (живой прогон 2026-10-26: «Va» перед её приглашением).
_RELLENO_RE = re.compile(r"^[\W_]*(?:va|ok|okay|okey|listo|sale|vale|bien|bueno|perfecto|genial|claro|"
                         r"entendido|de\s+acuerdo|muy\s+bien|excelente)[\W_]*$", re.IGNORECASE)


def sin_relleno(msgs: list[str]) -> list[str]:
    """Без пузыря-связки из одного слова, если в ответе есть ещё что-то."""
    if len(msgs) < 2:
        return msgs
    out = [b for b in msgs if not _RELLENO_RE.match(b)]
    return out or msgs


# Просьба лиду прислать свои фото — шире, чем вопрос по слоту («me falta una foto tuya», живой
# прогон 2026-10-26: её FOTOS и своя просьба модели ушли вместе). Не «fotos de las chicas».
_FOTO_PROPIA_RE = re.compile(r"\btus?\s+fotos?\b|\bfotos?\s+(?:tuyas?|de\s+ti)\b|\buna\s+foto\s+tuya\b",
                             re.IGNORECASE)
_PEDIR_RE = re.compile(r"\bm[aá]nd|\benv[ií](?:a|ame|as|arme|es)\b|\bcomp[aá]rt|\bp[aá]sa(?:me|s)\b|\bfalta|"
                       r"\bnecesit|\bocupo\b|\bpuedes\s+(?:mandar|enviar)", re.IGNORECASE)
_PREGUNTA_FOTO_RE = re.compile(r"(?:para\s+qu[eé]|por\s*qu[eé]|para\s+que)\b[^?]*\bfotos?\b|"
                               r"\bfotos?\b[^?]*(?:para\s+qu[eé]|por\s*qu[eé])", re.IGNORECASE)


def pide_foto(x: str) -> bool:
    return "photo" in antirepeticion.slots_preguntados(x) or (
        bool(_FOTO_PROPIA_RE.search(x)) and bool(_PEDIR_RE.search(x)))


# Её текст шага вместо запасного «Te platico…» (решение 2026-10-26): ответ модели не прошёл проверки,
# лид ничего не спрашивал — дословный текст Ани для текущего шага, если его ещё не было.
_ACUSES = ("Entiendo 😊", "Claro 😊", "Sí, claro 😊")


def texto_de_paso(lead: dict, mem: dict, user_text: str, extracted: dict | None = None) -> list[str]:
    """Дословный текст Ани для текущего шага по профилю (анкета → фото → приглашение → имя и email),
    которого бот ещё не отправлял; [] — нечего. Первый ответ — её приветствие с описанием агентства;
    описание услуги посреди разговора не повторяем (его шаг пишет модель)."""
    datos = {**lead, **(mem.get("datos_turno") or {}), **datos_validos(extracted or {})}
    foto = bool(datos.get("photo_received")) or "[фото одобрено" in (user_text or "")

    def nuevo(frase):
        return [] if _bot_ya_dijo(mem, frase) else [frase]
    if not _salientes(mem):
        return [servicio.BIENVENIDA] + ([] if is_bare_greeting(user_text) else [servicio.ANKETA])
    tiene = [datos.get("is_single") is True, bool(datos.get("age")), bool(datos.get("profession"))]
    if not any(tiene) and siguiente_paso(datos, mem, user_text) in ("saludo", "servicio"):
        return []                # услуга ещё не описана — анкету без неё не задаём
    if not all(tiene):
        if any(tiene):
            return []            # часть анкеты он уже сказал — составную анкету не повторяем
        recientes = set().union(*[antirepeticion.slots_preguntados(t)
                                  for t in _salientes(mem, antirepeticion.VENTANA)] or [set()])
        return [] if recientes & {"is_single", "age", "profession"} else nuevo(servicio.ANKETA)
    if not foto:
        return nuevo(servicio.FOTOS)
    if datos.get("videocall_event_id"):
        return [] if datos.get("email") else nuevo(servicio.NOMBRE_EMAIL)
    if invitacion_reciente(mem) or lead_rechazo_llamada(mem):
        return []
    return nuevo(servicio.INVITACION) or nuevo(servicio.INVITACION_CORTA)


def acuse(mem: dict, dio_datos: bool) -> str:
    """Короткое подтверждение без повтора последних трёх ответов бота."""
    recientes = {antirepeticion.normalizar(t) for t in _salientes(mem, 3)}
    opciones = ((servicio.GRACIAS,) if dio_datos else ()) + _ACUSES
    return next((x for x in opciones if antirepeticion.normalizar(x) not in recientes), _ACUSES[0])


def _preguntas_lead(user_text: str) -> list[str]:
    """Вопросы лида для «ℹ️ Бот ответил не на всё»: по существу, без вежливых; просьба без вопроса («mándame la
    info») — весь текст. Только вежливость («¿cómo estás?») — пусто (ревью 2026-10-26)."""
    qs = cobertura.preguntas(user_text)
    if qs:
        return qs
    return [user_text] if _PIDE_RE.search(user_text or "") else []


def pregunta_real(user_text: str) -> bool:
    """В пачке есть вопрос по существу или просьба (не только «¿cómo estás?», «¿te parece?»)."""
    return bool(_preguntas_lead(user_text))


def respaldo_modelo(lead: dict, mem: dict, user_text: str, **extra) -> dict:
    """Режим model: ответ не прошёл проверки (и после повторной генерации). Вопрос лида по существу —
    её «Te platico…» и «ℹ️»; иначе её текст шага; его уже отправляли — короткое подтверждение и «ℹ️»."""
    if mem.get("saludo_previo") and not pregunta_real(user_text):
        # первый ответ бота, ответ модели не прошёл: её приветствие дословно (con_saludo_previo его не дублирует)
        meta = {**(extra.pop("rag_meta", None) or {}), "fuentes": ["greeting_hola"], "literal": True}
        return _result(list(mem.pop("saludo_previo")), rag_meta=meta, **extra)
    if pregunta_real(user_text) and (_salientes(mem) or mem.get("saludo_previo")):
        # первый ответ — её приветствие (его добавит con_saludo_previo), потом «Te platico» и «ℹ️»
        texto = servicio.TE_PLATICO if not _bot_ya_dijo(mem, servicio.TE_PLATICO) else acuse(mem, False)
        return _result([texto], sin_respuesta=_preguntas_lead(user_text), **extra)
    meta = {**(extra.pop("rag_meta", None) or {})}
    paso = texto_de_paso(lead, mem, user_text, extra.get("extracted"))
    if paso:
        meta.update(fuentes=["respaldo_paso"], literal=True)
        recientes = {antirepeticion.normalizar(t) for t in _salientes(mem, 3)}
        if "[фото" in (user_text or "") and not _GRACIAS_INI_RE.search(paso[0]) \
                and antirepeticion.normalizar(PHOTO_THANKS_NO_NAME) not in recientes:
            paso = [PHOTO_THANKS_NO_NAME] + paso          # прислал фото — сначала спасибо за фото
        # вопрос лида после автоприветствия WhatsApp: её текст шага и «ℹ️» с вопросами — ни один не теряется
        # молча (прогон по реальным вопросам 2026-10-26: три вопроса, ушли BIENVENIDA и анкета, Аня не узнала)
        pendientes = _preguntas_lead(user_text)
        return _result(paso, rag_meta=meta, **({"sin_respuesta": pendientes} if pendientes else {}), **extra)
    dio = bool(mem.get("datos_turno")) or "[фото" in (user_text or "")
    if "?" in (user_text or "") and not pregunta_real(user_text) and not dio:
        # только вежливый вопрос («¿cómo andas?»): коротко и тепло, без «ℹ️» (ревью 2026-10-26)
        return _result([COURTESY_REPLY], rag_meta=meta, **extra)
    return _result([acuse(mem, dio)], sin_respuesta=[user_text or "[сообщение лида]"], rag_meta=meta, **extra)


def revision_previa(bubbles: list[str], mem: dict, lead: dict, user_text: str,
                    extracted: dict | None = None) -> list[tuple[int, str]]:
    """(номер пузыря, что не так) для пузырей, которые нельзя отправлять: повторное приветствие или
    представление, повтор смысла последних сообщений бота, вопрос о том, что лид уже сказал,
    откладывание звонка. Считается по истории исходящих в БД, не по памяти процесса."""
    probs: list[tuple[int, str]] = []
    bot_ya = bool(_salientes(mem))
    merged = {**lead, **(extracted or {})}
    llenos = _slots_llenos(merged, mem)
    previos = _salientes(mem, 6)
    for i, b in enumerate(bubbles):
        if b in _FRASES_DOSLOVNO:
            continue                 # её дословные фразы ставит код, один раз за диалог
        corto_a_saludo = is_bare_greeting(user_text) and len(_words(b)) <= 4 and not _SOY_ANNA_RE.search(b)
        if bot_ya and (_SALUDO_INICIO_RE.search(b) or _SOY_ANNA_RE.search(b)) and not corto_a_saludo:
            probs.append((i, "saluda o se presenta otra vez; ya escribiste en este diálogo"))
        elif previos and antirepeticion.es_repeticion(b, previos):
            probs.append((i, "repite lo que ya dijiste en tus últimos mensajes"))
        elif "?" in b and antirepeticion.slots_preguntados(b) & llenos:
            probs.append((i, "pregunta algo que el cliente ya dijo: "
                             + ", ".join(sorted(antirepeticion.slots_preguntados(b) & llenos))))
        elif "?" in b and _PREGUNTA_INTERES_RE.search(b) and lead.get("interest") in ("agency", "event"):
            probs.append((i, "pregunta qué busca, pero ya lo dijo"))
        elif _aplaza_llamada(b):
            probs.append((i, "pospone la llamada en vez de proponer una hora concreta"))
        elif _cola(b):
            probs.append((i, COLA_PROBLEMA))
        elif any(_CANCILLERIA_RE.search(x) for x in _sentences(b)):
            probs.append((i, CANCILLERIA_PROBLEMA))
    return probs


def _hasta_dos_emojis(bubbles: list[str]) -> list[str]:
    """Не больше двух эмодзи на ход: лишние (с конца) убираются."""
    total = emoji_count(bubbles)
    if total <= 2:
        return bubbles
    quitar = total - 2
    out = []
    for b in reversed(bubbles):
        while quitar and _EMOJI_RE.search(b):
            last = list(_EMOJI_RE.finditer(b))[-1]
            b = (b[:last.start()] + b[last.end():]).rstrip()
            quitar -= 1
        out.append(b)
    return [b for b in reversed(out) if b.strip()]


def _repetido_no_silencio(result: dict) -> dict:
    """Режим model: защита от повторов вырезала всё («повтор уже сказанного») — не тишина и не Аня:
    повторная генерация, а если не вышло, короткое сообщение без повтора и мягкий алерт."""
    if result.get("action") == "silent" and "повтор уже сказанного" in (result.get("silent_reason") or ""):
        return {**_result([]), "rag_meta": result.get("rag_meta") or {}, "_repetido": True,
                "extracted": result.get("extracted") or {}, "rag_estado": result.get("rag_estado")}
    return result


def _de_modelo(result: dict) -> bool:
    meta = result.get("rag_meta") or {}
    return not meta.get("literal") and not (set(meta.get("fuentes") or []) & (_FUENTES_CODIGO | {"agenda"}))


def seguro(result: dict, probs: list[tuple[int, str]], mem: dict, user_text: str,
           lead: dict | None = None) -> dict:
    """Проверка не прошла и после повторной генерации: без плохих пузырей; если ничего не осталось —
    короткая её фраза (или 😊) и мягкий алерт Ане «ℹ️ Бот ответил не на всё», без ручного режима."""
    malos = {i for i, p in probs if p not in (COLA_PROBLEMA, CANCILLERIA_PROBLEMA)}
    colas = {i for i, p in probs if p in (COLA_PROBLEMA, CANCILLERIA_PROBLEMA)}
    msgs = []
    for i, b in enumerate(result.get("messages") or []):
        if i in colas:
            # хвост или канцелярит — только это предложение, остальное уходит
            b = _drop_sentences(b, lambda x: _cola(x) or bool(_CANCILLERIA_RE.search(x)))
        if i not in malos and b.strip() and not re.fullmatch(r"[\W_]*", b):
            msgs.append(b)
    if msgs and not malos:
        return {**result, "messages": msgs}
    if not msgs:
        corta = como_te_comentaba(mem, lead or {}) if mem.get("repregunta") else None
        if not corta:
            # её текст шага; вопрос по существу — «Te platico…»; иначе короткое подтверждение и «ℹ️»
            r = respaldo_modelo(lead or {}, mem, user_text, rag_meta=dict(result.get("rag_meta") or {}),
                                extracted=result.get("extracted") or {})
            meta = dict(r.get("rag_meta") or {})
            meta["notas"] = list(meta.get("notas") or []) + [f"проверка перед отправкой: {[p for _, p in probs]}"]
            return {**result, "messages": r["messages"], "rag_meta": meta,
                    **({"sin_respuesta": r["sin_respuesta"]} if r.get("sin_respuesta") else {})}
        msgs = [corta]
    meta = dict(result.get("rag_meta") or {})
    meta["notas"] = list(meta.get("notas") or []) + [f"проверка перед отправкой: {[p for _, p in probs]}"]
    out = {**result, "messages": msgs, "rag_meta": meta}
    if pregunta_real(user_text) or mem.get("no_responder"):
        # «ℹ️ Бот ответил не на всё» — только если лид спрашивал или просил (решение 2026-10-26)
        out["sin_respuesta"] = result.get("sin_respuesta") or _preguntas_lead(user_text) or list(mem.get("no_responder") or [])
    else:
        out.pop("sin_respuesta", None)
    return out


def limites_modelo(paso_srv: dict, mem: dict) -> dict | None:
    """Режим model: из шагов Ани кодом остаются только жёсткие рамки и шаги записи — тишина (договор,
    оплата, повторная цена, гарантии, жалобы, «ты бот?», удалить фото), «Suerte!» и дальше Аня, имя
    и почта после записи. Остальное пишет модель. Первый вопрос о цене — метка для дословной фразы."""
    if paso_srv["action"] == "silent" or paso_srv.get("pasar_a_manual") or paso_srv.get("llamada_lista"):
        return paso_srv
    msgs = paso_srv.get("messages") or []
    if msgs and msgs[0] in (servicio.CORREO,):
        return paso_srv                       # имя без почты после записи — её «cual es correo…»
    if servicio.PRECIO in msgs:
        mem["precio_primera"] = True          # модель пишет остальное, код ставит её фразу дословно
    return None


# Описание агентства уже прозвучало: её приветствие (greeting_hola «Puedo presentarte personalmente
# mujeres…»), её первый ответ (BIENVENIDA), «как работает» или свои слова модели про агентство.
_SERVICIO_DICHO_RE = re.compile(r"agencia\s+boutique|trabajamos\s+principalmente|presentarte\s+personalmente|"
                                r"b[uú]squeda\s+personalizada\s+buscamos|te\s+presentamos\s+mujeres|"
                                r"ayudamos\s+a\s+(?:personas|hombres)\s+a\s+encontrar\s+pareja|matchmaking",
                                re.IGNORECASE)
_INSTRUCCION_PASO = {
    "saludo": "Primer mensaje y el cliente solo saludó: saluda y preséntate como en su ejemplo greeting_hola y "
              "pregúntale qué está buscando. Todavía NO le preguntes sus datos (edad, soltero, a qué se dedica).",
    "servicio": "Explica en 1 o 2 frases cortas qué hace la agencia, como en los ejemplos, y pregunta sus datos "
                "(soltero, edad, a qué se dedica) en una sola pregunta.",
    "datos": "La agencia ya está explicada: NO la expliques otra vez. Pregunta sus datos (soltero, edad, a qué se "
             "dedica) en una sola pregunta corta. Pregunta solo lo que falta en perfil_lead.",
    "esperar_datos": "Hace poco ya le preguntaste sus datos y todavía no los dio: NO se los vuelvas a pedir. "
                     "Contesta lo que dijo como una persona, corto (si dice qué busca, cuéntale en una frase cómo lo "
                     "hace Anna, sin repetir lo que ya dijiste).",
    "fotos": 'Toca pedir sus fotos: pon "paso": "fotos" y no escribas tú la petición de fotos ni «gracias» (el '
             'código añade la frase de Anna, que ya empieza con «Muchas gracias!»). Si preguntó algo, contéstalo; si '
             'solo dio sus datos, bubbles puede ir vacío.',
    "invitar": 'Contesta lo que dijo y pon "paso": "invitar" (el código añade la invitación de Anna a la llamada).',
    "hora": "Ya lo invitaste a la llamada. Contesta su mensaje; si acepta la llamada, pon necesita_slot.",
    "datos_contacto": "La llamada ya está agendada. Si faltan su nombre completo y su email, pídelos.",
    "responder": "Contesta su mensaje.",
}


def siguiente_paso(lead: dict, mem: dict, user_text: str) -> str:
    """Следующий шаг по её порядку (решение владелицы 2026-10-26): услуга кратко → анкета → фото →
    приглашение → время → имя и email. По истории исходящих и профилю, без модели."""
    todo = _salientes(mem)
    foto = bool(lead.get("photo_received")) or "[фото одобрено" in (user_text or "")
    if not todo and is_bare_greeting(user_text):
        return "saludo"            # на голое «Hola» анкету не задаём (прогон 2026-10-26: потом повтор)
    if not any(_SERVICIO_DICHO_RE.search(t) for t in todo):
        return "servicio"
    falta = {k for k, ok in (("is_single", lead.get("is_single") is True), ("age", lead.get("age")),
                             ("profession", lead.get("profession"))) if not ok}
    if falta:
        recientes = set().union(*[antirepeticion.slots_preguntados(t)
                                  for t in _salientes(mem, antirepeticion.VENTANA)] or [set()])
        # спросили недавно — тот же вопрос защита от повторов всё равно вырежет: не просим снова
        return "esperar_datos" if falta & recientes else "datos"
    if not foto:
        return "fotos"
    if lead.get("videocall_event_id"):
        return "datos_contacto" if not lead.get("email") else "responder"
    if not any(servicio.es_invitacion(t) for t in todo):
        return "invitar"
    return "hora"


def contexto_modelo(lead: dict, mem: dict, by_id: dict, user_text: str) -> dict:
    """Входы модели в режиме model (как у агента в n8n): профиль, пройденные шаги, отправленные ссылки
    и аккаунты, число сообщений бота, время, образцы Ани (3 по шагу и смыслу)."""
    ya = mem.get("ya_hecho") or {}
    todo = _salientes(mem)
    lead = {**lead, **(mem.get("datos_turno") or {})}     # с данными этого сообщения (разбор кодом)
    paso = ejemplos_ana.paso_actual(lead, ya)
    perfil = {k: lead.get(k) for k in ("name", "age", "is_single", "profession", "email", "city")
              if lead.get(k) not in (None, "")}
    perfil["foto"] = bool(lead.get("photo_received")) or "[фото одобрено" in (user_text or "")
    enviados = sorted({u for t in todo for u in _URL_RE.findall(t)} | {n for t in todo for n in _NICK_RE.findall(t)})
    sig = siguiente_paso(lead, mem, user_text)
    mem["siguiente_paso"] = sig
    return {
        "perfil_lead": perfil,
        "paso_actual": paso,
        "siguiente_paso": {"paso": sig, "instruccion": _INSTRUCCION_PASO[sig] + " Dilo con tus palabras, en el "
                           "estilo de los ejemplos, sin repetir lo que ya dijiste."},
        "pasos_hechos": {"saludo": bool(todo), "servicio": _bot_ya_dijo(mem, servicio.COMO_FUNCIONA[0])
                         or any("agencia boutique" in t for t in todo),
                         "datos_pedidos": any(cuestionario.es_compuesta(t) for t in todo),
                         "fotos_pedidas": any("fotos" in t.lower() for t in todo),
                         "invitacion": any(servicio.es_invitacion(t) for t in todo),
                         "llamada_agendada": bool(lead.get("videocall_event_id"))},
        "enlaces_enviados": enviados,
        "mensajes_bot": len(todo),
        "ahora": ai._ahora_cdmx(),
        "precio_primera_vez": bool(mem.get("precio_primera")),
        "ejemplos_ana": {"aviso": ejemplos_ana.AVISO,
                         "frases": ejemplos_ana.elegir(paso, user_text, by_id)},
    }


def frases_de_ana(bubbles: list[str], out: dict, mem: dict, user_text: str, invite_ok,
                  lead: dict | None = None) -> list[str]:
    """Режим model: две фразы Ани дословно (решение 2026-10-26). Приглашение на звонок — её INVITACION
    вместо приглашения своими словами модели, по метке «invitar» и счётчику приглашений; цена в первый
    раз — её «es un servicio 100% personalizado…» первым сообщением, без своих слов модели о цене."""
    def _es_inv(x):
        return bool(_CALL_RE.search(x)) and ("?" in x or bool(_OFERTA_LLAMADA_RE.search(x)))
    def _copia(b):            # модель сама написала её фразу (живой прогон: PRECIO ушла дважды)
        n = antirepeticion.normalizar(b)
        return any(antirepeticion.normalizar(f)[:40] in n for f in _FRASES_DOSLOVNO)
    bubbles = [b for b in bubbles if not _copia(b)]
    sin_inv = [b2 for b2 in ((_drop_sentences(b, _es_inv) if _es_inv(b) else b) for b in bubbles) if b2.strip()]
    quiere_inv = out.get("paso") == "invitar" or sin_inv != list(bubbles)
    bubbles = sin_inv
    if out.get("paso") in ("foto", "fotos") and not _bot_ya_dijo(mem, servicio.FOTOS):
        # её просьба о фото дословно (решение 2026-10-26): без «2 o 3 fotos» модели и без второго «gracias»
        # и без одинокой реакции перед ней («¡Qué bien!» и следом её «Muchas gracias!…» — два захода подряд)
        bubbles = [b2 for b2 in ((_drop_sentences(b, pide_foto) if pide_foto(b) else b) for b in bubbles)
                   if b2.strip() and not re.fullmatch(r"\W*(?:muchas\s+)?gracias\b[^.?!]{0,25}[.!]?\W*", b2,
                                                      re.IGNORECASE)
                   and not antirepeticion.es_reaccion_corta(b2)]
        return bubbles + [servicio.FOTOS]
    if (mem.get("precio_primera") or out.get("paso") == "precio_primera_vez") \
            and not _bot_ya_dijo(mem, servicio.PRECIO):
        bubbles = [servicio.PRECIO] + [b for b in bubbles
                                       if not re.search(r"precio|cost|cuesta|paquete", b, re.IGNORECASE)]
    bubbles = contenido_de_ana(bubbles, mem, user_text)
    if quiere_inv and invite_ok:
        # её приглашение дословно один раз за диалог; дальше — её короткое «estas disponible…»
        for frase in (servicio.INVITACION, servicio.INVITACION_CORTA):
            if frase not in bubbles and not _bot_ya_dijo(mem, frase):
                bubbles = bubbles + [frase]
                break
    return bubbles or list(sin_inv) or texto_de_paso(lead or {}, mem, user_text, out.get("extracted")) \
        or [acuse(mem, False)]


_PRECIO_SERVICIO_DICHO_RE = re.compile(r"\bse?r?vici|agencia|matchmaking|b[uú]squeda|personalizad", re.IGNORECASE)
_SITIO_RE = re.compile(r"matchmatchagency\.com", re.IGNORECASE)


def contenido_de_ana(bubbles: list[str], mem: dict, user_text: str) -> list[str]:
    """Режим model: содержание её текстов, которое модель теряла при пересказе (аудит живых прогонов
    2026-10-26), — её фразой дословно, если в ответе его нет и в диалоге оно ещё не звучало:
    - «¿cómo funciona?» — её ссылка на сайт («aqui puedes verlo en mas detalle: …»);
    - фото или каталог девушек — её «no manejamos un catalogo… te enseño los perfiles…»;
    - «¿es real? / ¿estafa?» — аккаунт агентства из фактов (личный Ани добавит con_cuenta_personal)."""
    todo = " ".join(_salientes(mem))
    texto = " ".join(bubbles)
    extra = []
    # «¿qué incluye el evento?» тоже ловится как «как работает» — ссылку агентства к ответу про ивент не даём
    if servicio.pregunta_como_funciona(user_text) and not interes.pregunta_evento(user_text) \
            and not _SITIO_RE.search(todo + " " + texto):
        extra.append(servicio.COMO_FUNCIONA[1])
    if servicio.pide_catalogo(user_text) and not re.search(r"cat[aá]logo|fotos?", texto, re.IGNORECASE) \
            and not _bot_ya_dijo(mem, servicio.CATALOGO):
        extra.append(servicio.CATALOGO)
    ficha = (mem.get("by_id") or {}).get("agency_instagram")
    if _DUDA_RE.search(user_text or "") and ficha and ficha.get("activo", True) \
            and "@matchmatchagency" not in todo + " " + texto:
        extra.append(ficha["contenido_es"])
    if not extra:
        return list(bubbles)
    # её фраза — до вопроса в конце ответа, чтобы ответ по-прежнему заканчивался вопросом
    if bubbles and bubbles[-1].rstrip().endswith("?"):
        return list(bubbles[:-1]) + extra + [bubbles[-1]]
    return list(bubbles) + extra


async def sin_aplazar(result: dict, lead: dict, mem: dict, user_text: str = "") -> dict:
    """Ветка агентства (оба режима): «avísame / en cuanto tengas un momento» про звонок не уходит —
    вместо этого конкретный ближайший слот из agenda (живой тест 2026-10-26)."""
    if result.get("action") != "respond" or not es_agencia(lead, mem.get("calificacion")) \
            and not mem.get("modelo_agencia"):
        return result
    msgs = list(result.get("messages") or [])
    if not any(_aplaza_llamada(b) for b in msgs):
        return result
    if not _slot_permitido(lead, mem):
        resto = [b for b in msgs if not _aplaza_llamada(b)]
        return {**result, "messages": resto} if resto else result
    modelo = bool(mem.get("modelo_agencia"))
    p = await agenda.slot_para_modelo(lead, user_text if modelo else "",
                                      agenda.HORA_MIN_LEAD if modelo else None)
    resto = [b for b in msgs if not _aplaza_llamada(b) and not (_CALL_RE.search(b) and "?" in b)]
    extra = {k: v for k, v in p.items() if k != "messages"}
    meta = dict(result.get("rag_meta") or {})
    meta["notas"] = list(meta.get("notas") or []) + ["«avísame» про звонок заменено конкретным слотом"]
    meta["fuentes"] = list(meta.get("fuentes") or []) + ["agenda"]
    meta["literal"] = True
    return {**result, **extra, "messages": resto + list(p["messages"]), "rag_meta": meta}


def _kb(recs: list[dict]) -> list[dict]:
    """Записи для поиска по базе: без фактов ивента «только для чтения» (их нет в поиске)."""
    return [r for r in recs if not r.get("solo_lectura")]


def es_agencia(lead: dict, cal: dict | None = None) -> bool:
    """Лид ветки агентства: интерес «agency»; «both», кроме хода с кодовым словом (решение
    2026-10-26: оба интереса — ответ в ветке агентства, факты ивента для чтения); путь услуги
    без сохранённого интереса."""
    interest, ruta = lead.get("interest"), (cal or {}).get("ruta")
    if interest == "agency":
        return True
    if interest == "both":
        return ruta != "evento"
    return ruta == "servicio" and interest != "event"


def load_prompt_agencia() -> str:
    """Промпт ветки агентства: блок Арины дословно (anna_prompt_agencia.md) + технические
    разделы общего промпта (что в контексте, формат JSON) — «блок заменяет только содержательную
    часть»."""
    global _prompt_agencia_cache
    if _prompt_agencia_cache is None:
        general = load_prompt()
        parts, keep = [], False
        for line in general.splitlines():
            if line.startswith("## "):
                keep = line.startswith(_SECCIONES_TECNICAS)
            if keep:
                parts.append(line)
        _prompt_agencia_cache = (PROMPT_AGENCIA_PATH.read_text(encoding="utf-8").rstrip() +
                                 "\n\n---\n# Parte técnica del prompt general (contexto y formato)\n\n" +
                                 "\n".join(parts).strip() + "\n")
    return _prompt_agencia_cache


def load_prompt() -> str:
    global _prompt_cache
    if _prompt_cache is None:
        if not PROMPT_PATH.exists():
            raise NotImplementedError("нет anna_prompt_conversation.md (этап 3)")
        _prompt_cache = PROMPT_PATH.read_text(encoding="utf-8")
    return _prompt_cache


async def _chat(model: str, system: str, user: dict | str, cost: Cost,
                max_tokens: int = 700, temperature: float = TEMPERATURE,
                retries: int | None = None) -> dict:
    content = user if isinstance(user, str) else json.dumps(user, ensure_ascii=False, default=str)
    r = await ai._openai_post("https://api.openai.com/v1/chat/completions",
                              chat_payload(model, system, content, max_tokens, temperature),
                              timeout=90 if model.startswith("gpt-5") else 60, max_retries=retries)
    data = r.json()
    cost.add(model, data.get("usage"))
    return json.loads(data["choices"][0]["message"]["content"])


def chat_payload(model: str, system: str, content: str, max_tokens: int, temperature: float) -> dict:
    """Тело запроса chat/completions: gpt-4.x — temperature и max_tokens; gpt-5 — без
    temperature, max_completion_tokens с запасом на рассуждение, reasoning_effort."""
    body = {"model": model, "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}]}
    if model.startswith("gpt-5"):
        body["max_completion_tokens"] = max(GPT5_MAX_COMPLETION_TOKENS, max_tokens)
        body["reasoning_effort"] = GPT5_REASONING_EFFORT
    else:
        body["temperature"] = temperature
        body["max_tokens"] = max_tokens
    return body


class TechFailure(Exception):
    """OpenAI не ответил после повторов и запасной модели. motivo — причина по-русски."""

    def __init__(self, motivo: str):
        super().__init__(motivo)
        self.motivo = motivo


def motivo_tecnico(e: BaseException) -> str:
    """Причина технического сбоя простыми словами (для алерта Ане)."""
    if isinstance(e, TechFailure):
        return e.motivo
    if isinstance(e, httpx.TimeoutException):
        return "OpenAI не ответил вовремя (таймаут)"
    if isinstance(e, httpx.HTTPStatusError):
        code = e.response.status_code
        if ai.is_quota_error(e.response):
            return "у OpenAI кончились деньги на счёте — пополни баланс"
        if code == 429:
            return "OpenAI ограничил запросы (лимит, 429)"
        if code >= 500:
            return f"у OpenAI сбой на сервере ({code})"
        if code in (401, 403):
            return f"OpenAI не принял ключ ({code})"
        return f"OpenAI отклонил запрос ({code})"
    if isinstance(e, httpx.TransportError):
        return "нет связи с OpenAI"
    if isinstance(e, (json.JSONDecodeError, ValueError, KeyError, TypeError, IndexError)):
        return "модель вернула битый ответ (не JSON)"
    return f"непредвиденная ошибка ({type(e).__name__})"


def _retryable(e: BaseException) -> bool:
    """4xx, кроме 429, повтором не лечится (ключ, формат запроса); 429 «нет денег» — тоже."""
    if isinstance(e, httpx.HTTPStatusError):
        if ai.is_quota_error(e.response):
            return False
        code = e.response.status_code
        return code == 429 or code >= 500
    return True


async def _chat_robust(model: str, fallback: str, system: str, user: dict | str, cost: Cost,
                       parse=None, **kw) -> dict:
    """_chat с повторами: TECH_ATTEMPTS попыток основной моделью (паузы RETRY_PAUSES), затем
    FALLBACK_ATTEMPTS — запасной. parse — разбор ответа (его сбой = битый ответ, повторяем).
    Всё упало → TechFailure с причиной последней ошибки."""
    last: BaseException | None = None
    for m, attempts in ((model, TECH_ATTEMPTS), (fallback, FALLBACK_ATTEMPTS)):
        for i in range(attempts):
            try:
                raw = await _chat(m, system, user, cost, retries=0, **kw)
                if not isinstance(raw, dict):
                    raise ValueError("ответ модели не объект JSON")
                return parse(raw) if parse else raw
            except Exception as e:
                last = e
                logger.warning("rag: %s попытка %d/%d: %s", m, i + 1, attempts, motivo_tecnico(e))
                if not _retryable(e):
                    break
                if i + 1 < attempts:
                    await _sleep(RETRY_PAUSES[min(i, len(RETRY_PAUSES) - 1)])
        if m == model:
            logger.warning("rag: %s не ответил — запасная модель %s", model, fallback)
    raise TechFailure(motivo_tecnico(last) if last else "OpenAI не ответил")


async def _embed_batch(texts: list[str], cost: Cost | None = None) -> list[list[float]]:
    r = await ai._openai_post("https://api.openai.com/v1/embeddings",
                              {"model": EMBED_MODEL, "input": texts}, timeout=30)
    data = r.json()
    if cost is not None:
        cost.add(EMBED_MODEL, data.get("usage"))
    return [d["embedding"] for d in sorted(data["data"], key=lambda d: d["index"])]


# ───────────────────────── распознавание сообщения ─────────────────────────

# Вопрос без «?» в любом месте сообщения («Hola buenas tardes\ncuanto cuesta el boleto»):
# code-review 2026-10-21 — иначе первое сообщение с вопросом получало дословное приветствие.
_QUESTION_WORD_RE = re.compile(
    r"\b(?:cu[aá]nto|cu[aá]ntos|cu[aá]ntas|cu[aá]ndo|d[oó]nde|c[oó]mo|cu[aá]l|cu[aá]les|"
    r"qui[eé]n|por\s*qu[eé]|se\s+puede|aceptan|incluye|precio|costo|requisitos)\b|"
    r"(?:^|\n|[,.]\s*)(?:qu[eé]|hay|puedo|tienen|tienes|es)\s",
    re.IGNORECASE)
_EVENT_INTEREST_RE = re.compile(r"evento|boleto|halloween|mascarada|slavic|novia\s+rusa", re.IGNORECASE)
_AGENCY_INTEREST_RE = re.compile(r"rus[ao]s?|eslav[ao]s?|ucranian|bielorrus|matchmak|agencia|"
                                 r"servicio|conocer\s+mujeres|busco\s+(?:pareja|esposa|novia)",
                                 re.IGNORECASE)
_PURCHASE_RE = re.compile(
    r"\bcompr(?:o|ar|arlo|arla|a)\b|\bpag(?:o|ar|arlo)\b|\bse\s+paga\b|\blink\b|\benlace\b|"
    r"\breserv(?:o|ar)\b|\bapart(?:o|ar)\b|quiero\s+(?:ir|asistir|mi\s+boleto|el\s+boleto|comprar)|"
    r"me\s+gustar[ií]a\s+(?:ir|asistir)|quiero\s+(?:\d+|un|uno|dos)\s+boletos?|"
    r"d[oó]nde\s+(?:consigo|compro|pago|obtengo)|c[oó]mo\s+(?:consigo|obtengo)|"
    r"me\s+apunto|inscrib|registr|ya\s+me\s+decid", re.IGNORECASE)
# Анна предложила ссылку, лид согласился — это тоже покупка.
_OFFER_LINK_RE = re.compile(
    r"(?:te\s+paso|quieres|te\s+mando|te\s+comparto)\s+(?:el\s+)?(?:link|enlace)|"
    r"te\s+lo\s+(?:mando|paso|comparto)|te\s+gustar[ií]a\s+(?:el\s+|que\s+te\s+(?:mande|pase)\s+el\s+)"
    r"(?:link|enlace)|apartar\s+tu\s+lugar|reservar\s+tu\s+lugar", re.IGNORECASE)
_AFFIRM_RE = re.compile(r"^\W*(?:s[ií]|claro|ok|okay|dale|por\s+favor|me\s+interesa|sale|"
                        r"de\s+acuerdo)\b", re.IGNORECASE)
# Решения владелицы: скидки, наличные, перевод, возврат — молча Ане (не полагаемся на модель).
# «promo» — только вопрос о скидке («¿hay promo?», «¿tienen alguna promoción?», «¿y la promo?»),
# не «vi la promo en Instagram» / «vi su promoción» (решение владелицы 2026-10-21).
def _sin_acento(text: str | None) -> str:
    import unicodedata
    t = unicodedata.normalize("NFD", (text or "").lower())
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


# Возврат (решение владелицы 2026-10-26): кодом, с опечатками и без акцентов, — её №42, Аня.
_REEMBOLSO_RE = re.compile(
    r"\bre+n?m?bol[sz]\w*|\brembols\w*|\brefund\w*|\bdevoluci\w*|"
    r"\bdevu?el?v[ae]n?(?:me|nos)?\s+(?:mi|el|mis|los|lo|la)?\s*(?:dinero|lana|pago|varo|boleto)|"
    r"\bdevolver(?:me|nos)?\s+(?:mi|el|los|la)\s+(?:dinero|lana|pago)|"
    r"\bregres(?:en|ar|a|ame|enme|arme|eme)\w*\s+(?:mi|el)\s+(?:dinero|lana|pago|varo)|"
    r"\bquiero\s+(?:mi|el)\s+(?:dinero|lana|varo)\b|"
    r"\bcancel\w*\s+(?:mi\s+|el\s+)?(?:boleto|lugar|compra|reserv\w*|entrada)")
# Другие способы оплаты — тишина и Аня, причина «оплата, способ».
_PAGO_METODO_RE = re.compile(
    r"transferencia|\btransferir|\bdeposit\w*|\boxxo\b|\bwalmart\b|\ba\s+meses\b|meses\s+sin\s+intereses|"
    r"\bmsi\b|\b(?:en|a)\s+(?:pagos|parcialidades|cuotas|plazos)\b|\bpaypal\b|mercado\s*pago|\bspei\b|"
    r"\bclabe\b")
# Оплата на ивенте: на месте, в двери, наличными — прямой ответ фактом (решение 2026-10-26).
# Место без слова об оплате («te veo en la entrada») — не про оплату.
_PAGO_PALABRA_RE = re.compile(r"\bpag\w*|\bcobr\w*|\bcompr\w*|\bboleto\w*|\bentrada\s+se\s+paga")
_PAGO_LUGAR_RE = re.compile(r"\ben\s+(?:el\s+)?evento\b|\ben\s+la\s+(?:puerta|entrada|fiesta)\b|\ben\s+taquilla\b|"
                            r"\bal\s+llegar\b|\bahi\s+mismo\b|\bel\s+mismo\s+dia\b|\ben\s+el\s+lugar\b|"
                            r"\ben\s+persona\b")
_PAGO_EFECTIVO_RE = re.compile(r"\befectivo\b|\bcash\b")


class _PagoEnEvento:
    """search() как у регулярки: оплата на ивенте (слово об оплате + место) или наличные."""
    @staticmethod
    def search(t: str) -> bool:
        return bool(_PAGO_EFECTIVO_RE.search(t) or (_PAGO_PALABRA_RE.search(t) and _PAGO_LUGAR_RE.search(t)
                                                     and not _PAGO_METODO_RE.search(t)))


_PAGO_EN_EVENTO_RE = _PagoEnEvento()
# Скидка и промо — молчать всегда, даже внутри вопроса об оплате на месте (ревью 2026-10-26).
_DESCUENTO_RE = re.compile(r"descuento|\bcupon|\bpromo|rebaja|mas\s+barato|precio\s+especial|\bcodigo")
REEMBOLSO_FRASE = "Déjame revisar tu caso, te respondo pronto 🤍"     # №42 в прод-БД (запасная)


def es_reembolso(text: str | None) -> bool:
    return bool(_REEMBOLSO_RE.search(_sin_acento(text)))


async def reembolso_paso(meta: dict) -> dict:
    """Возврат: её фраза сценария №42 дословно (из БД, тем же путём, что дословные сценарии),
    дальше ручной режим и алерт Ане и Арине «возврат» (main, флаг reembolso)."""
    try:
        reply = await _scenario_reply(42)
    except Exception:
        logger.exception("rag: сценарий №42 не прочитался — её запасная фраза")
        reply = None
    msgs = (reply or {}).get("messages") or [REEMBOLSO_FRASE]
    return _result(msgs, "escalate", used_scenario_id=42, reembolso=True,
                   rag_meta={**meta, "fuentes": ["scenario:42"], "literal": True})


_SILENT_TOPIC_RE = re.compile(
    r"\bdescuento|\bcup[oó]n|c[oó]digo\s+(?:de\s+)?(?:descuento|promo\w*)|alg[uú]n\s+c[oó]digo|"
    r"c[oó]digo\s*\?|"
    r"\b(?:hay|tienen|tienes|manejan|aplica|aplican|existe|dan|alg[uú]n|alguna)\s+"
    r"(?:alguna?\s+|una\s+)?promo(?:ci[oó]n|ciones)?\b|\bpromo(?:ci[oó]n)?\s*\?|"
    r"quiero\s+(?:la|el|una|un)\s+(?:promo\w*|descuento)|"
    r"promo(?:ci[oó]n)?\s+(?:sigue|est[aá]|aplica|vigente)|"
    r"\brebaja|m[aá]s\s+barato|"
    r"precio\s+especial|\befectivo\b|\boxxo\b|\bwalmart\b|transferencia|dep[oó]sito|"
    r"depositar|reembolso|devoluci[oó]n|regr[eé]s\w*\s+(?:mi|el)\s+dinero|"
    r"cancelar\s+(?:mi\s+)?boleto|"
    # ревью 2026-10-22: карта, рассрочка, оплата на входе — тоже Аня
    r"\btarjeta|meses\s+sin\s+intereses|\bmsi\b|"
    r"pag(?:ar|o|a|as)\s+(?:all[aá]\s+|ah[ií]\s+)?(?:en|a)\s+(?:la\s+)?(?:entrada|puerta)|"
    r"en\s+la\s+(?:entrada|puerta)\s+(?:se\s+)?pag", re.IGNORECASE)


# Не покупка (ревью 2026-10-22): возражение или колебание («me gustaría ir pero está muy caro»),
# отрицание («no puedo pagar ahorita»), прошедшее время («ya me registré», «ya pagué»).
_NOT_BUYING_RE = re.compile(
    r"\bno\s+(?:puedo|podr[eé]|podr[ií]a|voy\s+a|quiero|pienso|creo|tengo\s+(?:para|dinero)|"
    r"me\s+alcanza(?:\s+para)?)\s+(?:\w+\s+)?(?:pag|compr|reserv|apart|ir\b|asistir)|"
    r"\b(?:registr[eé]|pagu[eé]|compr[eé]|reserv[eé]|apart[eé])\b|ya\s+me\s+registr|ya\s+(?:lo\s+)?pag",
    re.IGNORECASE)
# Колебание без «no sé»: «no sé cómo pagar» — это как раз вопрос о покупке.
_HESITATE_RE = re.compile(r"\bpensar(?:lo|[eé])?\b|lo\s+pienso|\btal\s+vez\b|\bquiz[aá]s?\b|"
                          r"\bm[aá]s\s+adelante\b|\bdespu[eé]s\s+(?:veo|te\s+digo)|"
                          r"\bluego\s+(?:te\s+)?(?:aviso|digo)\b", re.IGNORECASE)


def is_purchase(text: str) -> bool:
    t = text or ""
    return bool(_PURCHASE_RE.search(t)) and not _NOT_BUYING_RE.search(t) \
        and not memory._PRICE_OBJECTION_RE.search(t) and not _HESITATE_RE.search(t)


def wants_to_buy(user_text: str, last_anna: str | None,
                 recent_lead: list[str] | None = None) -> bool:
    """Лид хочет купить: спросил сейчас, согласился на предложенную ссылку или спрашивал,
    как купить, в последних сообщениях (ссылку тогда придержали до имени и «холост ли»)."""
    if is_purchase(user_text):
        return True
    if last_anna and _OFFER_LINK_RE.search(last_anna) and _AFFIRM_RE.search(user_text or "") \
            and not _NOT_BUYING_RE.search(user_text or ""):
        return True
    return any(is_purchase(t) for t in (recent_lead or [])[-3:])


def solo_compra(user_text: str) -> bool:
    """В сообщении только покупка: других вопросов нет («¿Cómo pago? ¿Y cuántas mujeres van?»
    — второй вопрос отвечает модель, а не готовый ход покупки)."""
    qs = _QUESTION_SENT_RE.findall(user_text or "")
    return all(is_purchase(q) for q in qs)


def compra_pendiente(mem: dict, user_text: str) -> bool:
    """Лид спрашивал, как купить (сейчас или в последних 10 сообщениях), а ссылку ещё не
    получил: её придержали до имени, «холост ли» и одобренного фото."""
    if mem["ya_hecho"].get("enlace_enviado"):
        return False
    if wants_to_buy(user_text, mem.get("ultimo_mensaje_anna"), (mem.get("lead_texts") or [])[:-1]):
        return True
    # Глубже 3 сообщений — только вопрос или просьба о покупке, а не «me registré en Instagram».
    return any(is_purchase(t) and (has_question(t) or _BUY_REQUEST_RE.search(t))
               for t in (mem.get("lead_texts") or [])[:-1][-10:])


_BUY_REQUEST_RE = re.compile(r"quiero|me\s+apunto|me\s+decid|p[aá]same|m[aá]ndame|ap[aá]rtame",
                             re.IGNORECASE)


# Прямая просьба ссылки: повторяем, даже если ya_hecho.enlace_enviado.
_LINK_REQUEST_RE = re.compile(r"link|enlace|p[aá]same|m[aá]ndame\s+el|otra\s+vez|de\s+nuevo|"
                              r"c[oó]mo\s+(?:compro|pago|reservo)|d[oó]nde\s+(?:compro|pago|reservo)",
                              re.IGNORECASE)


def has_question(text: str) -> bool:
    text = text or ""
    return "?" in text or "¿" in text or bool(_QUESTION_WORD_RE.search(text))


# Просьба без вопроса («pásame el teléfono», «quiero saber las garantías», «dime los tiempos») —
# тоже вопрос для «ℹ️ Бот ответил не на всё» (режим model, ревью 2026-10-26).
_PIDE_RE = re.compile(r"\b(?:quiero\s+saber|quisiera\s+saber|necesito\s+saber|dime|d[ií]game|p[aá]same|"
                      r"m[aá]ndame|env[ií]ame|me\s+(?:das|pasas|mandas|env[ií]as|explicas|dices)|"
                      r"quiero\s+(?:un|una|el|la|los|las|ver)\b)", re.IGNORECASE)


def pregunta_o_pide(text: str) -> bool:
    return has_question(text) or bool(_PIDE_RE.search(text or ""))


def interes_en_extracted(result: dict, lead: dict, user_text: str) -> None:
    """Интерес лида (ивент или услуга), названный в сообщении, сохраняется кодом во всех
    путях ответа — готовых ходах, модели, молчании (main пишет extracted в лида). Модель его
    извлекает не всегда: прод 2026-10-22, «Me interesa el evento» не сохранилось, и после фото
    бот не понял, что лид про ивент."""
    if lead.get("interest"):
        return
    ex = result.get("extracted")
    if not isinstance(ex, dict):
        ex = result["extracted"] = {}
    if not ex.get("interest") and interes_de(user_text) in ("event", "agency"):
        ex["interest"] = interes_de(user_text)


def interes_de(text: str) -> str:
    """Интерес по сообщению (раунд 2026-10-24): кодовое слово «novia rusa» и слова про событие —
    ивент; «eslava/Slavic», «busco pareja/novia», «serious relationship» — услуга."""
    return servicio.interes(text)


def situacion_ok(sit: dict, mem: dict, user_text: str, lead: dict) -> bool:
    """Машинное условие base_script (knowledge.situacion)."""
    ya, cal = mem["ya_hecho"], mem["calificacion"]
    for key, want in (sit or {}).items():
        if key == "primer_mensaje_del_lead":
            have = mem["primer_mensaje_del_lead"]
        elif key == "pregunta_concreta":
            have = has_question(user_text)
        elif key == "presentacion_hecha":
            have = ya["presentacion"]
        elif key == "interes":
            if interes_de(user_text) not in want:
                return False
            continue
        elif key == "ruta":
            have = cal["ruta"] == "servicio" or lead.get("interest") in ("agency", "both")
            want = True
        elif key == "foto_aprobada":
            have = "[фото одобрено]" in (user_text or "")
        elif key == "slots_completos":
            have = all(lead.get(s) if s != "is_single" else lead.get("is_single") is True
                       for s in ("name", "is_single", "age", "profession"))
        elif key == "precio_servicio_dado":
            have = bool(ya["precio_servicio_dado"])
        elif key == "datos_servicio":
            have = lead.get("is_single") is True and bool(lead.get("age")) and bool(lead.get("profession"))
        elif key == "pitch_servicio_dado":
            have = bool(ya.get("pitch_servicio_dado") or ya.get("precio_servicio_dado"))
        elif key == "auto_saludo":
            have = bool(ya.get("auto_saludo"))     # автоприветствие WhatsApp уже ушло
        else:
            return False          # неизвестное условие — не рискуем дословной отправкой
        if bool(have) != bool(want):
            return False
    return True


# ───────────────────────── проверки ответа кодом ─────────────────────────

_TOKEN_RE = re.compile(r"\[[a-z_]+\]")
_NUM_RE = re.compile(r"\d+(?:[.,:]\d+)*")
_URL_RE = re.compile(r"https?://\S+|\bwww\.\S+|\b(?:[\w-]+\.)+(?:com|mx|net|org|io)\b(?:/\S*)?",
                     re.IGNORECASE)
_URL_TRAIL = ".,;:!?)]}\"'»*"
_5500_RE = re.compile(r"(?<!\d)5[\s.,]?500(?!\d)|cinco\s+mil\s+quinientos|5[.,]5\s*(?:mil|k)\b",
                      re.IGNORECASE)
_EMOJI_RE = re.compile("[\U0001F300-\U0001FAFF☀-➿]\uFE0F?")
_QUESTION_SENT_RE = re.compile(r"¿[^?]*\?|[^.!¿?]*\?")
_INTRO_RE = re.compile(r"\bsoy\s+anna\b[^.!?]*[.!?]?\s*", re.IGNORECASE)
_HOLA_START_RE = re.compile(r"^\s*¡?\s*hola\b[^.!?,]*[.!?,]?\s*", re.IGNORECASE)
_SERVICE_PRICE_RE = re.compile(r"10[.,]?000\s*(?:usd|d[oó]lares)?|\$\s*10", re.IGNORECASE)


_EVENT_PRICE_TOKEN_RE = re.compile(r"\[event_price_[a-z_]+\]\s*(?:mxn|pesos)?|\[event_promo\]",
                                   re.IGNORECASE)
_NICK_RE = re.compile(r"(?<![\w.])@[A-Za-z0-9_.]*[A-Za-z0-9_]")
_PROMESA_RE = re.compile(r"garantiz|\bgarant[ií]a|\bseguro\s+que\b|\bte\s+aseguro|\bdefinitivamente|"
                         r"\bsin\s+duda\s+(?:vas|encontrar)|\bguarantee|\bdefinitely\b|\bi\s+promise",
                         re.IGNORECASE)
MONEY_REASON = "сумма или валюта в ответе (цена услуги не называется)"


_FOREIGN_CURRENCY_RE = re.compile(r"usd|d[oó]lar|dlls?|euro", re.IGNORECASE)


def suma_no_evento(text: str, settings: dict | None = None) -> bool:
    """Сумма или валюта, кроме цены ивента (токены и числа карточки ивента в песо). Цена
    услуги, пакеты и любые другие суммы лиду не уходят (решение Арины 2026-10-24)."""
    t = _EVENT_PRICE_TOKEN_RE.sub(" ", text or "")
    t = _TOKEN_RE.sub(" ", t)
    event_nums = allowed_numbers([], settings or {}, {}, []) if settings else set()
    for m in servicio.MONEY_RE.finditer(t):
        frag = m.group(0)
        if _FOREIGN_CURRENCY_RE.search(frag):
            return True
        nums = {_norm_num(n) for n in _NUM_RE.findall(frag)}
        if not nums or not nums <= event_nums:
            return True
    return False


def _norm_num(s: str) -> str:
    if ":" in s:
        return s
    s = re.sub(r"[.,]00$", "", s)          # 6,000.00 → 6,000
    return s.replace(",", "").replace(".", "")


def _norm_url(u: str) -> str:
    return re.sub(r"^(?:https?://)?(?:www\.)?", "", u.rstrip(_URL_TRAIL).lower()).rstrip("/")


# Числа словами перед существительным-счётом: «unas cuarenta mujeres», «docenas de personas»
# (ревью 2026-10-22). Отдельно «dos» не считаем числом: «hay dos formas» — не факт о людях.
_WORD_NUMS = {"dos": "2", "tres": "3", "cuatro": "4", "cinco": "5", "seis": "6", "siete": "7",
              "ocho": "8", "nueve": "9", "diez": "10", "once": "11", "doce": "12", "quince": "15",
              "veinte": "20", "treinta": "30", "cuarenta": "40", "cincuenta": "50",
              "sesenta": "60", "setenta": "70", "ochenta": "80", "noventa": "90", "cien": "100",
              "ciento": "100", "docenas": "docenas", "decenas": "decenas", "cientos": "cientos",
              "miles": "miles"}
_COUNT_NOUN = (r"(?:mujeres|hombres|personas|chicas|chicos|invitad[oa]s|asistentes|parejas|"
               r"solter[oa]s|eslavas|eventos|boletos|lugares)")
_WORD_NUM_RE = re.compile(rf"\b({'|'.join(_WORD_NUMS)})\s+(?:de\s+)?{_COUNT_NOUN}", re.IGNORECASE)
_NUM_NOUN_RE = re.compile(rf"(\d[\d,.]*|\b(?:{'|'.join(_WORD_NUMS)})\b)\s+(?:de\s+)?([a-záéíóúñ]+)",
                          re.IGNORECASE)


def numbers_in(text: str) -> set[str]:
    text = _URL_RE.sub(" ", _TOKEN_RE.sub(" ", text or ""))   # цифры внутри ссылок не считаем
    return {_norm_num(n) for n in _NUM_RE.findall(text)} | \
        {_WORD_NUMS[m.group(1).lower()] for m in _WORD_NUM_RE.finditer(text)}


def num_pairs(text: str) -> set[tuple[str, str]]:
    """Пары «число + слово после него»: «30 mujeres eslavas» → ('30', 'muje')."""
    out = set()
    for m in _NUM_NOUN_RE.finditer(_TOKEN_RE.sub(" ", text or "")):
        raw, word = m.group(1).lower(), m.group(2)
        num = _WORD_NUMS.get(raw) or _norm_num(raw)
        stem = next(iter(_stems(word)), None)
        if stem:
            out.add((num, stem))
    return out


def render_tokens(text: str, settings: dict) -> str:
    """Подставить токены ивента для сверки (как сделает sender)."""
    def val(m):
        v = sender.event_token_value(m.group(0)[1:-1], settings)
        return "" if v is None else v
    return _TOKEN_RE.sub(val, text or "")


def allowed_numbers(fichas: list[dict], settings: dict, lead: dict, lead_texts: list[str]) -> set[str]:
    """Числа из подтверждённых фичей и карточки ивента. Возраст лида числом-фактом не
    считается («30 mujeres» у лида 30 лет не пройдёт); lead_texts в режиме rag пустой."""
    nums: set[str] = set()
    for f in fichas:
        nums |= numbers_in(render_tokens(f.get("contenido_es") or "", settings))
    for k in ("event_date", "event_start", "event_price_nonmember", "event_price_old",
              "event_presale_until"):
        nums |= numbers_in(sender.event_token_value(k, settings) or "")
    for t in lead_texts:
        nums |= numbers_in(t)
    return nums


def _sentences(text: str) -> list[str]:
    """Предложения по . ! ? (знак остаётся у предложения)."""
    return [s for s in re.split(r"(?<=[.!?])\s+", (text or "").strip()) if s.strip()]


def _drop_sentences(text: str, pred) -> str:
    parts = _sentences(text)
    if not any(pred(p) for p in parts):
        return text
    return " ".join(p for p in parts if not pred(p)).strip()


MAX_EMOJI_TOTAL = 2       # на весь ответ (решение владелицы 2026-10-21)
MAX_EMOJI_PER_BUBBLE = 1


def keep_emojis(bubbles: list[str], total: int = MAX_EMOJI_TOTAL,
                per_bubble: int = MAX_EMOJI_PER_BUBBLE) -> list[str]:
    """Не больше total эмодзи на ответ и per_bubble в одном пузыре; лишние вырезаем."""
    used = 0
    out = []
    for b in bubbles:
        in_bubble = 0

        def repl(m):
            nonlocal used, in_bubble
            if used >= total or in_bubble >= per_bubble:
                return ""
            used += 1
            in_bubble += 1
            return m.group(0)
        out.append(re.sub(r"[ \t]{2,}", " ", _EMOJI_RE.sub(repl, b)).strip())
    return out


def emojis_sin_tema(bubbles: list[str], settings: dict) -> list[str]:
    """keep_emojis (не больше MAX_EMOJI_TOTAL на ход), фраза темы ивента (🎃) вне лимита."""
    themes = [t for t in {(settings.get("event_theme_phrase") or "").strip(), HALLOWEEN_PHRASE} if t]
    holds = {t: f"\u0000THEME{i}\u0000" for i, t in enumerate(themes)}
    for t, h in holds.items():
        bubbles = [b.replace(t, h) for b in bubbles]
    bubbles = keep_emojis(bubbles)
    for t, h in holds.items():
        bubbles = [b.replace(h, t) for b in bubbles]
    return bubbles


def emoji_count(texts: list[str]) -> int:
    return sum(len(_EMOJI_RE.findall(t or "")) for t in texts)


def drop_repeated_reaction(bubbles: list[str], recent: list[str]) -> list[str]:
    """Одинаковая реакция в начале («¡Qué bien!», «Jaja», «Claro,») — не чаще раза за
    последние 3 ответа бота: при повторе её срезаем, ответ остаётся."""
    if not bubbles:
        return bubbles
    r = conversation_rules.reaction_start(bubbles[0])
    if not r or r not in set(recent or []):
        return bubbles
    rest = conversation_rules.REACTION_START_RE.sub("", bubbles[0], count=1)
    return ([_capitalize(rest)] if rest.strip() else []) + bubbles[1:]


def keep_last_question(bubbles: list[str]) -> list[str]:
    """Не больше одного вопроса на ответ: оставляем последний вопрос, прочие убираем."""
    found = [(i, m.group(0)) for i, b in enumerate(bubbles) for m in _QUESTION_SENT_RE.finditer(b)]
    if len(found) <= 1:
        return bubbles
    keep_i, keep_q = found[-1]
    out = []
    for i, b in enumerate(bubbles):
        for j, q in found:
            if j == i and not (j == keep_i and q == keep_q):
                b = b.replace(q, "", 1)
        out.append(re.sub(r"\s{2,}", " ", b).strip())
    return out


def strip_name_start(bubbles: list[str], name: str | None) -> list[str]:
    if not name:
        return bubbles
    rx = re.compile(rf"^\s*[¡¿]?\s*{re.escape(name)}\s*[,!.:]\s*", re.IGNORECASE)
    return [rx.sub("", b, count=1) for b in bubbles]


def clean_style(bubbles: list[str]) -> list[str]:
    """Зачин в начале пузыря срезаем; предложения с запрещённой фразой или сленгом убираем."""
    out = []
    for b in bubbles:
        m = conversation_rules.BANNED_OPENER_RE.search(b)
        if m:
            rest = b[m.end():]
            # «¡Perfecto, Luis! Gracias…» — запятая, потом имя: срезаем и обращение (смоук 2026-10-22)
            rest = re.sub(r"^\s*,", "", rest, count=1)
            tail = re.match(r"^[^,.!:;?¿]{0,15}[,.!:;]", rest)   # «Claro que sí, …»
            b = re.sub(r"^[\s,.!:;]+", "", rest[tail.end():] if tail else rest)
            b = _capitalize(b)
        b = _drop_sentences(b, lambda s: bool(conversation_rules.BANNED_PHRASE_RE.search(s)
                                              or conversation_rules.SLANG_RE.search(s)))
        out.append(b)
    return out


def _capitalize(b: str) -> str:
    """Заглавная первая буква, кроме ссылок и токенов (Https:// ломает сверку ссылки)."""
    if not b or re.match(r"^(?:https?://|www\.|\[)", b, re.IGNORECASE):
        return b
    return b[:1].upper() + b[1:]


# цена ивента как в карточке Ани «~9000 MXN~ $6,000 MXN» (решение владелицы 2026-10-27, токен [event_precio])
PRICE_SENTENCE = "El boleto cuesta [event_precio]."
# Лестница цен убрана (2026-10-22): «más adelante el precio sube», «la siguiente etapa».
_LADDER_RE = re.compile(r"m[aá]s\s+adelante\s+(?:el\s+precio\s+)?sube|precio\s+sube|"
                        r"siguiente\s+(?:etapa|precio|es\s+de)|despu[eé]s\s+(?:sube|costar[aá])", re.IGNORECASE)
_GRACIAS_START_RE = re.compile(r"^\W*(?:muchas\s+|mil\s+)?gracias\b[^.!?]*[.!?]*\s*", re.IGNORECASE)
_COMPLIMENT_RE = re.compile(
    r"eres\s+(?:muy\s+)?(?:linda|bonita|hermosa|guapa|amable|lind[ií]sima)|"
    r"qu[eé]\s+(?:linda|bonita|amable|hermosa)|felicidades|buen\s+trabajo|me\s+encanta\s+(?:tu|lo\s+que)",
    re.IGNORECASE)


_LEAD_THANKS_RE = re.compile(r"\bgracias\b|\bte\s+agradezco\b|\bmuy\s+amable\b", re.IGNORECASE)


# Вежливый вопрос лида («¿y tú cómo estás?», «bien y tú?», «¿qué tal tu día?») — отвечаем коротко
# и тепло, «gracias» здесь уместно (прогон 2026-10-23: «Gracias por preguntar» срезалось целиком).
_COURTESY_RE = re.compile(
    r"\by\s+t[uú]\b|c[oó]mo\s+(?:est[aá]s|te\s+va|has\s+estado|amaneciste|va\s+tu\s+d[ií]a)|"
    r"qu[eé]\s+tal(?:\s+(?:tu\s+d[ií]a|todo|est[aá]s))?\b", re.IGNORECASE)
_COURTESY_ONLY_RE = re.compile(
    r"^\W*(?:(?:hola|oye|jaja\w*|(?:muy\s+)?bien|todo\s+bien|gracias|y|t[uú]|c[oó]mo|est[aá]s|te|va|"
    r"has|estado|amaneciste|tu|d[ií]a|qu[eé]|tal|todo)\W*)+$", re.IGNORECASE)
COURTESY_REPLY = "Muy bien, gracias 😊"


def es_cortesia(text: str) -> bool:
    """Сообщение — только вежливый вопрос («¿y tú cómo estás?»), без другого вопроса или данных."""
    text = text or ""
    return bool(_COURTESY_RE.search(text)) and bool(_COURTESY_ONLY_RE.match(text))


def lead_dio_algo(user_text: str, extracted: dict, lead: dict | None = None) -> bool:
    """Лид что-то дал: новые данные о себе, фото, благодарность или комплимент — тогда
    «Gracias» уместно. Данные, которые уже были в профиле, новыми не считаются."""
    lead = lead or {}
    datos = {k: v for k, v in (extracted or {}).items()
             if k != "interest" and v not in (None, "") and lead.get(k) != v}
    return bool(datos) or "[фото одобрено" in (user_text or "") or \
        bool(_COMPLIMENT_RE.search(user_text or "")) or bool(_LEAD_THANKS_RE.search(user_text or "")) \
        or bool(_COURTESY_RE.search(user_text or ""))


def drop_repeated_slot_question(bubbles: list[str], last_reply: str | None,
                                answered: set[str] | frozenset = frozenset()) -> list[str]:
    """Вопрос по слоту, заданный в прошлом ответе и оставленный без ответа, не повторяем
    в следующем ответе подряд (решение владелицы 2026-10-22). Лид ответил на часть
    («¿Cómo te llamas y estás soltero?» → «Luis») — оставшееся переспросить можно."""
    asked = [slot for slot in memory.SLOT_QUESTION_RE if memory.pregunta_slot(slot, last_reply)]
    if not asked or set(asked) & set(answered):
        return bubbles

    def repeated(sent):
        return any(memory.pregunta_slot(slot, sent) for slot in asked)
    out = [_drop_sentences(b, repeated) for b in bubbles]
    return out if any(b.strip() for b in out) else bubbles   # пустым ответ не делаем


def drop_unearned_thanks(bubbles: list[str]) -> list[str]:
    """«Gracias…» в начале ответа, когда лид ничего не дал (просто вернулся или спросил)."""
    if not bubbles:
        return bubbles
    first = _GRACIAS_START_RE.sub("", bubbles[0], count=1)
    return [_capitalize(first.strip())] + bubbles[1:] if first != bubbles[0] else bubbles


def whole_price(bubbles: list[str], settings: dict) -> list[str]:
    """Цена ивента — предпродажа с зачёркнутой старой ценой (решение владелицы 2026-10-22):
    «El precio de preventa es de [event_price_nonmember] MXN[event_promo].» Лестницы цен
    больше нет: фразы про следующую ступень («Más adelante el precio sube a…») убираем.
    К фразе с текущей ценой без [event_promo] добавляем его (sender подставит «~9,000 MXN~»
    или ничего, если старой цены в настройках нет)."""
    now = re.sub(r"\D", "", settings.get("event_price_nonmember") or "")
    nxt = re.sub(r"\D", "", settings.get("event_price_next") or "")

    def says(sent, token, value):
        return token in sent or bool(value and value in {re.sub(r"\D", "", n) for n in numbers_in(sent)})

    def ladder(sent):
        return says(sent, "[event_price_next]", nxt) or bool(_LADDER_RE.search(sent))
    def cut_ladder(sent):
        # «Ahora cuesta 6000 MXN; la siguiente etapa es de 7000 MXN.» → часть про текущую цену
        keep = [c.strip() for c in re.split(r"\s*;\s*|,\s+", sent.rstrip(".!")) if c.strip() and not ladder(c)]
        return (", ".join(keep) + ".") if keep else ""
    old = re.sub(r"\D", "", settings.get("event_price_old") or "")

    def old_by_hand(part):
        return bool(old and old in {re.sub(r"\D", "", n) for n in numbers_in(part)})
    out = []
    for b in bubbles:
        # Зачёркнутую цену рисует [event_promo]; «~9,000~» и «antes costaba 9,000 MXN», написанные
        # моделью вручную, убираем (прогон 2026-10-22: двойная зачёркнутая и ложное молчание).
        b = re.sub(r"\s*~[^~\n]+~", "", b)
        for sent in _sentences(b):
            if old_by_hand(sent):
                keep = [c.strip() for c in re.split(r"\s*;\s*|,\s+", sent.rstrip(".!"))
                        if c.strip() and not old_by_hand(c)]
                b = b.replace(sent, (", ".join(keep) + ".") if keep else "", 1)
        for sent in _sentences(b):
            if ladder(sent):
                b = b.replace(sent, cut_ladder(sent), 1)
        if "[event_promo]" not in b and not _SERVICE_PRICE_RE.search(b):
            m = re.search(r"(\[event_price_nonmember\]|(?<![\d,.])" + (re.escape(now) if now else "@@")
                          + r"(?![\d,.]))\s*MXN", b)
            if m:
                b = b[:m.end()] + "[event_promo]" + b[m.end():]
        out.append(re.sub(r"[ \t]{2,}", " ", b).strip())
    return [b for b in out if b]


BUY_ONLINE_SENTENCE = "El boleto se compra en línea, en la página del evento."
PHOTO_REQUEST = "¿Me mandas una foto tuya?"
# «para completar tu registro», «para continuar» — объяснение, зачем фото (владелица: без него)
_PHOTO_WHY_RE = re.compile(r"\s*,?\s*(?:para|antes\s+de)\s+(?:completar|continuar|seguir|terminar|"
                           r"avanzar|registrarte|darte|enviarte|pasarte|confirmar)\b[^.?!¿]*",
                           re.IGNORECASE)
_ORPHAN_LA_RE = re.compile(r"¿?\s*me\s+la\s+(?:puedes\s+)?(?:mandar|enviar|mandas|env[ií]as|compartes)"
                           r"[^?]*\??", re.IGNORECASE)


# Пояснение, зачем фото, даже без слова «foto»: «Solo la reviso.», «Es solo para verificar.»
_PHOTO_EXPLAIN_RE = re.compile(
    r"^\W*(?:y\s+)?(?:s[oó]lo\s+)?(?:la|lo)\s+(?:reviso|revisamos|verifico|verificamos|veo|vemos|"
    r"uso|usamos|necesito|necesitamos)\b|"
    r"\b(?:es|ser[aá])\s+(?:s[oó]lo\s+)?para\s+(?:revisar|verificar|confirmar|validar)\b|"
    r"\bs[oó]lo\s+para\s+(?:revisar|verificar|confirmar|validar)\b", re.IGNORECASE)

# Фраза именно просит фото («falta una foto tuya», «mándame tu foto»), а не благодарит за него.
_PHOTO_ASK_RE = re.compile(r"\bfalta|\bnecesit|\bmand|\benv[ií]|\bcompart|\bp[aá]s(?:a|ame)|\bsub[ei]|"
                           r"\bpuedes|\bpodr[ií]as|\bme\s+(?:regalas|haces)", re.IGNORECASE)

# Фото самого лида (не «fotos de eventos pasados»).
_LEAD_PHOTO_RE = re.compile(r"\bfoto\s+tuya|\btu\s+foto\b|\buna\s+foto\b(?!s)(?!\s+de\s+(?:los|la|el|nuestros?)\s+event)"
                            r"|\bselfie", re.IGNORECASE)


def purchase_before_photo(bubbles: list[str], mem: dict, user_text: str) -> list[str]:
    """Лид спросил, как купить, а ссылку давать рано (этап calificacion): ответ по сути
    («se compra en línea…») и просьба фото, без объяснений вслух, зачем (решение 2026-10-22).
    Плюс осиротевшее «¿Me la puedes mandar?» после срезанной фразы про фото."""
    cal = mem["calificacion"]
    if "[фото одобрено" in (user_text or "") or (cal.get("tenemos") or {}).get("photo"):
        return bubbles      # фото уже есть: «Gracias por tu foto» — не просьба (прод 2026-10-22 15:53)
    # Просьба о фото лида — утверждением с объяснением («Para apartar tu lugar solo falta una
    # foto tuya, puede ser tipo selfie y reciente.», прод 2026-10-22): объяснений не даём, а
    # сверка такую фразу не пропускает — заменяем на короткий вопрос.
    replaced = False
    fixed = []
    for b in bubbles:
        # «Solo la reviso.», «Es solo para verificar.» — объяснение, зачем фото (прод 2026-10-22)
        b = _drop_sentences(b, lambda x: "?" not in x and bool(_PHOTO_EXPLAIN_RE.search(x)))
        new = _drop_sentences(b, lambda x: "?" not in x and bool(_LEAD_PHOTO_RE.search(x))
                              and bool(_PHOTO_ASK_RE.search(x)))
        replaced = replaced or new != b
        fixed.append(new)
    bubbles = [b for b in fixed if b.strip() and _words(b)] or bubbles
    if replaced:
        # «¿Me la mandas por aquí?» без фразы про фото — висит, заменяется общим вопросом
        bubbles = [_ORPHAN_LA_RE.sub("", b).strip() for b in bubbles]
        bubbles = [b for b in bubbles if b and _words(b)]
        if not any(memory.pregunta_slot("photo", b) for b in bubbles):
            bubbles.append(PHOTO_REQUEST)
    out = []
    for b in bubbles:
        if memory.pregunta_slot("photo", b) or re.search(r"\bfoto", b, re.IGNORECASE) \
                or _PHOTO_WHY_RE.search(b):
            b = _PHOTO_WHY_RE.sub("", b)
            # «Es para completar tu registro.» → без огрызка «Es.»
            b = _drop_sentences(b, lambda x: not _content_stems(x) and "?" not in x)
            b = re.sub(r"^\s*(?:s[oó]lo\s+)?(?:me\s+)?falta\s+una\s+foto\s+tuya\s*[.,]?\s*", "", b,
                       flags=re.IGNORECASE)
        out.append(b.strip())
    text = " ".join(out)
    if not re.search(r"\bfoto", text, re.IGNORECASE):
        out = [_ORPHAN_LA_RE.sub(PHOTO_REQUEST, b) for b in out]
    out = [b for b in out if b and _words(b)]
    buying = wants_to_buy(user_text, mem.get("ultimo_mensaje_anna"))
    nxt = cal.get("siguiente")
    if buying and cal["etapa"] == "calificacion" and nxt in ("name", "is_single", "photo"):
        text = " ".join(out)
        if not re.search(r"en\s+l[ií]nea|p[aá]gina", text, re.IGNORECASE):
            out.insert(0, BUY_ONLINE_SENTENCE)
        # До ссылки не хватает имени и «холост ли» — спрашиваем их (фото для покупки не нужно).
        question = slot_question({**cal, "puede_preguntar": True}) if nxt != "photo" else PHOTO_REQUEST
        if question and not memory.pregunta_slot(nxt, text) and \
                not memory.pregunta_slot(nxt, mem.get("ultimo_mensaje_anna")):
            out.append(question)
    return out or bubbles


# Темы, о которых лид спросил (факт по теме в ответе уместен). Ключи — как memory.HECHOS.
_ASK_TEMA = {
    "halloween": re.compile(r"disfra|halloween|m[aá]scara|tem[aá]tic|vest|ropa|dress|c[oó]digo",
                            re.IGNORECASE),
    "evento_30": re.compile(r"cu[aá]ntos\s+eventos|experiencia|primer|segur|confiable|\breal\b|"
                            r"estafa|cu[aá]nto\s+tiempo\s+llevan", re.IGNORECASE),
    "parejas": re.compile(r"funciona|resultad|pareja|vale\s+la\s+pena|[eé]xito|\bsirve", re.IGNORECASE),
    "incluye": re.compile(r"inclu|botana|bebida|comida|cena|trago|alcohol|barra", re.IGNORECASE),
    "ambiente": re.compile(r"gente|ambiente|amig|negocio|networking|qui[eé]n(?:es)?\s+va|tipo\s+de",
                           re.IGNORECASE),
    "fecha": re.compile(r"cu[aá]ndo|fecha|\bd[ií]a\b", re.IGNORECASE),
    "hora": re.compile(r"\bhora|cu[aá]ndo|empieza|inicia|termina|acaba", re.IGNORECASE),
    "lugar": re.compile(r"d[oó]nde|lugar|direcci|ubicaci|\bzona|\bsede|c[oó]mo\s+llego", re.IGNORECASE),
    "precio": re.compile(r"cu[aá]nto|precio|cuesta|costo|cobran|\bcar[oa]\b|\bpag|compr|boleto",
                         re.IGNORECASE),
}
# Общий вопрос про ивент или услугу («¿de qué se trata?») — можно рассказать, но без повтора.
_BROAD_ASK_RE = re.compile(r"de\s+qu[eé]\s+(?:se\s+trata|va|es)|c[oó]mo\s+(?:es|funciona|ser[aá])|"
                           r"cu[eé]ntame|m[aá]s\s+(?:info|detalles)|\binfo\b|informaci[oó]n|detalles|"
                           r"qu[eé]\s+es\s+(?:el|eso|esto)", re.IGNORECASE)


_INTEREST_RE = re.compile(r"\bme\s+interes|\bquiero\s+(?:saber|info|ir|asistir|participar|conocer)|"
                          r"\binfo\b|informaci[oó]n|\binformes\b|me\s+gustar[ií]a\s+(?:ir|saber|asistir)|"
                          r"\bcu[eé]ntame\b", re.IGNORECASE)


_NO_INTEREST_RE = re.compile(r"\b(?:no|ya\s+no|ni|sin)\s+(?:me\s+interes|necesito\s+info|quiero\s+(?:saber|info)|"
                             r"info|informaci)", re.IGNORECASE)


def temas_preguntados(user_text: str) -> set[str]:
    return {tema for tema, rx in _ASK_TEMA.items() if rx.search(user_text or "")}


def drop_unasked_facts(bubbles: list[str], user_text: str, mem: dict) -> list[str]:
    """Факт про ивент — только на вопрос лида (решение владелицы 2026-10-22).
    Убираем предложения с фактом, о котором лид не спрашивал: «Por cierto, el evento… es el 18
    de noviembre» после разговора о футболе, «Este es nuestro evento número 30.» после имени.
    На общий вопрос («¿de qué se trata?», возражение по цене) факт можно, но не уже сказанный
    (ya_hecho.hechos_dichos). Не трогаем: ход с одобренным фото (рассказ, ссылка, видео),
    ответ со ссылкой (покупка), вопросы и пересказ «la última vez platicamos…» после долгой паузы."""
    if "[фото одобрено" in (user_text or ""):
        return bubbles
    settings = mem["settings"]
    link = (settings.get("event_link") or "").strip()
    if any("[event_link]" in b or (link and link in b) for b in bubbles):
        return bubbles
    # Лид выразил интерес или попросил информацию — описание из базы не срезаем (прогон 2026-10-23:
    # «Me interesa el evento» → пустое «¡Qué gusto que te interese!»).
    asked = temas_preguntados(user_text)
    interes = bool(_INTEREST_RE.search(user_text or "")) and not _NO_INTEREST_RE.search(user_text or "")
    broad = interes or bool(_BROAD_ASK_RE.search(user_text or "")
                            or memory._PRICE_OBJECTION_RE.search(user_text or ""))
    said = set(mem["ya_hecho"].get("hechos_dichos") or [])

    def unasked(sent):
        if "?" in sent or (mem.get("regreso") == "largo" and _RECAP_RE.match(sent)):
            return False
        temas = memory.hechos_en(sent, settings)
        if not temas or temas & asked:
            return False
        return not broad or bool(temas & said)
    out = [_drop_sentences(b, unasked) for b in bubbles]
    return [b for b in out if b.strip() and _words(b)]


_SLOT_QUESTIONS = {
    ("name", "is_single"): "¿Cómo te llamas y estás soltero?", ("name",): "¿Cómo te llamas?",
    ("is_single",): "¿Estás soltero?",
    ("age", "profession"): "¿Cuántos años tienes y a qué te dedicas?", ("age",): "¿Cuántos años tienes?",
    ("profession",): "¿A qué te dedicas?", ("photo",): PHOTO_REQUEST,
}


_SLOT_QUESTIONS_CORTAS = {"profession": "¿Y a qué te dedicas?", "age": "¿Y cuántos años tienes?",
                          "is_single": "¿Y estás soltero?", "name": "¿Y cómo te llamas?"}


def slot_question(cal: dict) -> str | None:
    """Готовый вопрос по следующему слоту (имя и «холост ли» вместе, возраст и профессия
    вместе), если его сейчас можно задать. None — спрашивать нечего или не время. Лид ответил на
    часть пары — недостающая часть коротко: «¿Y a qué te dedicas?» (решение 2026-10-23)."""
    nxt = cal.get("siguiente")
    if not nxt or not cal.get("puede_preguntar"):
        return None
    if cal.get("ruta") == "servicio":
        # услуга: её вопросы, имя не спрашиваем (решение 2026-10-24)
        if nxt == "photo":
            return servicio.FOTOS
        tenemos = cal.get("tenemos") or {}
        falta = [s for s in ("is_single", "age", "profession")
                 if not (tenemos.get(s) is True if s == "is_single" else tenemos.get(s))]
        # один её вопрос за ход (в ответе модели остаётся только последний вопрос)
        for slot, q in (("is_single", servicio.P_SOLTERO), ("age", servicio.P_EDAD),
                        ("profession", servicio.P_PROFESION)):
            if slot in falta:
                return q
        return None
    if cal.get("pregunta_corta"):
        return _SLOT_QUESTIONS_CORTAS.get(nxt)
    pair = {"name": ("name", "is_single"), "is_single": ("name", "is_single"),
            "age": ("age", "profession"), "profession": ("age", "profession")}.get(nxt, (nxt,))
    tenemos = cal.get("tenemos") or {}
    missing = tuple(s for s in pair if not (tenemos.get(s) is True if s == "is_single" else tenemos.get(s)))
    return _SLOT_QUESTIONS.get(missing or (nxt,))


_SLOT_PAIR = {"name": ("name", "is_single"), "is_single": ("name", "is_single"),
              "age": ("age", "profession"), "profession": ("age", "profession")}


def slots_permitidos(cal: dict) -> frozenset:
    """О каких слотах сейчас можно спросить: следующий (с парой), если вопрос сейчас уместен.
    Слот, ответ на который уже есть, — нет («¿Cuántos años…?» лиду, назвавшему возраст)."""
    nxt = cal.get("siguiente")
    if not nxt or not cal.get("puede_preguntar"):
        return frozenset()
    tenemos = cal.get("tenemos") or {}
    return frozenset(s for s in _SLOT_PAIR.get(nxt, (nxt,))
                     if not (tenemos.get(s) is True if s == "is_single" else tenemos.get(s)))


def drop_out_of_order_slot_questions(bubbles: list[str], permitidos: frozenset) -> list[str]:
    """Вопрос по слоту не по порядку («¿te gustaría mandarme una foto tuya?», когда очередь
    возраста, а вопрос о возрасте только что остался без ответа) — убираем. Порядок: имя
    и «холост ли», возраст и профессия, фото (прогон 4, Д3)."""
    def wrong(sent):
        asked = {slot for slot in memory.SLOT_QUESTION_RE if memory.pregunta_slot(slot, sent)}
        return bool(asked) and not asked <= permitidos
    out = [_drop_sentences(b, wrong) for b in bubbles]
    out = [b for b in out if b.strip() and _words(b)]
    return out or bubbles


def paso_extra_ok(paso: dict, cal: dict) -> str | None:
    """Дополнительный шаг модели — только вопрос по слоту, который сейчас можно задать.
    Факт или другой вопрос «вдогонку» не берём."""
    texto = (paso or {}).get("texto") or ""
    if (paso or {}).get("tipo") != "pregunta" or "?" not in texto or not cal.get("puede_preguntar"):
        return None
    asked = {s for s in memory.SLOT_QUESTION_RE if memory.pregunta_slot(s, texto)}
    # только то, что сейчас можно спросить; про известное — нет (вместо него — вопрос кодом)
    return texto if asked and asked <= slots_permitidos(cal) else None


def add_slot_question(bubbles: list[str], question: str | None, user_text: str,
                      answered: set[str] | frozenset) -> list[str]:
    """Лид ответил на вопрос по слоту (или просто написал, ничего не спросив) — следующий
    ход сразу следующий вопрос по слоту: «me llamo Javier, sí soltero» → «¡Gracias, Javier! 😊
    ¿Cuántos años tienes y a qué te dedicas?». Если лид сам спросил — вопрос не обязателен."""
    if not question or any("?" in b for b in bubbles):
        return bubbles
    if "?" in (user_text or "") and not answered:
        return bubbles
    return bubbles + [question]


# «¿Te gustaría saber algo más sobre el evento?» — предложение рассказать, о чём лид не спрашивал.
_OFFER_MORE_RE = re.compile(r"¿\s*(?:te\s+gustar[ií]a|quieres|te\s+interesa)\s+(?:saber|conocer)\s+"
                            r"(?:algo\s+)?m[aá]s\b|"
                            # «¿Tienes alguna duda sobre el evento o necesitas ayuda para comprar tu
                            # boleto?» — вопрос-предложение, о чём лид не спрашивал (прогон 2026-10-22)
                            r"¿\s*tienes\s+(?:alguna\s+)?(?:otra\s+)?(?:duda|pregunta)|"
                            r"¿[^?]*\bnecesitas\s+ayuda\s+(?:para|con)\b", re.IGNORECASE)
_DANGLING_RE = re.compile(r"[,:;—–-]\s*$")


# «Es requisito para registrarte al evento.» — объяснение, зачем фото или данные (владелица: без него).
_REQUISITO_RE = re.compile(r"\brequisito\b|para\s+(?:tu\s+)?regist|para\s+completar\s+tu", re.IGNORECASE)


def drop_offer_more(bubbles: list[str]) -> list[str]:
    out = []
    for b in bubbles:
        # вопрос-предложение вырезаем от «¿» до «?», не задевая остальное («¡Gracias! 😊 ¿…?»)
        b = re.sub(r"\s*¿[^?¿]*\?", lambda m: "" if _OFFER_MORE_RE.search(m.group(0)) else m.group(0), b)
        b = _drop_sentences(b, lambda s: bool(_OFFER_MORE_RE.search(s) or _REQUISITO_RE.search(s)))
        out.append(b.strip())
    return [b for b in out if b and _words(b)]


def drop_dangling(bubbles: list[str]) -> list[str]:
    """Пузырь оборван на запятой («…emocionante. Volviendo al evento,»: вопрос модель унесла
    в paso_extra) — хвост после последнего законченного предложения убираем."""
    out = []
    for b in bubbles:
        if _DANGLING_RE.search(b):
            ends = [m.end() for m in re.finditer(r"[.!?]", b)]
            if ends:
                b = b[:ends[-1]]
            else:
                # «Jajaja, no lo vi, volviendo al evento,» → «Jajaja, no lo vi.»
                parts = [p for p in re.split(r"\s*,\s*", b.rstrip(" ,:;—–-")) if p.strip()]
                b = (", ".join(parts[:-1]) + ".") if len(parts) > 1 else ""
        if b.strip() and _words(b):
            out.append(b.strip())
    return out


_DATE_YEAR_RE = re.compile(rf"(\b\d{{1,2}}\s+de\s+(?:{memory._MONTHS}))\s+(?:de|del)\s+\d{{4}}\b",
                           re.IGNORECASE)


_END_TIME_Q_RE = re.compile(r"\btermina|\bacaba|hasta\s+qu[eé]\s+hora|cu[aá]nto\s+dura|"
                            r"a\s+qu[eé]\s+hora\s+(?:sale|se\s+acaba|cierra)", re.IGNORECASE)
_END_TIME_A_RE = re.compile(r"termin|acab|dura|cierr|hasta\s+(?:las|la|el)\b", re.IGNORECASE)


_CALL_RE = re.compile(r"videollamada|video\s*llamada|\bllamada\b|\bzoom\b|google\s+meet|"
                      r"te\s+llamo|platiquemos\s+por\s+tel", re.IGNORECASE)


def check_reply(bubbles: list[str], *, mem: dict, fichas: list[dict], lead: dict,
                user_text: str, dio_algo: bool = True,
                answered: set[str] | frozenset = frozenset(),
                pregunta_siguiente: str | None = None,
                permitidos: frozenset | None = None) -> tuple[list[str], str | None, list[str]]:
    """Проверки кодом. Возвращает (пузыри, причина silent или None, список правок)."""
    notes: list[str] = []
    settings, ya, cal = mem["settings"], mem["ya_hecho"], mem["calificacion"]
    # Дата лиду без года: «el 18 de noviembre», не «el 18 de noviembre de 2026».
    new = [_DATE_YEAR_RE.sub(r"\1", b) for b in bubbles]
    if new != bubbles:
        notes.append("убрала год из даты")
        bubbles = new
    text = "\n\n".join(bubbles)
    if _5500_RE.search(_TOKEN_RE.sub(" ", text)):
        return [], "в ответе 5,500", ["5500"]
    # агентство: никаких сумм, даже цены ивента (промпт агентства, ревью 2026-10-24)
    if suma_no_evento(text, None if mem.get("agencia") else settings) or (
            mem.get("agencia") and _EVENT_PRICE_TOKEN_RE.search(text)):
        return [], MONEY_REASON, ["money"]
    link = (settings.get("event_link") or "").strip()
    # ссылки из фичей, которые модель видела (сайт агентства), — тоже из базы
    ok_urls = {_norm_url(u) for f in fichas for u in _URL_RE.findall(f.get("contenido_es") or "")}
    for url in _URL_RE.findall(text):
        if not (link and _norm_url(url) == _norm_url(link)) and _norm_url(url) not in ok_urls:
            return [], f"ссылка не из базы: {url}", ["url"]
    if mem.get("agencia"):
        # ветка агентства: @ники — только из ФАКТОВ; обещания результата — нет (раунд 2026-10-24)
        ok_nicks = {n.lower() for f in fichas for n in _NICK_RE.findall(f.get("contenido_es") or "")}
        for nick in _NICK_RE.findall(text):
            if nick.lower() not in ok_nicks:
                return [], f"ник не из базы: {nick}", ["nick"]
        if _PROMESA_RE.search(text):
            return [], "обещание результата или гарантия", ["promesa"]
    if mem.get("modelo_agencia"):
        # режим model: дата («3 de diciembre») — только из фактов (решение владелицы 2026-10-26)
        # источники даты: факты и то, что сказал сам лид (он мог назвать «el 28 de octubre»)
        fuentes_txt = antirepeticion.normalizar(" ".join([f.get("contenido_es") or "" for f in fichas]
                                                         + [user_text or ""] + list(mem.get("lead_texts") or [])))
        for fecha in _FECHA_MES_RE.findall(text):
            if antirepeticion.normalizar(fecha) not in fuentes_txt:
                return [], f"fecha sin fuente: {fecha}", ["fecha"]
    # Числа — только из подтверждённой базы, карточки ивента и профиля лида (возраст).
    # Прошлые ответы бота и сообщения лида источником не считаются (решение 2026-10-22).
    extra = set(numbers_in(text)) - allowed_numbers(fichas, settings, lead, [])
    # Возраст лида можно повторить как «45 años» — но не как «30 mujeres» (ревью 2026-10-22).
    own = {str(lead.get(k)) for k in ("age",) if lead.get(k)} | numbers_in(user_text)
    extra = {n for n in extra if not (n in own and re.search(rf"(?<!\d){re.escape(n)}\s+a[ñn]os", text))}
    if extra:
        return [], f"числа без источника: {sorted(extra)}", ["numbers"]

    # Ссылка на билет: только на вопрос о покупке, только в этапе venta, без повтора.
    def has_link(b):
        return "[event_link]" in b or bool(link and _norm_url(link) in b.lower())
    if any(has_link(b) for b in bubbles):
        reason = None
        if mem.get("pago_en_evento"):
            pass                 # «¿puedo pagar en el evento?» — ответ со ссылкой на страницу билета
        elif not (mem.get("compra_pendiente") or wants_to_buy(
                user_text, mem.get("ultimo_mensaje_anna"), (mem.get("lead_texts") or [])[:-1])):
            reason = "лид не спрашивал, как купить"
        elif cal["etapa"] == "calificacion":
            reason = "этап calificacion"
        elif ya.get("enlace_enviado") and not _LINK_REQUEST_RE.search(user_text or ""):
            reason = "ссылка уже отправлена"
        if reason:
            # убираем только предложение со ссылкой, остальной текст пузыря сохраняем
            bubbles = [_drop_sentences(b, has_link) if has_link(b) else b for b in bubbles]
            bubbles = [b for b in bubbles if b and not has_link(b)]
            notes.append(f"убрала ссылку ({reason})")
    # Цена услуги — в этапе venta или на прямой вопрос о цене (вопрос лида не ждёт слотов).
    if cal["etapa"] == "calificacion" and cal["ruta"] == "servicio" \
            and not ai._is_price_question(user_text):
        new = [_drop_sentences(b, lambda s: bool(_SERVICE_PRICE_RE.search(s))) for b in bubbles]
        if new != bubbles:
            notes.append("убрала цену услуги (этап calificacion)")
            bubbles = new
    # Повторная презентация и приветствие посреди разговора.
    if ya.get("presentacion"):
        new = [_INTRO_RE.sub("", b) for b in bubbles]
        if mem.get("regreso") is None:
            new = [_HOLA_START_RE.sub("", b, count=1) for b in new]
        if new != bubbles:
            notes.append("убрала повторную презентацию")
            bubbles = new
    # Режим model ветки агентства (живой прогон 2026-10-26): шаги анкеты, вопросы и благодарности
    # ведёт модель по истории — слотовая логика ветки ивента её ответ ломала («Hola» без вопроса,
    # анкета из одного «¿eres soltero?», после данных «Te platico…» вместо просьбы о фото).
    if not mem.get("modelo_agencia"):
        # Факт без вопроса лида убираем; на его место — следующий вопрос по слоту, если он нужен.
        # Если от ответа ничего не остаётся — оставляем как есть: ложное молчание хуже.
        trimmed = drop_unasked_facts(bubbles, user_text, mem)
        if permitidos is not None:
            # вопросы не по очереди и про уже известное — до добавления вопроса кодом
            new = drop_out_of_order_slot_questions(trimmed, permitidos)
            if new != trimmed:
                notes.append("убрала вопрос по слоту не по порядку")
                trimmed = new
        new = add_slot_question(trimmed, pregunta_siguiente, user_text, answered)
        if not new:
            notes.append("факт без вопроса лида оставлен: без него ответ пустой")
        else:
            if trimmed != bubbles:
                notes.append("убрала факт без вопроса лида")
            if new != trimmed:
                notes.append("добавила вопрос по следующему слоту")
            bubbles = new
        new = drop_repeated_slot_question(bubbles, mem.get("ultimo_mensaje_anna"), answered)
        if new != bubbles:
            notes.append("убрала повтор вопроса по слоту")
            bubbles = new
        if not dio_algo:
            new = drop_unearned_thanks(bubbles)
            if new != bubbles:
                notes.append("убрала «Gracias» без повода")
                bubbles = new
        new = purchase_before_photo(bubbles, mem, user_text)
        if new != bubbles:
            notes.append("покупка до фото: ответ по сути и просьба фото без объяснений")
            bubbles = new
    new = whole_price(bubbles, settings)
    if new != bubbles:
        notes.append("цена целой мыслью")
        bubbles = new
    new = drop_dangling(drop_offer_more(bubbles))
    if new != bubbles and new:
        notes.append("убрала оборванную фразу или предложение рассказать ещё")
        bubbles = new
    name = lead.get("name") or ai._plausible_name(lead.get("whatsapp_name"))
    bubbles = strip_name_start(bubbles, name)
    styled = clean_style(bubbles)
    if styled != bubbles:
        notes.append("убрала зачин/фразу/сленг")
        bubbles = styled
    bubbles = drop_repeated_reaction(bubbles, mem.get("inicios_recientes") or [])
    # Воронка ивента без видеозвонка (решение владелицы 2026-10-23): фразы про звонок убираем.
    if cal.get("ruta") == "evento":
        new = [_drop_sentences(b, lambda x: bool(_CALL_RE.search(x))) for b in bubbles]
        new = [b for b in new if b.strip() and _words(b)]
        if new and new != bubbles:
            notes.append("убрала предложение созвониться (воронка ивента)")
            # висящий хвост вырезанного приглашения («¿Te gustaría?») — тоже убираем (2026-10-26)
            cola = [_drop_sentences(b, lambda x: "?" in x and len(_words(x)) <= 3) for b in new]
            cola = [b for b in cola if b.strip() and _words(b)]
            bubbles = cola or new
    # Эмодзи утверждённой фразы темы ивента (🎃) в лимит не считаются (решение 2026-10-23).
    theme = (settings.get("event_theme_phrase") or "").strip()
    hold = "\u0000THEME\u0000"
    if theme:
        bubbles = [b.replace(theme, hold) for b in bubbles]
    bubbles = keep_last_question(keep_emojis(bubbles))
    if theme:
        bubbles = [b.replace(hold, theme) for b in bubbles]
    # после удаления лишних вопросов могла остаться подводка «Volviendo al evento,» (прогон 6)
    new = drop_dangling(bubbles)
    if new and new != bubbles:
        notes.append("убрала оборванную фразу")
        bubbles = new
    bubbles = [_capitalize(b) for b in (b.strip() for b in bubbles) if b]
    if len(bubbles) > MAX_BUBBLES:
        bubbles = bubbles[:MAX_BUBBLES]
    if not bubbles:
        return [], "после проверок ответ пустой", notes
    return bubbles, None, notes


VERIFY_SYSTEM = (
    "Eres un verificador. Recibes la RESPUESTA de una asesora a un cliente y las FUENTES "
    "permitidas (fichas confirmadas y el evento actual). Busca en la RESPUESTA las "
    "afirmaciones de hecho sobre el evento, la agencia, el servicio, precios, pagos, fechas, "
    "horarios, lugares, cantidades, condiciones o promesas al cliente. Para cada una, copia "
    "la frase de FUENTES que la respalda: vale si lo dice con otras palabras o es una "
    "consecuencia directa. Si ninguna la respalda, respaldo = null. Lo que dijo el cliente o "
    "lo que se dijo antes en la conversación NO respalda nada sobre el evento o la agencia. "
    "NO son afirmaciones y no las listes: preguntas, pedidos al cliente (nombre, edad, "
    "profesión, foto), agradecimientos, saludos, reacciones, empatía, bromas o comentarios "
    "personales de la asesora sin datos, y lo que el cliente contó de sí mismo. Los tokens "
    "entre corchetes como [event_price_nonmember] son valores de las fuentes. "
    'Responde SOLO JSON: {"afirmaciones": [{"texto": "...", "respaldo": "cita" o null}]}.'
)

# Ветка агентства (раунд 2026-10-24): верификатор ещё и проверяет, ответ ли это на вопрос лида и
# на все ли вопросы, на которые есть данные в фичах.
VERIFY_AGENCIA = (
    " ADEMÁS: recibes PREGUNTA_DEL_CLIENTE. Lista cada pregunta distinta que hace el cliente en "
    "preguntas: para cada una, hay_dato = true si alguna frase de FUENTES la responde, y "
    "respondida = true si la RESPUESTA la responde con ese dato. evasiva = true si la RESPUESTA no "
    "responde lo que se preguntó y habla de otra cosa (por ejemplo, contesta con una frase general "
    "sobre el servicio a una pregunta concreta). Saludos, agradecimientos, «ok» y emojis del "
    "cliente no son preguntas. "
    'Responde SOLO JSON: {"afirmaciones": [...], "preguntas": [{"texto": "...", "hay_dato": true, '
    '"respondida": true}], "evasiva": false}.'
)

# Пустая отписка вместо ответа («No puedo decirte…») — данных нет: молча Ане, как falta_dato.
_NO_DATA_RE = re.compile(
    r"no\s+(?:puedo\s+(?:decirte|darte)|te\s+puedo\s+(?:decir|dar)|tengo\s+(?:ese\s+dato|esa\s+informaci[oó]n|"
    r"el\s+dato)|s[eé]\s+(?:cu[aá]nt|exactamente))", re.IGNORECASE)
_THANKS_RE = re.compile(r"^\W*(?:gracias|muchas\s+gracias|mil\s+gracias|hola|jaja)", re.IGNORECASE)
# Отрицание меняет смысл: «No incluye botanas» не подтверждается фразой «Incluye … botanas».
# «solo/únicamente» не считаем отрицанием: «Solo trabajamos con hombres solteros» ≈ «Aceptamos
# hombres solteros» (повторное ревью 2026-10-22). Отрицание сравниваем по частям фразы.
_NEG_RE = re.compile(r"\b(?:no|ni|nunca|sin|ning[uú]n[oa]?|tampoco|jam[aá]s|nada|nadie)\b",
                     re.IGNORECASE)
# Темы, где старый бот и модель выдумывали (оплата, что входит, скидки, время, люди):
# каждое такое предложение ответа код сверяет сам, даже если модель-сверщик его не назвала
# (code-review 2026-10-22: сверщик fail-open — пустой список пропускал всё).
_HARD_FACT_RES = [re.compile(p, re.IGNORECASE) for p in (
    r"\befectivo\b", r"\boxxo\b", r"\bwalmart\b", r"transferencia", r"dep[oó]sito", r"\btarjeta",
    r"meses\s+sin\s+intereses", r"\bpag(?:o|ar|as|a)\b", r"\bgratis\b|\bgratuit", r"descuento",
    r"promoci[oó]n", r"reembolso|devoluci[oó]n", r"\bno\s+(?:se\s+)?inclu",
    r"\bcena\b", r"barra\s+libre", r"alcoh[oó]l", r"estacionamiento|\bvalet\b",
    rf"(?:\d[\d,.]*|\b(?:{'|'.join(_WORD_NUMS)}))\s+(?:de\s+)?(?:mujeres|hombres|personas|chicas|"
    r"invitad[oa]s|asistentes)",
    r"\btermina\b|\bacaba\b|hasta\s+las\b|medianoche", r"garant[ií]a", r"\bcupo\b|\blugares\b")]


# Фраза касается агентства, ивента или услуги (или в ней число/токен). Личная реплика вроде
# «no le voy a ningún equipo» — не утверждение о нас, даже если сверщик её занёс (прогон 5, Д3).
_DOMAIN_RE = re.compile(
    r"\d|\[[a-z_]+\]|evento|agencia|servicio|boleto|precio|cuest|costo|mxn|usd|d[oó]lar|\bpag|"
    r"mujer|chica|hombre|persona|gente|pareja|matchmak|\bcita|noche|fiesta|polanco|cdmx|lugar|"
    r"\bhora|fecha|inclu|bebida|botana|comida|cena|disfra|m[aá]scara|halloween|video|foto|llamada|"
    r"garant|segur|selecci|contrato|reembolso|regist|p[aá]gina|correo|organiz|asist|invitad|"
    r"slavic|eslav|rusa|ucrania|bielorrus|nosotr|aqu[ií]\s+nos|entrada|parking|valet|estaciona|"
    r"descuent|promoci|gratis|cupo|reserv|apart|vestimenta|\bropa\b|c[oó]digo|\btraje|jeans|"
    r"\btarde\b|llegar", re.IGNORECASE)
# Личная реплика Анны («no le voy a ningún equipo», «me gusta ver los partidos»): из списка
# сверщика её не проверяем, если в ней нет темы агентства, ивента, цен и людей.
_PERSONAL_RE = re.compile(r"\b(?:me|mi|yo|disfruto|prefiero|creo|pienso|le\s+voy|vi|veo|s[eé]|"
                          r"estoy|suelo|jaja\w*|seguro\s+(?:estuvo|fue|est[aá]))\b", re.IGNORECASE)


def _words(text: str) -> set[str]:
    t = (text or "").lower().translate(str.maketrans("áéíóúü", "aeiouu"))
    return {w for w in re.findall(r"[a-zñ]+", t) if len(w) >= 4}


def _stems(text: str) -> set[str]:
    return {w[:4] for w in _words(text)}


def _neg(text: str) -> bool:
    return bool(_NEG_RE.search(text or ""))


def _fits(claim: str, sent: str, min_overlap: float) -> bool:
    """Одно предложение источника подтверждает утверждение: все числа (суммы, даты, время)
    есть в этом предложении точно, отрицание совпадает, значимых слов ≥ min_overlap."""
    words = _stems(claim)       # основы: «compra» ≈ «comprar», «incluidas» ≈ «incluye»
    if not numbers_in(claim) <= numbers_in(sent) or _neg(claim) != _neg(sent):
        return False
    return not words or len(words & _stems(sent)) >= min_overlap * len(words)


class Src(str):
    """Предложение источника с типом записи (event/service/…): тема «N mujeres» из записи
    услуги не подтверждает «N mujeres al evento» (ревью 2026-10-22)."""
    tipo: str = ""


def _src(text: str, tipo: str) -> Src:
    s = Src(text)
    s.tipo = tipo or ""
    return s


_CLAIM_EVENT_RE = re.compile(r"evento|boleto|\bnoche\b|fiesta|asist|\bvan\b", re.IGNORECASE)
_CLAIM_SERVICE_RE = re.compile(r"servicio|selecci|te\s+presento|agencia|trabajo\s+con", re.IGNORECASE)
_PEOPLE_COUNT_RE = re.compile(
    rf"(?:\d[\d,.]*|\b(?:{'|'.join(_WORD_NUMS)}))\s+(?:de\s+)?(?:mujeres|hombres|personas|chicas|"
    r"invitad[oa]s|asistentes)", re.IGNORECASE)


def _rec_topic(rec: dict) -> str:
    """Тема записи: service (услуга, тариф) или event; по id, а не по tipo — service_pitch
    имеет tipo base_script, а говорит об услуге."""
    rid, tipo = rec.get("id") or "", rec.get("tipo") or ""
    if tipo in ("service", "tariff") or rid.startswith(("service", "tariff", "obj_service",
                                                         "greeting_service")):
        return "service"
    if tipo == "event" or rid.startswith(("event", "obj_event", "greeting_event")):
        return "event"
    return tipo


def _same_topic(claim: str, src: str) -> bool:
    tipo = getattr(src, "tipo", "") or ""
    if _CLAIM_EVENT_RE.search(claim) and tipo.startswith("service"):
        return False
    if _CLAIM_SERVICE_RE.search(claim) and tipo == "event":
        return False
    return True


def _fits_num(claim: str, sent: str, min_overlap: float) -> bool:
    """Утверждение с числом: одно предложение источника — числа точно, пары «число + слово»,
    тема и отрицание вместе, без склейки двух фраз («evento número 30» + «3,000 mujeres» ≠
    «Van 30 mujeres al evento»). Слова — значимые основы (без «ahora», «pero»…)."""
    if not numbers_in(claim) <= numbers_in(sent) or _neg(claim) != _neg(sent):
        return False
    if not num_pairs(claim) <= num_pairs(sent) or not _same_topic(claim, sent):
        return False
    words = _content_stems(claim)
    return not words or len(words & _stems(sent)) >= min_overlap * len(words)


def claim_supported(claim: str, sources: list[str], respaldo: str | None = None) -> bool:
    """Код решает, подтверждено ли утверждение; источники — отдельные ПРЕДЛОЖЕНИЯ
    подтверждённых фич и карточки ивента (не запись целиком: «No …» в одной фразе записи
    не должно подтверждать отрицание в другой).

    1. Одно предложение: числа точно, отрицание совпадает, ≥ 80 % слов.
    2. Склейка двух предложений («más de 3,000 mujeres eslavas que buscan pareja»): только
       без отрицания; если есть числа — одно из двух само подтверждает числа и половину слов.
    3. Цитата модели, если она реально есть в источниках: тем же предложением числа и
       отрицание как в п. 1, слов ≥ 50 % (пересказ «No es obligatorio ir disfrazado»).
    """
    if numbers_in(claim):
        if any(_fits_num(claim, sent, 0.6) for sent in sources):
            return True
        if respaldo and _stems(respaldo):
            return any(len(_stems(respaldo) & _stems(sent)) >= 0.8 * min(len(_stems(respaldo)),
                                                                          len(_stems(sent)) or 1)
                       and _fits_num(claim, sent, 0.5) for sent in sources)
        return False
    if any(_fits(claim, sent, 0.8) for sent in sources):
        return True
    words = _stems(claim)
    if words and not _neg(claim):
        plain = [w & words for w in (_stems(x) for x in sources if not _neg(x))]
        plain = sorted(plain, key=len, reverse=True)[:6]
        anchors = ([_stems(x) & words for x in sources if _fits(claim, x, 0.5)]
                   if numbers_in(claim) else plain)
        if any(len(a | b) >= 0.8 * len(words) for a in anchors for b in plain):
            return True
    if respaldo and _stems(respaldo):
        for sent in sources:
            if len(_stems(respaldo) & _stems(sent)) >= 0.8 * min(len(_stems(respaldo)),
                                                                   len(_stems(sent)) or 1):
                if _fits(claim, sent, 0.5):
                    return True
    return False


def _clauses(text: str) -> list[str]:
    """Части фразы: по , ; : и « y »."""
    return [c for c in re.split(r"[,;:]\s*|\s+y\s+", text or "") if c.strip()]


def hard_fact_supported(sent: str, sources: list[str]) -> bool:
    """Каждая часть ответа с «опасной» темой подтверждается отдельно: «El boleto cuesta
    6,000 MXN y se paga en la página» — цена и оплата из разных фраз базы."""
    for part in _clauses(sent) if len(_clauses(sent)) > 1 else [sent]:
        if any(rx.search(part) for rx in _HARD_FACT_RES) and not _hard_part_supported(part, sources):
            return False
    return True


def _hard_part_supported(sent: str, sources: list[str]) -> bool:
    """Предложение на «опасную» тему: в одном предложении источника есть те же темы,
    числа, то же отрицание и хотя бы четверть основ слов («Puedes pagar en la página del
    evento» ← «El pago se hace en la página…»). Выдумку отсекает тема: «efectivo», «OXXO»,
    «cena», «valet» в подтверждённой базе нет ни в одном предложении."""
    topics = [rx for rx in _HARD_FACT_RES if rx.search(sent)]
    stems = _stems(sent)
    for src in sources:
        if all(rx.search(src) for rx in topics) and numbers_in(sent) <= numbers_in(src) \
                and num_pairs(sent) <= num_pairs(src) and _same_topic(sent, src) \
                and _neg(sent) == _neg(src) and len(stems & _stems(src)) * 4 >= len(stems):
            return True
    if _PEOPLE_COUNT_RE.search(sent):
        return False        # «N mujeres/personas» — только одним предложением, без склейки
    if not any(all(rx.search(src) for rx in topics) for src in sources):
        return False        # темы («estacionamiento», «tarjeta») нет ни в одной фразе базы
    return claim_supported(sent, sources)


def fact_sources(recs: list[dict], card: dict | None, settings: dict) -> list[str]:
    """Источники фактов — предложения ТОЛЬКО подтверждённых записей базы (knowledge.usable)
    и карточки ивента. Прошлые ответы бота и слова лида — никогда: у старых лидов там выдумки
    legacy («puedes pagar en OXXO», «30 mujeres») — решение владелицы 2026-10-22."""
    out: list[str] = []
    for r in recs:
        txt = r.get("contenido_es") or ""
        tipo = _rec_topic(r)
        for variant in (txt, render_tokens(txt, settings)) if txt else ():
            for sent in (x for part in variant.split("\n") for x in _sentences(part)):
                out.append(_src(sent, tipo))
                # части фразы: «…puedes venir disfrazado y, si no tienes disfraz, …» — отрицание
                # второй части не должно мешать подтвердить первую (повторное ревью 2026-10-22)
                out += [_src(c.strip(), tipo) for c in _clauses(sent) if c.strip() != sent and _stems(c)]
    if card:
        out += [_src(render_tokens(f"{k}: {v}", settings), "event") for k, v in card.items()
                if k != "valores"]
        out += [_src(f"{k}: {v}", "event") for k, v in (card.get("valores") or {}).items()]
        if (card.get("valores") or {}).get("event_date"):
            out.append(_src(sender._fmt_date_es(card["valores"]["event_date"]), "event"))
        # Одна фраза со всей карточкой: «El evento Slavic-Latino Connect Night será el 18 de
        # noviembre en Polanco» подтверждается целиком (смоук 2026-10-22).
        out.append(_src(render_tokens(
            f"El evento {card.get('nombre', '')} es y será el {card.get('dia', '')} "
            f"{card.get('fecha', '')}, empieza a las {card.get('inicio', '')}, en "
            f"{card.get('lugar', '')}; cuesta {card.get('precio', '')}.", settings), "event"))
    return out


# Пересказ разговора — не факт об ивенте: «La última vez platicamos del evento …» (смоук).
_RECAP_RE = re.compile(r"^\W*(?:la\s+)?[uú]ltima\s+vez\s+(?:que\s+)?(?:platicamos|hablamos|"
                       r"me\s+escribiste|nos\s+escribimos)\s*(?:de|del|sobre)?\s*", re.IGNORECASE)
# Служебные основы без фактов: «pero puedes hacerlo si quieres» — фактов нет.
_STOP_STEMS = {"pero", "pued", "hace", "quie", "tamb", "aqui", "ahor", "algo", "esto", "esta",
               "este", "como", "para", "todo", "toda", "bien", "clar", "much", "poco", "podr",
               "tien", "teng", "siem", "cada", "otra", "otro", "mism", "dond", "cuan", "porq",
               "verd", "cier", "segu", "rato", "tant", "quis"}


def _content_stems(text: str) -> set[str]:
    return _stems(text) - _STOP_STEMS


def _fact_sentences(text: str, name: str | None = None) -> list[str]:
    """Предложения-утверждения: без вопросов, без вводного «Gracias…/Hola…/Jaja…», без
    пересказа разговора и без имени лида («No es obligatorio ir disfrazado, Carlos.»)."""
    out = []
    for part in (text or "").split("\n"):
        for sent in _sentences(part):
            if name:
                sent = re.sub(rf",?\s*\b{re.escape(name)}\b", "", sent, flags=re.IGNORECASE)
            sent = _RECAP_RE.sub("", sent)
            sent = _GRACIAS_START_RE.sub("", sent).strip() if _THANKS_RE.match(sent) else sent
            sent = re.sub(r"^\W*(?:hola|jaja\w*)\b[^.!?]*[.!?,]+\s*", "", sent, flags=re.IGNORECASE)
            # «Incluye cena para 30 personas, ¿te late?» — утверждение с хвостом-вопросом
            sent = re.sub(r"[,;:\s]*¿[^?]*\?\s*$", "", sent).strip()
            if sent and not sent.endswith("?") and _content_stems(sent):
                out.append(sent)
    return out


def sentence_supported(sent: str, sources: list[str], respaldo: str | None = None) -> bool:
    """Целиком или по частям: «No es obligatorio ir disfrazado, pero puedes hacerlo si
    quieres» — вторая часть фактов не содержит."""
    if claim_supported(sent, sources, respaldo):
        return True
    clauses = _clauses(sent)
    parts = [c for c in clauses if _content_stems(c)]
    return len(clauses) > 1 and bool(parts) and all(claim_supported(c, sources, respaldo) for c in parts)


def drop_claims(bubbles: list[str], claims: list[str]) -> list[str]:
    """Убрать из ответа фразы с утверждениями без источника; пустые пузыри — тоже."""
    def norm(t):
        return re.sub(r"\s+", " ", _EMOJI_RE.sub("", t or "")).strip(" .!¡¿?").lower()
    bad = [norm(c.split(" (вопрос да/нет")[0]) for c in claims]
    bad = [b for b in bad if b]

    def is_bad(sent):
        # «Sí, Pedro, ya me dijiste…» против «Sí, ya me dijiste…»: вставленное имя — та же фраза
        n = norm(sent)
        return bool(n) and any(b in n or n in b or _fits(b, n, 0.8) for b in bad)
    out = [_drop_sentences(b, is_bad) for b in bubbles]
    return [b for b in out if b.strip() and _words(b) and not is_bad(b)]


def con_sustancia(bubbles: list[str], user_text: str) -> bool:
    """Остаток ответа можно отправить: лид спросил — есть фраза по сути (не «Gracias» и не
    вопрос по слоту); лид дал данные — достаточно чего угодно."""
    if not bubbles:
        return False
    if not has_question(user_text):
        return True
    for b in bubbles:
        for sent in _sentences(b):
            if "?" in sent or _THANKS_RE.match(sent) and len(_words(sent)) <= 3:
                continue
            if len(_words(sent)) >= 2 or _TOKEN_RE.search(sent) or re.search(r"\d", sent):
                return True
    return False


async def verify_claims(bubbles: list[str], recs: list[dict], card: dict | None,
                        lead_texts: list[str], cost: Cost,
                        settings: dict | None = None, name: str | None = None,
                        pregunta: str | None = None, extra_out: dict | None = None) -> list[str]:
    """Утверждения ответа без источника (список пуст — всё подтверждено). pregunta — ветка
    агентства: верификатор ещё оценивает полноту и уклончивость, результат в extra_out."""
    contenidos = [r.get("contenido_es") for r in recs if r.get("contenido_es")]
    payload = {
        "RESPUESTA": bubbles,
        "FUENTES": {"evento_actual": card, "fichas": contenidos},
        "LO_QUE_DIJO_EL_CLIENTE": lead_texts[-15:],
    }
    system = VERIFY_SYSTEM
    if pregunta is not None:
        payload["PREGUNTA_DEL_CLIENTE"] = pregunta
        texto_f = " ".join(contenidos)
        payload["PERMITIDOS"] = {"nicks": sorted(set(_NICK_RE.findall(texto_f))),
                                 "enlaces": sorted(set(_URL_RE.findall(texto_f)))}
        system = VERIFY_SYSTEM + VERIFY_AGENCIA
    out = await _chat_robust(CHECK_MODEL, CHECK_FALLBACK_MODEL, system, payload, cost,
                             max_tokens=600, temperature=0)
    if extra_out is not None:
        extra_out["preguntas"] = [p for p in (out.get("preguntas") or []) if isinstance(p, dict)]
        extra_out["evasiva"] = bool(out.get("evasiva"))
    items = out.get("afirmaciones")
    if items is None:                       # старый формат ответа
        items = [{"texto": c, "respaldo": None} for c in out.get("sin_fuente") or []]
    sources = fact_sources(recs, card, settings or {})
    claims: list[str] = []
    for it in items:
        it = it if isinstance(it, dict) else {"texto": it, "respaldo": None}
        for sent in _fact_sentences(str(it.get("texto") or ""), name):
            # без темы агентства и ивента пропускаем только личную реплику Анны; остальное
            # (в т.ч. с respaldo=null) сверяем (ревью 2026-10-22)
            if not (_DOMAIN_RE.search(sent) or any(rx.search(sent) for rx in _HARD_FACT_RES)) \
                    and _PERSONAL_RE.search(sent):
                continue
            if not sentence_supported(sent, sources, it.get("respaldo")) and sent not in claims:
                claims.append(sent)
    # Страховка кодом: «опасные» темы проверяем сами, независимо от списка модели.
    for b in bubbles:
        for sent in _fact_sentences(b, name):
            if any(rx.search(sent) for rx in _HARD_FACT_RES) and \
                    not hard_fact_supported(sent, sources) and sent not in claims:
                claims.append(sent)
    return claims


# Вопрос да/нет лида и короткий ответ «¡Sí!» / «Claro» / «No.» (ревью 2026-10-22): само «Sí»
# сверке нечего сравнивать, поэтому проверяем утверждение «вопрос лида + ответ».
_YESNO_START_RE = re.compile(r"^\W*(s[ií]|claro|por\s+supuesto|desde\s+luego|no)\b", re.IGNORECASE)
_WH_QUESTION_RE = re.compile(r"^\W*(?:y\s+)?(?:qu[eé]|cu[aá]l|cu[aá]nt|c[oó]mo|d[oó]nde|cu[aá]ndo|"
                             r"qui[eé]n|por\s*qu[eé]|a\s+qu[eé]|de\s+qu[eé]|hasta\s+qu[eé])", re.IGNORECASE)


def yes_no_claim(user_text: str, bubbles: list[str]) -> str | None:
    """Утверждение из вопроса да/нет лида и короткого ответа («¿Hay estacionamiento?» +
    «Sí, hay.» → «Sí hay estacionamiento»). None — не тот случай."""
    if not bubbles:
        return None
    first = (_sentences(bubbles[0]) or [""])[0]
    m = _YESNO_START_RE.match(first)
    if not m or len(_content_stems(first[m.end():])) > 1:
        return None
    for q in _QUESTION_SENT_RE.findall(user_text or ""):
        body = q.strip(" ¿?¡!.,")
        if not body or _WH_QUESTION_RE.match(body):
            continue
        if any(rx.search(body) for rx in _HARD_FACT_RES) or _DOMAIN_RE.search(body):
            negative = m.group(1).lower() == "no"
            return ("No " if negative and not _neg(body) else "") + body
    return None


def promesa_de_anya(claims: list[str], historial: list[dict]) -> bool:
    """Неподтверждённое утверждение повторяет то, что Аня писала вручную, — решает она
    (policy_anya_promise): бот не подтверждает и не отрицает."""
    anya = [m.get("texto") or "" for m in historial or [] if m.get("autor") == "anya_manual"]
    return any(len(_words(c) & _words(a)) >= 0.5 * max(1, len(_words(c)))
               for c in claims for a in anya)


# ───────────────────────── сводка памяти ─────────────────────────

SUMMARY_SYSTEM = (
    "Resume la parte antigua de una conversación de WhatsApp entre un cliente (lead) y Anna "
    "(asesora de una agencia de matchmaking). Escribe en español, máximo 120 palabras, en "
    "viñetas: qué contó el cliente de sí mismo (solo lo que él escribió, autor lead); qué "
    "preguntó; qué le prometió Anna escribiendo a mano (autor anya_manual); sus objeciones; en "
    "qué quedaron. No copies datos sobre el evento, precios, pagos o la agencia que dijo el bot "
    "(autor anna_bot): pueden tener errores. Si hay resumen_anterior, intégralo con los mensajes "
    "nuevos sin perder lo que contó el cliente. SOLO lo que está en los mensajes, sin "
    "suposiciones. Responde JSON: {\"resumen\": \"...\"}."
)
SUMMARY_LAG = 20
# Сводка, которую не удалось записать в БД (008 не применена, сбой): держим в памяти процесса,
# чтобы не пересчитывать её на каждом ответе (code-review 2026-10-22).
_summary_cache: dict[str, tuple[str, int]] = {}


async def maybe_refresh_summary(lead: dict, mem: dict, cost: Cost, force: bool = False) -> None:
    """Сводка всего, что старше окна в 40 сообщений, если её нет или она отстала на 20+.
    Накопительная: прошлая сводка + новые сообщения, ранние факты о лиде не теряются."""
    prior = mem["prior"]
    older = prior[:-memory.WINDOW]
    phone = lead.get("phone")
    if not older or not phone:
        return
    cached = _summary_cache.get(phone)
    if cached and cached[1] > int(lead.get("memoria_mensajes") or 0):
        lead["memoria_resumen"], lead["memoria_mensajes"] = cached
        mem["resumen"] = cached[0]
    covered = int(lead.get("memoria_mensajes") or 0)
    if not force and lead.get("memoria_resumen") and len(older) - covered < SUMMARY_LAG:
        return
    previo = lead.get("memoria_resumen") if 0 < covered <= len(older) else None
    nuevos = older[covered:] if previo else older
    lines = [{"fecha": memory.fecha(m["created_at"]) if isinstance(m.get("created_at"), datetime)
              else None, "autor": memory.autor(m), "texto": m.get("text") or ""}
             for m in nuevos[-400:]]
    payload = {"resumen_anterior": previo, "mensajes": lines}
    out = await _chat(SUMMARY_MODEL, SUMMARY_SYSTEM, payload, cost, max_tokens=400, temperature=0)
    resumen = (out.get("resumen") or "").strip()
    if not resumen:
        return
    last_id = older[-1].get("id")
    try:
        await db.update_memory_summary(phone, resumen, last_id, len(older))
        _summary_cache.pop(phone, None)
    except Exception as e:
        logger.exception("rag: не сохранила сводку памяти [%s]", phone)
        if phone not in _summary_cache:
            await _tech_alert(f"сводка памяти не записалась (миграция 008?): {e!r}", phone)
        _summary_cache[phone] = (resumen, len(older))
    lead["memoria_resumen"] = resumen
    lead["memoria_mensajes"] = len(older)
    mem["resumen"] = resumen


async def refresh_stale_summaries(limit: int = 5, quiet_hours: int = 6) -> int:
    """Планировщик: лиды, которые молчат > quiet_hours и чья сводка отстала. Возвращает число."""
    try:
        phones = await db.leads_needing_summary(memory.WINDOW + SUMMARY_LAG, quiet_hours, limit)
    except Exception:
        logger.exception("rag: не нашла лидов для сводки (миграция 008 применена?)")
        return 0
    done = 0
    for phone in phones:
        cost = Cost()
        try:
            lead = await db.get_lead_by_phone(phone) or {"phone": phone}
            mem = await memory.build(lead, "")
            await maybe_refresh_summary(lead, mem, cost)
            done += 1
        except Exception:
            logger.exception("rag: сводка памяти упала [%s]", phone)
        finally:
            await _record_daily_cost(cost)
    return done


# ───────────────────────── ответ ─────────────────────────

def _result(messages: list[str], action: str = "respond", **extra) -> dict:
    base = {"messages": messages, "funnel_stage": None, "action": action, "extracted": {},
            "needs_escalation": action in ("escalate", "silent"), "used_scenario_id": None,
            "send_event_photo": False, "send_event_video": False,
            "proposed_videocall_at": None}
    base.update(extra)
    return base


async def _attach_media_captions(result: dict, lead: dict) -> None:
    """Подписи к видео и фото ивента (только если медиа реально уйдёт), в общем лимите
    эмодзи на ход вместе с текстом."""
    text = result["messages"] + (result.get("after_media") or [])
    if result.get("send_event_video"):
        await ai._maybe_announce_event_video(result, None, lead)
        if result.get("video_caption"):
            result["video_caption"] = _caption_within_budget(VIDEO_CAPTION, text)
    if result.get("send_event_photo"):
        await ai._maybe_announce_event_photo(result, None, lead)
        if result.get("photo_caption"):
            result["photo_caption"] = _caption_within_budget(
                PHOTO_CAPTION, text + [result.get("video_caption") or ""])


def _caption_within_budget(caption: str, bubbles: list[str]) -> str:
    """Подпись, которую добавляет код, тоже в лимите эмодзи на ответ."""
    if emoji_count(bubbles) + emoji_count([caption]) <= MAX_EMOJI_TOTAL:
        return caption
    return re.sub(r"\s{2,}", " ", _EMOJI_RE.sub("", caption)).strip()


async def _tech_alert(text: str, phone: str | None) -> None:
    """Техалерт в Telegram; его сбой ответ не роняет."""
    try:
        import escalation
        await escalation.notify_error("ai_conversation.generate_reply", text, phone)
    except Exception:
        logger.exception("rag: техалерт не ушёл")


async def unrendered_tokens(bubbles: list[str]) -> str | None:
    """Что не подставится при отправке: пузырь выпал (пустая настройка) или остался
    служебный текст ([токен]). None — всё подставилось."""
    rendered = await sender.render_bubbles(bubbles, None, True)
    if len(rendered) != len(bubbles):
        missing = sorted({t for b in bubbles for t in _TOKEN_RE.findall(b)})
        return f"пузырь не отрисовался, токены {missing}"
    for r in rendered:
        why = sender.service_text_reason(r)
        if why:
            return f"{why}: {r[:80]}"
    return None


async def _literal_checked(result: dict, lead: dict, fuente: str, meta: dict) -> dict:
    """Готовый ход без модели (приветствие, дословный сценарий, покупка, ход после фото):
    все токены должны подставиться до отправки. Хоть один не подставился — не шлём ничего:
    молчание (main: ручной режим и алерт Ане) и техалерт (ревью 2026-10-22)."""
    texts = (result.get("messages") or []) + (result.get("after_media") or [])
    try:
        ev_settings = await db.get_settings(list(memory.EVENT_KEYS))
    except Exception:
        logger.exception("rag: не прочитала настройки ивента для проверки сумм")
        ev_settings = {}
    if any(suma_no_evento(t, ev_settings) for t in texts):
        logger.warning("rag: сумма в готовом тексте (%s) — не отправляю", fuente)
        return _silent(MONEY_REASON, kind=VERIFICACION, rag_meta={**meta, "fuentes": [fuente]})
    problem = await unrendered_tokens(texts)
    if problem:
        await _tech_alert(f"токен не подставился ({fuente}): {problem}", lead.get("phone"))
        return _silent(f"токен не подставился ({problem}) — ответь сама",
                       rag_meta={**meta, "fuentes": [fuente]})
    return result


# Три вида молчания (решение Арины 2026-10-23): алерт говорит, какой случай; счёт — в логе.
TECNICO, VERIFICACION, FUERA_DE_BASE = "tecnico", "verificacion", "fuera_de_base"
_KIND_TAG = {TECNICO: "[техническая ошибка]", VERIFICACION: "[проверка не пройдена]",
             FUERA_DE_BASE: "[вне базы]", "filtro": "[не прошёл анкету]"}
_KIND_PREFIX = {TECNICO: "Техническая ошибка", VERIFICACION: "Проверка не пройдена",
                FUERA_DE_BASE: "Вопрос вне базы", "filtro": "Лид не прошёл первый вопрос"}
_KIND_BY_TEXT = [
    (TECNICO, ("сбой", "техническ", "недоступн", "лимит расхода", "токен не подставился")),
    (VERIFICACION, ("утверждения без источника", "числа без источника", "в ответе 5,500", "сумма или валюта",
                    "ссылка не из базы", "после проверок ответ пустой", "проверк")),
]
SILENT_COUNTS: collections.Counter = collections.Counter()


def _kind_of(reason: str) -> str:
    for kind, keys in _KIND_BY_TEXT:
        if any(k in reason for k in keys):
            return kind
    return FUERA_DE_BASE


def _silent(reason: str, kind: str | None = None, **extra) -> dict:
    kind = kind or _kind_of(reason)
    SILENT_COUNTS[kind] += 1
    logger.info("rag silencio tipo=%s motivo=%s | всего: %s", kind, reason, dict(SILENT_COUNTS))
    return _result([], "silent", silent_reason=f"Режим rag {_KIND_TAG[kind]}: {reason}",
                   silent_kind=kind, **extra)


# Алерт «бот промолчал» простым текстом (решение 2026-10-22): одна фраза причины.
UNVERIFIED = "Бот не нашел подтвержденного ответа и ничего не отправил, чтобы не соврать"
FAILURE = "Не получилось составить ответ, лид ничего не получил"
_ALERT_CAUSES = [
    (("Деловое предложение",), "Деловое предложение: сотрудничество, реклама или партнёрство, ответь сама"),
    (("утверждения без источника", "числа без источника", "в ответе 5,500", "ссылка не из базы",
      "после проверок ответ пустой"), UNVERIFIED),
    (("policy_anya_promise",), "Лид спрашивает о том, что ты обещала ему лично, а в базе этого нет"),
    (("скидка, способ оплаты или возврат",), "Лид спрашивает про скидку, способ оплаты или возврат, это решаешь ты"),
    (("Лид без фото хочет билет",), "Лид хочет билет, но не прислал фото после двух просьб"),
    (("третий раз подряд не по теме",), "Лид третий раз подряд пишет не по теме"),
    (("время окончания",), "Лид спрашивает, когда заканчивается ивент, а этого нет в базе"),
    (("хочет оплатить переводом",), "Лид хочет оплатить переводом, нужны реквизиты"),
    (("оплата, способ",), "Оплата, способ: лид спрашивает про перевод, депозит, Oxxo или рассрочку, это решаешь ты"),
    # ситуации из живых переписок (решения владелицы 2026-11-03)
    (("не наш лид",), "Не наш лид (женщина, спам или автоответ другого бизнеса): бот не отвечает, повторов алерта не будет"),
    (("сексуальное или навязчивое",), "Сексуальное или навязчивое сообщение, ответь сама или заблокируй"),
    (("контакт конкретной девушки",), "Лид просит контакт конкретной девушки"),
    (("фактура, IVA",), "Фактура, IVA, договор или паспорт: это решаешь ты"),
    (("отели, рестораны",), "Лид спрашивает про отели, рестораны или советы по городу"),
    (("второй раз зовёт Аню",), "Лид второй раз зовёт тебя на свидание или встретиться, ответь сама"),
    (("спрашивает про места",), "Лид спрашивает про места"),
    (("второй раз возражает по цене",), "Лид второй раз говорит, что дорого (по цене), реши сама"),
    (("нет данных в базе",), "На этот вопрос в базе нет ответа"),
    (("модель решила передать Ане", "политика молчания"), "Это вопрос, который по правилам решаешь ты"),
    (("дневной лимит",), "Бот исчерпал дневной лимит расходов и сегодня больше не отвечает"),
]


def silent_alert(silent_reason: str | None) -> str:
    """Фраза «Причина: …» для алерта: какой из трёх случаев и что именно. Неизвестное — сбой."""
    r = silent_reason or ""
    kind = next((k for k, tag in _KIND_TAG.items() if tag in r), None) or _kind_of(r)
    if kind == "filtro":
        # «Лид не прошёл первый вопрос: «solo curiosidad»» — что ответил лид (решение 2026-10-23)
        said = r.split("лид не прошёл первый вопрос:", 1)[-1].strip()
        return f"{_KIND_PREFIX[kind]}: {said}"
    if kind == TECNICO and "техническая ошибка:" in r:
        detail = r.split("техническая ошибка:", 1)[1].strip()
        return f"{_KIND_PREFIX[kind]}: {detail}. Повторы и запасная модель не помогли, лид ничего не получил"
    phrase = next((p for keys, p in _ALERT_CAUSES if any(k in r for k in keys)), None)
    if phrase is None:
        # причины нет в списке фраз — сама причина, а не общее «не получилось» (владелица 2026-11-28)
        motivo = re.sub(r"^\s*Режим\s+rag(?:\s*\[[^\]]*\])?\s*:\s*", "", r).strip()
        if motivo.startswith("агент:"):
            motivo = "бот передал тебе: " + motivo[len("агент:"):].strip()
        # технические слова в алерт Ане не пускаем — тогда общая фраза
        tecnico = re.search(r"\brag\b|режим|policy|fuentes|стади|traceback|error", motivo, re.IGNORECASE)
        phrase = (motivo[:1].upper() + motivo[1:])[:220] if motivo and not tecnico else FAILURE
    return f"{_KIND_PREFIX[kind]}: {phrase}"


def _clean_extracted(ex: dict) -> dict:
    """Типы под колонки leads (прод 2026-10-22: модель вернула age "35" строкой — запись в БД
    упала, возраст не сохранился). age — целое, is_single — bool; непонятное — выкидываем."""
    out = dict(ex)
    if "age" in out:
        m = re.search(r"\d{1,3}", str(out["age"]))
        if m:
            out["age"] = int(m.group(0))
        else:
            out.pop("age")
    if "is_single" in out and not isinstance(out["is_single"], bool):
        v = str(out["is_single"]).strip().lower()
        if v in ("true", "sí", "si", "yes", "1"):
            out["is_single"] = True
        elif v in ("false", "no", "0"):
            out["is_single"] = False
        else:
            out.pop("is_single")
    return out


def _parse_model(raw: dict) -> dict:
    bubbles = raw.get("bubbles") or raw.get("messages") or []
    if not isinstance(bubbles, list):
        bubbles = [str(bubbles)]
    raw_ex = raw.get("extracted") or {}
    extracted = _clean_extracted({k: raw_ex.get(k) for k in ai._EXTRACTED_KEYS if raw_ex.get(k) is not None})
    stage = raw.get("funnel_stage")
    paso = raw.get("paso_extra") if isinstance(raw.get("paso_extra"), dict) else {}
    return {
        "bubbles": [str(b).strip() for b in bubbles if str(b).strip()],
        "paso_extra": {"tipo": paso.get("tipo") if paso.get("tipo") == "pregunta" else None,
                       "texto": str(paso.get("texto") or "").strip()},
        "accion": "silent" if raw.get("accion") == "silent" else "respond",
        "fuentes": [str(f) for f in (raw.get("fuentes") or [])],
        "falta_dato": bool(raw.get("falta_dato")),
        "query_extra": (raw.get("query_extra") or "").strip() or None,
        "en_tema": raw.get("en_tema") is not False,
        "extracted": extracted,
        "send_event_photo": bool(raw.get("send_event_photo")),
        "funnel_stage": stage if stage in ai.funnel.FUNNEL_STAGES else None,
        # режим model ветки агентства (2026-10-26): метка шага и метки для кода
        "paso": str(raw.get("paso") or "").strip().lower() or None,
        "necesita_slot": raw.get("necesita_slot") is True,
        "silencio": raw.get("silencio") is True,
        "motivo": str(raw.get("motivo") or "").strip(),
        "proposed_videocall_at": (raw.get("proposed_videocall_at")
                                  if isinstance(raw.get("proposed_videocall_at"), str)
                                  and raw.get("proposed_videocall_at").strip() else None),
    }


def build_context(lead: dict, mem: dict, fichas: list[dict], always: dict, user_text: str,
                  card: dict | None) -> dict:
    cal = {k: v for k, v in mem["calificacion"].items()}
    cal["compra_pendiente"] = bool(mem.get("compra_pendiente"))
    return {
        "ahora_cdmx": ai._ahora_cdmx(),
        "evento_actual": card,
        "calificacion": cal,
        "memoria": {
            "resumen": mem["resumen"],
            "aviso_resumen": "El resumen describe al lead y la conversación; no es fuente de "
                             "datos sobre la agencia ni el evento.",
            "ya_hecho": mem["ya_hecho"],
            "notas_internas": {"aviso": "Interno: no citar ni parafrasear al lead.",
                               "notas": mem["notas_internas"]},
        },
        "regreso": mem["regreso"],
        "historial": mem["historial"],
        "fichas": [knowledge.ficha_for_model(f) for f in fichas],
        "estilo": always["estilo"],
        "ejemplos_buenos": always["ejemplos_buenos"],
        "lead": {"nombre": lead.get("name") or ai._plausible_name(lead.get("whatsapp_name"))},
        "lead_message": user_text,
    }


# Ход после одобренного фото для ивента (решение владелицы 2026-10-22): имя, «холост ли» и
# фото есть — сразу к покупке. Пузыри по порядку: благодарность, рассказ (без уже сказанного),
# призыв со ссылкой; потом видео и фото прошлых ивентов; последним — вопрос о возрасте и
# профессии (если нужен). Текст собирает код из подтверждённых записей, без модели.
PHOTO_THANKS = "¡Gracias por tu foto, {name}! 😊"
PHOTO_THANKS_NO_NAME = "¡Gracias por tu foto! 😊"
CTA_LINK = "Aquí puedes apartar tu lugar: [event_link]"
ETIQUETA_REASON = "в ответе осталась метка [..]"
SUMMARY_SENTENCE = "Te espero el [event_date] a las [event_start] en [event_address]"
_ANGER_RE = re.compile(r"molest|enoj|harto|hart[ao]|fastidi|spam|deja\s+de|no\s+me\s+escrib|"
                       r"no\s+me\s+interesa", re.IGNORECASE)


def _story_after_photo(by_id: dict, said: set[str]) -> str:
    """Сводка ивента одной фразой в момент покупки (решение владелицы 2026-10-22, правило «без
    повтора» здесь не действует): дата, время, место и что входит — токены карточки и запись
    event_includes. Хеллоуин — только если о нём ещё не говорили."""
    parts = []
    if by_id.get("event_date_time"):
        summary = SUMMARY_SENTENCE
        inc = by_id.get("event_includes")
        m = re.match(r"^\s*Incluye\s+(.+?)\.?\s*$", inc["contenido_es"]) if inc else None
        if m:
            summary += f", con {m.group(1)}"
        parts.append(summary + ".")
        if inc and not m:
            parts.append(inc["contenido_es"])
    elif by_id.get("event_includes"):
        parts.append(by_id["event_includes"]["contenido_es"])
    if by_id.get("event_halloween") and "halloween" not in said:
        parts.append(by_id["event_halloween"]["contenido_es"])
    return " ".join(parts)


# Прямой вопрос о покупке (решение владелицы 2026-10-22): ссылка сразу, фото лида не нужно,
# нужны имя и «холост ли». Пузыри: ссылка, оплата на странице (там же фото и детали), видео
# (если ещё не слали). Без просьбы фото, без вопроса о возрасте, без фото прошлых ивентов.
BUY_LINK = "Puedes comprar tu boleto aquí: [event_link]"
BUY_PAGE = "El pago se hace en la página y ahí mismo ves fotos de eventos pasados y todos los detalles."
BUY_VIDEO_CAPTION = "Te dejo también un video del evento."


def venta_por_compra(lead: dict, mem: dict, user_text: str) -> dict | None:
    """Ход покупки по прямому вопросу. lead — с данными этого сообщения (имя и «холост ли»
    могли прийти сейчас). None — случай не наш: не ивент, ивент выключен, уже купил,
    нет имени или «холост ли»."""
    ya, settings = mem["ya_hecho"], mem["settings"]
    ruta = memory.ruta(lead, user_text)
    # интерес не известен — нужен признак ивента в самом сообщении («¿cómo se paga el servicio?»)
    if ruta == "sin_definir" and not memory._EVENT_WORD_RE.search(user_text or ""):
        return None
    if ruta == "servicio" or ya.get("boleto_comprado") \
            or settings.get("event_active") != "1" or not (settings.get("event_link") or "").strip():
        return None
    if not (lead.get("name") and lead.get("is_single") is True):
        return None
    return _result([BUY_LINK, BUY_PAGE], send_event_video=not ya.get("video_enviado"))


async def _venta_por_compra_lista(result: dict, lead: dict, meta: dict) -> dict:
    checked = await _literal_checked(result, lead, "venta_por_compra", meta)
    if checked is not result:
        return checked
    result["rag_meta"] = {**meta, "fuentes": ["venta_por_compra"]}
    await _attach_media_captions(result, lead)
    if result.get("video_caption"):
        result["video_caption"] = _caption_within_budget(BUY_VIDEO_CAPTION, result["messages"])
    return result


def media_fits(mem: dict) -> bool:
    """Фото прошлых ивентов к месту: лид в последних сообщениях не возражал, не прощался
    и не злился."""
    recent = [t for t in (mem.get("lead_texts") or [])[-3:] if t]
    return not any(memory._PRICE_OBJECTION_RE.search(t) or memory._FAREWELL_RE.search(t)
                   or _ANGER_RE.search(t) or filters.is_aggression(t) for t in recent)


# Подпись к фото — только имя и данные о себе («soy Carlos, 35 años, ingeniero»). Вопрос,
# покупка, спутник, звонок, оплата — уже не «только данные»: отвечает модель (ревью 2026-10-22).
_NOT_SELF_RE = re.compile(r"\?|cu[aá]nt|c[oó]mo|d[oó]nde|cu[aá]ndo|qu[eé]\s|compr|pag|precio|"
                          r"boleto|novia|amig|espos|pareja|llam|escrib|descuent|tarjeta|efectivo",
                          re.IGNORECASE)


def caption_only_self_data(rest: str) -> bool:
    """Подписи нет или в ней только имя и данные о себе — тогда ход после фото собирает код."""
    rest = (rest or "").strip()
    if not rest:
        return True
    return len(rest.split()) <= 12 and not _NOT_SELF_RE.search(rest)


_OBJ_PHRASE_RE = re.compile(
    r"(?:\b(?:qu[eé]|muy|tan|demasiado|est[aá]|es|se\s+me\s+hace|bien|s[uú]per|uf+|ay|pero|"
    r"me\s+parece|lo\s+veo|sale)\s*,?\s*)*(?:" + memory.PRICE_OBJECTION_RE.pattern + r")\w*",
    re.IGNORECASE)
_OBJ_OTHER_Q_RE = re.compile(r"\b(?:cu[aá]nd[oa]|d[oó]nde|c[oó]mo|cu[aá]l|cu[aá]nt[oa]s?|qui[eé]n|"
                             r"hay\s+descuento|incluye)\b", re.IGNORECASE)


# Вопрос (не любое упоминание: «estoy seguro», «trabajo en seguridad») о том, чего нет в базе.
_ASK_SENT_RE = re.compile(
    r"[?¿]|^\s*(?:y\s+|oye,?\s+|hola,?\s+)?(?:qu[eé]|c[oó]mo|cu[aá]nt\w*|cu[aá]l\w*|d[oó]nde|"
    r"qui[eé]n\w*|hay|es|son|quedan?|tienen|habr[aá]|puedo|se\s+puede)\b|"
    r"\b(?:dime|cu[eé]ntame|plat[ií]came|expl[ií]came|(?:quisiera|quiero|me\s+gustar[ií]a)\s+saber)\b",
    re.IGNORECASE)
_PEOPLE = r"(?:invitad\w*|asistent\w*|participant\w*|gente|personas)"
_FUERA_DE_BASE = [
    ("безопасность", re.compile(r"\bes\s+segur[oa]\b|\bqu[eé]\s+tan\s+segur[oa]\b|\bseguridad\b|"
                                r"\bpeligr\w*|\briesgos[oa]?\b", re.IGNORECASE)),
    # «¿es real? ¿no es estafa?» — реальных ответов Ани нет ни в базе, ни в выгрузках: молча Ане
    # (решение Арины 2026-10-24, не выдумывать).
    ("реально ли это / не обман", re.compile(
        r"\bes\s+real\b|\bson\s+reales\b|estafa|fraude|\bfake\b|confiable|\bscam\b|"
        r"garant[ií]a|garantiza", re.IGNORECASE)),
    ("отзывы", re.compile(r"testimoni\w*|\brese[ñn]as?\b|\bopiniones\b|\breferencias\b|"
                          r"\bqui[eé]n(?:es)?\s+(?:ya\s+)?(?:ha|han)\s+(?:ido|asistido)\b", re.IGNORECASE)),
    ("отбор гостей", re.compile(r"\b(?:seleccion\w*|escog\w*|elig\w*|filtr\w*|verific\w*)\b[^.?!]{0,30}\b"
                                + _PEOPLE + r"|\bcualquier(?:a|\s+persona)\s+puede\s+(?:ir|entrar|asistir)\b",
                                re.IGNORECASE)),
    ("остались ли места", re.compile(
        r"\bquedan?\b[^.?!]{0,15}\b(?:lugar|lugares|boletos?|espacios?|cupos?|entradas?)\b|"
        r"\bhay\s+(?:todav[ií]a\s+|a[uú]n\s+)?(?:lugar|lugares|cupo|espacio|boletos?|entradas?)\b|"
        r"\bcupos?\b|\baforo\b|\b(?:lugares|boletos?)\s+disponibles\b|\bagotad[oa]s?\b|\bse\s+agot\w*|"
        r"\bse\s+acabaron\s+(?:los\s+|las\s+)?(?:boletos|lugares|entradas)\b", re.IGNORECASE)),
]


def tema_fuera_de_base(text: str) -> str | None:
    """Тема вопроса, на который в базе нет ответа (тема и вопрос — в одном предложении)."""
    for sent in re.split(r"(?<=[.!?…])\s+|\n+|[,;]?\s+(?=¿)", (text or "").strip()):
        if not _ASK_SENT_RE.search(sent):
            continue
        for tema, rx in _FUERA_DE_BASE:
            if rx.search(sent):
                return tema
    return None


def objecion_precio(lead: dict, mem: dict, user_text: str, by_id: dict) -> list[str] | str | None:
    """Возражение по цене ивента: первое в диалоге — пузыри утверждённого текста
    obj_event_price (дословно, без модели), второе — "segunda" (молча Ане). None — не наш случай:
    нет возражения, путь услуги, или в сообщении есть другой вопрос."""
    text = user_text or ""
    if not memory.es_objecion_precio(text) or memory.ruta(lead, text) == "servicio":
        return None
    # «uf, qué caro», «es caro ¿no?» — не вопрос; «está caro, ¿cuándo es?» — вопрос
    other = _OBJ_PHRASE_RE.sub(" ", text)
    other = re.sub(r"¿?\s*(?:no|verdad|cierto|neta)\s*\?", " ", other, flags=re.IGNORECASE)
    if "?" in other or "¿" in other or _OBJ_OTHER_Q_RE.search(other):
        return None
    previas = [o for o in mem["ya_hecho"].get("objeciones") or []
               if o.get("tipo") == "precio" and o.get("actual", True)]
    if previas:
        return "segunda"
    rec = by_id.get("obj_event_price")
    # дословно — только утверждённая запись с literal (старая запись в БД до импорта seed
    # literal=false: тогда как раньше, через модель)
    if not rec or not rec.get("confirmado") or not rec.get("literal") \
            or not (rec.get("contenido_es") or "").strip():
        return None
    bubbles = [b.strip() for b in rec["contenido_es"].split("\n\n") if b.strip()]
    return keep_emojis(bubbles, per_bubble=MAX_EMOJI_TOTAL)


def venta_tras_foto(lead: dict, mem: dict, by_id: dict, user_text: str,
                    requiere_datos: bool = True) -> dict | None:
    """Ответ на одобренное фото лида ивента, у которого есть имя и «холост ли»: сразу к
    покупке. None — случай не наш (другая ветка, ссылку уже давали, в сообщении есть вопрос)."""
    if "[фото одобрено" not in (user_text or ""):
        return None
    rest = re.sub(r"\[фото одобрено[^\]]*\]", "", user_text).strip()
    ya, settings = mem["ya_hecho"], mem["settings"]
    if not caption_only_self_data(rest):
        return None             # в подписи вопрос или что-то кроме данных о себе — модель
    ruta = memory.ruta(lead, user_text)
    desde_historia = False
    if ruta == "sin_definir" and any(interes_de(t) == "event" for t in (mem.get("lead_texts") or [])[-10:]):
        ruta, desde_historia = "evento", True   # назван раньше, но не сохранился (прод 2026-10-22)
    if ruta != "evento" or ya.get("enlace_enviado") \
            or ya.get("boleto_comprado") or settings.get("event_active") != "1" \
            or not (settings.get("event_link") or "").strip():
        return None
    if requiere_datos and not (lead.get("name") and lead.get("is_single") is True):
        return None
    name = lead.get("name") or ai._plausible_name(lead.get("whatsapp_name"))
    # благодарность по очереди, как у Ани (решение 2026-10-23)
    bubbles = [cuestionario.gracias(ya.get("turnos_bot", 0), name) + " 😊"]
    story = _story_after_photo(by_id, set(ya.get("hechos_dichos") or []))
    if story:
        bubbles.append(story)
    bubbles.append(CTA_LINK)
    # Вопрос — возраст/профессия, если их нет. Фото в ответ на вопрос о возрасте — это ответ
    # лида, а не игнор: спрашиваем последним пузырём (решение 2026-10-22). Больше двух раз
    # одно и то же не спросим — это держит счётчик попыток в calificacion.
    cal = memory.calificacion(lead, ya, user_text, None)
    question = slot_question(cal) if cal.get("siguiente") in ("age", "profession") else None
    return _result(bubbles, funnel_stage="qualified",
                   extracted={"interest": "event"} if desde_historia else {},
                   send_event_video=not ya.get("video_enviado"),
                   send_event_photo=False,   # фото — только при сомнениях (модель), видео хватает
                   after_media=[question] if question else [])


def venta_tras_datos(lead: dict, merged: dict, mem: dict, by_id: dict, user_text: str) -> dict | None:
    """Фото уже одобрено раньше, а имя и «холост ли» лид дал только сейчас (прогон 2026-10-23:
    бот только благодарил) — тот же шаг, что после фото: благодарность, ивент одной фразой,
    ссылка, видео и фото прошлых ивентов. Фото не просим, возраст и профессию не спрашиваем."""
    ya, settings = mem["ya_hecho"], mem["settings"]
    if not lead.get("photo_received") or "[фото" in (user_text or ""):
        return None
    if lead.get("name") and lead.get("is_single") is True:
        return None              # данные были и раньше — это не момент «закрыли анкету»
    if not (merged.get("name") and merged.get("is_single") is True):
        return None
    # данные — в самом сообщении лида, а не только в извлечении модели (ревью 2026-10-23)
    text = user_text or ""
    if not lead.get("name") and str(merged["name"]).split()[0].lower() not in text.lower():
        return None
    if lead.get("is_single") is not True and not memory.responde_slot("is_single", text, False):
        return None
    if not caption_only_self_data(user_text or ""):
        return None              # в сообщении ещё и вопрос — пусть отвечает модель
    if memory.ruta(merged, user_text) == "servicio" or ya.get("enlace_enviado") \
            or ya.get("boleto_comprado") or settings.get("event_active") != "1" \
            or not (settings.get("event_link") or "").strip():
        return None
    bubbles = [cuestionario.gracias(ya.get("turnos_bot", 0), merged.get("name")) + " 😊"]
    story = _story_after_photo(by_id, set(ya.get("hechos_dichos") or []))
    if story:
        bubbles.append(story)
    bubbles.append(CTA_LINK)
    # возраст и профессию — только если ещё не спрашивали (правило «один вопрос — один раз»)
    cal = memory.calificacion(merged, ya, user_text, None)
    question = slot_question(cal) if cal.get("siguiente") in ("age", "profession") else None
    return _result(bubbles, funnel_stage="qualified",
                   send_event_video=not ya.get("video_enviado"),
                   send_event_photo=False,   # фото — только при сомнениях (модель), видео хватает
                   after_media=[question] if question else [])


PHOTO_FIRST_THANKS = "¡Gracias por tu foto! 😊"
DUDA_OPENER = "Claro, sin problema 🤍"
PAYMENT_QUESTION = "¿Prefieres pagar con tarjeta o con transferencia?"
SEATS_YES = "si, claro! todavia hay lugares 🤍"   # в её стиле (решение владелицы 2026-11-26: «да, конечно»)
_PAY_ASK_RE = re.compile(r"\btarjeta|transferencia|c[oó]mo\s+(?:te\s+|les\s+)?(?:pago|se\s+paga|puedo\s+pagar|"
                         r"lo\s+pago|hago\s+el\s+pago)|forma\s+de\s+pago|m[eé]todos?\s+de\s+pago|"
                         r"d[oó]nde\s+(?:pago|deposito)", re.IGNORECASE)
_SERVICE_WORD_RE = re.compile(r"\bservicio|\bpaquete|membres[ií]a|\bcontrato", re.IGNORECASE)
_PAY_CARD_RE = re.compile(r"\btarjeta|cr[eé]dito|d[eé]bito|\bcard\b", re.IGNORECASE)
_PAY_TRANSFER_RE = re.compile(r"transferencia|transfer|depositar|por\s+dep[oó]sito|"
                              r"hacer\s+(?:un\s+|el\s+)?dep[oó]sito|\bspei\b", re.IGNORECASE)


def pago_paso(lead: dict, mem: dict, user_text: str) -> dict | str | None:
    """Оплата (решение владелицы 2026-10-23): вопрос «¿aceptan tarjeta?», «¿cómo pago?» →
    «¿Prefieres pagar con tarjeta o con transferencia?»; tarjeta — ссылка на билет;
    transferencia — "transfer" (молча Ане, реквизиты только у неё). None — не про это."""
    text = user_text or ""
    if memory.ruta(lead, text) == "servicio" or _SERVICE_WORD_RE.search(text):
        return None                     # оплата услуги — не этот шаг (модель или Аня)
    # другой вопрос в том же сообщении («¿Cómo pago? ¿Y cuántas mujeres van?») — модель
    if any(not _PAY_ASK_RE.search(q) for q in _QUESTION_SENT_RE.findall(text)):
        return None
    asked = PAYMENT_QUESTION in (mem.get("ultimo_mensaje_anna") or "")
    card, transfer = bool(_PAY_CARD_RE.search(text)), bool(_PAY_TRANSFER_RE.search(text))
    if transfer and not card:
        return "transfer"               # перевод (и вопрос «¿puedo hacer transferencia?») — Ане
    if asked or not has_question(text):
        if card and not transfer and (asked or re.search(r"pag|compr|quiero|prefiero|con\s+tarjeta", text, re.IGNORECASE)):
            settings = mem["settings"]
            if settings.get("event_active") != "1" or not (settings.get("event_link") or "").strip():
                return "transfer"          # нет ссылки — решает Аня
            # ссылка — по тем же правилам, что «¿cómo compro?»: нужны имя и «холост»
            compra = venta_por_compra({**lead, "interest": lead.get("interest") or "event"}, mem,
                                      text + " boleto")
            if compra:
                return compra
            ya = mem["ya_hecho"]
            extra = [] if ya.get("cuestionario") is not None else [
                cuestionario.pregunta_compuesta("evento", _foto(lead, text))]
            return _result([BUY_ONLINE_SENTENCE] + extra)
    if has_question(text) and _PAY_ASK_RE.search(text):
        # «¿cómo pago el boleto?» — страница билета, как «¿cómo compro?» (решение владелицы
        # 2026-10-26; раньше «¿tarjeta o transferencia?»)
        settings = mem["settings"]
        if settings.get("event_active") == "1" and (settings.get("event_link") or "").strip():
            compra = venta_por_compra({**lead, "interest": lead.get("interest") or "event"}, mem,
                                      text + " boleto")
            if compra:
                return compra
            ya = mem["ya_hecho"]
            extra = [] if ya.get("cuestionario") is not None else [
                cuestionario.pregunta_compuesta("evento", _foto(lead, text))]
            return _result([BUY_ONLINE_SENTENCE] + extra)
        return _result([PAYMENT_QUESTION])
    return None
FILTRO = "filtro"

_OTRA_PREGUNTA_RE = re.compile(r"c[oó]mo\s+funciona|qu[eé]\s+incluye|d[oó]nde|cu[aá]ndo|es\s+real|"
                               r"es\s+segur|garant|c[oó]mo\s+es\s+el\s+proceso", re.IGNORECASE)


def _bot_ya_dijo(mem: dict, texto: str) -> bool:
    """Этот готовый текст бот уже отправлял в этом диалоге."""
    return any(memory.autor(m) == "anna_bot" and texto in (m.get("text") or "")
               for m in mem.get("prior") or [])


_OFERTA_LLAMADA_RE = re.compile(r"si\s+quieres|te\s+parece|platiquemos|agend|tienes\s+tiempo|"
                                r"est[aá]s\s+disponible|podemos\s+(?:hablar|platicar)", re.IGNORECASE)
INVITE_EVERY_TURNS = 3       # приглашение на звонок — не чаще раза за 3 ответа бота (2026-10-24)


def _turnos_bot(mem: dict, n: int) -> list[str]:
    """Последние n ходов бота (подряд идущие исходящие — один ход), новые первыми."""
    turns, cur, prev_out = [], [], False
    for m in reversed(mem.get("prior") or []):
        out = memory.autor(m) in ("anna_bot", "anya_manual")
        if out:
            cur.append(m.get("text") or "")
        elif prev_out and cur:
            turns.append("\n".join(reversed(cur)))
            cur = []
            if len(turns) >= n:
                break
        prev_out = out
    if cur and len(turns) < n:
        turns.append("\n".join(reversed(cur)))
    return turns[:n]


def invitacion_reciente(mem: dict) -> bool:
    """Приглашение было в одном из двух последних ответов бота — по журналу ya_hecho
    (invitacion_turno: и готовые фразы Ани, и приглашения модели своими словами)."""
    ya = mem.get("ya_hecho") or {}
    t = ya.get("invitacion_turno")
    if t is not None:
        return ya.get("turnos_bot", 0) - t < INVITE_EVERY_TURNS - 1
    return any(servicio.es_invitacion(t) for t in _turnos_bot(mem, INVITE_EVERY_TURNS - 1))


def lead_rechazo_llamada(mem: dict) -> bool:
    """Лид отказался от звонка после какого-либо приглашения бота."""
    invitado = False
    for m in mem.get("prior") or []:
        if memory.autor(m) in ("anna_bot", "anya_manual"):
            invitado = invitado or servicio.es_invitacion(m.get("text") or "")
        elif invitado and servicio.rechaza_llamada(m.get("text") or ""):
            return True
    return False


def con_invitacion(bubbles: list[str], mem: dict, invitacion: str) -> list[str]:
    """Её приглашение на звонок в конце — только если в двух прошлых ответах бота его не было
    и лид от звонка не отказывался (счётчик кодом по истории, решение Арины 2026-10-24).
    Иначе ответ заканчивается её утверждением, без вопроса."""
    if invitacion_reciente(mem) or lead_rechazo_llamada(mem):
        return list(bubbles)
    return list(bubbles) + [invitacion]


def _repite(mem: dict, text: str, detector, tema: str) -> dict | None:
    """Лид повторяет вопрос, на который бот уже ответил готовым текстом: второй раз — короткий
    ответ моделью («como te comentaba…»), третий — тишина и Аня."""
    veces = sum(1 for t in _lead_previos(mem) if detector(t)) + 1
    if veces >= 3:
        return _silent(f"лид в третий раз спрашивает одно и то же ({tema}) — ответь сама", kind=FUERA_DE_BASE)
    mem["repregunta"] = mem.get("repregunta") or tema
    return None


def servicio_paso(lead: dict, mem: dict, user_text: str) -> dict | None:
    """Ветка агентства словами Ани (решения Арины 2026-10-24), кодом, без модели.
    До звонка с Аней и не дальше: контракт, документы, оплата, суммы — только Аня. Время звонка
    назначает agenda.paso (решение владелицы 2026-10-26), он стоит раньше. None — не наш случай."""
    text = user_text or ""
    cal, settings, ya = mem["calificacion"], mem["settings"], mem["ya_hecho"]
    ruta = cal.get("ruta") or memory.ruta(lead, text)
    last = (mem.get("ultimo_mensaje_anna") or "").strip()
    estado = dict(lead.get("rag_estado") or {})

    # Имя и почта для звонка (её «cual es tu nombre completo y tu email?»): есть почта — Ане
    # (ручной режим и алерт, лиду ничего: время и приглашение делает она).
    # последний ход бота может быть из нескольких пузырей — смотрим, чем он закончился
    if last.endswith((servicio.NOMBRE_EMAIL, servicio.NOMBRE_EMAIL_WHATSAPP)) or last.endswith(servicio.CORREO):
        if servicio.no_son_datos(text):
            return _silent(f"лид не дал имя и почту для звонка: «{text[:150]}» — ответь сама",
                           kind=FUERA_DE_BASE)
        nombre, email = servicio.nombre_y_email(text)
        nombre = nombre or estado.get("nombre_completo")
        if not email and last.endswith((servicio.NOMBRE_EMAIL, servicio.NOMBRE_EMAIL_WHATSAPP)):
            if nombre:
                estado["nombre_completo"] = nombre
            return _result([servicio.CORREO], rag_estado=estado)
        # её «Muchas gracias!» один раз, дальше молчим (ручной режим, алерт Ане)
        # записан на звонок (agenda) — стадия остаётся «Записан на звонок»
        etapa = "videocall_set" if lead.get("videocall_event_id") else "pitched"
        return _result([servicio.GRACIAS], llamada_lista=True,
                       llamada_datos={"nombre": nombre, "email": email},
                       extracted={"email": email} if email else {}, funnel_stage=etapa)

    # Догон (её цепочка): «Estas saliendo con alguien?» → «no» — профили и видеозвонок.
    if last.endswith(servicio.DOGON[-1]):
        if servicio.es_no(text):
            return _result(list(servicio.DOGON_NO))
        if servicio.ya_sale_con_alguien(text) or re.match(r"^\W*s[ií]\b", text, re.IGNORECASE):
            return _result([servicio.SUERTE], pasar_a_manual=True, funnel_stage="nurture")

    # Согласие на звонок: её вопрос про имя и почту, без времени.
    # интерес лида не меняем (ревью: «both» уводил вопросы про ивент в ветку услуги)
    ofrecida = servicio.ofrecio_llamada(last)
    if servicio.acepta_llamada(text, ofrecida=ofrecida) and (ofrecida or lead.get("interest") == "agency"):
        return _result([servicio.NOMBRE_EMAIL])

    if ruta == "servicio" and servicio.ya_sale_con_alguien(text):
        return _result([servicio.SUERTE], pasar_a_manual=True, funnel_stage="nurture")

    if lead.get("interest") == "agency" and ya.get("presentacion"):
        # «no sé» на приглашение — спокойно, без давления
        if ofrecida and re.match(r"^\W*no\s+s[eé]\W*$", text, re.IGNORECASE):
            return _result([servicio.SIN_PROBLEMA])
        # повторное «hola» — короткий вариант, не уже сказанный текст
        if is_bare_greeting(text) and any(is_bare_greeting(t) for t in _lead_previos(mem)[1:]):
            return _result([servicio.HOLA_DE_NUEVO])
        # «¿tienen colombianas / latinas / mexicanas?» — её факт: славянки (service_origin)
        rec = (mem.get("by_id") or {}).get("service_origin")
        if rec and "?" in text and servicio.NACIONALIDAD_RE.search(text) \
                and not _bot_ya_dijo(mem, rec["contenido_es"]):
            return _result([rec["contenido_es"]])

    # Не из CDMX — её ответ (Канкун): подбор и регистрация; не может в среду — её три сообщения.
    motivo = servicio.fuera_o_miercoles(text)
    filtros = lead.get("is_single") is not False and not re.search(r"\d|casad|no\s+soy\s+soltero", text, re.I)
    # ответ на анкету («soy de Monterrey, abogado, soltero») — сначала анкета (ревью 2026-10-24)
    en_anketa = cuestionario.es_compuesta(last) or last.endswith(tuple(servicio.preguntas_faltantes(
        ["is_single", "age", "profession"]) + [servicio.P_EDAD, servicio.P_PROFESION]))
    fuera = servicio.fuera_bubbles(text)
    if motivo == "fuera" and filtros and not en_anketa and not _bot_ya_dijo(mem, fuera[0]):
        return _result(con_invitacion(fuera, mem, servicio.INVITACION))
    if motivo == "miercoles" and filtros and ruta != "servicio" and settings.get("event_active") == "1" \
            and not _bot_ya_dijo(mem, servicio.MIERCOLES[1]):
        return _result(con_invitacion(servicio.MIERCOLES, mem, servicio.MIERCOLES_LLAMADA))

    # «¿Para qué la llamada?» — утверждённый вариант A; короткое приглашение по счётчику.
    if servicio.pregunta_para_que_llamada(text, invitacion_reciente(mem)):
        if _bot_ya_dijo(mem, servicio.PARA_QUE_LLAMADA[0]):
            return _repite(mem, text, lambda t: servicio.pregunta_para_que_llamada(t, True), "зачем звонок")
        return _result(con_invitacion(servicio.PARA_QUE_LLAMADA, mem, servicio.INVITACION_CORTA))

    # Дальше — только лиды агентства (interest=agency); «both» и ивент — как раньше (ревью).
    agencia = es_agencia(lead, {"ruta": ruta})
    if not agencia and not servicio.pregunta_precio(text, "sin_definir"):
        return None
    # Тишина и Аня — только где можно потерять сделку или навредить (решение Арины 2026-10-24)
    if servicio.BOT_PREGUNTA_RE.search(text):
        return _silent("прямой вопрос «ты бот?» — ответь сама", kind=FUERA_DE_BASE)
    if servicio.QUEJA_RE.search(text):
        return _silent("жалоба, недовольство или юридический вопрос — ответь сама", kind=FUERA_DE_BASE)
    if servicio.BORRAR_FOTO_RE.search(text):
        return _silent("лид просит удалить своё фото — ответь сама", kind=FUERA_DE_BASE)
    sin_anya = [q for q in servicio.preguntas_de(text) if servicio.SIN_RESPUESTA_ANYA_RE.search(q)]
    if sin_anya:
        if len(sin_anya) == len(servicio.preguntas_de(text)):
            return _silent("гарантии, число знакомств или сроки — у Ани пока нет ответа, ответь сама",
                           kind=FUERA_DE_BASE)
        mem["no_responder"] = sin_anya       # на остальные вопросы ответит модель, эти — Ане
    ruta = "servicio" if agencia else ruta
    sin_pago = re.sub(r"\bpag\w*", " ", text, flags=re.IGNORECASE)
    if servicio.pregunta_precio(text, ruta) and not servicio.solo_anya(sin_pago):
        if _bot_ya_dijo(mem, servicio.PRECIO):
            # повторный вопрос о цене — сразу Ане (решение Арины 2026-10-24)
            return _silent("лид второй раз спрашивает цену услуги — ответь сама", kind=FUERA_DE_BASE)
        return _result(con_invitacion([servicio.PRECIO], mem, servicio.INVITACION))
    if servicio.solo_anya(text):
        return _silent("контракт, документы, оплата или пакеты услуги — ведёшь только ты",
                       kind=FUERA_DE_BASE)
    if memory.es_objecion_precio(text):
        if _bot_ya_dijo(mem, servicio.CARO):
            return _silent("лид второй раз говорит, что услуга дорогая — реши сама", kind=FUERA_DE_BASE)
        if invitacion_reciente(mem) or lead_rechazo_llamada(mem):
            # её «ah ok ok entiendo» и её же фраза про цену — без нового приглашения
            return _result([servicio.CARO_SIN_LLAMADA, servicio.PRECIO])
        return _result([servicio.CARO])
    # её короткие ответы — один раз; повтор того же вопроса — Ане
    for asks, reply, invite in ((servicio.pregunta_para_que_foto, servicio.PARA_QUE_FOTO, None),
                                (servicio.pregunta_cuantas_fotos, servicio.CUANTAS_FOTOS, None),
                                (servicio.pide_catalogo, servicio.CATALOGO, servicio.CATALOGO_LLAMADA)):
        if asks(text):
            if _bot_ya_dijo(mem, reply):
                return _repite(mem, text, asks, "тот же вопрос")
            return _result(con_invitacion([reply], mem, invite) if invite else [reply])
    if servicio.pregunta_como_funciona(text):
        if _bot_ya_dijo(mem, servicio.COMO_FUNCIONA[0]):
            return _repite(mem, text, servicio.pregunta_como_funciona, "как работает")
        return _result(con_invitacion(servicio.COMO_FUNCIONA, mem, servicio.COMO_FUNCIONA_LLAMADA))
    tipo = servicio.tipo_buscado(text)
    if tipo and not _bot_ya_dijo(mem, servicio.TIPO[0]):
        return _result(con_invitacion([servicio.TIPO[0], servicio.TIPO[1].format(tipo=tipo)], mem,
                                      servicio.TIPO_LLAMADA))
    return None


def _gracias_tras_foto(mem: dict) -> bool:
    """После фото бот уже сказал «Muchas gracias!» (приглашение могло не уйти по счётчику)."""
    foto = False
    for m in mem.get("prior") or []:
        if memory.autor(m) == "lead" and "[photo" in (m.get("text") or ""):
            foto = True
        elif foto and memory.autor(m) == "anna_bot" and (m.get("text") or "").strip() == servicio.GRACIAS:
            return True
    return False


def cuestionario_servicio(lead: dict, mem: dict, datos: dict, foto: bool, rest: str,
                          extracted: dict, extra: dict) -> list[str] | None:
    """Анкета услуги словами Ани: имя не спрашиваем; недостающее — только её вопрос по слоту
    (каждый не больше MAX_SLOT_TRIES раз вместе с анкетой); потом фото; после фото — «Muchas
    gracias!» и приглашение на короткий звонок. None — отвечает модель (вопрос лида и т.п.)."""
    ya = mem["ya_hecho"]
    tries = ya.get("preguntas_calificacion") or {}
    falta = [s for s in ("is_single", "age", "profession")
             if not (datos.get(s) is True if s == "is_single" else datos.get(s))]
    pend = [s for s in falta if tries.get(s, 0) < memory.MAX_SLOT_TRIES]
    foto_pedida = tries.get("photo", 0) >= 1
    if has_question(rest):
        pedir = " ".join(servicio.preguntas_faltantes(pend)) or (
            servicio.FOTOS if not foto and not foto_pedida else None)
        mem["cuestionario_modo"] = {"ruta": "servicio", "falta": falta, "extra": extra, "pedir": pedir}
        return None
    if foto and not pend:
        if ya.get("pitch_servicio_dado") or _gracias_tras_foto(mem):
            return None
        return con_invitacion([servicio.GRACIAS], mem, servicio.INVITACION)
    if pend:
        return servicio.preguntas_faltantes(pend)
    if not foto and not foto_pedida:
        return [servicio.FOTOS]
    if extracted:
        return [servicio.GRACIAS]
    mem["cuestionario_modo"] = {"ruta": "servicio", "falta": falta, "extra": extra, "pedir": None}
    return None

def _foto(lead: dict, user_text: str) -> bool:
    return bool(lead.get("photo_received")) or "[фото одобрено" in (user_text or "")


def salto_a_evento(lead: dict, mem: dict, by_id: dict, user_text: str) -> dict | None:
    """Кодовое слово «novia rusa» посреди разговора: описание ивента из greeting_event (без
    повторного «Hola, soy Anna», без уже сказанного — sin_tema_repetido) и только то, чего не
    хватает для ивента (имя и «холост»), одним её вопросом; интерес лида → event. Первое
    сообщение с кодовым словом идёт обычным greeting_event (situacion «interes»)."""
    ya = mem["ya_hecho"]
    if not servicio.es_codigo(user_text) or lead.get("interest") == "event" or not ya.get("presentacion"):
        return None
    if mem["settings"].get("event_active") != "1":
        return None
    desc = [b for b in _bubbles_of(by_id.get("greeting_event"))[1:] if not cuestionario.es_compuesta(b)]
    if not desc:
        return None
    if any("Slavic-Latino Connect Night" in (m.get("text") or "") for m in mem.get("prior") or []
           if memory.autor(m) == "anna_bot"):
        desc = []                       # описание ивента уже звучало — не повторяем
    return _entrar_evento(lead, mem, desc)


def _entrar_evento(lead: dict, mem: dict, desc: list[str]) -> dict | None:
    """Лид перешёл в ивент (кодовое слово или смена интереса): описание (если не звучало), только
    недостающее для ивента одним вопросом; всё есть — следующий шаг ивента: фото или ссылка на
    билет (как после фото), ничего не переспрашивая (решение 2026-10-26)."""
    ya, settings = mem["ya_hecho"], mem["settings"]
    falta = [k for k in ("name",) if not lead.get(k)] + (["single"] if lead.get("is_single") is not True else [])
    bubbles = list(desc)
    extra = {}
    if falta:
        bubbles.append(cuestionario.mensaje_faltante(falta, "evento", "").strip())
    elif not lead.get("photo_received"):
        bubbles.append(cuestionario.FOTO_PEDIDO)
    elif not ya.get("enlace_enviado") and not ya.get("boleto_comprado") \
            and (settings.get("event_link") or "").strip():
        bubbles.append(CTA_LINK)
        extra = {"send_event_video": not ya.get("video_enviado")}
    if not bubbles:
        return None
    return _result(bubbles, funnel_stage="qualifying", extracted={"interest": "event"}, **extra)


def _desc_evento(mem: dict, by_id: dict) -> list[str]:
    """Описание ивента из greeting_event без «Hola, soy Anna» и анкеты; уже звучало — пусто."""
    if any("Slavic-Latino Connect Night" in (m.get("text") or "") for m in mem.get("prior") or []
           if memory.autor(m) == "anna_bot"):
        return []
    return [b for b in _bubbles_of(by_id.get("greeting_event"))[1:] if not cuestionario.es_compuesta(b)]


def cambio_paso(lead: dict, mem: dict, by_id: dict, user_text: str) -> dict | None:
    """Интерес сменился в этом ходе (решение 2026-10-26): сразу следующий шаг новой ветки. В
    сообщении вопрос — отвечает обычный путь (модель или готовый шаг), не этот."""
    cambio = mem.get("cambio_interes")
    if not cambio or "?" in (user_text or "") or not mem["ya_hecho"].get("presentacion"):
        return None
    if _SILENT_TOPIC_RE.search(user_text or "") or servicio.solo_anya(user_text or "") \
            or servicio.SIN_RESPUESTA_ANYA_RE.search(user_text or ""):
        return None              # скидка, оплата, гарантии — как раньше, молча Ане (ревью)
    if cambio[1] == "event":
        return _entrar_evento(lead, mem, _desc_evento(mem, by_id))
    if cambio[1] == "agency":
        falta = [k for k in ("is_single", "age", "profession")
                 if (lead.get(k) is not True if k == "is_single" else not lead.get(k))]
        if falta:
            preguntas = servicio.preguntas_faltantes(falta)
            if any(_bot_ya_dijo(mem, q) for q in preguntas):
                return None      # уже спрашивала — не переспрашиваем (ревью)
            return _result(preguntas, extracted={"interest": "agency"})
        if not lead.get("photo_received"):
            return _result([servicio.FOTOS], extracted={"interest": "agency"})
        inv = con_invitacion([], mem, servicio.INVITACION)
        return _result(inv, funnel_stage="pitched", extracted={"interest": "agency"}) if inv else None
    return None


def ambos_primero(lead: dict, mem: dict) -> dict | None:
    """Первое сообщение про обе ветки («el evento y también el servicio»): текст
    greeting_hola_evento_4p — ивент, личный подбор и один вопрос «¿Qué te interesa más…?»."""
    cambio = mem.get("cambio_interes")
    if not cambio or cambio[1] != "both" or mem["ya_hecho"].get("presentacion"):
        return None
    return _result(list(interes.AMBOS_PRIMERO), funnel_stage="qualifying", extracted={"interest": "both"})


def tras_interes(result: dict, lead: dict, mem: dict, user_text: str) -> dict:
    """После ответа (решение 2026-10-26): без второго «Muchas gracias!» подряд; ветка агентства на
    вопрос об ивенте, когда ивента нет, — её фраза про подбор; оба интереса — один раз вопрос
    «¿Qué te interesa más…?», если в ответе ещё нет вопроса."""
    msgs = list(result.get("messages") or [])
    if result.get("action") != "respond" or not msgs:
        return result
    paso_fijo = bool(result.get("agenda") or result.get("llamada_lista"))
    last = (mem.get("ultimo_mensaje_anna") or "").strip().lower()
    if len(msgs) > 1 and msgs[0].strip() == servicio.GRACIAS and last.startswith("muchas gracias"):
        msgs = msgs[1:]
    dichos = " ".join(_salientes(mem))
    settings = mem.get("settings") or {}
    if es_agencia(lead, mem.get("calificacion")) and interes.pregunta_evento(user_text) \
            and not interes.evento_vigente(settings) and servicio.MIERCOLES[1] not in dichos \
            and servicio.MIERCOLES[1] not in msgs:
        msgs.append(servicio.MIERCOLES[1])
    if lead.get("interest") == "both" and not paso_fijo and interes.evento_vigente(settings) \
            and interes.PREGUNTA_PREFERENCIA not in dichos \
            and not any(interes.PREGUNTA_PREFERENCIA in m for m in msgs) and "?" not in msgs[-1]:
        msgs.append(interes.PREGUNTA_PREFERENCIA)
    return {**result, "messages": msgs} if msgs != result.get("messages") else result


def interes_tras_saludo(lead: dict, mem: dict, by_id: dict, user_text: str) -> dict | None:
    """«Hola» → приветствие №1 → «me interesa el evento»: описание ивента (или услуги) и анкета
    одним сообщением. None — не наш случай (анкету уже задавали, есть вопрос, нет интереса)."""
    ya = mem["ya_hecho"]
    if ya.get("cuestionario") is not None or not ya.get("presentacion") or has_question(user_text):
        return None
    if "[фото" in (user_text or "") or ya.get("enlace_enviado"):
        return None
    if any((ya.get("preguntas_calificacion") or {}).get(s) for s in ("name", "is_single", "age",
                                                                     "profession", "photo")):
        return None      # вопросы анкеты уже задавали по одному — анкета целиком их повторила бы
    interes = interes_de(user_text)
    if interes not in ("event", "agency"):
        return None
    rid = "greeting_event" if interes == "event" else "greeting_service"
    if interes == "event" and mem["settings"].get("event_active") != "1":
        return None
    if interes == "agency":
        # её первый ответ про агентство и её анкета (решение 2026-10-24); бот уже поздоровался —
        # без повторного «Hola! Muchas gracias por tu mensaje!» и представления (живой тест 2026-10-26)
        return _result([servicio.bienvenida_tras_saludo(), servicio.ANKETA], funnel_stage="qualifying",
                       extracted={"interest": interes})
    desc = [b for b in _bubbles_of(by_id.get(rid))[1:] if not cuestionario.es_compuesta(b)]
    if not desc:
        return None
    return _result(desc + [cuestionario.pregunta_compuesta("evento", _foto(lead, user_text))],
                   funnel_stage="qualifying", extracted={"interest": interes})


def _datos_cuestionario(lead: dict, r: dict, estado: dict) -> dict:
    datos = {k: (lead.get(k) if lead.get(k) not in (None, "") else r.get(k))
             for k in ("name", "age", "profession")}
    datos["is_single"] = r["is_single"] if r.get("is_single") is not None else lead.get("is_single")
    datos["seria"] = r.get("seria") or estado.get("relacion_seria")
    return datos


def _ruta_cuestionario(lead: dict, user_text: str) -> str:
    return "servicio" if memory.ruta(lead, user_text) == "servicio" else "evento"


def _datos_falta(falta: list[str]) -> list[str]:
    return [f for f in falta if f != "photo"]


def cuestionario_pendiente(lead: dict, mem: dict, user_text: str) -> bool:
    """Анкету задали, а для шага к покупке чего-то не хватает (ссылку ещё не давали)."""
    ya = mem["ya_hecho"]
    if ya.get("cuestionario") is None or ya.get("enlace_enviado") or ya.get("precio_servicio_dado"):
        return False
    ruta = _ruta_cuestionario(lead, user_text)
    datos = _datos_cuestionario(lead, {}, dict(lead.get("rag_estado") or {}))
    return bool(cuestionario.faltantes(datos, ruta, _foto(lead, user_text)))


def _cola_cuestionario(falta: list[str], ya: dict, thanks: str) -> str | None:
    """Что спросить после ответа на анкету (один раз каждое): недостающие данные одним
    сообщением; потом — фото («Y por último, mándame 2 o 3 fotos…»), когда лид ответил."""
    datos = _datos_falta(falta)
    if datos and ya.get("faltante") is None:
        return cuestionario.mensaje_faltante(datos, "", thanks).strip()
    foto_pedida = (ya.get("preguntas_calificacion") or {}).get("photo", 0) >= 1
    if "photo" in falta and not foto_pedida:
        return cuestionario.pedir_fotos(thanks)
    return None


async def cuestionario_paso(lead: dict, mem: dict, by_id: dict, user_text: str,
                            meta: dict) -> dict | None:
    """Ответ лида на анкету. None — не наш случай или лид задал вопрос (тогда модель, а
    недостающее добавит _generate через mem['cuestionario_modo'])."""
    ya = mem["ya_hecho"]
    if not cuestionario_pendiente(lead, mem, user_text):
        return None
    ruta = _ruta_cuestionario(lead, user_text)
    estado = dict(lead.get("rag_estado") or {})
    last = mem.get("ultimo_mensaje_anna") or ""
    r = cuestionario.analizar(user_text, cuestionario.es_compuesta(last) or cuestionario.es_faltante(last))
    if r.get("seria"):
        estado["relacion_seria"] = r["seria"]
    extracted = {k: r[k] for k in ("name", "age", "profession", "is_single")
                 if r.get(k) is not None and lead.get(k) in (None, "")}
    if r.get("is_single") is False:
        extracted["is_single"] = False
    datos = _datos_cuestionario(lead, r, estado)
    extra = {"extracted": extracted, "rag_estado": estado}
    rest = re.sub(r"\[фото[^\]]*\]", "", user_text or "").strip()
    # явный отказ от серьёзных отношений или женат — молча Ане (решение владелицы 2026-10-23)
    if (ruta != "servicio" and r.get("seria") == "no") or r.get("is_single") is False:
        return _silent(f"лид не прошёл первый вопрос: «{rest[:200]}»", kind=FILTRO,
                       rag_meta={**meta, "fuentes": ["cuestionario"]}, **extra)
    age = datos.get("age")
    if isinstance(age, int) and not (MIN_AGE <= age <= MAX_AGE):
        reply = await _scenario_reply(7 if age < MIN_AGE else 8) or _result(
            list(ai._AGE_OUT_OF_RANGE_BUBBLES), "block")
        reply.update(rag_meta={**meta, "fuentes": ["cuestionario"]}, **extra)
        return reply
    foto = _foto(lead, user_text)
    if ruta == "servicio":
        bubbles = cuestionario_servicio(lead, mem, datos, foto, rest, extracted, extra)
        if bubbles is None:
            return None
        foto_ok = foto
        pitch = bubbles[0] == servicio.GRACIAS and foto_ok
        literal = _result(bubbles, funnel_stage="pitched" if pitch else "qualifying",
                          rag_meta={**meta, "fuentes": ["service_pitch" if pitch else "cuestionario"],
                                    "literal": True}, **extra)
        return await _literal_checked(literal, lead, "cuestionario", meta)
    falta = cuestionario.faltantes(datos, ruta, foto)
    if ruta != "servicio" and r.get("seria") == "duda" and not has_question(rest):
        # «solo curiosidad», «no sé»: тепло, информация об ивенте, один мягкий возврат к анкете
        bubbles = [DUDA_OPENER]
        info = " ".join(b for b in (_bubbles_of(by_id.get("event_what")) +
                                    _bubbles_of(by_id.get("event_date_time"))) if b)
        if info:
            bubbles.append(info)
        if _datos_falta(falta) and ya.get("faltante") is None:
            back = cuestionario.mensaje_faltante(_datos_falta(falta), ruta, "").strip()
            bubbles.append("Si te animas, " + back[0].lower() + back[1:])
        literal = _result(bubbles, funnel_stage="qualifying",
                          rag_meta={**meta, "fuentes": ["cuestionario", "event_what"], "literal": True},
                          **extra)
        return await _literal_checked(literal, lead, "cuestionario", meta)
    if has_question(rest):
        # вопрос лида — отвечает модель по базе; недостающее — к её ответу, один раз
        mem["cuestionario_modo"] = {"ruta": ruta, "falta": falta, "extra": extra,
                                    "pedir": _cola_cuestionario(falta, ya, "")}
        return None
    merged = {**lead, **{k: v for k, v in extracted.items()}}
    thanks = cuestionario.gracias(ya.get("turnos_bot", 0), datos.get("name"))
    # к покупке: холост, имя, фото. Про серьёзные отношения не ответил — не блок (спросили один
    # раз в «Me falta saber»); «no» или неясно — уже молчание выше.
    # как раньше для ивента: имя и «холост» после двух вопросов (анкета и «Me falta saber») не
    # блокируют — «casado» уже молчание выше
    tries = ya.get("preguntas_calificacion") or {}
    single_ok = datos.get("is_single") is True or tries.get("is_single", 0) >= memory.MAX_SLOT_TRIES
    name_ok = bool(datos.get("name")) or tries.get("name", 0) >= memory.MAX_SLOT_TRIES
    if foto and single_ok and name_ok:
        if ruta == "servicio":
            rec = by_id.get("service_pitch")
            if rec and rec.get("literal"):
                pitch = _result(_bubbles_of(rec), funnel_stage="pitched",
                                rag_meta={**meta, "fuentes": ["service_pitch"], "literal": True}, **extra)
                return await _literal_checked(pitch, lead, "service_pitch", meta)
        else:
            venta = venta_tras_foto({**merged, "photo_received": True}, mem, by_id,
                                    user_text if "[фото одобрено" in (user_text or "")
                                    else "[фото одобрено]", requiere_datos=False)
            if venta:
                venta["after_media"] = []           # анкету уже задали целиком — не переспрашиваем
                venta.update(extra)
                venta["extracted"] = {**venta.get("extracted", {}), **extracted}
                checked = await _literal_checked(venta, lead, "venta_tras_foto", meta)
                if checked is not venta:
                    return checked
                venta["rag_meta"] = {**meta, "fuentes": ["venta_tras_foto", "cuestionario"]}
                await _attach_media_captions(venta, lead)
                return venta
    cola = _cola_cuestionario(falta, ya, thanks)
    if cola:
        bubbles = [cola]
    elif extracted or r.get("seria"):
        bubbles = [thanks + " 😊"]           # дал новые данные — коротко спасибо
    else:
        # ничего нового («ok», «jaja»): не крутим «gracias», отвечает модель (без вопросов анкеты)
        mem["cuestionario_modo"] = {"ruta": ruta, "falta": falta, "extra": extra, "pedir": None}
        return None
    literal = _result(bubbles, funnel_stage="qualifying",
                      rag_meta={**meta, "fuentes": ["cuestionario"], "literal": True}, **extra)
    return await _literal_checked(literal, lead, "cuestionario", meta)


# Голое приветствие без вопроса («hola», «buenas», «buenos días»): ответ всегда готовым текстом
# без модели, тишины не бывает (решение 2026-10-22: при выключенном ивенте модель на «Hola»
# сочинила описание агентства, проверка его отбросила, лид остался без ответа).
_BARE_GREETING_RE = re.compile(
    r"^\W*(?:(?:hola+|holi|buenas|buen[oa]s?\s+(?:d[ií]as?|tardes|noches)|buen\s+d[ií]a|"
    r"qu[eé]\s+tal|hey|saludos|que\s+onda|ana|anna|"
    # английский и русский — ответ всё равно на испанском (2026-10-22)
    r"hello|hi|good\s+(?:morning|afternoon|evening)|"
    r"привет\w*|здравствуй\w*|добр(?:ый|ое)\s+(?:день|утро|вечер))\W*)+$", re.IGNORECASE)

# Приветствие на первое «hola» — сценарий №1 дословно (greeting_hola). Пока ивент включён и
# его дата не прошла (по Мехико), в конец абзаца про ивент добавляется одна фраза (решение
# владелицы 2026-10-22). Сценарий №1 в БД не меняется.
# Тема ивента 18 ноября — маскарад (решение владелицы 2026-10-27, было Halloween). Берётся из настроек
# (event_theme_phrase). Пустая настройка — без фразы (2026-11-26); константа осталась для
# emojis_sin_tema и старых тестов. Имя константы прежнее.
HALLOWEEN_PHRASE = "Esta vez es una noche de máscaras 🎭"
_EVENT_PARAGRAPH_END = "una relación seria."
_EVENT_CITY_DEFAULT = "evento en CDMX"


def halloween_activo(settings: dict) -> bool:
    if settings.get("event_active") != "1":
        return False
    return (settings.get("event_date") or "") >= knowledge.today_cdmx()


# Города ивентов вне CDMX, которые узнаём в адресе (ревью 2026-11-26: «последняя часть после
# запятой» давала «evento en Q. Roo» / «evento en 77500»). Нет в списке — текст с CDMX как есть.
_EVENT_CITIES = ((re.compile(r"\bcanc[uú]n\b", re.IGNORECASE), "Cancún"),)


def event_city(settings: dict) -> str:
    """Город ивента вне CDMX, найденный в event_address по списку; иначе ''."""
    address = settings.get("event_address") or ""
    for pattern, name in _EVENT_CITIES:
        if pattern.search(address):
            return name
    return ""


def greeting_hola_bubbles(rec: dict | None, settings: dict) -> list[str]:
    bubbles = _bubbles_of(rec)
    if not halloween_activo(settings):
        # ивент выключен или прошёл (решение владелицы 2026-10-26): её предложение про ближайший ивент
        # убирается целиком («O, si prefieres algo más espontáneo, tenemos nuestro próximo evento…»),
        # остальной текст дословно
        out = [_drop_sentences(b, lambda x: bool(re.search(r"\bevento\b", x, re.IGNORECASE))) for b in bubbles]
        return [b for b in out if b.strip()]
    # Город ивента (2026-11-26: ивент 9 декабря в Канкуне): в её фразе «próximo evento en CDMX»
    # CDMX меняется на город, узнанный в адресе ивента (event_city: «Zona Hotelera, Cancún» →
    # Cancún). Город берём из адреса, а не из отдельной настройки: адрес правят в форме
    # мини-CRM, и город сменится вместе с ним.
    ciudad = event_city(settings)
    # Тема — только из настроек; пусто = без фразы (решение владелицы 2026-11-26: «темы нет»)
    tema = (settings.get("event_theme_phrase") or "").strip()
    out, added = [], False
    for b in bubbles:
        if not added and "evento" in b and b.endswith(_EVENT_PARAGRAPH_END):
            if ciudad:
                b = b.replace(_EVENT_CITY_DEFAULT, f"evento en {ciudad}")
            if tema:
                b = f"{b} {tema}"
            added = True
        out.append(b)
    return out


def is_bare_greeting(text: str) -> bool:
    return bool(_BARE_GREETING_RE.match((text or "").strip())) and "?" not in (text or "")


def _bubbles_of(rec: dict | None) -> list[str]:
    return [b.strip() for b in ((rec or {}).get("contenido_es") or "").split("\n\n") if b.strip()]


def saludo_fijo(user_text: str, mem: dict, by_id: dict) -> list[str] | None:
    """Ответ на голое приветствие из готовых текстов базы. None — не приветствие или
    подставить нечего (тогда — модель).
    - Анна ещё не представлялась и автоприветствия не было: greeting_hola (сценарий №1)
      и фраза про Хеллоуин, если ивент включён и не прошёл.
    - Иначе «¡Hola! 🤍» и вопрос по следующему слоту анкеты, если его сейчас можно задать."""
    if not is_bare_greeting(user_text):
        return None
    ya = mem["ya_hecho"]
    if not ya.get("presentacion") and not ya.get("auto_saludo"):
        return greeting_hola_bubbles(by_id.get("greeting_hola"), mem["settings"]) or None
    hola = (_bubbles_of(by_id.get("greeting_hola")) or [None])[0]
    question = slot_question(mem["calificacion"])
    return [hola, question] if hola and question else None


def revisar(out: dict, mem: dict, lead: dict, merged: dict, user_text: str,
            fichas: list[dict]) -> tuple[list[str], str | None, list[str]]:
    """Ответ модели → пузыри для лида: основной ответ плюс не больше одного шага (вопрос по
    слоту из paso_extra или следующий вопрос по слоту кодом), затем все проверки check_reply.
    lead — профиль до этого сообщения, merged — с данными из него."""
    answered = {k for k, v in out["extracted"].items() if v not in (None, "")}
    # Слоты с учётом данных из этого сообщения. Лид ответил на вопрос — прошлый вопрос не
    # «проигнорирован», оставшееся можно спросить сразу.
    cal_next = memory.calificacion(merged, mem["ya_hecho"], user_text,
                                   None if answered else mem["ultimo_mensaje_anna"],
                                   compra=bool(mem.get("compra_pendiente")))
    if mem.get("cuestionario_modo"):
        # анкету задали целиком: отдельных вопросов по слотам нет, недостающее добавит _generate
        cal_next = {**cal_next, "puede_preguntar": False}
    bubbles = list(out["bubbles"])
    if mem.get("modelo_agencia"):
        # режим model: вопрос шага пишет модель в своих пузырях (или в paso_extra), без кода слотов
        texto_paso = ((out.get("paso_extra") or {}).get("texto") or "").strip()
        paso = texto_paso if texto_paso and texto_paso not in bubbles else None
    else:
        paso = paso_extra_ok(out.get("paso_extra") or {}, cal_next)
    if paso:
        bubbles.append(paso)
    # Числа — из фич, которые модель видела, и карточки ивента: «10,000» из тарифа услуги
    # в ответе про ивент не пройдёт (code-review 2026-10-22).
    bubbles, reason, notes = check_reply(bubbles, mem=mem, fichas=fichas, lead=merged,
                                         user_text=user_text,
                                         dio_algo=lead_dio_algo(user_text, out["extracted"], lead),
                                         answered=answered, pregunta_siguiente=slot_question(cal_next),
                                         permitidos=slots_permitidos(cal_next))
    if (out.get("paso_extra") or {}).get("texto") and not paso:
        notes.append("paso_extra не вопрос по слоту — убран")
    return bubbles, reason, notes


async def _verbatim_scenario(vec: list[float]) -> dict | None:
    """Сценарий из VERBATIM_IDS с уверенным совпадением → дословный ответ (как legacy)."""
    literal = "[" + ",".join(repr(float(x)) for x in vec) + "]"
    rows = [dict(r) for r in await db.search_scenarios_by_vector(literal, 3)]
    if not rows or rows[0]["id"] not in VERBATIM_IDS:
        return None
    top = rows[0]
    ambiguous = len(rows) >= 2 and rows[0]["score"] - rows[1]["score"] < 0.05
    block = top.get("mode") == "bot_then_block" or top.get("blocks_lead")
    if ambiguous or top["score"] < (ai.FIXED_BLOCK_SCORE if block else ai.FIXED_SCORE):
        return None
    return top


async def _scenario_reply(sid: int) -> dict | None:
    row = await db.get_scenario_row(sid)
    return ai._fixed_reply(row) if row else None


async def over_hard_limit(phone: str | None) -> float | None:
    """Расход за сутки превысил жёсткий лимит → сумма, иначе None. Сбой чтения — не блокируем."""
    try:
        raw = (await db.get_settings([HARD_LIMIT_KEY])).get(HARD_LIMIT_KEY)
        limit = float(raw) if raw and raw.strip() else HARD_LIMIT_DEFAULT_USD
        spent = await db.get_daily_amount(COST_COUNTER)
    except Exception:
        logger.exception("rag: не прочитала дневной лимит расхода")
        return None
    if spent < limit:
        return None
    day = knowledge.today_cdmx()
    if _hard_limit_alerted["day"] != day:
        _hard_limit_alerted["day"] = day
        await _tech_alert(f"режим rag: расход за сутки ${spent:.2f} ≥ лимита ${limit:.2f} — "
                          f"OpenAI не зову до завтра, лиды уходят Ане", phone)
    return spent


async def generate_reply(lead: dict, history: list[dict], user_text: str) -> dict:
    """Ответ в режиме rag. Контракт результата тот же, что у ai.generate_reply, плюс
    silent_reason (текст алерта Ане) и rag_estado (сохраняет main)."""
    prompt = load_prompt()          # нет промпта → NotImplementedError → legacy
    cost = Cost()
    lead = dict(lead or {})
    spent = await over_hard_limit(lead.get("phone"))
    if spent is not None:
        result = _silent(f"дневной лимит расхода OpenAI исчерпан (${spent:.2f}) — ответь сама")
        result["rag_meta"] = {"usd": 0.0, "tokens": {}, "fuentes": ["hard_limit"]}
        return result
    try:
        result = await _generate(lead, user_text, prompt, cost)
        nuevo = lead.pop("_interes_nuevo", None)
        if nuevo:
            result["extracted"] = {**(result.get("extracted") or {}), "interest": nuevo}
            if nuevo == "agency" and lead.get("funnel_stage") != "event_attended":
                # ушёл из ивента в агентство: напоминания об ивенте ему не нужны (ревью)
                result["extracted"]["selected_service"] = "agency"
    except Exception as e:
        logger.exception("rag: сбой режима")
        await _tech_alert(repr(e), lead.get("phone"))
        result = _silent(f"техническая ошибка: {motivo_tecnico(e)}", kind=TECNICO)
    finally:
        await _record_daily_cost(cost)
    interes_en_extracted(result, lead, user_text)
    meta = result.setdefault("rag_meta", {})
    meta["usd"] = round(cost.usd, 5)
    meta["tokens"] = dict(cost.tokens)
    logger.info("rag [%s]: action=%s etapa=%s slot=%s fuentes=%s memoria≈%s tok "
                "tokens=%s usd=%.4f notas=%s", lead.get("phone"), result["action"],
                meta.get("etapa"), meta.get("slot"), meta.get("fuentes"),
                meta.get("memoria_tokens"), cost.tokens, cost.usd, meta.get("notas"))
    return result


async def _interes_del_turno(lead: dict, mem: dict, user_text: str, cost: Cost) -> tuple | None:
    """Текущий интерес по всему разговору (решение 2026-10-26): модель интереса только при словах
    другой ветки, страховка кодом. Возврат (было, стало) или None — интерес не меняется."""
    viejo = lead.get("interest")
    last = mem.get("ultimo_mensaje_anna") or ""
    if not interes.necesita_modelo(user_text, viejo, last):
        return None
    historial = [{"lead": memory.autor(m) == "lead", "texto": m.get("text") or ""}
                 for m in mem.get("prior") or []]
    propuesta = await interes.clasificar(historial, user_text, viejo, _chat, cost)
    nuevo = interes.confirmado(propuesta, viejo, user_text, last,
                               interes.evento_vigente(mem.get("settings") or {}))
    logger.info("interes [%s]: %s → модель %s → %s", lead.get("phone"), viejo, propuesta, nuevo or viejo)
    return (viejo, nuevo) if nuevo else None


async def _generate(lead: dict, user_text: str, prompt: str, cost: Cost) -> dict:
    mem = await memory.build(lead, user_text)
    cambio = await _interes_del_turno(lead, mem, user_text, cost)
    if cambio:
        lead["interest"] = cambio[1]
        lead["_interes_nuevo"] = cambio[1]          # generate_reply кладёт в extracted (main сохранит)
        mem = await memory.build(lead, user_text)   # анкета и маршрут — по новому интересу
        mem["cambio_interes"] = cambio
    if modo_agencia(mem.get("settings") or {}) == "agente":
        # agency_mode='model' (решение владелицы 2026-10-26): весь разговор ведёт агент с поиском по базе,
        # код только страхует (agente.py); остальное ниже — режимы templates и model_v1
        import agente
        return await agente.responder(lead, user_text, cost, mem)
    if modo_agencia(mem.get("settings") or {}) == "agent":
        # agency_mode='agent' (2026-10-31): агент с инструментами, код только проверяет
        import agente_tools
        return await agente_tools.responder(lead, user_text, cost, mem)
    result = tras_interes(await _generate_turno(lead, user_text, prompt, cost, mem), lead, mem, user_text)
    result = await sin_aplazar(result, lead, mem, user_text)
    if not mem.get("modelo_agencia"):
        if mem.get("datos_turno"):
            # режим model, первый ответ кодом (её приветствие): данные из этого сообщения тоже в профиль —
            # иначе следующим ходом её анкета спросила бы уже сказанное (прогон 2026-10-26)
            result = {**result, "extracted": con_datos(result.get("extracted"), mem)}
        return con_preguntas_pendientes(con_saludo_previo(result, mem), mem, user_text)
    result = await _revision_modelo(result, lead, user_text, prompt, cost, mem)
    if result.get("messages"):
        result = {**result, "messages": sin_relleno(sin_doble_gracias(result["messages"]))}
    # данные лида из этого сообщения — во всех путях ответа (готовые шаги, запись, тишина), как в n8n
    return con_preguntas_pendientes(
        con_saludo_previo({**result, "extracted": con_datos(result.get("extracted"), mem)}, mem), mem, user_text)


# Ходы, где ответ на вопрос — следующий шаг по правилам, а не потерянный вопрос: её уточнение «¿Qué te interesa
# más…?» на общий вопрос о цене, повторный вопрос («como te comentaba»), выбор ветки при двух интересах,
# запись на звонок («¿te parece a las 5?» — согласование времени).
_SIN_REVISAR_FUENTES = {"precio_aclarar", "repeticion", "interes_ambos", "agenda"}


def con_preguntas_pendientes(result: dict, mem: dict, user_text: str) -> dict:
    """Ни один вопрос лида не теряется молча (решение владелицы 2026-10-26). Ответы, которые верификатор на
    полноту не проверял (её дословные тексты и шаги кодом в обеих ветках, ответы модели ветки ивента): вопрос
    лида, на который ответ не отвечает, — тихое уведомление Ане «ℹ️ Бот ответил не на всё» со списком.
    Текст лиду не меняется."""
    if result.get("action") != "respond" or not result.get("messages") or result.get("sin_envio") \
            or result.get("sin_respuesta") or mem.get("repregunta") or es_charla(user_text):
        return result
    if mem.get("agencia") and _de_modelo(result):
        return result                  # ответ модели ветки агентства — полноту уже проверил верификатор
    if set((result.get("rag_meta") or {}).get("fuentes") or []) & _SIN_REVISAR_FUENTES:
        return result
    pendientes = cobertura.sin_cubrir(user_text, list(result["messages"]) + list(result.get("after_media") or []))
    if not pendientes:
        return result
    meta = dict(result.get("rag_meta") or {})
    meta["notas"] = list(meta.get("notas") or []) + [f"вопрос без ответа — «ℹ️» Ане: {pendientes}"]
    return {**result, "sin_respuesta": pendientes, "rag_meta": meta}


def _precio_pendiente(lead: dict, mem: dict, cal: dict, user_text: str) -> bool:
    """Лид спросил цену, бот уточнил «¿Qué te interesa más…?», лид выбрал услугу (не новый вопрос о цене).
    Выбор — по интересу или по словам ответа («la búsqueda personalizada»); маршрутизацию не трогаем."""
    previos = _lead_previos(mem)
    if previos and previos[-1].strip() == (user_text or "").strip():
        previos = previos[:-1]                 # текущее сообщение уже в истории
    previo = (previos or [""])[-1]
    t = user_text or ""
    # короткий ответ-выбор («el servicio», «la búsqueda personalizada»), без вопроса, без ивента и без «ambos»
    elige_servicio = "?" not in t and len(_words(t)) <= 6 and not re.search(
        r"\bevento\b|\bambos\b|\blos\s+dos\b", t, re.IGNORECASE) and (
        lead.get("interest") == "agency" or bool(re.search(
            r"\bse?r?vicio\b|b[uú]squeda|personalizad|matchmaking", t, re.IGNORECASE)))
    return elige_servicio and interes.PREGUNTA_PREFERENCIA in (mem.get("ultimo_mensaje_anna") or "") \
        and servicio.pregunta_precio(previo, "servicio") and not servicio.pregunta_precio(user_text, "servicio")


def con_saludo_previo(result: dict, mem: dict) -> dict:
    """Режим model, первый ответ бота, который пишет модель: её приветствие дословно, потом ответ одним
    сообщением (без своего приветствия и представления модели). Тишина — без приветствия."""
    saludo = mem.pop("saludo_previo", None)
    msgs = list(result.get("messages") or [])
    if not saludo or result.get("action") != "respond" or not msgs or result.get("sin_envio"):
        return result
    meta = result.get("rag_meta") or {}
    if meta.get("literal") and any(_SALUDO_INICIO_RE.search(b) for b in msgs):
        # её готовый первый текст уже здоровается (приветствие, BIENVENIDA), в том числе не первым пузырём:
        # фото первым сообщением — «¡Gracias por tu foto!» и её приветствие (прогон 2026-10-26: приветствие
        # уходило дважды, 6 пузырей)
        return result
    if meta.get("literal"):
        return {**result, "messages": list(saludo) + msgs}       # её текст после приветствия, как есть
    resto = []
    for b in msgs:
        b = _SALUDO_PREFIJO_RE.sub("", b, count=1)          # «¡Hola! », «Hola, …» — только начало, ответ остаётся
        b = _drop_sentences(b, lambda x: bool(_SOY_ANNA_RE.search(x)) and len(_words(x)) <= 10)
        b = _capitalize(_EMOJI_RE.sub("", b).strip())         # эмодзи уже в её приветствии (лимит на ход)
        if b and not re.fullmatch(r"[\W_]*", b):
            resto.append(b)
    return {**result, "messages": list(saludo) + ([" ".join(resto)] if resto else [])}


_SALUDO_PREFIJO_RE = re.compile(r"^\W*(?:hola|buen[oa]s\s+(?:d[ií]as|tardes|noches))\b[\s,!.¡]*", re.IGNORECASE)


async def _revision_modelo(result: dict, lead: dict, user_text: str, prompt: str, cost: Cost,
                           mem: dict) -> dict:
    """Режим model: общая проверка перед отправкой и одна повторная генерация."""
    result = _repetido_no_silencio(result)
    if result.get("action") != "respond":
        return result
    # Режим model: общая проверка перед отправкой (решение владелицы 2026-10-26). Ответ модели —
    # одна повторная генерация с указанием, что не так; дословные и кодовые — только без плохого пузыря.
    if (set((result.get("rag_meta") or {}).get("fuentes") or []) & {"agenda"}):
        # запись на звонок (предложение, подтверждение, имя и почта) — тексты кодом, не проверяем на повтор
        return result
    probs = revision_previa(result.get("messages") or [], mem, lead, user_text, result.get("extracted"))
    if result.pop("_repetido", False):
        probs = probs or [(-1, "repite lo que ya dijiste en tus últimos mensajes")]
    if probs and not _de_modelo(result):
        probs = [p for p in probs if p[1].startswith("saluda")]   # готовые тексты — только приветствие
    if probs and _de_modelo(result):
        mem["revision_previa"] = [p for _, p in probs]
        logger.info("rag модель агентства: проверка перед отправкой %s — повторная генерация", probs)
        r2 = tras_interes(await _generate_turno(lead, user_text, prompt, cost, mem), lead, mem, user_text)
        r2 = _repetido_no_silencio(await sin_aplazar(r2, lead, mem, user_text))
        if r2.get("action") != "respond":
            return r2
        p2 = revision_previa(r2.get("messages") or [], mem, lead, user_text, r2.get("extracted"))
        if r2.pop("_repetido", False):
            p2 = p2 or [(-1, "repite lo que ya dijiste en tus últimos mensajes")]
        if not p2:
            return {**r2, "messages": _hasta_dos_emojis(r2.get("messages") or [])}
        result, probs = r2, p2
    if probs:
        result = seguro(result, probs, mem, user_text, lead)
    return {**result, "messages": _hasta_dos_emojis(result.get("messages") or [])}


async def _generate_turno(lead: dict, user_text: str, prompt: str, cost: Cost, mem: dict) -> dict:
    pre = pre_repeticion(mem, user_text)
    if pre is not None:
        return pre

    async def otra_vez(no_repetir: list[str]) -> dict:
        mem["no_repetir"] = no_repetir
        return sin_tema_repetido(await _generate_core(lead, user_text, prompt, cost, mem), mem)
    result = sin_tema_repetido(await _generate_core(lead, user_text, prompt, cost, mem), mem)
    if result.get("action") == "silent" and es_charla(user_text) \
            and result.get("silent_kind") == VERIFICACION:
        # на «ok», «gracias», «😊» проверки ничего не оставили — просто не отвечаем, без алерта
        return {**_result([]), "sin_envio": True, "rag_meta": result.get("rag_meta") or {}}
    return await guardia_repeticion(result, mem, lead, user_text, otra_vez)


# ───────────────────────── защита от повторов (раунд 2026-10-24) ─────────────────────────

def _salientes(mem: dict, n: int | None = None) -> list[str]:
    out = [m.get("text") or "" for m in mem.get("prior") or []
           if memory.autor(m) in ("anna_bot", "anya_manual")]
    return out[-n:] if n else out


def _lead_previos(mem: dict) -> list[str]:
    return [m.get("text") or "" for m in mem.get("prior") or [] if memory.autor(m) == "lead"]


def pre_repeticion(mem: dict, user_text: str) -> dict | None:
    """Лид снова спрашивает уже отвеченный факт: второй раз — mem["repregunta"] (короткий ответ
    «как я говорила», без ссылок и цифр), третий — тишина и Аня."""
    dichos = antirepeticion.hechos_en("\n".join(_salientes(mem)))
    for tema in antirepeticion.temas_preguntados(user_text) & dichos:
        veces = antirepeticion.veces_preguntado(tema, _lead_previos(mem)) + 1
        if veces >= 3:
            return _silent(f"лид в третий раз спрашивает одно и то же ({tema}) — ответь сама",
                           kind=FUERA_DE_BASE, rag_meta={"fuentes": ["repeticion"]})
        if veces == 2:
            mem["repregunta"] = tema
    return None


def _slots_llenos(lead: dict, mem: dict) -> set[str]:
    cal = mem.get("calificacion") or {}
    ten = cal.get("tenemos") or {}
    out = {s for s in ("name", "age", "profession", "email") if lead.get(s) or ten.get(s)}
    if lead.get("is_single") is not None or ten.get("is_single") is not None:
        out.add("is_single")
    if lead.get("photo_received") or ten.get("photo"):
        out.add("photo")
    if lead.get("city"):
        out.add("city")
    return out


def _filtrar(bubbles: list[str], mem: dict, lead: dict, user_text: str, modelo: bool) -> tuple[list[str], list[str]]:
    """(оставленные пузыри, повторы). Модельный ответ: без вопросов по заполненным слотам и
    спрошенным в последних 10 сообщениях, без фактов, уже сказанных в диалоге (если лид их не
    переспросил). Любой ответ: без пузырей, повторяющих последние исходящие (готовые тексты
    воронки — раз за диалог)."""
    salientes = _salientes(mem, antirepeticion.VENTANA)
    todo = _salientes(mem)
    llenos = _slots_llenos(lead, mem)
    recientes = set().union(*[antirepeticion.slots_preguntados(t) for t in salientes]) if salientes else set()
    if mem.get("modelo_agencia") and (_PREGUNTA_FOTO_RE.search(user_text or "") or (
            has_question(user_text) and re.search(r"\bfotos?\b", user_text or "", re.IGNORECASE))):
        recientes = recientes - {"photo"}      # «¿para qué las fotos?» — ответ может снова попросить фото
    dichos = antirepeticion.hechos_en("\n".join(todo))
    pedidos = antirepeticion.temas_preguntados(user_text)
    link = (mem["settings"].get("event_link") or "").strip()
    pide_link = bool(_LINK_REQUEST_RE.search(user_text or "")) or is_purchase(user_text or "")
    if pide_link and not modelo:
        return list(bubbles), []       # лид сам снова просит ссылку — готовый шаг покупки целиком
    # ссылка (кроме ссылки на билет), уже отправленная этому лиду, — вырезается из любого текста
    ya_links = {_norm_url(u) for t in todo for u in _URL_RE.findall(t)}
    limpias = []
    for b in bubbles:
        for u in _URL_RE.findall(b):
            if _norm_url(u) in ya_links and not (link and _norm_url(u) == _norm_url(link)):
                b = b.replace(u, " ")
        b = re.sub(r"[ \t]+\n|\n[ \t]+", "\n", b).strip()
        if b and not re.fullmatch(r"(?is)\W*(?:aqu[ií]\s+puedes\s+verlo\s+en\s+m[aá]s\s+detalle|"
                                  r"here\s+you\s+can\s+see\s+more)\W*", b):
            limpias.append(b)
    bubbles = limpias
    out, repetidos = [], []
    ultimos3 = {antirepeticion.normalizar(t) for t in _salientes(mem, 3)}
    todos = {antirepeticion.normalizar(t) for t in todo}
    for b in bubbles:
        if modelo:
            b = _drop_sentences(b, lambda s: bool(antirepeticion.slots_preguntados(s) & (llenos | recientes)))
            b = _drop_sentences(b, lambda s: bool((antirepeticion.hechos_en(s) & dichos) - pedidos))
            if not b.strip():
                continue
        if pide_link and link and (link in b or "[event_link]" in b):
            out.append(b)
            continue
        if modelo:
            rep = antirepeticion.es_repeticion(b, salientes)
        else:
            # готовые тексты: длинный — раз за диалог (точное совпадение), короткая реакция — не
            # чаще раза в 3 исходящих
            n = antirepeticion.normalizar(b)
            rep = n in ultimos3 if antirepeticion.es_reaccion_corta(b) else n in todos
            if rep and antirepeticion.es_reaccion_corta(b):
                # благодарность готового шага — другой её вариант, не выброс (заход раз в 3 ответа)
                alt = next((g for g in _variantes_gracias(lead, b)
                            if antirepeticion.normalizar(g) not in ultimos3), None)
                if alt:
                    out.append(alt)
                    continue
        if rep:
            repetidos.append(b)
            continue
        out.append(b)
    return out, repetidos


def _variantes_gracias(lead: dict, bubble: str) -> list[str]:
    """Варианты её благодарности («¡Muchas gracias!», «¡Gracias, Имя!», «¡Qué bien, gracias!»)
    с тем же хвостом-эмодзи, если пузырь — одна из них."""
    name = lead.get("name") or ai._plausible_name(lead.get("whatsapp_name"))
    base = [g.format(name=name or "") for g in cuestionario._GRACIAS if name or "{name}" not in g]
    for g in base:
        if bubble.startswith(g):
            tail = bubble[len(g):]
            return [x + tail for x in base if x != g]
    return []


# Ходы, которые собирает код (без модели), хотя в rag_meta нет «literal».
_FUENTES_CODIGO = {"venta_por_compra", "venta_tras_foto", "venta_tras_datos", "cuestionario",
                   "service_pitch", "servicio_sin_precio", "codigo_novia_rusa"}


def _tope_burbujas(bubbles: list[str], tope: int = 3) -> list[str]:
    if len(bubbles) <= tope:
        return bubbles
    return bubbles[:tope - 1] + ["\n".join(bubbles[tope - 1:])]


async def guardia_repeticion(result: dict, mem: dict, lead: dict, user_text: str, otra_vez) -> dict:
    """Общая защита от повторов (все ветки rag): повтор — одна повторная попытка с «не повторяй»,
    потом повтор выбрасывается; ничего не осталось — короткую реакцию просто не шлём, содержательный
    ответ — тишина и Аня («повтор уже сказанного»). Не больше 3 пузырей; имя лида — не чаще раза
    в 4 ответа."""
    if result.get("action") != "respond" or not result.get("messages"):
        return result
    if (result.get("agenda") or {}).get("paso") in agenda.RESERVA:
        # запись на звонок уже сделана (Google + БД) — подтверждение лиду не вырезаем
        return result
    if (result.get("agenda") or {}).get("paso") == "calificacion":
        # просит звонок до анкеты или фото — «¡Claro! 😊» и её анкета или фото снова, дословно (решение 2026-10-28)
        return result
    meta_r = result.get("rag_meta") or {}
    modelo = not meta_r.get("literal") and not (set(meta_r.get("fuentes") or []) & _FUENTES_CODIGO)
    original = list(result["messages"])
    msgs, rep = _filtrar(result["messages"], mem, lead, user_text, modelo)
    guard_notas = []
    if rep:
        guard_notas.append(f"дубль-гард: повтор {rep}")
    if len(msgs) + len(rep) < len(original) or any(m not in original for m in msgs):
        guard_notas.append("дубль-гард: вырезан вопрос по слоту, повтор факта или заход")
    if rep and modelo and not mem.get("no_repetir"):
        guard_notas.append("дубль-гард: повторная попытка")
        logger.info("rag: повтор уже сказанного %s — повторная попытка", rep)
        nuevo = await otra_vez(rep)
        if nuevo.get("action") != "respond" or not nuevo.get("messages"):
            return nuevo
        result = nuevo
        msgs, rep2 = _filtrar(result["messages"], mem, lead, user_text, True)
        rep = rep + rep2
    if not msgs:
        # повторный вопрос лида, а модель и после повторной попытки повторила сказанное (повтор
        # пузыря или уже сказанные факты) — короткое «como te comentaba» (ветка агентства)
        corta = como_te_comentaba(mem, lead)
        if corta:
            meta = dict(result.get("rag_meta") or {})
            meta["notas"] = list(meta.get("notas") or []) + guard_notas + [
                "дубль-гард: повтор и после повторной попытки — короткое «como te comentaba»"]
            return {**result, "messages": [corta], "rag_meta": meta}
        if rep and all(antirepeticion.es_reaccion_corta(r) for r in rep):
            return {**result, "messages": [], "sin_envio": True}
        if rep:
            return _silent("повтор уже сказанного", kind=VERIFICACION,
                           rag_meta=result.get("rag_meta") or {})
        return {**result, "messages": [], "sin_envio": True}
    if modelo:
        nombre = lead.get("name") or ai._plausible_name(lead.get("whatsapp_name"))
        if nombre and any(re.search(rf"\b{re.escape(nombre)}\b", t) for t in _turnos_bot(mem, 3)):
            msgs = [quitar_nombre(b, nombre) for b in msgs]
            msgs = [b for b in msgs if b.strip()]
        if not msgs:
            return {**result, "messages": [], "sin_envio": True}
    if guard_notas:
        meta = dict(result.get("rag_meta") or {})
        meta["notas"] = list(meta.get("notas") or []) + guard_notas
        result = {**result, "rag_meta": meta}
    return {**result, "messages": _tope_burbujas(msgs)}


# Повторный вопрос лида, модель и после повторной попытки повторила сказанное (ветка агентства,
# решение Арины 2026-10-24): одно короткое предложение в её тоне, без ссылок и цифр.
_COMO_TE_COMENTABA = {
    "cuenta_agencia": "Como te comentaba, puedes ver nuestra cuenta de Instagram arriba 😊",
    "blog": "Como te comentaba, puedes ver nuestra cuenta de Instagram arriba 😊",
    "sitio": "Como te comentaba, el enlace a la página está arriba 😊",
}
COMO_TE_COMENTABA = "Como te comentaba arriba 😊"


def como_te_comentaba(mem: dict, lead: dict) -> str | None:
    """Короткий ответ на повторный вопрос (второй раз; третий — тишина в pre_repeticion).
    Только ветка агентства; та же фраза уже уходила — None (тишина, как раньше)."""
    tema = mem.get("repregunta")
    if not tema or not es_agencia(lead, mem.get("calificacion")):
        return None
    frase = _COMO_TE_COMENTABA.get(tema, COMO_TE_COMENTABA)
    if antirepeticion.normalizar(frase) in {antirepeticion.normalizar(t) for t in _salientes(mem)}:
        return None
    return frase


def sin_zacin(bubble: str, mem: dict) -> str:
    """«Perfecto, Luis! 😊», «¡Perfecto!», «Genial, Luis!» — запрещённый заход в короткой реакции:
    остаток без захода и имени, а если остатка нет — короткое «Va» или «Genial» (то, чего не было в
    последних трёх ответах), без имени (решение Арины 2026-10-24)."""
    m = conversation_rules.BANNED_OPENER_RE.search(bubble or "")
    if not m:
        return bubble
    rest = re.sub(r"^\s*,?\s*(?:[A-ZÁÉÍÓÚ][a-záéíóúñ]+)?\s*[,.!]*\s*", "", bubble[m.end():], count=1)
    if re.search(r"\w", antirepeticion.normalizar(rest)):
        return _capitalize(rest.strip())
    recientes = {antirepeticion.normalizar(t) for t in _salientes(mem, 3)}
    return next((x for x in ("Va", "Genial") if antirepeticion.normalizar(x) not in recientes), "Va")


# «¿es real? ¿no es estafa?» — сомнение: рядом с аккаунтом агентства её личный из ФАКТОВ.
_DUDA_RE = re.compile(r"\bes\s+real\b|\bson\s+reales\b|estafa|fraude|\bfake\b|confiable|\bscam\b|"
                      r"\bes\s+verdad\b|\bes\s+en\s+serio\b", re.IGNORECASE)


def con_cuenta_personal(bubbles: list[str], user_text: str, recs: list[dict]) -> list[str]:
    """Сомнение лида и в ответе аккаунт агентства, а личного аккаунта Ани нет — добавляем
    «mi cuenta personal: @…» (ник из факта anya_instagram); вопрос в конце убираем."""
    if not _DUDA_RE.search(user_text or ""):
        return bubbles
    ficha = next((r for r in recs or [] if r.get("id") == "anya_instagram" and r.get("activo", True)), None)
    nick = (_NICK_RE.findall((ficha or {}).get("contenido_es") or "") or [None])[0]
    texto = " ".join(bubbles)
    if not nick or nick in texto or "@matchmatchagency" not in texto:
        return bubbles
    out = []
    for b in bubbles:
        if "@matchmatchagency" in b and nick not in " ".join(out):
            b = re.sub(r"[\s.]+$", "", b) + f", y mi cuenta personal: {nick}"
        out.append(b)
    out = [_drop_sentences(b, lambda x: "?" in x) for b in out]
    return [b for b in out if b.strip()]


_PALABRAS_VACIAS = {"como", "cuanto", "cuanta", "cuantos", "cuantas", "donde", "cuando", "quien", "quienes",
                    "cual", "cuales", "tienen", "tiene", "puedo", "pueden", "puede", "para", "esta", "estan",
                    "hacen", "hace", "ustedes", "tambien", "pero", "porque", "sobre", "ellas"}


def _claves(q: str) -> set[str]:
    return {w for w in antirepeticion.normalizar(q).split() if len(w) >= 4 and w not in _PALABRAS_VACIAS}


def _misma_pregunta(a: str, b: str) -> bool:
    ka, kb = _claves(a), _claves(b)
    if ka and kb:
        return bool(ka & kb)
    return antirepeticion.normalizar(a) == antirepeticion.normalizar(b)


def unir_preguntas(preguntas: list[str]) -> list[str]:
    out: list[str] = []
    for q in preguntas:
        q = (q or "").strip()
        if q and not any(_misma_pregunta(q, o) for o in out):
            out.append(q)
    return out


def sin_respuesta_real(user_text: str, bubbles: list[str], preguntas: list[dict]) -> list[str]:
    """Вопросы лида, на которые ответ действительно не отвечает (раунд 2026-10-24):
    - верификатор сказал «не отвечено» или «отвечено без фактов», а ответ не по теме вопроса;
    - вопрос из письма, которого нет в списке верификатора (письмо с несколькими вопросами);
    - кроме тех, где в ответе уже есть факт по теме («¿es estafa?» и в ответе @matchmatchagency, «¿cuántas
      fotos?» и «2 o 3») и кроме вежливых «¿cómo estás?».
    «Отвечено без фактов» (hay_dato=false) и ответ по теме — отвечено: утверждения без источника режет проверка
    фактов (прогон по реальным вопросам 2026-10-26: «2 o 3», «Sí, claro» уходили с «Te platico…» и ложным «ℹ️»)."""
    texto = " ".join(bubbles)
    en_respuesta = antirepeticion.hechos_en(texto)

    def cubierta(q: str) -> bool:
        if cobertura.es_cortesia(q) or antirepeticion.temas_preguntados(q) & en_respuesta:
            return True
        if cobertura.temas_de(q) and cobertura.cubierta(q, texto):
            return True
        return bool(_DUDA_RE.search(q)) and bool(en_respuesta & {"cuenta_agencia", "parejas", "tres_anos", "blog"})

    def sin_responder(p: dict) -> bool:
        q = str(p.get("texto") or "")
        if not p.get("respondida"):
            return True
        # «отвечено», но фактов нет: верим, только если ответ по теме вопроса («¿dónde viven?» и ответ про
        # языки — не ответ)
        return p.get("hay_dato") is False and not cobertura.cubierta(q, texto, estricta=True)

    out = [str(p.get("texto") or "") for p in preguntas
           if sin_responder(p) and not cubierta(str(p.get("texto") or ""))]
    if preguntas and "?" in (user_text or ""):
        for q in cobertura.preguntas(user_text):
            if not any(_misma_pregunta(q, str(p.get("texto") or "")) for p in preguntas) and not cubierta(q):
                out.append(q)
    return unir_preguntas(out)


def sin_tema_repetido(result: dict, mem: dict) -> dict:
    """Тему ивента («Esta vez es una noche de máscaras 🎭») говорим один раз за диалог: уже
    сказали — из нового ответа фразу убираем (решение Арины 2026-10-23: спросит — ответим)."""
    if not mem["ya_hecho"].get("halloween_mencionado"):
        return result
    theme = (mem["settings"].get("event_theme_phrase") or "").strip()
    out = []
    for b in result.get("messages") or []:
        b = b.replace("[event_theme_phrase]", "")
        if theme:
            b = b.replace(theme, "")
        b = re.sub(r"[ \t]+(\n|$)", r"\1", b)
        b = re.sub(r"[ \t]{2,}", " ", b).strip()
        if b:
            out.append(b)
    if out != (result.get("messages") or []):
        result = {**result, "messages": out}
        result.setdefault("rag_meta", {}).setdefault("notas", []).append("убрала повтор темы ивента")
    return result


async def _generate_core(lead: dict, user_text: str, prompt: str, cost: Cost, mem: dict) -> dict:
    settings = mem["settings"]
    mem["compra_pendiente"] = compra_pendiente(mem, user_text)
    if mem["compra_pendiente"]:
        # хочет купить: возраст и профессию не спрашиваем, следующий вопрос — фото
        mem["calificacion"] = memory.calificacion(lead, mem["ya_hecho"], user_text,
                                                  mem["ultimo_mensaje_anna"], compra=True)
    cal = mem["calificacion"]
    meta = {"etapa": cal["etapa"], "slot": cal["siguiente"]}
    # Режим model ветки агентства (решение владелицы 2026-10-26): лид агентства или первый контакт
    # без ясного интереса — ответы пишет модель по образцам Ани; шаблоны кодом по триггеру не шлём.
    # Ивент, жёсткие рамки, запись на звонок, английский, граница запуска — как раньше.
    modelo_ag = modo_agencia(settings) == "model" and (
        es_agencia(lead, cal) or (not lead.get("interest") and cal.get("ruta") == "sin_definir"))
    # Первый ответ бота лиду (решение владелицы 2026-10-26): как в режиме templates — её приветствие
    # дословно (greeting_hola / greeting_service / greeting_event, тот же выбор и та же логика про ивент),
    # её готовые шаги на то же сообщение; модель — только там, где templates тоже отвечает моделью.
    # Живая модель с её образцами — со второго ответа.
    primer = modelo_ag and not _salientes(mem)
    modelo_pre = modelo_ag and not primer
    # её приветствие перед ответом модели — только если автоприветствия WhatsApp ещё не было (ревью)
    saludo_codigo = primer and not mem["ya_hecho"].get("auto_saludo")
    mem["modelo_agencia"] = modelo_pre
    if modelo_ag:
        meta["modo"] = "model" if modelo_pre else "model_primer_contacto"
        mem["datos_turno"] = datos_de_texto(user_text, mem)

    if len(mem["prior"]) > memory.WINDOW:
        try:
            await maybe_refresh_summary(lead, mem, cost)
        except Exception:
            logger.exception("rag: сводка памяти перед ответом упала")

    query = user_text
    if len((user_text or "").split()) < 4 and mem["ultimo_mensaje_anna"]:
        query = f"{mem['ultimo_mensaje_anna']} {user_text}"
    # Склейка с последней репликой Анны — только для поиска по базе знаний. Дословные
    # блок-сценарии ищем по одному тексту лида, как legacy (иначе «45» после «¿Qué edad
    # tienes?» могло набрать порог блока №7/№8).
    texts = [user_text or ""] + ([query] if query != user_text else [])
    vecs = await _embed_batch(texts, cost)
    vec_user, vec = vecs[0], vecs[-1]

    # 0. Возврат (решение владелицы 2026-10-26): кодом, обе ветки, до и после оплаты — её фраза
    # сценария №42, ручной режим и алерт Ане и Арине «возврат».
    if es_reembolso(user_text):
        return await reembolso_paso(meta)
    # 0.1. Лид оплатил текущий ивент (Аня подтвердила или бот уже ответил на скрин её ACK) — бот
    # молчит: без ответа, без ручного режима и без алерта (решение 2026-10-26). Напоминание перед
    # ивентом шлёт планировщик, как раньше.
    ya0 = mem.get("ya_hecho") or {}
    if ya0.get("boleto_comprado") or ya0.get("pago_avisado"):
        logger.info("rag [%s]: лид оплатил ивент — бот молчит", lead.get("phone"))
        return {**_result([]), "sin_envio": True, "aviso_pagado": True,
                "rag_meta": {**meta, "fuentes": ["pagado_silencio"]}}

    # 1. Дословные сценарии (бот?, блоки) — как в legacy, без модели.
    try:
        top = await _verbatim_scenario(vec_user)
    except Exception:
        logger.exception("rag: поиск дословных сценариев упал")
        top = None
    if top:
        reply = ai._fixed_reply(top)
        reply["rag_meta"] = {**meta, "fuentes": [f"scenario:{top['id']}"]}
        return await _literal_checked(reply, lead, f"scenario:{top['id']}", meta)

    # 1.5. Первое сообщение про обе ветки — её текст про ивент и подбор, один вопрос (2026-10-26).
    ambos = ambos_primero(lead, mem)
    if ambos:
        ambos["rag_meta"] = {**meta, "fuentes": ["interes_ambos"], "literal": True}
        return await _literal_checked(ambos, lead, "interes_ambos", meta)

    # 2. base_script при точном совпадении ситуации.
    recs = knowledge.usable(await knowledge.records(), settings, knowledge.today_cdmx())
    by_id = {r["id"]: r for r in recs}
    if saludo_codigo:
        # первый ответ бота (решение 2026-10-26): её приветствие дословно перед любым ответом, который сам не
        # здоровается (её фраза о цене, уточнение, ответ модели одним сообщением); её приветствия greeting_*
        # и тишина — как есть (con_saludo_previo)
        mem["saludo_previo"] = greeting_hola_bubbles(by_id.get("greeting_hola"), settings)
    for rid in CODE_LITERAL_IDS:
        if modelo_pre and rid in ("greeting_hola", "greeting_service", "service_pitch"):
            continue                    # режим model: приветствие и шаг после фото пишет модель
        rec = by_id.get(rid)
        if rec and rec.get("literal") and situacion_ok(rec.get("situacion") or {}, mem,
                                                        user_text, lead):
            stage = "pitched" if rid == "service_pitch" else "qualifying"
            interest = {"greeting_event": "event", "greeting_service": "agency"}.get(rid)
            text = (greeting_hola_bubbles(rec, settings) if rid == "greeting_hola"
                    else [b.strip() for b in rec["contenido_es"].split("\n\n") if b.strip()])
            foto = bool(lead.get("photo_received")) or "[фото одобрено" in (user_text or "")
            if rid == "greeting_hola" and "[фото" in (user_text or ""):
                # первым сообщением прислал фото — сначала спасибо (решение 2026-10-23);
                # эмодзи на весь ход не больше двух, 🎃 темы не считается (2026-10-24)
                text = emojis_sin_tema([PHOTO_FIRST_THANKS] + text, settings)
            if rid == "greeting_service":
                # её первый ответ про агентство целиком и её анкета (решение 2026-10-24); если бот
                # уже писал — без приветствия и представления (живой тест 2026-10-26)
                bien = servicio.bienvenida_tras_saludo() if _salientes(mem) else servicio.BIENVENIDA
                text = [bien, servicio.ANKETA]
            elif rid == "greeting_event":
                # анкета одним сообщением; фото уже есть — без просьбы о фото
                text = [cuestionario.pregunta_compuesta("evento", foto) if cuestionario.es_compuesta(b)
                        else b for b in text]
            literal = _result(text,
                              funnel_stage=stage, extracted={"interest": interest} if interest else {},
                              rag_meta={**meta, "fuentes": [rid], "literal": True})
            return await _literal_checked(literal, lead, rid, meta)

    # 2.1. Голое приветствие — готовый текст без модели, никогда не тишина.
    agencia = es_agencia(lead, cal)
    saludo = None if ((agencia and mem["ya_hecho"].get("presentacion")) or modelo_pre) \
        else saludo_fijo(user_text, mem, by_id)
    if saludo:
        literal = _result(saludo, funnel_stage="qualifying",
                          rag_meta={**meta, "fuentes": ["saludo_fijo"], "literal": True})
        return await _literal_checked(literal, lead, "saludo_fijo", meta)

    # 2.2. Только вежливый вопрос — коротко и тепло, дальше вопрос по слоту, если его ещё можно
    # задать (правило «один вопрос — один раз»), без модели.
    if es_cortesia(user_text) and not modelo_pre:
        q = slot_question(cal)
        literal = _result([COURTESY_REPLY] + ([q] if q else []),
                          rag_meta={**meta, "fuentes": ["cortesia"], "literal": True})
        return await _literal_checked(literal, lead, "cortesia", meta)

    # 2.3. «Ya te dije», а спрашивать больше нечего — извиниться, не молчать (решение 2026-10-23).
    if not modelo_pre and memory.YA_TE_DIJE_RE.search(user_text or "") and not has_question(user_text) \
            and not slot_question(cal) and not cuestionario_pendiente(lead, mem, user_text):
        literal = _result([cuestionario.YA_TE_DIJE_REPLY],
                          rag_meta={**meta, "fuentes": ["ya_te_dije"], "literal": True})
        return await _literal_checked(literal, lead, "ya_te_dije", meta)

    # 2.39. Кодовое слово «novia rusa» от лида, который уже в разговоре (в том числе в ветке
    # агентства): переход в ветку ивента без повторов (раунд 2026-10-24).
    a_agencia = (mem.get("cambio_interes") or (None, None))[1] == "agency"
    salto = salto_a_evento(lead, mem, by_id, user_text) or (
        None if (modelo_pre and a_agencia) else cambio_paso(lead, mem, by_id, user_text))
    if salto:
        salto["rag_meta"] = {**meta, "fuentes": ["codigo_novia_rusa"], "literal": True}
        return await _literal_checked(salto, lead, "codigo_novia_rusa", meta)

    # 2.4. Интерес к ивенту или услуге после приветствия («Hola» → «me interesa el evento»):
    # описание и анкета одним сообщением, как в первом ответе (решение 2026-10-23).
    interes_paso = interes_tras_saludo(lead, mem, by_id, user_text)
    if modelo_pre and interes_paso is not None and (
            servicio.bienvenida_tras_saludo() not in interes_paso["messages"]
            or _bot_ya_dijo(mem, servicio.bienvenida_tras_saludo())):
        # режим model: из этого шага — только её объяснение услуги и анкета после приветствия (как в templates,
        # решение 2026-10-26), один раз за диалог; остальное пишет модель
        interes_paso = None
    if modelo_pre and interes_paso is not None and _precio_pendiente(lead, mem, cal, user_text) \
            and not _bot_ya_dijo(mem, servicio.PRECIO):
        # спросил цену, на её «¿Qué te interesa más…?» выбрал услугу: объяснение, её фраза о цене, анкета
        msgs = list(interes_paso["messages"])
        interes_paso["messages"] = msgs[:-1] + [servicio.PRECIO, msgs[-1]]
    if modelo_pre and interes_paso is not None and lead.get("is_single") is True and lead.get("age") \
            and lead.get("profession") and servicio.ANKETA in interes_paso["messages"]:
        # анкету лид уже дал (одним сообщением раньше): её анкету не повторяем, следующий шаг — её FOTOS
        foto = bool(lead.get("photo_received")) or "[фото" in (user_text or "")
        sin_anketa = [x for x in interes_paso["messages"] if x != servicio.ANKETA]
        if not foto:
            siguiente = [] if _bot_ya_dijo(mem, servicio.FOTOS) else [servicio.FOTOS]
        else:                                    # и фото уже есть — её приглашение на звонок
            siguiente = [] if _bot_ya_dijo(mem, servicio.INVITACION) or invitacion_reciente(mem) \
                else [servicio.INVITACION]
        interes_paso["messages"] = sin_anketa + siguiente
    if interes_paso:
        interes_paso["rag_meta"] = {**meta, "fuentes": ["cuestionario"], "literal": True}
        return await _literal_checked(interes_paso, lead, "cuestionario", meta)

    # 2.44. Способ оплаты ивента (решение владелицы 2026-10-26): перевод, депозит, Oxxo, рассрочка —
    # тишина и Аня; «¿puedo pagar en el evento / en la puerta / en efectivo?» — прямой ответ модели
    # фактом: на ивенте платить нельзя, регистрация и оплата заранее на странице билета.
    if _PAGO_METODO_RE.search(_sin_acento(user_text)) and not agencia:
        return _silent("оплата, способ: лид спрашивает про перевод, депозит, Oxxo или рассрочку",
                       kind=FUERA_DE_BASE, rag_meta={**meta, "fuentes": ["policy_cash_transfer"]})
    mem["pago_en_evento"] = bool(_PAGO_EN_EVENTO_RE.search(_sin_acento(user_text))) and not agencia
    # 2.45. Оплата: «¿cómo pago?» и «con tarjeta» — страница билета; transferencia — Ане.
    pago = None if mem["pago_en_evento"] else pago_paso(lead, mem, user_text)
    if pago == "transfer":
        return _silent("лид хочет оплатить переводом, нужны реквизиты", kind=FUERA_DE_BASE,
                       rag_meta={**meta, "fuentes": ["pago_transferencia"]})
    if pago is not None:
        if BUY_LINK in pago["messages"]:
            return await _venta_por_compra_lista(pago, lead, meta)
        pago["rag_meta"] = {**meta, "fuentes": ["pago_pregunta"], "literal": True}
        return await _literal_checked(pago, lead, "pago_pregunta", meta)

    # 2.5. Скидки, наличные, перевод, возврат — решение владелицы: молча Ане.
    if _SILENT_TOPIC_RE.search(user_text or "") and not (
            mem["pago_en_evento"] and not _DESCUENTO_RE.search(_sin_acento(user_text))):
        return _silent("скидка, способ оплаты или возврат (решение владелицы)",
                       rag_meta={**meta, "fuentes": ["policy_silent_topic"]})
    # 2.51. Безопасность, отзывы, отбор гостей, остались ли места — в базе этого нет: молча Ане
    # до модели (прогон 2026-10-23: модель уходила от «¿es seguro?» и выдумывала «sí, hay lugares»).
    tema = tema_fuera_de_base(user_text)
    if agencia or modelo_pre or (modelo_ag and tema == "реально ли это / не обман"):
        # «¿es real esto?» в режиме model — и первым сообщением отвечает модель фактами (решение 2026-10-26)
        tema = None          # агентство: на общие вопросы отвечает модель фактами (решение 2026-10-24);
        #                      режим model — и лид без ясного интереса («¿es real esto?»), кроме первого ответа:
        #                      там границы режима templates (решение 2026-10-26)
    if tema == "остались ли места":
        # места: «Todavía hay lugares» только при app_settings.event_seats_available='1'
        if settings.get("event_seats_available") == "1":
            literal = _result([SEATS_YES], rag_meta={**meta, "fuentes": ["event_seats"], "literal": True})
            return await _literal_checked(literal, lead, "event_seats", meta)
        return _silent("лид спрашивает про места", kind=FUERA_DE_BASE,
                       rag_meta={**meta, "fuentes": ["policy_fuera_de_base"]})
    if tema:
        return _silent(f"нет данных в базе знаний: {tema}", kind=FUERA_DE_BASE,
                       rag_meta={**meta, "fuentes": ["policy_fuera_de_base"]})

    # 2.515. Услуга без цены: звонок вместо суммы, согласие на звонок — Ане (решения 2026-10-24);
    # после скидок/оплаты (2.5) и тем вне базы (2.51) — они важнее (ревью 2026-10-24).
    mem["by_id"] = by_id
    # 2.514. Запись на звонок (решение владелицы 2026-10-26): согласие на звонок, наше
    # предложение времени, его время, перенос — кодом через booking и Google Календарь.
    # Только ветка агентства; ивент — как раньше. Режим model — и лид без названного интереса
    # (живой прогон 2026-10-26: согласился на звонок, а записи не было — интерес пустой).
    paso_agenda = await agenda.paso(lead, mem, user_text, agencia or modelo_pre)
    if paso_agenda is not None:
        extra = {k: v for k, v in paso_agenda.items() if k != "messages"}
        return _result(paso_agenda["messages"], **extra,
                       rag_meta={**meta, "fuentes": ["agenda"], "literal": True})
    paso_srv = servicio_paso(lead, mem, user_text)
    if paso_srv is not None and modelo_pre:
        paso_srv = limites_modelo(paso_srv, mem)
    if paso_srv is not None:
        if paso_srv["action"] == "silent":
            paso_srv["rag_meta"] = {**meta, "fuentes": ["servicio_sin_precio"]}
            return paso_srv
        paso_srv["rag_meta"] = {**meta, "fuentes": ["servicio_sin_precio"], "literal": True}
        return await _literal_checked(paso_srv, lead, "servicio_sin_precio", meta)

    # 2.52. «Está muy caro» (ивент): первый раз — утверждённый текст владелицы дословно, второй —
    # молча Ане (решение 2026-10-23). Возражение плюс другой вопрос — модель.
    objecion = objecion_precio(lead, mem, user_text, by_id)
    if objecion is not None:
        if objecion == "segunda":
            return _silent("лид второй раз возражает по цене — реши сама", kind=FUERA_DE_BASE,
                           rag_meta={**meta, "fuentes": ["obj_event_price"]})
        literal = _result(objecion, rag_meta={**meta, "fuentes": ["obj_event_price"], "literal": True})
        return await _literal_checked(literal, lead, "obj_event_price", meta)

    # 2.55. Прямой вопрос о покупке в этом сообщении, имя и «холост ли» есть — ссылка сразу,
    # без фото (решение владелицы 2026-10-22). Давний «¿y cómo pago?» в переписке не считается:
    # иначе ссылка ушла бы в ответ на «¿cuántas mujeres van?».
    if wants_to_buy(user_text, mem["ultimo_mensaje_anna"]) and solo_compra(user_text) \
            and not mem["pago_en_evento"]:
        compra = venta_por_compra(lead, mem, user_text)
        if compra:
            return await _venta_por_compra_lista(compra, lead, meta)

    # 2.6. Ивент: фото не прислал после двух просьб — ссылки без фото нет, решает Аня.
    if cal.get("foto_agotada") and cal["etapa"] == "calificacion" and not mem["pago_en_evento"]:
        return _silent("Лид без фото хочет билет, реши сама (две просьбы прислать фото без ответа)",
                       rag_meta={**meta, "fuentes": ["foto_agotada"]})

    # 2.65. Ответ на анкету (cuestionario): разбор кодом, недостающее одним сообщением один раз,
    # «no»/«solo curiosidad»/неясно про серьёзные отношения — молча Ане; вопрос лида — модель
    # (недостающее добавится к её ответу один раз).
    # Цена (жёсткая рамка). Режим model, общий вопрос о цене, а по истории неясно, ивент или услуга
    # («Hola, cuánto cuesta?»): её вопрос «¿Qué te interesa más…?» без цены (решение 2026-10-26); лид выбрал
    # услугу — её «100% personalizado»; ясно про услугу — как раньше: первый раз её фраза, второй — тишина.
    precio_pendiente = modelo_ag and _precio_pendiente(lead, mem, cal, user_text)
    if modelo_ag and (servicio.pregunta_precio(user_text, "servicio") or precio_pendiente) \
            and not servicio.solo_anya(user_text):
        # ясно про услугу: лид агентства, назвал услугу, выбрал её на уточнение, бот уже говорил её цену
        # или ивента сейчас нет (спрашивать «ивент или подбор» нельзя — ревью)
        claro = es_agencia(lead, cal) or bool(_PRECIO_SERVICIO_DICHO_RE.search(user_text or "")) \
            or precio_pendiente or _bot_ya_dijo(mem, servicio.PRECIO) or not interes.evento_vigente(settings)
        if not claro and not _bot_ya_dijo(mem, interes.PREGUNTA_PREFERENCIA):
            return _result([interes.PREGUNTA_PREFERENCIA], extracted=con_datos({}, mem),
                           rag_meta={**meta, "fuentes": ["precio_aclarar"], "literal": True})
    else:
        claro = False
    precio_srv = modelo_pre or (modelo_ag and claro)
    if precio_srv and (servicio.pregunta_precio(user_text, "servicio") or precio_pendiente) \
            and not servicio.solo_anya(user_text):
        # цена услуги (жёсткая рамка, как в шаблонах): первый раз её фраза дословно, второй — тишина
        if _bot_ya_dijo(mem, servicio.PRECIO):
            return _silent("лид второй раз спрашивает цену услуги — ответь сама", kind=FUERA_DE_BASE,
                           rag_meta={**meta, "fuentes": ["servicio_sin_precio"]})
        preguntas = servicio.preguntas_de(user_text) or [user_text]
        if precio_pendiente or all(servicio.pregunta_precio(q, "servicio") for q in preguntas):
            # только вопрос о цене — её фраза сразу, без модели (живой прогон 2026-10-26: модель
            # дважды не проходила проверку денег); её приглашение по счётчику, как в шаблонах
            return _result(con_invitacion([servicio.PRECIO], mem, servicio.INVITACION),
                           extracted=con_datos({}, mem) if modelo_ag else {},
                           rag_meta={**meta, "fuentes": ["servicio_sin_precio"], "literal": True})
        mem["precio_primera"] = True            # цена и ещё вопрос — модель, её фраза вставится кодом
    paso = None if (modelo_pre or mem["pago_en_evento"]) else \
        await cuestionario_paso(lead, mem, by_id, user_text, meta)
    if paso is not None:
        return paso

    # 2.7. Одобренное фото лида ивента с именем и «холост ли» — сразу к покупке (кодом).
    venta = venta_tras_foto(lead, mem, by_id, user_text)
    if venta:
        checked = await _literal_checked(venta, lead, "venta_tras_foto", meta)
        if checked is not venta:
            return checked
        venta["rag_meta"] = {**meta, "fuentes": ["venta_tras_foto"]}
        await _attach_media_captions(venta, lead)
        return venta

    # 2.8. Ветка агентства только её словами (решение 2026-10-24): на что у Ани нет готового
    # ответа — не модель, а тишина, ручной режим и алерт Ане.
    if es_agencia(lead, cal) and not modelo_pre:
        if "[фото" in (user_text or ""):
            # фото без анкеты в истории — тот же её порядок: недостающий вопрос или приглашение
            datos = {k: lead.get(k) for k in ("is_single", "age", "profession")}
            foto_ok = _foto(lead, user_text)
            bubbles = cuestionario_servicio(lead, mem, datos, foto_ok, "", {}, {})
            if bubbles:
                pitch = bubbles[0] == servicio.GRACIAS and foto_ok
                literal = _result(bubbles, funnel_stage="pitched" if pitch else "qualifying",
                                  rag_meta={**meta, "fuentes": ["service_pitch" if pitch else "cuestionario"],
                                            "literal": True})
                return await _literal_checked(literal, lead, "cuestionario", meta)

    # 3. Поиск по базе знаний и вызов модели. Ветка агентства (2026-10-24): её промпт, ФАКТЫ —
    # только записи AGENCY_FACT_IDS, флаг invite_allowed (счётчик приглашений кодом).
    invite_ok = None
    agencia = agencia or modelo_ag
    mem["agencia"] = agencia
    mem["modelo_agencia"] = modelo_ag      # ответ модели — правила и проверки режима model (и в первом ответе)

    # короткая реплика лида («ok», «gracias»); режим model: одно фото — не она (живой прогон 2026-10-26:
    # из ответа модели на фото оставался зачин «Va» перед её приглашением)
    charla = es_charla(user_text) and not (modelo_ag and "[фото" in (user_text or ""))
    if agencia:
        recs = [r for r in recs if r["id"] in AGENCY_FACT_IDS]
        prompt = load_prompt_agencia_modelo() if modelo_ag else load_prompt_agencia()
        invite_ok = not (invitacion_reciente(mem) or lead_rechazo_llamada(mem))
    else:
        # записи только для агентства — ветке ивента их не даём (ветка ивента без изменений)
        recs = [r for r in recs if r["id"] not in AGENCY_ONLY_IDS]

    async def embed_records(texts):
        return await _embed_batch(texts, cost)
    if agencia:
        # ФАКТЫ агентства — все активные записи AGENCY_FACT_IDS (их ~20): по близости к вопросу,
        # но без отсечения, чтобы нужный факт не потерялся при поиске (раунд 2026-10-24)
        fichas = await knowledge.search(vec, recs, embed_records, top_k=len(recs), min_score=-1.0)
        if interes.pregunta_evento(user_text) or (modelo_ag and not mem["ya_hecho"].get("presentacion")):
            # вопрос об ивенте в ветке агентства (и первый контакт в режиме model — её приветствие
            # упоминает ивент): факты ивента для чтения, метки подставлены;
            # ивента нет — «Ahora no hay un evento próximo.» (решение 2026-10-26). Мимо поиска —
            # всегда в ФАКТАХ и в источниках проверки.
            evento = interes.hechos_evento(by_id, settings, user_text)
            fichas, recs = fichas + evento, recs + evento
    else:
        fichas = await knowledge.search(vec, recs, embed_records, top_k=TOP_K)
        if mem.get("pago_en_evento"):
            # «¿puedo pagar en el evento?» — факт об оплате заранее и страница билета (2026-10-26)
            seen = {f["id"] for f in fichas}
            fichas = fichas + [by_id[i] for i in ("event_pay_onsite", "event_how_to_buy")
                               if i in by_id and i not in seen]
    if modelo_ag:
        # режим model: выбранные образцы Ани — её утверждённые тексты, тоже источник для проверок
        # (живой прогон 2026-10-26: верификатор резал её же «no manejamos un catálogo…»)
        muestras = [{"id": f"ejemplo_{e['id']}", "tipo": "fact", "titulo": "Frase de Anna",
                     "contenido_es": e["texto"], "solo_lectura": True}
                    for e in ejemplos_ana.elegir(ejemplos_ana.paso_actual(lead, mem.get("ya_hecho") or {}),
                                                 user_text, by_id)]
        fichas, recs = fichas + muestras, recs + muestras
    always = ({"estilo": [], "ejemplos_buenos": []} if agencia else knowledge.always_in_context(recs))
    name_rec = by_id.get("event_name")
    card = memory.evento_actual(settings)
    if card and name_rec:
        card["nombre"] = name_rec["contenido_es"]
    context = build_context(lead, mem, fichas, always, user_text, card)
    if any(h.get("solo_contexto") for h in context.get("historial") or []):
        # сообщения до включения бота — только контекст (решение владелицы 2026-10-26)
        context["antes_del_inicio"] = (
            "Los mensajes del cliente marcados solo_contexto llegaron antes de que empezaras a "
            "contestar: son solo contexto. No contestes preguntas de esos mensajes, salvo que el "
            "cliente las repita en su mensaje actual.")
    if modelo_ag and not mem.get("repregunta"):
        # режим model: лид спрашивает то, что бот уже сказал сам (без его вопроса), — коротко
        # «como te comentaba», а не повтор (живой прогон 2026-10-26: «tienen instagram?» → «😊»)
        dichos = antirepeticion.hechos_en("\n".join(_salientes(mem)))
        tema = next(iter(antirepeticion.temas_preguntados(user_text) & dichos), None)
        if tema:
            mem["repregunta"] = tema
    if mem.get("repregunta"):
        context["repregunta"] = (
            "El cliente vuelve a preguntar algo que ya le respondiste. Contesta en UNA frase corta, "
            "tipo «como te decía, …», sin repetir enlaces ni cifras.")
    if mem.get("saludo_previo"):
        context["saludo_ya_enviado"] = {
            "aviso": "El saludo y la presentación de Anna ya van antes de tu respuesta (los manda el código): no "
                     "saludes ni te presentes. Contesta solo lo que preguntó, en un solo mensaje corto.",
            "saludo": mem["saludo_previo"]}
    if mem.get("no_repetir"):
        context["no_repetir"] = {"aviso": "Esto ya se lo dijiste. No lo repitas ni con otras palabras.",
                                 "ya_dicho": mem["no_repetir"]}
    if mem.get("pago_en_evento"):
        context["pago_en_evento"] = (
            "El cliente pregunta si puede pagar en el evento (en la puerta, en efectivo). Contesta directo, "
            "en 1 o 2 frases cortas, con la ficha event_pay_onsite: no se puede pagar en el evento, el pago se "
            "hace antes, por transferencia o en OXXO o Walmart con código QR. Pon el link del evento con "
            "[event_link]: ahí están los datos para pagar.")
    if agencia:
        context["rama"] = "agencia"
        if mem.get("no_responder"):
            context["no_responder"] = {"aviso": "No contestes estas preguntas (Anna las responde):",
                                       "preguntas": mem["no_responder"]}
        context["invite_allowed"] = invite_ok
        context["evento_actual"] = None        # ивент не упоминаем, если лид сам не спросил
        if modelo_ag:
            context["modo_agencia"] = contexto_modelo(lead, mem, by_id, user_text)
            context["historial"] = (context.get("historial") or [])[-HISTORIAL_MODELO:]
            if mem.get("revision_previa"):
                context["revision_previa"] = {
                    "aviso": "Tu respuesta anterior no se envió. Escríbela otra vez sin esto:",
                    "problemas": mem["revision_previa"]}
        if interes.pregunta_evento(user_text):
            # спросил про ивент (решение 2026-10-26): реальные данные или «ивента нет» — иначе
            # модель без карточки пишет «ahora no tenemos evento» (живой прогон 2026-10-26)
            context["evento_actual"] = interes.tarjeta_evento(settings)
    meta["memoria_tokens"] = len(json.dumps(
        {k: context[k] for k in ("memoria", "historial", "calificacion")},
        ensure_ascii=False, default=str)) // 4

    # Модель → проверки. Проверка не прошла: отправляем прошедшие пузыри; ничего не прошло —
    # одна повторная попытка с другим поиском в базе, потом молчание (решение 2026-10-23).
    estado = dict(lead.get("rag_estado") or {})
    fallo = None
    sin_respuesta: list[str] = []
    for intento in (1, 2):
        try:
            out = await _chat_robust(MODEL, FALLBACK_MODEL, prompt, context, cost, parse=_parse_model)
            if out["falta_dato"] and out["query_extra"]:
                vec2 = (await _embed_batch([out["query_extra"]], cost))[0]
                more = await knowledge.search(vec2, _kb(recs), embed_records, top_k=TOP_K)
                seen = {f["id"] for f in fichas}
                fichas = fichas + [f for f in more if f["id"] not in seen]
                context["fichas"] = [knowledge.ficha_for_model(f) for f in fichas]
                context["reintento"] = "Segunda búsqueda con query_extra. Si aún falta el dato: falta_dato=true."
                out = await _chat_robust(MODEL, FALLBACK_MODEL, prompt, context, cost, parse=_parse_model)
        except Exception as e:
            # Сбой после повторов и запасной модели: старый ответ НЕ отправляем — молчание,
            # ручной режим, алерт Ане с причиной и техалерт (решение владелицы 2026-10-22).
            logger.exception("rag: OpenAI/разбор ответа упал после повторов")
            await _tech_alert(repr(e), lead.get("phone"))
            return _silent(f"техническая ошибка: {motivo_tecnico(e)}", kind=TECNICO, rag_meta=meta)

        meta["fuentes"] = out["fuentes"]
        if modelo_ag:
            out["extracted"] = con_datos(out["extracted"], mem)
        if intento == 1:
            if out["en_tema"]:
                estado["fuera_de_tema_seguidos"] = 0
                estado["regresos"] = 0
            else:
                estado["fuera_de_tema_seguidos"] = int(estado.get("fuera_de_tema_seguidos") or 0) + 1
        extra = {"rag_estado": estado, "extracted": out["extracted"], "rag_meta": meta}

        if agencia and any(_aplaza_llamada(b) for b in out["bubbles"]) and _slot_permitido(lead, mem):
            # «en cuanto tengas un momento, me avisas y agendamos» — не уходит (оба режима, живой тест
            # 2026-10-26): вместо этого конкретный ближайший слот («ahorita no» — режим model, с завтра)
            p = await agenda.slot_para_modelo(lead, user_text if modelo_ag else "",
                                              agenda.HORA_MIN_LEAD if modelo_ag else None)
            return _result(p["messages"], **{k: v for k, v in p.items() if k != "messages"},
                           extracted=out["extracted"], rag_estado=estado,
                           rag_meta={**meta, "fuentes": ["agenda"], "literal": True,
                                     "notas": ["«avísame» про звонок заменено конкретным слотом"]})
        foto_ya = bool(lead.get("photo_received")) or "[фото" in (user_text or "")
        pregunta_fotos = bool(_PREGUNTA_FOTO_RE.search(user_text or "")) or (
            has_question(user_text) and bool(re.search(r"\bfotos?\b", user_text or "", re.IGNORECASE)))
        if modelo_ag and not foto_ya and not _bot_ya_dijo(mem, servicio.FOTOS):
            # шаг фото: её фраза вставится кодом — своя просьба модели о фото («2 o 3 fotos») не идёт
            # в проверки, иначе проверка чисел отклоняла весь ответ (живой прогон 2026-10-26);
            # по просьбе модели — только когда шаг фото и правда следующий (анкета собрана)
            nuevos = {**(mem.get("datos_turno") or {}), **datos_validos(out["extracted"])}
            datos = {**lead, **nuevos}
            paso_fotos = siguiente_paso(datos, mem, user_text) == "fotos"
            # лид ответил на анкету (всё есть, часть — этим сообщением): сразу её FOTOS, без переспроса
            # (прогон по реальным вопросам 2026-10-26: «¿cómo te gustaría tu pareja ideal?» вместо фото)
            anketa_hoy = datos.get("is_single") is True and bool(datos.get("age")) and bool(datos.get("profession")) \
                and any(k in nuevos for k in ("is_single", "age", "profession"))
            if out.get("paso") in ("foto", "fotos") or anketa_hoy or (
                    paso_fotos and any(pide_foto(b) for b in out["bubbles"])):
                out["paso"] = "fotos"
                out["bubbles"] = [b2 for b2 in ((_drop_sentences(b, pide_foto) if pide_foto(b) else b)
                                                for b in out["bubbles"]) if b2.strip()]
                if anketa_hoy:
                    # следующий вопрос — её просьба о фото: свои вопросы модели не идут (два вопроса подряд)
                    out["bubbles"] = [b2 for b2 in (_drop_sentences(b, lambda x: "?" in x) for b in out["bubbles"])
                                      if b2.strip()]
        elif modelo_ag and (foto_ya or _bot_ya_dijo(mem, servicio.FOTOS)) and not pregunta_fotos:
            # фото уже есть или её просьба уже ушла: своя просьба модели о фото не идёт (одна просьба
            # за диалог; повтор — только на прямой вопрос лида «¿para qué las fotos?»)
            if out.get("paso") in ("foto", "fotos"):
                out["paso"] = None
            out["bubbles"] = [b2 for b2 in ((_drop_sentences(b, pide_foto) if pide_foto(b) else b)
                                            for b in out["bubbles"]) if b2.strip()]
        if mem.get("modelo_agencia") and not out["bubbles"] and (
                mem.get("precio_primera") or out.get("paso") in ("precio_primera_vez", "invitar", "fotos")):
            # модель по правилам ничего не написала о цене или звонке — только её дословная фраза
            return _result(frases_de_ana([], out, mem, user_text, invite_ok, lead), extracted=out["extracted"],
                           rag_estado=estado, rag_meta={**meta, "fuentes": ["servicio_sin_precio"], "literal": True})
        if mem.get("modelo_agencia"):
            if out.get("silencio"):
                # опасная тема, которую модель увидела сама (договор, гарантии, «ты бот?» и т. п.)
                return _silent(f"модель: {(out.get('motivo') or 'тема для Ани')[:120]} — ответь сама",
                               kind=FUERA_DE_BASE, **extra)
            if out.get("necesita_slot"):
                # согласие на звонок, которое модель поняла сама: конкретный слот, не «avísame»
                p = await agenda.slot_para_modelo(lead, user_text, agenda.HORA_MIN_LEAD)
                return _result(p["messages"], **{k: v for k, v in p.items() if k != "messages"},
                               extracted=out["extracted"], rag_estado=estado,
                               rag_meta={**meta, "fuentes": ["agenda"], "literal": True})
        if out["falta_dato"]:
            if agencia:
                # нет фактов — не тишина: её спокойная фраза и тихое уведомление Ане (2026-10-24);
                # режим model — уведомление только на вопрос лида
                if modelo_ag and not pregunta_real(user_text):
                    return respaldo_modelo(lead, mem, user_text, **extra)
                return _result([servicio.TE_PLATICO], sin_respuesta=_preguntas_lead(user_text), **extra)
            return _silent("нет данных в базе знаний", kind=FUERA_DE_BASE, **extra)
        if out["accion"] == "silent":
            return _silent("модель решила передать Ане", kind=FUERA_DE_BASE, **extra)
        silent_ids = {f["id"] for f in fichas if f.get("accion") == "silent_escalate"}
        if silent_ids & set(out["fuentes"]):
            return _silent(f"политика молчания ({', '.join(sorted(silent_ids & set(out['fuentes'])))})",
                           kind=FUERA_DE_BASE, **extra)
        if not out["en_tema"] and intento == 1:
            if estado["fuera_de_tema_seguidos"] >= 3 or int(estado.get("regresos") or 0) >= 2:
                return _silent("лид третий раз подряд не по теме", kind=FUERA_DE_BASE, **extra)
            estado["regresos"] = int(estado.get("regresos") or 0) + 1

        # Фильтры по данным, названным в этом сообщении: дословно №7/№8/№9 и блок.
        merged = {**lead, **out["extracted"]}
        age = merged.get("age")
        if isinstance(age, str) and age.strip().isdigit():
            age = int(age.strip())
        if isinstance(age, int) and not (MIN_AGE <= age <= MAX_AGE):
            reply = await _scenario_reply(7 if age < MIN_AGE else 8) or _result(
                list(ai._AGE_OUT_OF_RANGE_BUBBLES), "block")
            reply.update(extracted=out["extracted"], rag_estado=estado, rag_meta=meta)
            return reply
        if out["extracted"].get("is_single") is False:
            reply = await _scenario_reply(9) or _result([NOT_SINGLE_FALLBACK], "block")
            reply.update(extracted=out["extracted"], rag_estado=estado, rag_meta=meta)
            return reply

        # Фото одобрено раньше, имя и «холост ли» пришли сейчас — шаг к покупке, как после фото.
        venta = venta_tras_datos(lead, merged, mem, by_id, user_text)
        if venta:
            venta.update(extracted=out["extracted"], rag_estado=estado,
                         rag_meta={**meta, "fuentes": ["venta_tras_datos"]})
            checked = await _literal_checked(venta, lead, "venta_tras_datos", meta)
            if checked is not venta:
                return checked
            await _attach_media_captions(venta, lead)
            return venta

        # Купить хотел раньше, имя и «холост ли» пришли сейчас — ссылка сразу после его ответа.
        if mem["compra_pendiente"] and not (lead.get("name") and lead.get("is_single") is True) \
                and "[фото одобрено" not in (user_text or ""):
            compra = venta_por_compra(merged, mem, user_text)
            if compra:
                compra.update(extracted=out["extracted"], rag_estado=estado)
                return await _venta_por_compra_lista(compra, lead, meta)

        bubbles, reason, notes = revisar(out, mem, lead, merged, user_text, fichas)
        if reason and reason != MONEY_REASON:
            # весь ответ отклонён (число, ссылка, 5,500) — оставляем пузыри, прошедшие проверку
            good = [b for b in out["bubbles"]
                    if not revisar({**out, "bubbles": [b], "paso_extra": {}}, mem, lead, merged,
                                   user_text, fichas)[1]]
            if good and len(good) < len(out["bubbles"]):
                bubbles, reason, notes = revisar({**out, "bubbles": good}, mem, lead, merged,
                                                 user_text, fichas)
                notes.append(f"отправлены пузыри, прошедшие проверку ({len(good)} из {len(out['bubbles'])})")
        if agencia and not invite_ok and not reason and not _CALL_RE.search(user_text or ""):
            # приглашение на звонок — только при invite_allowed (счётчик кодом, 2026-10-24).
            # Режем только вопрос-приглашение («¿…una llamada?»), а не утверждение про звонок; если
            # лид сам спрашивает про звонок — не трогаем (ревью).
            def _es_inv(x):
                return bool(_CALL_RE.search(x)) and ("?" in x or bool(_OFERTA_LLAMADA_RE.search(x)))
            new = [_drop_sentences(b, _es_inv) if _es_inv(b) else b for b in bubbles]
            new = [b for b in new if b.strip()]          # «Va 😊» — короткое, но не пустое
            if new != bubbles:
                notes.append("убрала приглашение на звонок (invite_allowed=false)")
                if new:
                    bubbles = new
                else:
                    reason = "после проверок ответ пустой"
        if agencia and charla and _salientes(mem) \
                and (not reason or reason == "после проверок ответ пустой"):
            # (первый контакт «Hola» в режиме model — не короткая реплика посреди разговора: приветствие
            # с вопросом уходит целиком, живой прогон 2026-10-26)
            # короткая реплика лида — один короткий тёплый ответ без вопроса, приглашения и фактов.
            # Берём первую реплику модели (общая чистка выбрасывает «Va 😊» как «пустую») и
            # прогоняем через три ограждения: суммы, ники/ссылки, обещания.
            first = sin_zacin((out["bubbles"] or [""])[0], mem)
            if suma_no_evento(first) or _NICK_RE.search(first) or _URL_RE.search(first) \
                    or _PROMESA_RE.search(first):
                first = ""
            reason = None
            first = _drop_sentences(first, lambda x: "?" in x or servicio.es_invitacion(x)
                                    or bool(antirepeticion.hechos_en(x)))
            bubbles = [first] if first.strip() else []
            if not bubbles:
                reason = "после проверок ответ пустой"
        elif agencia and not reason and mem.get("repregunta"):
            # повторный вопрос — одно короткое предложение без ссылок, цифр и ников
            first = _sentences(" ".join(bubbles))[:1]
            first = [x for x in first if not (_URL_RE.search(x) or re.search(r"\d", x) or _NICK_RE.search(x))]
            if first:
                bubbles = first
        if agencia and not reason:
            # шаблонные заходы и концовки — вырезаем (раунд 2026-10-24)
            new = [_drop_sentences(b, lambda x: bool(servicio.PLANTILLAS_RE.match(x.strip())))
                   for b in bubbles]
            new = [b for b in new if b.strip()]
            if new != bubbles and new:
                notes.append("убрала шаблонный заход")
                bubbles = new
            # имя лида — не чаще раза за 4 ответа бота (счётчик кодом)
            nombre = merged.get("name") or ai._plausible_name(lead.get("whatsapp_name"))
            if nombre and any(re.search(rf"\b{re.escape(nombre)}\b", t) for t in _turnos_bot(mem, 3)):
                new = [quitar_nombre(b, nombre) for b in bubbles]
                if new != bubbles:
                    notes.append("убрала имя лида (было в последних 3 ответах)")
                    bubbles = [b for b in new if b.strip()] or bubbles
        if agencia and not reason and interes.etiquetas(bubbles):
            # метка вида [event_date] в ответе агентства: брак — одна повторная попытка, потом
            # метка вырезается (решение 2026-10-26)
            if intento == 1:
                reason = ETIQUETA_REASON
            else:
                notes.append(f"вырезала метки {interes.etiquetas(bubbles)}")
                bubbles = interes.quitar_etiquetas(bubbles)
                if not bubbles:
                    reason = "после проверок ответ пустой"
        meta["notas"] = notes
        if reason:
            fallo = (reason, "числа" in reason)
        else:
            if any(_NO_DATA_RE.search(x) for x in bubbles):
                return _silent("нет данных в базе (модель ответила отпиской)", kind=FUERA_DE_BASE, **extra)
            # Спросил, когда заканчивается, а в ответе про окончание ничего (времени конца в базе
            # нет) — уклонение вроде «La hora de inicio es…»: молча Ане (прогон 2026-10-22).
            if not agencia and _END_TIME_Q_RE.search(user_text or "") \
                    and not _END_TIME_A_RE.search(" ".join(bubbles)):     # время окончания — про ивент
                return _silent("спросил время окончания — в базе его нет", kind=FUERA_DE_BASE, **extra)
            ver: dict = {}
            try:
                claims = await verify_claims(bubbles, recs, card, mem["lead_texts"], cost, settings,
                                             merged.get("name") or ai._plausible_name(lead.get("whatsapp_name")),
                                             pregunta=user_text if agencia else None,
                                             extra_out=ver if agencia else None)
            except Exception as e:
                logger.exception("rag: проверка второй моделью упала после повторов")
                return _silent(f"техническая ошибка: проверяющая модель недоступна — {motivo_tecnico(e)}",
                               kind=TECNICO, **extra)
            yn = yes_no_claim(user_text, bubbles)
            if yn:
                sources = fact_sources(recs, card, settings)
                hard = any(rx.search(yn) for rx in _HARD_FACT_RES)
                if not (hard_fact_supported(yn, sources) if hard else sentence_supported(yn, sources)):
                    claims = list(claims) + [f"{yn} (вопрос да/нет: «{bubbles[0][:60]}»)"]
            if agencia and claims:
                # «Puedes ver nuestra cuenta: @matchmatchagency» — ник из ФАКТОВ подтверждает себя сам
                fuentes_txt = " ".join(r.get("contenido_es") or "" for r in recs)
                claims = [c for c in claims
                          if not (_NICK_RE.search(c) and not re.search(r"\d", c)
                                  and all(n in fuentes_txt for n in _NICK_RE.findall(c)))]
            if claims and promesa_de_anya(claims, mem.get("historial") or []):
                return _silent(f"policy_anya_promise: лид спрашивает о том, что обещала Аня, в базе "
                               f"этого нет — реши сама ({claims})", kind=FUERA_DE_BASE, **extra)
            if claims:
                kept = drop_claims(bubbles, claims)
                if con_sustancia(kept, user_text):
                    notes.append(f"убрала утверждения без источника, остальное отправлено: {claims}")
                    bubbles, claims = kept, []
            if not claims and agencia:
                # Уклончивость — повторная попытка; неполнота не блокирует: на что нет фактов —
                # тихое уведомление Ане «ℹ️ Бот ответил не на всё» (решение Арины 2026-10-24).
                # Короткие реплики и повторный вопрос не проверяем.
                if charla or mem.get("repregunta"):
                    break
                sin_resp = sin_respuesta_real(user_text, bubbles, ver.get("preguntas") or [])
                # режим model: «уклончивость» только у вопроса лида — данные или «busco pareja» не вопрос
                # (прогон 2026-10-26: ответ на них дважды отклонялся, и уходил запасной «Te platico…»)
                evasiva = (ver.get("evasiva") and (not modelo_ag or pregunta_o_pide(user_text))) or (
                    servicio.PRECIO.lower()[:30] in " ".join(bubbles).lower()
                    and not servicio.pregunta_precio(user_text, "servicio"))
                if evasiva:
                    fallo = ("ответ уклончивый — не отвечает на вопрос лида", None)
                else:
                    sin_respuesta = sin_resp
                    break
            elif not claims:
                break
            else:
                fallo = (f"утверждения без источника: {claims}", f"«{claims[0]}»")
        if intento == 1:
            # повторная попытка: поиск по одному тексту лида, шире, и подсказка модели
            logger.info("rag: проверка не прошла (%s) — повторная попытка с другим поиском", fallo[0])
            more = await knowledge.search(vec_user, _kb(recs), embed_records, top_k=TOP_K * 2)
            seen = {f["id"] for f in fichas}
            fichas = fichas + [f for f in more if f["id"] not in seen]
            context["fichas"] = [knowledge.ficha_for_model(f) for f in fichas]
            context["reintento"] = (
                "Tu respuesta anterior no pasó la verificación: " + str(fallo[0])[:300] +
                ". Responde solo con datos de las fichas y del evento actual, sin repetir eso. "
                "Si el dato no está: falta_dato=true.")
            if agencia and fallo[0].startswith(("ответ уклончивый", "ответ не на все")):
                context["reintento"] = (
                    "Tu respuesta anterior no contestó lo que preguntó el cliente. Contesta "
                    "exactamente cada pregunta que tenga dato en las fichas, en un solo mensaje "
                    "(una o dos burbujas). Si ninguna pregunta tiene dato: falta_dato=true.")
            if fallo[0] == ETIQUETA_REASON:
                context["reintento"] = (
                    "Tu respuesta anterior tenía una etiqueta entre corchetes (como [event_date]). "
                    "Escribe los datos reales tal como vienen en las fichas, sin corchetes.")
            if fallo[0] == MONEY_REASON:
                context["reintento"] = (
                    "Tu respuesta anterior tenía un monto o una moneda. Del servicio nunca das "
                    "precio, paquetes ni montos: depende de cada caso y se platica en una llamada "
                    "corta. Escribe la respuesta sin ningún monto ni moneda.")
    else:
        reason, detail = fallo
        if agencia and charla and not (modelo_ag and not _salientes(mem)):
            return {**_result([]), "sin_envio": True, **extra}     # «ok», «gracias» — просто не отвечаем
        if modelo_ag and not reason.startswith("техническ"):
            logger.info("rag модель агентства: проверка не прошла (%s) — её текст шага", reason)
            return respaldo_modelo(lead, mem, user_text, **extra)
        if agencia and not reason.startswith("техническ"):
            # ответ не прошёл проверки и после повторной попытки — не тишина, а её спокойная
            # фраза и тихое уведомление Ане (суммы, ники и обещания до лида не дошли)
            logger.info("rag агентство: проверка не прошла (%s) — спокойная фраза", reason)
            pregunto = not modelo_ag or pregunta_o_pide(user_text)
            return _result([servicio.TE_PLATICO], sin_respuesta=(servicio.preguntas_de(user_text)
                                                                 or [user_text]) if pregunto else [], **extra)
        return _silent(reason, kind=VERIFICACION,
                       silent_detail=(reason if detail is True else detail or None), **extra)

    # Токены: каждый должен подставиться (нет event_price_next в настройках → не отправляем).
    problem = await unrendered_tokens(bubbles)
    if problem:
        await _tech_alert(f"токен не подставился: {problem}", lead.get("phone"))
        return _silent(f"токен не подставился ({problem}) — ответь сама", kind=TECNICO, **extra)

    modo = mem.get("cuestionario_modo")
    if modo:
        # данные из ответа на анкету (кодом) — к извлечению модели; недостающее — один раз
        out["extracted"] = {**modo["extra"]["extracted"], **{k: v for k, v in out["extracted"].items()
                                                             if v not in (None, "")}}
        estado = {**estado, **modo["extra"]["rag_estado"]}
        if modo["pedir"]:
            bubbles = bubbles + [modo["pedir"]]
    if mem.get("modelo_agencia"):
        bubbles = frases_de_ana(bubbles, out, mem, user_text, invite_ok, lead)
    if mem.get("pago_en_evento") and settings.get("event_active") == "1" \
            and (settings.get("event_link") or "").strip() \
            and not any("[event_link]" in b or settings["event_link"].strip() in b for b in bubbles):
        bubbles = bubbles + [CTA_LINK]       # ссылка на страницу билета — из фактов (решение 2026-10-26)
    result = _result(bubbles, extracted=out["extracted"], funnel_stage=out["funnel_stage"],
                     rag_estado=estado, rag_meta=meta)
    if agencia:
        result["messages"] = con_cuenta_personal(result["messages"], user_text, recs)
    pendientes = unir_preguntas(list(mem.get("no_responder") or []) + list(sin_respuesta))
    if modelo_ag and not pregunta_real(user_text):
        # режим model: лид ни о чём не спрашивал — без «ℹ️» и без «Te platico…» (темы «отвечает Аня» — остаются)
        pendientes = unir_preguntas(list(mem.get("no_responder") or []))
    if pendientes and agencia:
        result["sin_respuesta"] = pendientes        # тихое уведомление Ане «ℹ️ Бот ответил не на всё»
        # её спокойная фраза — только если в ответе нет приглашения на звонок (там то же самое)
        texto = " ".join(result["messages"])
        if servicio.TE_PLATICO not in result["messages"] and not charla \
                and not servicio.es_invitacion(texto) and not _CALL_RE.search(texto):
            msgs = result["messages"]
            # до вопроса в конце ответа, чтобы ответ заканчивался вопросом (прогон 2026-10-26: «…¿a qué te
            # dedicas?» и следом «Te platico…»)
            if msgs and msgs[-1].rstrip().endswith("?"):
                result["messages"] = msgs[:-1] + [servicio.TE_PLATICO, msgs[-1]]
            else:
                result["messages"] = msgs + [servicio.TE_PLATICO]
    if cal["pasar_a_llamada"]:
        result["needs_escalation"] = True
    # Видео — один раз, вместе с первой ссылкой на билет.
    link = (settings.get("event_link") or "").strip()
    if any("[event_link]" in b or (link and link in b) for b in bubbles) and \
            not mem["ya_hecho"].get("video_enviado"):
        result["send_event_video"] = True
    if out["send_event_photo"] and not mem["ya_hecho"].get("foto_enviada") and not mem.get("agencia"):
        result["send_event_photo"] = True
    await _attach_media_captions(result, lead)
    # Ивент: время звонка модель не назначает. Ветка агентства записывает на звонок кодом
    # (agenda, решение владелицы 2026-10-26), время модели там не используется.
    if out["proposed_videocall_at"] and not agencia:
        notes.append("запись на звонок не делаю (время назначает Аня)")
    return result
