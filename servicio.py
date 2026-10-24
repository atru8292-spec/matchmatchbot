"""Ветка агентства (услуга) словами Ани (решения Арины 2026-10-24, по разбору её переписок
docs/agency_branch_vs_anya_2026-10-24.md).

Все тексты для лида ниже — её реальные сообщения лидам. Правки только такие: убраны имена,
дни и часы звонка, PDF; исправлены явные опечатки (porfavor → por favor, aque → a qué,
ayudae → ayudame, tal ves → tal vez); недостающие ¡ и ¿ не добавляем (её стиль). Где Арина в
решении написала фразу сама (с ударениями) — берём её написание.

Бот ведёт лида до звонка с Аней и не дальше: время звонка, приглашение, контракт, документы,
оплату, пакеты и суммы ведёт только Аня (тишина, ручной режим, алерт). Цену услуги бот не
называет; сумма или валюта в ответе — ответ не уходит.
"""
from __future__ import annotations

import re

SITE = "https://matchmatchagency.com/es/"

# ── тексты Ани (испанский как у неё) ──
# Первый ответ на интерес к услуге — её текст одним сообщением, как она шлёт всем; строку
# «Por favor ayudame con tu registro aqui» и ссылку убрали: анкета и фото — в чате (2026-10-24).
BIENVENIDA = (
    "Hola! Muchas gracias por tu mensaje! Sí, somos una agencia boutique de matchmaking. "
    "Ayudamos a personas a encontrar pareja y construir relaciones serias.\n\n"
    "Trabajamos principalmente con hombres mexicanos, tanto en México como en Estados Unidos, "
    "que están interesados en conocer mujeres de Rusia, Ucrania y Bielorrusia.\n\n"
    "Nuestros servicios tienen una duración a partir de 6 meses e incluyen un proceso muy "
    "personalizado, en el que te presentamos mujeres cuidadosamente seleccionadas que cumplen "
    "con tus preferencias y requisitos.")
ANKETA = "Platicame de ti - eres soltero? tu edad? a que te dedicas?"
# Недостающее — только её вопрос по каждому слоту.
P_SOLTERO = "Eres soltero?"
P_EDAD = "Cuántos años tienes?"
P_PROFESION = "y a qué te dedicas?"
P_EDAD_PROFESION = "cuantos años tienes? a que te dedicas?"
FOTOS = "Muchas gracias! Y por último, mándame unas fotos de ti por favor"
CUANTAS_FOTOS = "2 o 3"
PARA_QUE_FOTO = "para que podamos invitar mujeres para ti"
GRACIAS = "Muchas gracias!"
# Приглашение на звонок с причиной — её фраза (без «esta semana»): лиду понятно, зачем звонок.
INVITACION = "tienes tiempo para una llamada y te platico en mas detalles como este funciona?"
# Короткое приглашение — её же, когда причина уже сказана (ответ на «¿para qué la llamada?»).
INVITACION_CORTA = "estas disponible para una breve llamada?"
# «¿Para qué la llamada?» — вариант A, утверждён Ариной 2026-10-24 (у Ани такой фразы нет).
PARA_QUE_LLAMADA = ["En la llamada vemos qué buscas, cómo sería el proceso para ti y qué incluye, "
                    "y te resuelvo todas tus dudas."]
COMO_FUNCIONA = [
    "Cuando hacemos una busqueda personalizada buscamos parejas basado en tus necesidades y "
    "deseos, tus valores y estilo de vida. Te presentamos mujeres que cumplen con todo esto y "
    "tu eliges con quien salir.",
    # её два сообщения «aqui puedes verlo en mas detalle:» и ссылка — одним пузырём (не больше 3)
    f"aqui puedes verlo en mas detalle:\n{SITE}",
]
COMO_FUNCIONA_LLAMADA = "que te parece si agendamos una llamada y platicamos en mas detalle?"
PRECIO = "es un servicio 100% personalizado, se depende de tus necesidades"
CARO = "ah ok ok entiendo... estas disponible para una breve llamada y te platico del costo?"
CARO_SIN_LLAMADA = "ah ok ok entiendo"      # её начало той же фразы, когда звать на звонок рано
MIERCOLES = [
    "ufff! lo siento!",
    "tal vez el servicio de matchmaking personalizado es la mejor opción para ti?",
]
MIERCOLES_LLAMADA = "tienes tiempo esta semana para una llamada y te platico en mas detalles como este funciona?"
FUERA_CIUDAD = "en {ciudad} te podemos ayudar con matchmaking personalizado"
FUERA_SIN_CIUDAD = "te podemos ayudar con matchmaking personalizado"
CATALOGO = ("no manejamos un catalogo de mujeres donde 'eliges' a una pareja. Que te parece si te "
            "enseño los perfiles que te pueden funcionar...")
CATALOGO_LLAMADA = "estas disponible para una video llamada?"
TIPO = ["muchas!", "con mucho gusto te podemos presentar con una {tipo}"]
TIPO_LLAMADA = "tienes tiempo para una llamada y platicamos?"
SUERTE = "Suerte! 😍"
NOMBRE_EMAIL = "cual es tu nombre completo y tu email?"
CORREO = "cual es correo electronico?"
# Догон (сейчас выключен, scheduler_enabled=0): её цепочка без дня и часа и без пакетов.
DOGON = ["Hola! Como estas?", "Estas saliendo con alguien?"]
DOGON_NO = ["me gustaría enseñarte unos perfiles de nuevas mujeres que llegaron a nuestra agencia!",
            "estas disponible para una video llamada?"]

TEXTOS = ([BIENVENIDA, ANKETA, P_SOLTERO, P_EDAD, P_PROFESION, P_EDAD_PROFESION, FOTOS,
           CUANTAS_FOTOS, PARA_QUE_FOTO, GRACIAS, INVITACION, INVITACION_CORTA, PRECIO, CARO,
           CARO_SIN_LLAMADA, FUERA_CIUDAD, FUERA_SIN_CIUDAD, CATALOGO, CATALOGO_LLAMADA, SUERTE, NOMBRE_EMAIL, CORREO,
           COMO_FUNCIONA_LLAMADA, MIERCOLES_LLAMADA, TIPO_LLAMADA]
          + COMO_FUNCIONA + MIERCOLES + TIPO + DOGON + DOGON_NO + PARA_QUE_LLAMADA)
# Приглашения на звонок — для счётчика «не чаще раза за 3 ответа».
INVITACIONES = (INVITACION, INVITACION_CORTA, COMO_FUNCIONA_LLAMADA, CATALOGO_LLAMADA,
                TIPO_LLAMADA, MIERCOLES_LLAMADA, CARO, DOGON_NO[-1])

# ── сумма или валюта в ответе (услуга: не звучит никогда) ──
MONEY_RE = re.compile(
    r"\$\s*\d|\d[\d.,]*\s*(?:usd|mxn|d[oó]lares|dollars?|pesos|dlls?|euros?)\b|"
    r"\b(?:usd|mxn|d[oó]lares|dollars?|dlls)\b|\$|"
    r"\b\d+\s*(?:mil|k|thousand)\b(?!\s+(?:mujeres|personas|solteras|parejas|women|couples))|"
    r"\bthousands?\s+of\s+dollars",
    re.IGNORECASE)

# ── вопросы лида ──
_PRICE_Q_RE = re.compile(
    r"cu[aá]nto\s+(?:me\s+)?(?:cuesta|cuestan|sale|es|vale|cobran|cobras|ser[ií]a|se\s+paga|se\s+cobra|"
    r"hay\s+que\s+pagar|tengo\s+que\s+pagar|le\s+tengo\s+que\s+pagar)|"
    r"\bprecios?\b|\bcostos?\b|\btarifas?\b|\binversi[oó]n\b|qu[eé]\s+(?:precio|costo)|how\s+much|"
    r"\bprice\b|\bcost\b|\bfee\b",
    re.IGNORECASE)
_SERVICE_WORD_RE = re.compile(
    r"\bservicio|\bagencia|matchmak|\bpaquete|membres[ií]a|\bcontrato|personalizad|"
    r"\bb[uú]squeda|acompañamiento", re.IGNORECASE)
_EVENT_WORD_RE = re.compile(r"\bevento|\bboleto|\bentrada|\bfiesta|\bnoche\b|halloween|\bcena\b",
                            re.IGNORECASE)
_COMO_FUNCIONA_RE = re.compile(r"c[oó]mo\s+funciona|c[oó]mo\s+es\s+el\s+(?:proceso|servicio)|"
                               r"en\s+qu[eé]\s+consiste|c[oó]mo\s+trabajan|de\s+qu[eé]\s+se\s+trata|"
                               r"qu[eé]\s+incluye", re.IGNORECASE)
_PARA_QUE_FOTO_RE = re.compile(r"para\s+qu[eé]\s+(?:es|son|quieres|necesitas|sirve|sirven)?\s*"
                               r"(?:la\s+|las\s+|mis\s+|una\s+)?fotos?|fotos?\s+(?:para|pa)\s+qu[eé]",
                               re.IGNORECASE)
_CUANTAS_FOTOS_RE = re.compile(r"cu[aá]ntas\s+fotos", re.IGNORECASE)
_CATALOGO_RE = re.compile(r"cat[aá]logo|ver\s+(?:a\s+)?(?:las\s+)?(?:chicas|mujeres)|"
                          r"fotos?\s+de\s+(?:las\s+)?(?:chicas|mujeres)|perfiles\s+de\s+(?:las\s+)?(?:chicas|mujeres)|"
                          r"(?:elegir|escoger)\s+(?:a\s+)?(?:una\s+)?(?:chica|mujer)", re.IGNORECASE)
_TIPOS = (r"jud[ií]a|cristiana|cat[oó]lica|rubia|morena|pelirroja|alta|delgada|rusa|ucraniana|"
          r"bielorrusa|joven|madura|divorciada|con\s+hijos|sin\s+hijos")
_TIPO_RE = re.compile(rf"\b(?:tienes|tienen|hay|manejas|manejan)\s+(?:alguna\s+|mujeres\s+|chicas\s+|"
                      rf"una\s+)?({_TIPOS})\b", re.IGNORECASE)
_SALIENDO_RE = re.compile(r"estoy\s+saliendo\s+con|conoc[ií]\s+a\s+alguien|ya\s+(?:tengo|encontr[eé])\s+"
                          r"(?:novia|pareja|a\s+alguien)|estoy\s+(?:en\s+una\s+relaci[oó]n|conociendo\s+a\s+alguien)",
                          re.IGNORECASE)
# Контракт, документы, оплата, пакеты, суммы — только Аня (тишина, ручной режим, алерт).
_SOLO_ANYA_RE = re.compile(
    r"contrato|documento|identificaci[oó]n|\bine\b|pasaporte|paquetes?|membres[ií]a|"
    r"\bpag(?:o|ar|ue|u[eé]|os)\b|tarjeta|transferencia|transferir|dep[oó]sito|depositar|efectivo|"
    r"anticipo|factura|meses\s+sin\s+intereses|mensualidad|plazos|cuotas|reembolso|descuento",
    re.IGNORECASE)

# ── не из CDMX / не может в среду ──
# Белый список мест вне CDMX (чёрный список районов CDMX ловил «vivo en la Narvarte»).
_LUGARES = {
    "monterrey": "Monterrey", "guadalajara": "Guadalajara", "quer[eé]taro": "Querétaro",
    "puebla": "Puebla", "canc[uú]n": "Cancún", "tijuana": "Tijuana", "m[eé]rida": "Mérida",
    "le[oó]n": "León", "toluca": "Toluca", "cuernavaca": "Cuernavaca", "pachuca": "Pachuca",
    "veracruz": "Veracruz", "oaxaca": "Oaxaca", "chihuahua": "Chihuahua",
    "hermosillo": "Hermosillo", "culiac[aá]n": "Culiacán", "aguascalientes": "Aguascalientes",
    r"san\s+luis\s+potos[ií]": "San Luis Potosí", "saltillo": "Saltillo", "morelia": "Morelia",
    "acapulco": "Acapulco", r"playa\s+del\s+carmen": "Playa del Carmen",
    r"los\s+cabos": "Los Cabos", r"ju[aá]rez": "Juárez", r"mazatl[aá]n": "Mazatlán",
    r"torre[oó]n": "Torreón", "jalisco": "Jalisco", r"nuevo\s+le[oó]n": "Nuevo León",
    r"estados\s+unidos": "Estados Unidos", r"usa": "Estados Unidos", r"eeuu": "Estados Unidos",
    "texas": "Texas", "california": "California", "miami": "Miami",
    r"nueva\s+york": "Nueva York", r"canad[aá]": "Canadá", r"espa[ñn]a": "España",
    "argentina": "Argentina", r"per[uú]": "Perú", "colombia": "Colombia", "chile": "Chile",
    "europa": "Europa",
}
_LUGAR_RE = "(" + "|".join(_LUGARES) + ")"
_FUERA_CDMX_RE = re.compile(
    r"no\s+(?:vivo|estoy|radico)\s+en\s+(?:la\s+)?(?:cdmx|ciudad\s+de\s+m[eé]xico|m[eé]xico|el\s+df|la\s+ciudad)\b|"
    rf"\b(?:vivo|radico|estoy\s+viviendo|soy|me\s+encuentro)\s+(?:en|de)\s+(?:la\s+ciudad\s+de\s+)?{_LUGAR_RE}\b|"
    r"(?:estoy|vivo)\s+fuera\s+(?:de\s+)?(?:m[eé]xico|la\s+ciudad|cdmx|del\s+pa[ií]s)",
    re.IGNORECASE)
_NO_MIERCOLES_RE = re.compile(
    r"no\s+(?:puedo|podr[eé]|voy\s+a\s+poder)\s+(?:ir\s+|asistir\s+)?(?:(?:el|los|en)\s+)?mi[eé]rcoles|"
    r"mi[eé]rcoles\s+(?:no\s+puedo|se\s+me\s+complica|(?:es|est[aá])\s+(?:muy\s+)?dif[ií]cil|imposible|trabajo)|"
    r"(?:en|los|el)\s+mi[eé]rcoles\s+(?:es|est[aá])\s+(?:muy\s+)?(?:dif[ií]cil|complicado)",
    re.IGNORECASE)

# ── согласие на звонок ──
_CALL_OFFER_RE = re.compile(r"\bllamada\b|videollamada|video\s*llamada", re.IGNORECASE)
_CALL_YES_RE = re.compile(
    r"^\W*(?:s[ií]+|claro|ok|okay|va|vale|dale|sale|perfecto|de\s+acuerdo|me\s+parece|"
    r"est[aá]\s+bien|con\s+gusto|por\s+supuesto|cuando\s+quieras|platicamos)\b|"
    r"\bll[aá]m(?:ame|enme)\b|\bm[aá]rcame\b|\bh[aá]blame\b|\bagend(?:a|emos)\b|"
    r"\bs[ií],?\s+(?:me\s+)?(?:parece|interesa|platiquemos|hablemos)",
    re.IGNORECASE)
_CALL_EXPLICIT_RE = re.compile(r"\bll[aá]m(?:ame|enme)\b|\bm[aá]rcame\b|\bh[aá]blame\b", re.IGNORECASE)
_CALL_NO_RE = re.compile(r"^\W*no\b|\bno\s+(?:gracias|puedo|quiero|me\s+interesa)|prefiero\s+(?:por\s+)?"
                         r"(?:aqu[ií]|escrito|mensaje|chat)|\bpor\s+(?:aqu[ií]|chat|mensaje)", re.IGNORECASE)
_TIME_Q_RE = re.compile(r"cu[aá]ndo|a\s+qu[eé]\s+hora|qu[eé]\s+d[ií]a|qu[eé]\s+horario", re.IGNORECASE)
_DATA_RE = re.compile(r"\d|\bsoy\b|\bme\s+llamo\b|\btengo\b|\bpero\b|cu[aá]nto|precio|cuesta",
                      re.IGNORECASE)
MAX_WORDS_YES = 6
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_NO_RE = re.compile(r"^\W*(?:no|nop|nel|nada|todav[ií]a\s+no|a[uú]n\s+no|para\s+nada)\b", re.IGNORECASE)


def tiene_suma(text: str | None) -> bool:
    """Есть сумма или валюта (кроме токенов ивента, их подставит отправка)."""
    return bool(MONEY_RE.search(re.sub(r"\[[a-z_]+\]", " ", text or "")))


def pregunta_precio(text: str, ruta: str) -> bool:
    """Вопрос о цене услуги: на пути услуги или со словом про услугу; про ивент — не наш."""
    text = text or ""
    if not _PRICE_Q_RE.search(text) or _EVENT_WORD_RE.search(text):
        return False
    return ruta == "servicio" or bool(_SERVICE_WORD_RE.search(text))


def pregunta_como_funciona(text: str) -> bool:
    return bool(_COMO_FUNCIONA_RE.search(text or ""))


def pregunta_para_que_foto(text: str) -> bool:
    return bool(_PARA_QUE_FOTO_RE.search(text or ""))


def pregunta_cuantas_fotos(text: str) -> bool:
    return bool(_CUANTAS_FOTOS_RE.search(text or ""))


def pide_catalogo(text: str) -> bool:
    return bool(_CATALOGO_RE.search(text or ""))


def tipo_buscado(text: str) -> str | None:
    m = _TIPO_RE.search(text or "")
    return m.group(1).lower() if m else None


def ya_sale_con_alguien(text: str) -> bool:
    return bool(_SALIENDO_RE.search(text or ""))


def solo_anya(text: str) -> bool:
    """Контракт, документы, оплата, пакеты, суммы — ведёт только Аня (и по-английски)."""
    return bool(_SOLO_ANYA_RE.search(text or "") or SOLO_ANYA_EN_RE.search(text or ""))


def fuera_o_miercoles(text: str) -> str | None:
    """«fuera» — живёт не в CDMX; «miercoles» — не может в среду/в дату ивента; иначе None."""
    text = text or ""
    if _FUERA_CDMX_RE.search(text):
        return "fuera"
    if _NO_MIERCOLES_RE.search(text):
        return "miercoles"
    return None


def ciudad_fuera(text: str) -> str | None:
    """Город/страна из «vivo en Monterrey» — для «en {ciudad} te podemos ayudar…»."""
    m = re.search(rf"\b(?:vivo|radico|estoy\s+viviendo|soy|me\s+encuentro|estoy)\s+(?:en|de)\s+"
                  rf"(?:la\s+ciudad\s+de\s+)?{_LUGAR_RE}\b", text or "", re.IGNORECASE)
    if not m:
        return None
    found = m.group(1).lower()
    for pat, name in _LUGARES.items():
        if re.fullmatch(pat, found, re.IGNORECASE):
            return name
    return None


def fuera_bubbles(text: str) -> list[str]:
    """Её ответ лиду не из CDMX без просьбы о регистрации (анкета в чате, 2026-10-24)."""
    ciudad = ciudad_fuera(text)
    return [FUERA_CIUDAD.format(ciudad=ciudad) if ciudad else FUERA_SIN_CIUDAD]


_PARA_QUE_LLAMADA_RE = re.compile(
    r"para\s+qu[eé]\s+(?:es\s+|ser[ií]a\s+|quieres\s+|sirve\s+)?(?:la\s+|una\s+|el\s+)?"
    r"(?:llamada|videollamada|video\s*llamada|zoom|meet)|"
    r"(?:de|sobre)\s+qu[eé]\s+(?:se\s+)?(?:trata|es|ser[ií]a|vamos\s+a\s+hablar)\s+(?:la\s+)?"
    r"(?:llamada|videollamada)|qu[eé]\s+vamos\s+a\s+(?:ver|hablar|platicar)", re.IGNORECASE)
_DE_QUE_TRATA_RE = re.compile(r"^\W*(?:y\s+)?(?:de|sobre)\s+qu[eé]\s+(?:se\s+)?trata\W*$", re.IGNORECASE)


def pregunta_para_que_llamada(text: str, invitacion_reciente: bool = False) -> bool:
    """«¿Para qué la llamada?» / «¿de qué trata?» (если бот только что звал на звонок)."""
    text = text or ""
    return bool(_PARA_QUE_LLAMADA_RE.search(text)) or (
        invitacion_reciente and bool(_DE_QUE_TRATA_RE.search(text)))


def es_invitacion(text: str) -> bool:
    """Приглашение на звонок: готовые фразы Ани или своими словами модели (раунд 2026-10-24)."""
    return es_invitacion_libre(text)


def rechaza_llamada(text: str) -> bool:
    return bool(_CALL_NO_RE.search(text or ""))


def preguntas_faltantes(falta: list[str]) -> list[str]:
    """Её вопросы по недостающему, в её порядке: холост, возраст, профессия."""
    out = []
    if "is_single" in falta:
        out.append(P_SOLTERO)
    if "age" in falta and "profession" in falta:
        out.append(P_EDAD_PROFESION)
    elif "age" in falta:
        out.append(P_EDAD)
    elif "profession" in falta:
        out.append(P_PROFESION)
    return out


def ofrecio_llamada(last_bot: str | None) -> bool:
    """Последнее сообщение бота предлагало звонок вопросом."""
    last = last_bot or ""
    return bool(_CALL_OFFER_RE.search(last)) and "?" in last


def acepta_llamada(text: str, ofrecida: bool = True) -> bool:
    """Согласие на звонок: короткое «sí», «va», «llámame», «sí, ¿a qué hora?». Без предложения
    бота — только явное «llámame / márcame / háblame». Отказ, данные о себе, «pero…», вопрос о
    цене или другой вопрос — нет."""
    text = (text or "").strip()
    if not text or _CALL_NO_RE.search(text) or not _CALL_YES_RE.search(text):
        return False
    if not ofrecida and not _CALL_EXPLICIT_RE.search(text):
        return False
    if len(text.split()) > MAX_WORDS_YES or _DATA_RE.search(text):
        return False
    if "?" in text and not _TIME_Q_RE.search(text):
        return False
    return True


_NO_DATOS_RE = re.compile(r"\?|¿|\bno\b|para\s+qu[eé]|ll[aá]m|mejor|despu[eé]s|luego", re.IGNORECASE)


def no_son_datos(text: str) -> bool:
    """Ответ на «cual es tu nombre completo y tu email?» — не данные (вопрос, отказ, «luego»)."""
    return not EMAIL_RE.search(text or "") and bool(_NO_DATOS_RE.search(text or ""))


def es_no(text: str) -> bool:
    return bool(_NO_RE.search(text or "")) and "?" not in (text or "")


def nombre_y_email(text: str) -> tuple[str | None, str | None]:
    """Имя и почта из ответа на «cual es tu nombre completo y tu email?»."""
    text = text or ""
    m = EMAIL_RE.search(text)
    email = m.group(0) if m else None
    rest = EMAIL_RE.sub(" ", text)
    rest = re.sub(r"\+?\d[\d\s-]{6,}", " ", rest)
    rest = re.sub(r"\b(?:mi\s+nombre\s+(?:completo\s+)?es|me\s+llamo|soy|mi|email|correo|mail|y)\b", " ",
                  rest, flags=re.IGNORECASE)
    rest = re.sub(r"[\s,;:./-]+", " ", rest).strip()
    nombre = rest if rest and len(rest.split()) <= 6 else None
    return nombre, email


# ───────────────────────── раунд 2026-10-24 (живой прогон) ─────────────────────────

# Кодовое слово из рекламы Ани: «novia rusa» в любом написании — интерес к ИВЕНТУ, приоритет над
# всеми признаками услуги (решение Арины 2026-10-24).
CODIGO_RE = re.compile(r"#?\bn[o0][vb]i[ae]?a?[\s\-_.]*r[uúo][sz]+i?a\b", re.IGNORECASE)
# Ивент — только слова про событие (не «eslava/Slavic» сами по себе).
EVENTO_RE = re.compile(
    r"\bevento|\bevent\b|\bevents\b|\bparty\b|\bfiesta|\btickets?\b|\bboletos?\b|halloween|"
    r"18\s+de\s+noviembre|november\s+18|slavic[\s\-]*latino|connect\s+night", re.IGNORECASE)
# Услуга: серьёзные отношения, жена, девушка, агентство (по-испански и по-английски).
SERVICIO_RE = re.compile(
    r"looking\s+for\s+(?:a\s+)?(?:serious\s+relationship|wife|girlfriend|partner|a\s+woman)|"
    r"serious\s+relationship|matchmak|\bagency\b|\bagencia\b|servicio|"
    r"busco\s+(?:a\s+)?(?:una\s+)?(?:pareja|esposa|novia|mujer)|mujer\s+para\s+algo\s+serio|"
    r"algo\s+serio|relaci[oó]n\s+seria|conocer\s+(?:a\s+)?(?:una\s+)?mujer|"
    r"\beslav[ao]s?\b|\bslavic\b|\brus[ao]s?\b|ucranian|bielorrus|ukrainian|russian\b", re.IGNORECASE)


def es_codigo(text: str | None) -> bool:
    return bool(CODIGO_RE.search(text or ""))


def interes(text: str | None) -> str:
    """Интерес по сообщению: кодовое слово → event; слова про событие → event; услуга → agency."""
    text = text or ""
    if es_codigo(text) or EVENTO_RE.search(text):
        return "event"
    if SERVICIO_RE.search(text):
        return "agency"
    return "sin_definir"


# Приглашение на звонок своими словами модели тоже считается приглашением (счётчик ya_hecho).
_OFERTA_RE = re.compile(r"si\s+quieres|te\s+parece|platiquemos|agend|tienes\s+tiempo|"
                        r"est[aá]s\s+disponible|podemos\s+(?:hablar|platicar)|would\s+you\s+like|"
                        r"are\s+you\s+available|do\s+you\s+have\s+time|let'?s\s+(?:talk|schedule)|"
                        r"we\s+can\s+schedule", re.IGNORECASE)
_LLAMADA_RE = re.compile(r"\bllamada\b|videollamada|video\s*llamada|\bcall\b|\bzoom\b", re.IGNORECASE)


def es_invitacion_libre(text: str | None) -> bool:
    """Приглашение на звонок в любом тексте: готовые фразы Ани или вопрос/предложение про звонок."""
    text = text or ""
    if any(inv in text for inv in INVITACIONES):
        return True
    for sent in re.split(r"(?<=[.!?])\s+|\n+", text):
        if _LLAMADA_RE.search(sent) and ("?" in sent or _OFERTA_RE.search(sent)):
            return True
    return False


# Шаблонные заходы и концовки (живой прогон 2026-10-24) — вырезаются кодом.
PLANTILLAS_RE = re.compile(
    r"^\W*claro,?\s+entiendo\s+tu\s+duda\W*$|^\W*entiendo\s+tu\s+duda\W*$|"
    r"^\W*si\s+tienes\s+(?:alguna\s+)?(?:otra\s+)?duda,?\s*(?:dime|aqu[ií]\s+estoy|con\s+gusto|"
    r"me\s+dices|av[ií]same)\b.*$|^\W*if\s+you\s+have\s+any\s+(?:other\s+)?questions?.*$",
    re.IGNORECASE)

# ── английские тексты Ани (из её переписки по-английски, 2026-10-22) ──
# Первый ответ про агентство — её текст американцу без строки о регистрации.
BIENVENIDA_EN = (
    "Hello! Thank you so much for your message!\n\n"
    "Yes, we are a boutique matchmaking agency. We help people find their ideal partner and "
    "build serious, long-term relationships.\n\n"
    "We primarily work with Mexican men, both in Mexico and the United States, who are "
    "interested in meeting women from Russia, Ukraine, and Belarus.\n\n"
    "Our matchmaking programs start at 6 months and offer a highly personalized approach. We "
    "carefully select and introduce you to women who match your preferences, expectations, "
    "and relationship goals.")
# Не из CDMX — её «we'd be happy to help you with a more personalized matchmaking approach in …».
FUERA_EN_CIUDAD = "we'd be happy to help you with a more personalized matchmaking approach in {ciudad}"
FUERA_EN = "we'd be happy to help you with a more personalized matchmaking approach"

# Англоязычные «только Аня»: контракт, оплата, пакеты, скидки, возврат, гарантии, «ты бот?».
SOLO_ANYA_EN_RE = re.compile(
    r"\bcontract\b|\bdocuments?\b|\bpassport\b|\bpay(?:ment|ing)?\b|\bpackages?\b|\bdiscount\b|"
    r"\brefund\b|\bdeposit\b|\btransfer\b|\bcash\b|\binvoice\b|\binstall?ments?\b|"
    r"\bguarantee[ds]?\b|are\s+you\s+(?:a\s+)?(?:bot|robot|real\s+person|human|an?\s+ai)",
    re.IGNORECASE)


# ───────────────────────── раунд «умный бот» 2026-10-24 ─────────────────────────

# Спокойная фраза в стиле Ани, когда на часть вопроса фактов нет (без вопроса в конце).
TE_PLATICO = "Te platico en mas detalles como este funciona."
TE_PLATICO_EN = "I'll tell you in more detail how it works."
HOLA_DE_NUEVO = "Hola de nuevo 😊"
HOLA_DE_NUEVO_EN = "Hi again 😊"
SIN_PROBLEMA = "Sin problema 😊"

# Английские версии её фраз воронки (дословный перевод, решение Арины 2026-10-24).
EN = {
    ANKETA: "Tell me about yourself: are you single? how old are you? what do you do?",
    FOTOS: "Thank you! And lastly, please send me a few photos of yourself",
    PRECIO: "It's a 100% personalized service, it depends on your needs",
    INVITACION: "Do you have time for a call? I'll tell you in more detail how it works",
    INVITACION_CORTA: "Do you have time for a call? I'll tell you in more detail how it works",
    CARO: "I understand… are you available for a short call so I can tell you about the cost?",
    NOMBRE_EMAIL: "What's your full name and email?",
    GRACIAS: "Thank you so much!",
    HOLA_DE_NUEVO: HOLA_DE_NUEVO_EN,
    TE_PLATICO: TE_PLATICO_EN,
}

# Тишина и Аня — только где можно потерять сделку или навредить (решение Арины 2026-10-24).
BOT_PREGUNTA_RE = re.compile(r"\beres\s+(?:un\s+|una\s+)?(?:bot|robot|ia|inteligencia\s+artificial|"
                             r"humana?|persona\s+real|real)\b|\bhablo\s+con\s+(?:un\s+)?(?:bot|robot)|"
                             r"are\s+you\s+(?:a\s+)?(?:bot|robot|real\s+person|human|an?\s+ai)", re.IGNORECASE)
QUEJA_RE = re.compile(r"\bqueja|\bmal\s+servicio|p[eé]simo|no\s+me\s+gust[oó]\s+(?:el|su|tu)\s+servicio|"
                      r"estoy\s+(?:muy\s+)?(?:molesto|enojado|decepcionado)|\bdenuncia|\bdemandar?\b|profeco|"
                      r"mi\s+abogado|complaint|disappointed|\bsue\b|lawyer", re.IGNORECASE)
BORRAR_FOTO_RE = re.compile(r"(?:borr|elimin|quit)\w*\s+(?:mis?\s+)?fotos?|delete\s+my\s+photos?|"
                            r"remove\s+my\s+photos?", re.IGNORECASE)
# Гарантии, число знакомств, сроки, «если никто не понравится» — пока Аня не ответит (п. 9).
SIN_RESPUESTA_ANYA_RE = re.compile(
    r"garant|guarantee|cu[aá]nt[oa]s\s+(?:mujeres|citas|presentaciones|matches|perfiles)\s+(?:me\s+)?"
    r"(?:van\s+a\s+presentar|presentan|incluye|son|tendr[eé]|voy\s+a\s+conocer)|"
    r"cu[aá]nto\s+(?:dura\s+el\s+servicio|tiempo\s+(?:toma|tarda|dura))|"
    r"qu[eé]\s+pasa\s+si\s+no\s+me\s+gusta|y\s+si\s+no\s+me\s+gusta\s+ninguna|"
    r"how\s+many\s+(?:women|matches|dates)|how\s+long\s+does\s+(?:it|the\s+service)\s+take",
    re.IGNORECASE)
NACIONALIDAD_RE = re.compile(
    r"\b(?:colombian|latin|mexican|venezolan|argentin|peruan|chilen|cuban|brasile|brazilian|"
    r"american|gringa|asi[aá]tic|europe)\w*", re.IGNORECASE)


def preguntas_de(text: str | None) -> list[str]:
    """Отдельные вопросы сообщения («¿a? ¿b?» → ['a', 'b'])."""
    parts = [p.strip(" ¿?¡!.,") for p in re.split(r"\?", text or "") if p.strip(" ¿?¡!.,")]
    return parts if "?" in (text or "") else ([text.strip()] if (text or "").strip() else [])
