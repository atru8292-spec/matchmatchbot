"""Защита от повторов для всех веток режима rag (решение Арины 2026-10-24: лид ни на секунду не
должен почувствовать бота или рассылку — бот никогда не повторяется и не переспрашивает).

Чистые функции без БД:
- повтор пузыря: сравнение с последними исходящими (нормализация, difflib >= 0.8 или общий кусок
  из 8+ слов подряд);
- реестр сказанных фактов: каждый факт — раз за диалог, пока лид явно не переспросит;
- счётчик одинаковых вопросов лида: второй раз — короткий ответ «как я говорила», третий —
  тишина и Аня;
- вопросы по слотам, которые уже заполнены или спрашивались в последних 10 сообщениях.
"""
from __future__ import annotations

import difflib
import re
import unicodedata

VENTANA = 10                  # последние исходящие для сравнения
SIMILITUD = 0.8
RACHA_PALABRAS = 8

_EMOJI_RE = re.compile("[\U0001F300-\U0001FAFF☀-➿️]")


def normalizar(text: str | None) -> str:
    t = _EMOJI_RE.sub(" ", text or "").lower()
    t = unicodedata.normalize("NFKD", t)
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"[^\w\s@./:]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _racha(a: list[str], b: list[str]) -> int:
    m = difflib.SequenceMatcher(None, a, b, autojunk=False).find_longest_match(0, len(a), 0, len(b))
    return m.size


def es_repeticion(bubble: str, enviados: list[str]) -> bool:
    """Пузырь повторяет одно из уже отправленных: совпадение, сходство >= 0.8 или общий кусок
    из 8+ слов подряд."""
    n = normalizar(bubble)
    if not n:
        return False
    words = n.split()
    for prev in enviados:
        p = normalizar(prev)
        if not p:
            continue
        if n == p or difflib.SequenceMatcher(None, n, p).ratio() >= SIMILITUD:
            return True
        if len(words) >= RACHA_PALABRAS and _racha(words, p.split()) >= RACHA_PALABRAS:
            return True
    return False


def es_reaccion_corta(bubble: str) -> bool:
    """«😊», «Gracias!», «Va 😊» — короткая реакция: её повтор можно просто не отправлять."""
    n = normalizar(bubble)
    return len(n.split()) <= 3 and "?" not in bubble


# ── реестр фактов: что бот сказал (маркер в исходящем) и как лид об этом спрашивает ──
HECHOS = {
    "sitio": (r"matchmatchagency\.com", r"p[aá]gina|\bweb\b|sitio|website"),
    "parejas": (r"\b180\b", r"cu[aá]ntas\s+parejas|casos\s+de\s+[eé]xito|resultados|how\s+many\s+couples"),
    "base": (r"6[,.]?000\s+mujeres|6[,.]?000\s+women", r"cu[aá]ntas\s+mujeres|tama[ñn]o|how\s+many\s+women"),
    "tres_anos": (r"\b3\s+a[ñn]os|tres\s+a[ñn]os", r"cu[aá]nto\s+tiempo\s+llevan|desde\s+cu[aá]ndo"),
    "llamada_30": (r"(?:30|45)\s+minutos|(?:30|45)-minute", r"cu[aá]nto\s+dura\s+la\s+llamada|how\s+long.*call"),
    "seis_meses": (r"6\s+meses|6\s+months", r"cu[aá]nto\s+(?:dura|tiempo)(?!.*llamada)|how\s+long(?!.*call)"),
    "cuenta_agencia": (r"@matchmatchagency", r"es\s+real|estafa|fraude|confiable|instagram|\bscam\b|legit|is\s+it\s+real"),
    "blog": (r"@rusaencdmx", r"qui[eé]n\s+eres|d[oó]nde\s+(?:publican|veo)|tu\s+instagram"),
    "origen": (r"rusia,?\s+ucrania|russia,?\s+ukraine|rusas,?\s+ucranianas",
               r"de\s+d[oó]nde\s+son|son\s+(?:mexicanas|rusas)|nacionalidad|where\s+are\s+they\s+from|"
               r"de\s+qu[eé]\s+pa[ií]s(?:es)?|qu[eé]\s+pa[ií]ses|de\s+d[oó]nde\s+vienen"),
    "precio": (r"100%\s+personalizado|100%\s+personalized", r"cu[aá]nto\s+(?:cuesta|cobran|es|sale)|precio|"
               r"costo|how\s+much|\bprice\b|\bcost\b"),
    "como_funciona": (r"busqueda\s+personalizada\s+buscamos|b[uú]squeda\s+personalizada\s+buscamos|"
                      r"we\s+look\s+for\s+partners", r"c[oó]mo\s+funciona|how\s+does\s+it\s+work|"
                                                     r"c[oó]mo\s+es\s+el\s+(?:proceso|servicio)"),
}
_HECHO_RE = {k: (re.compile(m, re.IGNORECASE), re.compile(q, re.IGNORECASE)) for k, (m, q) in HECHOS.items()}


def hechos_en(text: str | None) -> set[str]:
    return {k for k, (m, _q) in _HECHO_RE.items() if m.search(text or "")}


def temas_preguntados(text: str | None) -> set[str]:
    return {k for k, (_m, q) in _HECHO_RE.items() if q.search(text or "")}


def veces_preguntado(tema: str, textos_lead: list[str]) -> int:
    q = _HECHO_RE[tema][1]
    return sum(1 for t in textos_lead if q.search(t or ""))


# ── слоты: вопрос по слоту в тексте бота ──
SLOT_PREGUNTA = {
    "name": re.compile(r"c[oó]mo\s+te\s+llamas|tu\s+nombre\b(?!\s+completo)|what'?s\s+your\s+name", re.IGNORECASE),
    "age": re.compile(r"qu[eé]\s+edad|tu\s+edad|cu[aá]ntos\s+a[ñn]os|how\s+old", re.IGNORECASE),
    "profession": re.compile(r"a\s+qu[eé]\s+te\s+dedicas|tu\s+profesi[oó]n|en\s+qu[eé]\s+trabajas|"
                             r"what\s+do\s+you\s+do", re.IGNORECASE),
    "is_single": re.compile(r"\bsoltero\b|are\s+you\s+single", re.IGNORECASE),
    "city": re.compile(r"de\s+d[oó]nde\s+eres|en\s+qu[eé]\s+ciudad|d[oó]nde\s+vives|where\s+do\s+you\s+live",
                       re.IGNORECASE),
    "photo": re.compile(r"(?:m[aá]nd|env[ií]|p[aá]s|compart)\w*\s+(?:\w+\s+){0,3}fotos?\b|fotos?\s+(?:tuyas?|de\s+ti)|"
                        r"send\s+(?:me\s+)?(?:a\s+few\s+)?photos?", re.IGNORECASE),
    "email": re.compile(r"\bcorreo\b|\bemail\b|e-mail", re.IGNORECASE),
}


def slots_preguntados(text: str | None) -> set[str]:
    out = set()
    for sent in re.split(r"(?<=[?.!])\s+|\n+", text or ""):
        if "?" in sent or re.search(r"m[aá]ndame|send\s+me", sent, re.IGNORECASE):
            out |= {s for s, rx in SLOT_PREGUNTA.items() if rx.search(sent)}
    return out
