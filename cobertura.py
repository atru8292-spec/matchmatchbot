"""Ответил ли бот на каждый вопрос лида (решение владелицы 2026-10-26: ни один вопрос не теряется молча).

Для ответов, которые верификатор на полноту не проверяет: её дословные тексты и шаги кодом (приветствие,
BIENVENIDA, анкета, цена) и ответы ветки ивента. Неотвеченные вопросы уходят Ане тихим уведомлением
«ℹ️ Бот ответил не на всё» (main), текст лиду не меняется.

Вопрос отвечен, если ответ говорит о той же теме (таблица тем ниже) или, если тема не известна, в ответе
есть значимое слово вопроса. Вежливые «¿cómo estás?», «¿qué tal?» — не вопросы по существу.
"""
from __future__ import annotations

import re
import unicodedata

# «¿cómo estás?», «¿qué tal?», «¿todo bien?» — вежливость, не вопрос по существу (прогон 2026-10-26: «ℹ️» на
# «Hola, ¿cómo está?»)
# Подтверждения в конце фразы («¿te parece?», «¿está bien?», «¿ok?») — тоже не вопрос (ревью 2026-10-26).
_CORTESIA_RE = re.compile(
    r"^\W*(?:y\s+)?(?:hola\w*[\s,!]*)?(?:(?:qu[eé]\s+tal|c[oó]mo\s+(?:est[aá]s?|est[aá]\s+usted|te\s+va|le\s+va|"
    r"va\s+todo|has\s+estado|ha\s+estado|amaneciste|amaneci[oó]|andas|anda|te\s+fue|le\s+fue|"
    r"(?:te|se|le)\s+encuentras?|(?:te|le)\s+encuentra)|todo\s+bien|qu[eé]\s+onda|qu[eé]\s+hubo|quiubo|"
    r"te\s+parece|le\s+parece|est[aá]\s+bien|ok|okay|va|sale|verdad|cierto|s[ií]|no)"
    r"(?:[\s,]+(?:hoy|anna?|guapa|amiga|hermosa|se[nñ]orita|bien|as[ií]))*)\W*$",
    re.IGNORECASE)
_QUESTION_WORD_RE = re.compile(
    r"\b(?:qu[eé]|cu[aá]l(?:es)?|cu[aá]nt[oa]s?|c[oó]mo|d[oó]nde|cu[aá]ndo|qui[eé]n(?:es)?|por\s*qu[eé]|"
    r"se\s+puede|puedo|pueden|hay|tienen|aceptan|dime|d[ií]game)\b", re.IGNORECASE)
# Начало вопроса без «?»: «cuánto cuesta», «oye dónde es», «quiero saber cuánto cuesta», «dime la fecha»
_INICIO_PREGUNTA_RE = re.compile(
    r"^\W*(?:(?:oye|y|pero|entonces|bueno|ok|oki|disculpa|perd[oó]n|una\s+pregunta|"
    r"(?:quiero|quisiera|me\s+gustar[ií]a|necesito)\s+saber)\W+)*"
    r"(?:qu[eé]|cu[aá]l|cu[aá]nt|c[oó]mo|d[oó]nde|cu[aá]ndo|qui[eé]n|por\s*qu[eé]|para\s+qu[eé]|con\s+qui[eé]n|"
    r"se\s+puede|puedo|pueden|hay|tienen|aceptan|a\s+qu[eé]|de\s+qu[eé]|en\s+qu[eé]|dime\b|d[ií]game\b)",
    re.IGNORECASE)

# Темы: (как лид спрашивает, что в ответе значит «ответил»)
TEMAS: dict[str, tuple[str, str]] = {
    "precio": (r"cu[aá]nto\s+(?:cuesta|cobran|es|sale|vale|cuestan|ser[ií]a)|precio|costo|tarifa|cu[aá]nto\s+"
               r"(?:hay\s+que|tengo\s+que|le\s+tengo\s+que)\s+pagar|cu[aá]nto\s+se\s+cobra",
               r"100%\s+personalizado|\$|\bmxn\b|precio|\bcuesta\b|\bcosto\b|6[,.]?000|\[event_price|"
               r"precios?\s+iniciales"),
    "pago": (r"forma\s+de\s+pago|c[oó]mo\s+(?:se\s+)?pag|m[eé]todos?\s+de\s+pago|tarjeta|transferencia|efectivo",
             r"\bpag|tarjeta|transferencia|efectivo|boleto|p[aá]gina|link|\[event_link\]|https?://"),
    "fecha": (r"cu[aá]ndo\s+(?:es|ser[aá]|hay|va\s+a\s+ser|hacen|son)|qu[eé]\s+(?:d[ií]a|fecha)|fecha|"
              r"pr[oó]ximo\s+evento|siguiente\s+evento|a[uú]n\s+(?:estoy|llego)\s+a\s+tiempo",
              r"enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|octubre|noviembre|diciembre|\[event_date|lunes|martes|mi[eé]rcoles|"
              r"jueves|viernes|s[aá]bado|domingo|fecha|a\s+tiempo|cada\s+mes|al\s+mes"),
    "frecuencia": (r"cada\s+cu[aá]n(?:do|to)|frecuencia|qu[eé]\s+tan\s+seguido|seguido\s+(?:hacen|hay|tienen)|"
                   r"m[aá]s\s+eventos|otro\s+evento|habr[aá]\s+otro",
                   r"una\s+vez\s+al\s+mes|cada\s+mes|al\s+mes|mensual|cada\s+\w+\s+semanas"),
    "hora": (r"a\s+qu[eé]\s+hora|qu[eé]\s+hora|horario|a\s+las?\s+cu[aá]ntas",
             r"\b\d{1,2}(?::\d\d)?\s*(?:pm|am|p\.\s*m|a\.\s*m|hrs?)\b|\bhoras?\b|\[event_start|medianoche"),
    "lugar": (r"d[oó]nde\s+(?:es|ser[aá]|est[aá]n?|queda|lo\s+hacen|se\s+hace)|en\s+d[oó]nde|\by\s+d[oó]nde\W*$|"
              r"ubicaci[oó]n|"
              r"direcci[oó]n|qu[eé]\s+lugar|en\s+qu[eé]\s+(?:lugar|zona|parte)",
              r"roma\s+norte|cdmx|ciudad\s+de\s+m[eé]xico|\[event_address|ubicaci[oó]n|direcci[oó]n|polanco|"
              r"condesa|en\s+l[ií]nea"),
    "ubicacion_mujeres": (r"d[oó]nde\s+(?:viven|est[aá]n|se\s+encuentran)\s+(?:las\s+)?(?:mujeres|chicas|muchachas)|"
                          r"(?:mujeres|chicas|muchachas)\s+(?:viven|est[aá]n)\s+(?:en\s+)?(?:d[oó]nde|m[eé]xico|aqu[ií])",
                          r"viven\s+en|vive\s+en|est[aá]n\s+en\s+(?:m[eé]xico|cdmx|sus\s+pa[ií]ses)|mudarse"),
    "cuantas_mujeres": (r"cu[aá]nt[ao]s\s+(?:mujeres|chicas|muchachas|invitadas|hombres|personas)",
                        r"\b\d[\d,.]*\s+(?:mujeres|chicas|hombres|personas|invitadas)|\b(?:treinta|cien|mil)\b"),
    "duracion_llamada": (r"cu[aá]nto\s+(?:dura|tiempo\s+(?:dura|toma|necesitas|es|ser[aá]))[^?]*"
                         r"(?:llamada|videollamada|video\s*llamada)|(?:llamada|videollamada)[^?]*cu[aá]nto\s+dura",
                         r"\bminutos?\b|\bmin\b|media\s+hora|\bhora\b"),
    "edad_mujeres": (r"(?:qu[eé]|cu[aá]l\s+es\s+la)\s+edad\s+(?:de\s+las|tienen)|edad\s+de\s+las\s+"
                     r"(?:mujeres|chicas|muchachas|invitadas)|cu[aá]ntos\s+a[nñ]os\s+tienen\s+(?:las|ellas)",
                     r"\b[1-9]\d\s*(?:y|a|-|al?)\s*[1-9]\d\b|entre\s+[1-9]\d|m[aá]s\s+de\s+[1-9]\d|[1-9]\d\s+a[nñ]os"),
    "religion": (r"religi[oó]n|cat[oó]lic|cristian|creyentes|iglesia",
                 r"religi|cat[oó]lic|cristian|ortodox|creyente|iglesia|\bfe\b"),
    "idioma": (r"hablan\s+(?:espa[nñ]ol|ingl[eé]s)|idioma|qu[eé]\s+lengua",
               r"espa[nñ]ol|ingl[eé]s|idioma"),
    "origen": (r"de\s+d[oó]nde\s+(?:son|vienen)|nacionalidad|qu[eé]\s+pa[ií]s(?:es)?|de\s+qu[eé]\s+pa[ií]s|"
               r"son\s+(?:rusas|mexicanas|extranjeras)",
               r"rusia|ucrania|bielorrus|eslav|rusas"),
    "fotos_para": (r"para\s+qu[eé]\s+(?:es|son|sirve|sirven|quieres|necesitas)\s+(?:la|las|una|unas|mis)?\s*fotos?|"
                   r"(?:la|las)\s+fotos?\s+(?:para\s+qu[eé]|por\s+qu[eé])|por\s+qu[eé]\s+(?:la|las|una)\s+fotos?|"
                   r"especie\s+de\s+filtro|es\s+un\s+filtro",
                   r"fotos?[^.]*(?:proceso|conocer|uso\s+interno|solo\s+para\s+m[ií]|no\s+la\s+comparto|"
                   r"para\s+(?:saber|ver|invitar))|(?:proceso|conocer|uso\s+interno)[^.]*fotos?"),
    "cuantas_fotos": (r"cu[aá]ntas\s+fotos",
                      r"\b[1-9]\b|\bdos\b|\btres\b|\bcuatro\b"),
    "como_funciona": (r"c[oó]mo\s+funciona|c[oó]mo\s+es\s+el\s+(?:proceso|servicio)|en\s+qu[eé]\s+consiste|"
                      r"c[oó]mo\s+trabajan",
                      r"buscamos|presentamos|presento|proceso|personalizad|seleccion|matchmaking|"
                      r"matchmatchagency\.com|llamada"),
    "real": (r"\bes\s+real\b|\bson\s+reales\b|estafa|fraude|confiable|\bes\s+en\s+serio\b|\bes\s+verdad\b",
             r"@matchmatchagency|parejas|a[nñ]os\s+trabajando|\b3\s+a[nñ]os|\breal\b"),
    "registro": (r"registr|crear\s+(?:una\s+)?cuenta|formulario|otra\s+forma|llenar\s+(?:el|la)",
                 r"por\s+aqu[ií]|registr|formulario|link|https?://|m[aá]ndame|platicame|cu[eé]ntame"),
    "vestimenta": (r"dress\s*code|c[oó]digo\s+de\s+vestimenta|vestimenta|c[oó]mo\s+(?:me\s+)?visto|"
                   r"qu[eé]\s+(?:me\s+)?pongo|c[oó]mo\s+(?:hay\s+que\s+)?ir\s+vestido|disfra",
                   r"vestimenta|disfra|\bropa\b|c[oó]modo|casual|formal|dress|m[aá]scara|traje|vestid"),
    "invitadas": (r"mismas\s+(?:chicas|mujeres|invitadas)|siempre\s+(?:son|van)\s+las\s+mismas|"
                  r"nuevas\s+(?:chicas|mujeres|invitadas)",
                  r"nuevas|diferente|mismas|regres"),
    "admite": (r"(?:igual|tambi[eé]n|a[uú]n\s+as[ií])\s+se\s+puede|se\s+puede\s+(?:si|aunque)|puedo\s+(?:participar|"
               r"entrar|ir|aplicar)\s+(?:si|aunque)|aceptan\s+(?:a\s+)?(?:extranjeros|hombres\s+de)",
               r"\bs[ií]\b|claro|se\s+puede|podemos|por\s+supuesto"),
}
_TEMA_RE = {k: (re.compile(q, re.IGNORECASE), re.compile(a, re.IGNORECASE)) for k, (q, a) in TEMAS.items()}

# слова, которые не говорят о теме вопроса (служебные и общие слова агентства/ивента)
_VACIAS = {
    "como", "cuanto", "cuanta", "cuantos", "cuantas", "donde", "cuando", "quien", "quienes", "cual", "cuales",
    "tienen", "tiene", "tengo", "puedo", "pueden", "puede", "para", "esta", "estan", "este", "esto", "estos",
    "estas", "hacen", "hace", "ustedes", "tambien", "pero", "porque", "sobre", "ellas", "ellos", "cada", "algo",
    "alguna", "algun", "alguno", "pregunta", "duda", "saber", "quisiera", "quiero", "gustaria", "informacion",
    "info", "favor", "hola", "buenas", "tardes", "noches", "dias", "gracias", "entonces", "bueno", "seria",
    "evento", "eventos", "agencia", "servicio", "mujeres", "chicas", "muchachas", "senoritas", "anna",
    "ahora", "todo", "toda", "todos", "todas", "mismo", "misma", "otra", "otro", "puedes", "podria", "podrias",
    "tener", "hacer", "estar", "habra", "existe", "menos", "mucho", "mucha", "muchos", "muchas", "solo",
    "nada", "cosa", "cosas", "manera", "forma", "verdad", "claro", "disculpa", "perdon",
}


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFD", (s or "").lower())
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


def _claves(q: str) -> set[str]:
    return {w[:5] for w in re.findall(r"[a-zñ]+", _norm(q)) if len(w) >= 4 and w not in _VACIAS}


def es_cortesia(q: str) -> bool:
    return bool(_CORTESIA_RE.match(q or ""))


def preguntas(user_text: str | None) -> list[str]:
    """Вопросы лида по существу: части с «?» или с вопросительным словом, без вежливых."""
    text = re.sub(r"\[фото[^\]]*\]|\[photo received\]", " ", user_text or "")
    out: list[str] = []
    resto = text
    if "?" in text:
        partes = re.split(r"\?", text)
        for p in partes[:-1]:
            # от части до «?» — последнее предложение и после «¿» («Ok. ¿Y dónde es» → «Y dónde es»)
            frag = re.split(r"[.!¡\n]", p.split("¿")[-1])[-1].strip(" ¿,;")
            if frag and not es_cortesia(frag):
                out.append(frag)
        resto = partes[-1]                  # после последнего «?» — вопрос без знака («¿Cuánto? Y dónde es»)
    for s in re.split(r"[.!,;\n]", resto):
        s = s.strip(" ¿,;")
        if s and not es_cortesia(s) and _INICIO_PREGUNTA_RE.match(s):
            out.append(s)
    return out


def temas_de(q: str) -> set[str]:
    return {k for k, (rq, _ra) in _TEMA_RE.items() if rq.search(q or "")}


def cubierta(q: str, respuesta: str, estricta: bool = False) -> bool:
    """Ответ отвечает на вопрос: по каждой теме вопроса («¿cuándo es y dónde?» — обе), иначе по значимому слову.
    estricta — вопрос без темы и без значимых слов не считается отвеченным (сверка с «отвечено без фактов»)."""
    temas = temas_de(q)
    if temas:
        return all(_TEMA_RE[t][1].search(respuesta or "") for t in temas)
    claves = _claves(q)
    if not claves:
        return not estricta             # нечего сверять («¿me das más información?»)
    return bool(claves & _claves(respuesta))


def sin_cubrir(user_text: str | None, bubbles: list[str]) -> list[str]:
    """Вопросы лида, на которые ответ (пузыри) не отвечает."""
    texto = " ".join(bubbles or [])
    return [q for q in preguntas(user_text) if not cubierta(q, texto)]
