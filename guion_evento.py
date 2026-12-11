"""Сценарий Риты для ветки ивента в Telegram (2026-12-07, Арина «да»):

    кнопка «El evento» → карточка ивента (🗓️ дата · 💸 цена · 📍 город) + «¿Quieres ir?» [Sí]
    «Sí» → «Súper! Seleccionamos a los invitados… Ayúdame con algunos datos básicos de ti. ¿Eres soltero?»
    → «¿Tu edad?» → «¿A qué te dedicas?» → «Y por último, mándame unas fotos de ti por favor»

Ближайшего ивента нет — то же самое, но вместо карточки «estamos preparando la próxima fecha», а после фото —
«te aviso en cuanto tengamos la próxima fecha» и лид на доске «Лиды» → «Ивент» в колонке «Следующий ивент»
(deferred). «No puedo» на карточку — тоже в «Следующий ивент» и те же вопросы.

Код только задает вопросы по порядку. Спросил что-то лид — отвечает модель, как раньше; следующий его ответ без
вопроса — снова следующий вопрос. Тот же вопрос дважды подряд не задаем (ответ не разобрался — дальше модель).
"""
from __future__ import annotations

import re

import agente
import interes
import sender

# Что за ивент — перед карточкой с датой и ценой (Арина 2026-12-11: «сначала кратко, что это, потом дата, цена»).
# Факты из базы: event_name, event_what, event_attendees, event_owner_facts_2026_10_23, event_includes. Без смайликов
DESCRIPCION = ("Es nuestra Slavic-Latino Connect Night: una noche para conocer en persona a mujeres eslavas solteras que "
               "buscan una relación seria. Van hasta 40 mujeres y 30 hombres, puedes platicar con cada una, y si te da pena "
               "acercarte, nosotros te presentamos. Incluye bebida de bienvenida y botanas.")
CARD_Q = "¿Quieres ir?"
TARJETA_INICIO = "El evento sería:"
SI = "Sí"
INTRO = ("Súper! Seleccionamos a los invitados de nuestros eventos con mucho cuidado. "
         "Ayúdame con algunos datos básicos de ti.")
PREGUNTAS = (("is_single", "¿Eres soltero?"), ("age", "¿Tu edad?"), ("profession", "¿A qué te dedicas?"))
FOTOS = "Y por último, mándame unas fotos de ti por favor"
SIN_FECHA = "Ahorita estamos preparando la próxima fecha 🤍 te apunto en la lista para avisarte primero."
NO_PUEDO = "Sin problema 🤍 te apunto para el siguiente evento y te aviso con tiempo."
GRACIAS_ESPERA = "¡Gracias! Te aviso en cuanto tengamos la próxima fecha 🤍"
ICONOS = ("🗓", "💸", "📍")         # значки карточки — не в счет «одно эмодзи на ответ» (sender.un_emoji)

# Начало «да» на «¿Quieres ir?» («sí, 35, abogado» — «да» и данные). Само «да» — только из слов-согласий (es_si)
SI_INICIO_RE = re.compile(r"^\W*(?:s[ií]+|claro|va|dale|ok(?:ay|ey)?|me\s+interesa|quiero(?:\s+ir)?|por\s+supuesto|"
                          r"me\s+late|obvio|de\s+una|perfecto)\b", re.IGNORECASE)
# Отказ от ДАТЫ, а не любое «no puedo» (аудит 2026-12-11: «no me queda claro», «no puedo abrir el video» уводили в лист
# ожидания, и на этот ивент его больше не звали)
_NO_PUEDO_RE = re.compile(
    r"\bno\s+(?:puedo|podr[eé]|voy\s+a\s+poder|alcanzo|llego|creo\s+que\s+pueda)\s+(?:ir|asistir|llegar|ese\s+d[ií]a|"
    r"esa\s+fecha|ese\s+mi[eé]rcoles|el\s+\d{1,2}|en\s+esa\s+fecha|en\s+enero|este\s+mes|esa\s+noche)\b|"
    r"\bno\s+me\s+queda\s+(?:la\s+fecha|ese\s+d[ií]a|el\s+d[ií]a|bien\s+(?:la\s+fecha|ese\s+d[ií]a))\b|"
    r"\b(?:esa|esta)\s+fecha\s+no\b|\bese\s+d[ií]a\s+no\b|\bno\s+estoy\s+en\s+(?:cdmx|m[eé]xico|la\s+ciudad)\b|"
    r"\bestoy\s+(?:de\s+viaje|fuera\s+de\s+(?:la\s+ciudad|m[eé]xico))\b", re.IGNORECASE)


_NO_SI = {"no", "pero", "saber", "más", "mas", "info", "información", "informacion", "déjame", "dejame", "deja", "ver",
          "después", "despues", "luego", "primero", "pensar", "pienso", "checo", "checar", "reviso", "revisar", "aviso",
          "cuánto", "cuanto", "dónde", "donde", "cuándo", "cuando", "precio", "video", "nunca", "tampoco", "difícil",
          "dificil", "duda", "dudas", "quizás", "quizas", "tal", "vez", "creo"}
_SI_FUERTE = {"si", "sí", "sii", "siii", "sip", "claro", "quiero", "interesa", "encanta", "voy", "vamos", "gustaría",
              "gustaria", "estaré", "estare", "supuesto", "obvio", "late"}


def es_si(texto: str) -> bool:
    """«Да» на «¿Quieres ir?»: начинается с согласия («sí», «claro», «va», «👍»), короткое, без цифр и вопроса, без
    отказа и сомнения («claro que no», «quiero saber más», «va, déjame ver» — не «да», аудит 2026-12-11). «Ok gracias»
    без сильного «да» — вежливость, не «да». «Sí me interesa mucho», «sí, vamos», «sí me gustaría ir» — «да»."""
    t = (texto or "").strip().lower()
    if t in ("👍", "👌", "🙌") or t == SI.lower():
        return True
    palabras = re.findall(r"[a-záéíóúñü]+", t)
    if not palabras or "?" in t or "¿" in t or re.search(r"\d", t) or len(palabras) > 8 or not SI_INICIO_RE.match(t):
        return False
    if any(p in _NO_SI for p in palabras):
        return False
    if palabras[0] in ("ok", "okay", "okey", "va", "dale", "sale", "vale") and "gracias" in palabras \
            and not any(p in _SI_FUERTE for p in palabras):
        return False
    return True


def fecha(settings: dict) -> str:
    """«martes 13 de enero» из настроек ивента; даты нет — пустая строка."""
    return " ".join(x for x in (sender.event_token_value("event_weekday", settings),
                                sender.event_token_value("event_date", settings)) if x)


AMBOS_INICIO = "Perfecto, te cuento de los dos."


def ambos(settings: dict) -> str:
    """Её фраза на кнопку «✨ Evento y servicio» (2026-12-10): про оба, дальше — вопросы подбора. Город — только
    город (не полный адрес места): вне CDMX по адресу, иначе CDMX."""
    if not interes.evento_vigente(settings):
        return (f"{AMBOS_INICIO} Ahorita estamos preparando la próxima fecha del evento y te aviso en cuanto la "
                "tengamos. Mientras, puedo presentarte mujeres que seleccione especialmente para ti.")
    import ai_conversation as rag
    f = fecha(settings)
    cuando = f"El {f} tenemos evento" if f else "Pronto tenemos evento"
    return (f"{AMBOS_INICIO} {cuando} en {rag.event_city(settings) or 'CDMX'}, y también puedo presentarte "
            "mujeres que seleccione especialmente para ti.")


def tarjeta(settings: dict) -> list[str]:
    """Карточка ближайшего ивента из настроек «Ивент» в CRM. Чего-то нет — строку пропускаем."""
    fecha_txt = fecha(settings)
    precio = sender.precio_evento(settings)
    if precio and sender.event_token_value("event_presale_until", settings):
        precio = f"{precio}, PREVENTA"
    ciudad = _ciudad(settings)
    lineas = [TARJETA_INICIO]
    for icono, valor in (("🗓️", fecha_txt), ("💸", precio), ("📍", ciudad)):
        if valor:
            lineas.append(f"{icono} {valor}")
    return ["\n".join(lineas), CARD_Q]


def _ciudad(settings: dict) -> str | None:
    import ai_conversation as rag
    return rag.event_city(settings) or (settings.get("event_address") or "").strip() or None


def _es_tarjeta(x: str | None) -> bool:
    """Карточка ивента или её вопрос. С 2026-12-10 между ними видео, и вопрос может не уйти (лид написал, пока шло
    видео) — карточку узнаём и по её началу."""
    t = (x or "").strip()
    return t.endswith(CARD_Q) or TARJETA_INICIO in t          # карточка может идти после описания ивента


def empezado(salientes: list[str]) -> bool:
    """Анкета Риты началась (её «Súper!…», лист ожидания или «no puedo»)."""
    return _dicho(salientes, INTRO) or _dicho(salientes, SIN_FECHA) or _dicho(salientes, NO_PUEDO)


def tarjeta_pendiente(salientes: list[str]) -> bool:
    """Карточка показана, ответа «Sí» ещё не было (анкета не началась)."""
    return not empezado(salientes) and any(_es_tarjeta(x) for x in salientes[-6:])


def pendiente(lead: dict, salientes: list[str]) -> str | None:
    """Что сейчас ждём по сценарию Риты: «¿Quieres ir?» (карточка без ответа), её вопрос анкеты или фото. Ответ
    модели в этот момент кончается этим вопросом, без своего шага и без номера (аудит 2026-12-11: вставки кода
    вытесняли её вопрос, и ответ «35» не сохранялся, вопрос шёл 2–3 раза)."""
    if lead.get("videocall_event_id") or lead.get("is_single") is False:
        return None
    if tarjeta_pendiente(salientes):
        return CARD_Q
    if not empezado(salientes):
        return None
    q = siguiente(lead)
    if q:
        return q
    if not lead.get("photo_received") and _dicho(salientes, FOTOS):
        return FOTOS
    return None


def _dicho(salientes: list[str], texto: str) -> bool:
    clave = texto.lower()[:40]
    return any(clave in (s or "").lower() for s in salientes)


def _ultimo(salientes: list[str]) -> str:
    return (salientes[-1] if salientes else "") or ""


def siguiente(lead: dict) -> str | None:
    """Следующий вопрос анкеты по порядку или None (все есть)."""
    for campo, pregunta in PREGUNTAS:
        valor = lead.get(campo)
        if valor in (None, "") or (campo == "is_single" and valor is not True):
            return pregunta
    return None


def _pedir(lead: dict) -> list[str]:
    """Что попросить дальше: вопрос анкеты, фото или ничего (все уже есть)."""
    q = siguiente(lead)
    if q:
        return [f"Ayúdame con algunos datos básicos de ti. {q}"]
    return [] if lead.get("photo_received") else [FOTOS]


def paso(lead: dict, texto: str, salientes: list[str], settings: dict, boton_evento: bool) -> dict | None:
    """Шаг сценария: {"mensajes": [...], "teclado": "si"|None, "espera": bool} или None (дальше как раньше).

    lead — с данными этого хода (лид + datos_turno). salientes — исходящие бота по порядку. boton_evento — лид сейчас
    выбрал ивент (кнопка «El evento»; «Evento y servicio» — ветка подбора, см. ambos)."""
    if lead.get("videocall_event_id") or lead.get("is_single") is False:
        return None
    vigente = interes.evento_vigente(settings)
    texto = (texto or "").strip()
    pregunta_lead = agente.has_q(texto)
    ultimo = _ultimo(salientes)
    empezado = _dicho(salientes, INTRO) or _dicho(salientes, SIN_FECHA) or _dicho(salientes, NO_PUEDO)

    if "[фото одобрено" in texto:
        otra_fecha = _dicho(salientes, NO_PUEDO)          # отказался от этой даты — его ждем на следующий
        if (not vigente or otra_fecha) and empezado and not _dicho(salientes, GRACIAS_ESPERA):
            return {"mensajes": [GRACIAS_ESPERA], "teclado": None, "espera": True}
        return None                                       # ивент есть — приглашение после фото, как раньше

    if boton_evento and not any(_es_tarjeta(x) for x in salientes) and not empezado:
        if vigente:
            # описание и карточка — одним сообщением (Арина 2026-12-11), видео и «¿Quieres ir?» — после
            card = tarjeta(settings)
            return {"mensajes": [f"{DESCRIPCION}\n\n{card[0]}"] + card[1:], "teclado": "si", "espera": False}
        return {"mensajes": [SIN_FECHA] + _pedir(lead), "teclado": None, "espera": True}

    if pregunta_lead:
        return None                                       # вопрос — отвечает модель

    # карточка среди последних сообщений бота: между ней и «sí» лид мог спросить что-то, и ответила модель
    if not empezado and any(_es_tarjeta(x) for x in salientes[-6:]):
        if _NO_PUEDO_RE.search(texto):
            return {"mensajes": [NO_PUEDO] + _pedir(lead), "teclado": None, "espera": True}
        if es_si(texto):
            q = siguiente(lead)
            if q:
                return {"mensajes": [f"{INTRO} {q}"], "teclado": None, "espera": False}
            if not lead.get("photo_received"):
                return {"mensajes": ["Súper! " + FOTOS], "teclado": None, "espera": False}
            return None                                   # все есть — дальше как раньше (приглашение)
        return None

    if not empezado:
        return None
    q = siguiente(lead)
    if q:
        if ultimo.strip().endswith(q):
            return None                                   # тот же вопрос подряд — не долбим, дальше модель
        return {"mensajes": [q], "teclado": None, "espera": False}
    if not lead.get("photo_received") and not _dicho(salientes, FOTOS):
        return {"mensajes": [FOTOS], "teclado": None, "espera": False}
    return None
