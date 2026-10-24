"""Запрещённые зачины, фразы и сленг режима rag — ТОЛЬКО для проверки ответа кодом.

В промпт и в базу знаний, которую видит модель, эти списки не попадают (решение владелицы
2026-10-21): модель копирует слова из списков «так нельзя» (perfil, dos caminos, avanzar —
уже было). Ответ модели с совпадением отбрасывается проверкой (ai_conversation), а
knowledge/seed.json проверяется тестом.
"""
from __future__ import annotations

import re

# Начало пузыря: шаблонная вежливость и лесть вместо ответа. Живые реакции на слова лида
# («¡Qué bien!», «¡Me encanta!», «¡Claro!», «Qué gusto») разрешены (решение владелицы
# 2026-10-21): Анна живая и немного экспрессивная. Их повтор ловит check_reply.
BANNED_OPENER_RE = re.compile(
    r"^\W*(?:gracias\s+por\s+tu\s+inter[eé]s|excelente\s+pregunta|muy\s+buena\s+pregunta|"
    r"buena\s+pregunta|qu[eé]\s+buena\s+pregunta|qu[eé]\s+bueno\s+que\s+preguntes|"
    r"perfecto|genial|s[uú]per|con\s+mucho\s+gusto)\b",
    re.IGNORECASE,
)

# В любом месте ответа.
BANNED_PHRASE_RE = re.compile(
    r"te\s+va\s+a\s+encantar|te\s+encantar[aá]|experiencia\s+incre[ií]ble|"
    r"cualquier\s+duda[^.?!]*aqu[ií]\s+estoy|aqu[ií]\s+estoy\s+para\s+lo\s+que\s+necesites|"
    r"(?:as[ií]|para)\s+(?:te\s+)?confirm\w*\s+(?:si|que)\s+(?:el\s+evento\s+)?(?:es\s+)?"
    r"(?:ideal|para\s+ti)|"
    r"(?:as[ií]|para)\s+(?:veo|ver|saber)\s+si\s+(?:encajas|el\s+evento\s+es\s+para\s+ti)|"
    r"es\s+ideal\s+para\s+ti|dos\s+caminos|dos\s+opciones|\bavanzar\b|\bperfil\b|\bguapo\b|"
    r"\bbase\s+de\b(?!\s+datos)|muchos\s+(?:me\s+)?dicen|quedan\s+pocos|[uú]ltimos\s+lugares|"
    r"no\s+te\s+lo\s+pierdas|\baprovecha\b|antes\s+de\s+que\s+suba|vale\s+la\s+pena|"
    r"inversi[oó]n\s+en\s+algo\s+tan\s+importante|"
    # похвала самого лида и агентства
    r"(?:eres|se\s+nota\s+que\s+eres)\s+(?:un\s+)?(?:hombre\s+)?(?:muy\s+)?"
    r"(?:interesante|especial|exitoso|admirable|incre[ií]ble|encantador)|"
    r"seguro\s+eres|eres\s+un\s+gran|gran\s+hombre|qu[eé]\s+(?:hombre|caballero)\s+tan|"
    r"la\s+mejor\s+agencia|somos\s+(?:los|las|la)\s+mejor(?:es)?|n[uú]mero\s+(?:uno|1)\s+en",
    re.IGNORECASE,
)

# Сленг и разговорные словечки (нейтральный мексиканский испанский, tuteo cortés).
# «jaja» разрешено (смех, когда лид шутит), его повтор в начале ловит check_reply.
SLANG_RE = re.compile(
    r"\b(?:porfa|ahorita|checa|checar|chequ\w+|chance|te\s+late|padr[ií]simo|"
    r"muy\s+padre|[óo]rale|oye|embone|chido|neta|g[üu]ey|wey)\b|(?:^|[.!?¿¡]\s*)mira\b|"
    r"¡va!|^\W*va[,!.]",
    re.IGNORECASE | re.MULTILINE,
)

# Короткая реакция в начале пузыря — её повтор подряд звучит как шаблон.
# Только белый список реакций: «¡Es en Polanco!» — информация, а не реакция (code-review).
REACTION_START_RE = re.compile(
    r"^\s*(?:ja(?:ja)+\w*[\s,!.]*|¡?\s*(?:claro|qu[eé]\s+gusto|qu[eé]\s+bien|me\s+encanta|"
    r"qu[eé]\s+alegr[ií]a|qu[eé]\s+emoci[oó]n|entiendo|te\s+entiendo|ok|bueno|wow|ay|"
    # 2026-10-24: «Gracias», «Muchas gracias» — тоже заходы (не чаще раза в 3 ответа)
    r"(?:muchas\s+)?gracias(?:\s+a\s+ti)?(?:,?\s+[A-ZÁÉÍÓÚ][a-záéíóúñ]+)?)"
    r"\s*[,!.])\s*",
    re.IGNORECASE,
)


def reaction_start(text: str) -> str | None:
    """Нормализованная реакция в начале текста («¡qué bien!» → «que bien») или None."""
    m = REACTION_START_RE.match(text or "")
    if not m:
        return None
    norm = re.sub(r"[^\w\s]", "", m.group(0).lower()).strip()
    norm = norm.translate(str.maketrans("áéíóú", "aeiou"))
    return "jaja" if norm.startswith("jaja") else norm


def violations(text: str) -> list[str]:
    """Нарушения в тексте ответа (пузыри через \\n\\n). Пустой список — всё чисто."""
    out = []
    for bubble in (text or "").split("\n\n"):
        m = BANNED_OPENER_RE.search(bubble)
        if m:
            out.append(f"зачин: {m.group(0).strip()!r}")
    for rx, label in ((BANNED_PHRASE_RE, "фраза"), (SLANG_RE, "сленг")):
        for m in rx.finditer(text or ""):
            out.append(f"{label}: {m.group(0).strip()!r}")
    return out
