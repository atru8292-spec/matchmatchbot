"""Английские версии текстов для команды (Рита читает CRM и алерты по-английски). Словари пишем сами, без ИИ
(владелица 2026-12-10: «не надо на это деньги тратить»).

Каждая часть — модуль textos_en/<часть>.py с двумя списками:
  PARES  — [(русский кусок, английский кусок)]: постоянные куски текста как есть в коде (между {подстановками}).
  REGLAS — [(регулярка, замена)]: где меняется порядок слов, числа с падежами («3 лида»), склонения.
Сначала REGLAS, потом PARES — от длинных к коротким, чтобы длинная фраза не разрезалась короткой.
Короткие слова («лид», «Аня») — только регуляркой с границами слова, иначе испортят соседние слова.
"""
from __future__ import annotations

import importlib
import logging
import re

logger = logging.getLogger("matchmatch.textos_en")

PARTES = ("escalation", "motivos", "digest", "manager_bot")
CIRILICA = re.compile(r"[А-Яа-яЁё]")

_cache: tuple[list, list] | None = None


def _cargar() -> tuple[list, list]:
    global _cache
    if _cache is None:
        pares, reglas = [], []
        for parte in PARTES:
            try:
                m = importlib.import_module(f"textos_en.{parte}")
            except ModuleNotFoundError:
                continue
            pares += list(getattr(m, "PARES", []))
            reglas += [(re.compile(rx) if isinstance(rx, str) else rx, rep) for rx, rep in getattr(m, "REGLAS", [])]
        pares.sort(key=lambda p: len(p[0]), reverse=True)
        _cache = (pares, reglas)
    return _cache


def traducir(texto: str) -> str:
    """Русские куски — английскими по словарям. Чего нет — остается как было."""
    if not texto or not CIRILICA.search(texto):
        return texto
    pares, reglas = _cargar()
    for rx, rep in reglas:
        texto = rx.sub(rep, texto)
    for ru, en in pares:
        if ru in texto:
            texto = texto.replace(ru, en)
    return texto


def faltan(texto: str) -> list[str]:
    """Строки, где после перевода осталась кириллица (для лога и тестов)."""
    return [linea for linea in (texto or "").splitlines() if CIRILICA.search(linea)]
