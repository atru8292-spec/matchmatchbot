"""Ссылки на бота с меткой источника (владелица 2026-11-28: «откуда пришел лид», «в CRM где-то ссылки, куда какую
и кому давать»).

Ссылка t.me/<бот>?start=<метка>: человек жмет «Старт», Telegram присылает «/start <метка>», бот записывает метку в
leads.source_campaign (только первый раз: повторный «Старт» по другой ссылке источник не перезатирает). leads.source —
канал (whatsapp/telegram), его не трогаем.

Справочник ссылок (название, куда ставить, кому давать) — app_settings «lead_links» (JSON). Пусто — стандартные
четыре. Новые ссылки команда заводит в CRM (раздел «Ссылки»), код метки собирается из названия.
"""
from __future__ import annotations

import json
import logging
import re

import db
from config import settings

logger = logging.getLogger("matchmatch.lead_links")

KEY = "lead_links"

# Instagram — это блог Ани (владелица 2026-11-28)
DEFAULTS: list[dict] = [
    {"code": "instagram", "label": "Instagram Ани",
     "where": "Ссылка в шапке профиля Instagram Ани и в сторис",
     "who": "Ставит Аня в свой Instagram"},
    {"code": "site", "label": "Сайт",
     "where": "Кнопка «Написать» на сайте matchmatchagency.com",
     "who": "Тому, кто ведет сайт"},
    {"code": "ads", "label": "Реклама",
     "where": "Кнопка в рекламе. Для каждой кампании лучше завести свою ссылку",
     "who": "Тому, кто запускает рекламу"},
    {"code": "ref", "label": "Рекомендация",
     "where": "Пересылают друзьям и знакомым",
     "who": "Клиентам и знакомым, которые советуют агентство"},
]

_CODE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
_TRANSLIT = str.maketrans({
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh", "з": "z", "и": "i", "й": "y",
    "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f",
    "х": "h", "ц": "c", "ч": "ch", "ш": "sh", "щ": "sch", "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
    "á": "a", "é": "e", "í": "i", "ó": "o", "ú": "u", "ü": "u", "ñ": "n",
})


def norm_code(raw: str | None) -> str | None:
    """Метка из «/start <метка>» или из CRM: латиница, цифры, _ и -, до 40 знаков. Мусор — None."""
    c = (raw or "").strip().lower()
    c = re.sub(r"[^a-z0-9_-]", "", c)[:40]
    # «none» занято фильтром «без источника» в CRM
    return c if c and c != "none" and _CODE_RE.match(c) else None


def code_from_label(label: str, taken: set[str]) -> str:
    """«Реклама декабрь» → «reklama_dekabr»; занято — с номером «_2», «_3»…"""
    base = re.sub(r"[^a-z0-9]+", "_", (label or "").lower().translate(_TRANSLIT)).strip("_")[:32] or "link"
    code, n = base, 2
    while code in taken or code == "none":
        code, n = f"{base}_{n}", n + 1
    return code


def url(code: str) -> str:
    return f"https://t.me/{settings.tg_lead_bot_username}?start={code}"


def _clean(item: dict) -> dict | None:
    code = norm_code(item.get("code"))
    label = (item.get("label") or "").strip()[:60]
    if not code or not label:
        return None
    return {"code": code, "label": label, "where": (item.get("where") or "").strip()[:200],
            "who": (item.get("who") or "").strip()[:200]}


async def get_links() -> list[dict]:
    """Справочник ссылок. Пусто или битый JSON — стандартные (битый — в лог)."""
    raw = (await db.get_settings([KEY])).get(KEY)
    if not raw:
        return [dict(x) for x in DEFAULTS]
    try:
        items = [c for c in (_clean(x) for x in json.loads(raw) if isinstance(x, dict)) if c]
    except (ValueError, TypeError):
        logger.error("lead_links: битый JSON в app_settings, показываю стандартные")
        return [dict(x) for x in DEFAULTS]
    return items or [dict(x) for x in DEFAULTS]


async def save_links(items: list[dict]) -> None:
    await db.set_setting(KEY, json.dumps([c for c in (_clean(x) for x in items) if c], ensure_ascii=False))


def label_for(code: str | None, links: list[dict]) -> str | None:
    """Название источника для карточки: из справочника, иначе сама метка."""
    if not code:
        return None
    for it in links:
        if it["code"] == code:
            return it["label"]
    return code


async def record_start(phone: str, start_param: str | None) -> bool:
    """«Старт» по ссылке с меткой: записать источник лиду, если его еще нет. True — записали."""
    code = norm_code(start_param)
    if not code:
        return False
    ok = await db.set_source_campaign_if_empty(phone, code)
    if ok:
        logger.info("источник лида [%s]: %s", phone, code)
    return ok
