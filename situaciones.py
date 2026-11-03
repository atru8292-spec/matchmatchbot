"""Нестандартные ситуации из живых переписок (решения владелицы 2026-11-03, docs/ANNA_RULES.md, раздел 11).

Только распознавание по тексту лида — что делать, решают agente_tools.responder (до модели) и main (отзывы).
Тишина везде — как у остальных опасных тем: ручной режим и алерт Ане (повтор от того же лида уже молчит без алерта).
"""
from __future__ import annotations

import re

# 1. зовёт Аню на свидание / встретиться с ней («vamos a cenar», «quiero conocerte a ti», «te puedo invitar a salir?»)
_CITA_RE = re.compile(
    r"\bconocerte\s+(?:a\s+ti|mejor|en\s+persona)\b|\bquiero\s+conocerte\b|\bme\s+gustar[ií]a\s+conocerte\b|"
    r"\b(?:vamos|te\s+invito|te\s+puedo\s+invitar|podemos\s+ir|quieres\s+ir|salimos)\s+(?:a\s+)?"
    r"(?:cenar|comer|desayunar|tomar\s+(?:un\s+caf[eé]|algo|una\s+copa|un\s+trago)|un\s+caf[eé]|bailar|al\s+cine)\b|"
    r"\binvitar(?:te)?\s+a\s+(?:salir|cenar|comer|un\s+caf[eé])\b|\b(?:una\s+)?cita\s+contigo\b(?![^.?!]{0,30}"
    r"\b(?:llamada|videollamada|hablar|platicar|agendar))|"
    r"\bsalir\s+conmigo\b|\b(?:quieres|gustas)\s+ser\s+mi\s+(?:amiga|novia)\b|\bverte\s+(?:en\s+persona|nuevamente)\b|"
    r"\bpresencial\w*\s+(?:un\s+)?caf[eé]|\bnos\s+(?:vemos|tomamos)\s+un\s+caf[eé]|"
    r"\b(?:t[uú]|usted)\s+(?:vienes|est[aá]s)\s+incluida\b|\bcomo\s+le\s+hago\s+para\s+conocerte\b",
    re.IGNORECASE)
_AGENDAR_RE = re.compile(r"\bagendar\b|\bllamada\b|\bvideollamada\b", re.IGNORECASE)

# 2. отзыв или жалоба о прошедшем ивенте: явно про ивент — у любого лида; «me la pasé increíble» без слова «evento» —
# только у гостя ивента или после опроса (иначе это может быть про его неделю)
_OPINION_EVENTO_RE = re.compile(
    r"\b(?:el\s+evento|la\s+(?:fiesta|noche|cena))\s+(?:estuvo|fue|me\s+gust[oó]|me\s+pareci[oó])\b|"
    r"\b(?:estuvo|fue)\s+(?:muy\s+|super\s+)?(?:bien|padre|incre[ií]ble|genial|divertid[oa]|bonit[oa])\s+(?:el|la)\s+"
    r"(?:evento|fiesta|noche|cena)\b|\bgracias\s+por\s+(?:el|la|tu)\s+(?:evento|fiesta|noche|organizaci[oó]n)\b|"
    r"\bfelicidades?\s+por\s+(?:el|la|tu)\s+(?:evento|fiesta|noche)\b|\bfelicitarte\s+por\s+tu\s+evento\b|"
    r"\b(?:en|del)\s+(?:el\s+)?evento\s+(?:hubo|falt[oó]|no\s+hubo)\b",
    re.IGNORECASE)
_OPINION_SUELTA_RE = re.compile(
    r"\bme\s+la\s+pas[eé]\b|\bla\s+pas[eé]\s+(?:muy\s+|super\s+|s[uú]per\s+)?(?:bien|incre[ií]ble|padre|genial|mal)\b|"
    r"\bla\s+(?:m[uú]sica|rotaci[oó]n|luz|comida|organizaci[oó]n|din[aá]mica)\s+(?:estuvo|fue|no)\b|"
    r"\bconoc[ií]\s+a\s+una\s+chica\s+(?:interesante|muy|que\s+me)\b|\b(?:estuvo|fue)\s+(?:muy\s+)?(?:bien|padre|"
    r"incre[ií]ble|genial|divertido)\b",
    re.IGNORECASE)

# 5. контакт конкретной девушки
_NO_CHICA = {"whatsapp", "instagram", "facebook", "matchmatch", "match", "anna", "ana", "anya", "mila", "rita", "polanco",
             "cdmx", "mexico", "méxico", "la", "el", "usted", "ustedes", "la agencia"}
_CONTACTO_DE_RE = re.compile(
    r"(?i:\b(?:su|el)\s+(?:n[uú]mero|whats(?:app)?|contacto|tel[eé]fono|cel(?:ular)?|instagram|insta|ig)\s+de\s+)"
    r"(?P<quien>(?i:la\s+chica|esa\s+chica|ella|la\s+rubia|la\s+morena)|[A-ZÁÉÍÓÚ]\w{2,})")
_CONTACTO_CHICA_RE = re.compile(
    r"(?i:\b(?:es\s+posible|puedes?|podr[ií]as?|me\s+(?:pasas|das|compartes))\s+(?:tener\s+|darme\s+|pasarme\s+)?"
    r"su\s+(?:n[uú]mero|whats(?:app)?|contacto|tel[eé]fono|instagram)\s+(?:de\s+ella|de\s+la\s+chica)\b)|"
    r"(?i:\bnunca\s+tuve\s+su\s+contacto\b|\b(?:darle|pasarle)\s+mis\s+datos\s+a\s+(?:(?:la|las|una|unas)\s+)?chicas?\b)|"
    r"(?i:\bn[uú]mero\s+de\s+)[A-ZÁÉÍÓÚ][a-záéíóú]+(?i:\s+no\s+funciona\b)")

# 6. не наш лид: автоответ другого бизнеса, реклама и спам, лид-женщина
_AUTORESPUESTA_RE = re.compile(
    r"\bgracias\s+por\s+(?:comunicarte|contactarnos|escribirnos|tu\s+mensaje)\s+(?:con|a)\b|\bdeja\s+tu\s+mensaje\b|"
    r"\bmensaje\s+autom[aá]tico\b|\brespuesta\s+autom[aá]tica\b|\ben\s+breve\s+(?:te|le)\s+(?:atendemos|atenderemos|"
    r"responderemos|contactaremos)\b|\bnuestro\s+horario\s+de\s+atenci[oó]n\b|\bno\s+estoy\s+disponible\s+en\s+este\s+"
    r"momento\b|\bte\s+responder[eé]\s+(?:lo\s+antes\s+posible|a\s+la\s+brevedad)\b",
    re.IGNORECASE)
_SPAM_RE = re.compile(          # без «cripto», «forex»: это бывает профессия лида (ревью 2026-11-03)
    r"\bgana\s+dinero\b|\binversi[oó]n\s+(?:segura|garantizada)\b|\bpromoci[oó]n\s+(?:especial|exclusiva|v[aá]lida)\b|"
    r"\b(?:descarga|instala)\s+(?:la|nuestra)\s+app\b|\bhaz\s+clic\b|\bpr[eé]stamos?\s+(?:r[aá]pidos?|inmediatos?)\b|"
    r"\bfelicidades,?\s+(?:has\s+)?ganad[oa]\b|\bparticipa\s+en\s+(?:el|nuestro)\s+sorteo\b",
    re.IGNORECASE)
_MUJER_RE = re.compile(
    r"\bsoy\s+(?:una\s+)?(?:mujer|chica|se[ñn]ora|muchacha)\b|\bbusco\s+(?:a\s+)?(?:un\s+)?(?:hombre|novio|esposo|"
    r"caballero)\b|\b(?:haces|hacen)\s+match\s+a\s+mujeres\b|\b(?:participar|registrarme|inscribirme)\s+como\s+"
    r"(?:chica|mujer|candidata)\b|\bsoy\s+(?:rusa|ucraniana|bielorrusa)\b",
    re.IGNORECASE)

# 9. секс и навязчивость к Ане (эскорт и оскорбления — filters, блок)
_SEXUAL_RE = re.compile(
    r"\bnudes?\b|\bfotos?\s+(?:desnud\w*|sin\s+ropa|hot|sexys?|[ií]ntimas?)\b|\bcog[eé]r\w*\b|\bfollar\b|"
    r"\bme\s+excitas\b|\bhacer\s+el\s+amor\b|\buna\s+noche\s+contigo\b|\bmanda(?:me)?\s+(?:una\s+)?foto\s+tuya\b|"
    r"\bvideollamada\s+(?:hot|privada)\b|\bsexting\b|\balgo\s+casual\b|\bcasual\s+sin\s+compromiso\b|"
    r"\bno\s+busco\s+(?:nada|algo)\s+serio\b",
    re.IGNORECASE)

# 10. фактура, IVA, договор, паспорт
_DOCUMENTOS_RE = re.compile(
    r"\bfactura\w*|\bfacturar\b|\bIVA\b|\bRFC\b|\bCFDI\b|\bdeducib\w*|\bcontrato\b|\bpasaporte\b|"
    r"\bconstancia\s+(?:fiscal|de\s+situaci[oó]n)\b|\bdatos\s+fiscales\b",
    re.IGNORECASE)

# 8. рассрочка, депозит, часть сейчас, оплата позже
_PAGO_PARTES_RE = re.compile(
    r"\ba\s+(?:meses|plazos)\b|\bparcialidades\b|\ben\s+(?:partes|pagos)\b|\bmeses\s+sin\s+intereses\b|\banticipo\b|"
    r"\bapartar\s+(?:mi|el|con)\b|\bdep[oó]sito\s+(?:inicial|parcial|de\s+garant[ií]a)\b|\b50\s*%|\bla\s+mitad\s+"
    r"(?:ahora|antes|y)\b|\bplan\s+de\s+pagos?\b|\bpagar(?:te|le|lo)?\s+(?:despu[eé]s|luego|m[aá]s\s+(?:adelante|tarde)|"
    r"(?:la\s+)?(?:pr[oó]xima|otra)\s+semana|en\s+(?:enero|febrero|diciembre|quincena))\b|\bcuando\s+me\s+paguen\b|"
    r"\b(?:pago|pagar[eé])\s+(?:la\s+)?(?:pr[oó]xima|otra)\s+(?:semana|quincena)\b",
    re.IGNORECASE)

# 11. третьи лица
_ASISTENTE_RE = re.compile(
    r"\bsoy\s+(?:el|la|su)\s+(?:asistente|secretari[oa]|herman[oa]|mam[aá]|pap[aá]|hij[oa]|prim[oa]|t[ií][oa])\s+"
    r"(?:de|del)\b|\b(?:le\s+)?escribo\s+(?:de\s+parte|en\s+nombre|por\s+parte)\s+de\b|"
    r"\b(?:mi|el)\s+(?:jefe|patr[oó]n|cliente)\s+(?:est[aá]|quiere|busca|me\s+pidi[oó])\b|"
    r"\bescribo\s+por\s+mi\s+(?:hermano|hijo|pap[aá]|jefe|t[ií]o|primo)\b|\ble\s+dej[eé]\s+mi\s+tel[eé]fono\s+a\s+mi\s+asistente\b",
    re.IGNORECASE)
_RECOMIENDA_RE = re.compile(
    r"\b(?:te\s+)?recomiend\w*\s+(?:a\s+)?(?:un|una|mi|mis)\s+(?:amig[oa]s?|conocid[oa]s?|compa\w*)\b|"
    r"\btengo\s+(?:un|una|unos)\s+(?:amig[oa]s?|conocid[oa]s?)\s+(?:que|al\s+que|a\s+quien)\s+(?:le|les)?\s*"
    r"(?:interesa|gustar[ií]a|podr[ií]a)\b|\b(?:boleto|entrada)\s+(?:para|a)\s+(?:mi|un)\s+(?:amig[oa]|herman[oa]|"
    r"conocid[oa])\b|\b(?:comprarle|regalarle|pagarle)\s+(?:un|el)\s+(?:boleto|entrada)\s+a\s+(?:mi|un)\b|"
    r"\b(?:le\s+)?(?:paso|doy|comparto)\s+tu\s+(?:n[uú]mero|contacto)\s+a\s+(?:mi|un)\b",
    re.IGNORECASE)
_CIUDAD_RE = re.compile(
    r"\b(?:hotel|hospedaje|airbnb)\w*\s+(?:cerca|bueno|barato|recomiendas|me\s+recomiendas|por\s+la\s+zona)\b|"
    r"\b(?:recomiendas|aconsejas)\s+(?:un\s+|alg[uú]n\s+)?(?:hotel|hospedarme|restaurante|bar|lugar)\b|"
    r"\b(?:restaurante|bar|antro)s?\s+(?:cerca|bueno|recomiendas|por\s+la\s+zona)\b|"
    r"\bd[oó]nde\s+(?:comer|cenar|hospedarme|quedarme|dormir|salir\s+de\s+noche)\b|"
    r"\bqu[eé]\s+(?:me\s+)?recomiendas\s+(?:visitar|para\s+comer|conocer\s+en\s+(?:la\s+ciudad|cdmx))\b|"
    r"\bzona\s+(?:segura|para\s+quedarme)\b",
    re.IGNORECASE)


def cita_con_anna(t: str) -> bool:
    """Зовёт саму Аню на свидание; «agendar una cita contigo» про звонок — не свидание (ревью 2026-11-03)."""
    t = t or ""
    if re.search(r"\bagendar\s+(?:una\s+)?cita\b", t, re.IGNORECASE):
        return False
    return bool(_CITA_RE.search(t))


def opinion_evento(t: str, invitado: bool = False) -> bool:
    """Отзыв о прошедшем ивенте. invitado — гость ивента или ему ушёл опрос: тогда и без слова «evento». Не гость с
    вопросом («¿el evento fue ayer?») — не отзыв (ревью 2026-11-03)."""
    t = t or ""
    if not invitado and "?" in t:
        return False
    return bool(_OPINION_EVENTO_RE.search(t) or (invitado and _OPINION_SUELTA_RE.search(t)))


def contacto_chica(t: str) -> bool:
    """Контакт конкретной девушки — не агентства, не Ани, не WhatsApp (ревью 2026-11-03)."""
    t = t or ""
    if _CONTACTO_CHICA_RE.search(t):
        return True
    return any(m.group("quien").lower() not in _NO_CHICA for m in _CONTACTO_DE_RE.finditer(t))


def no_es_lead(t: str) -> str | None:
    """Не наш лид: причина или None."""
    t = t or ""
    if _AUTORESPUESTA_RE.search(t):
        return "автоответ другого бизнеса"
    if _SPAM_RE.search(t):
        return "реклама или спам"
    if _MUJER_RE.search(t):
        return "пишет женщина"
    return None


def sexual(t: str) -> bool:
    return bool(_SEXUAL_RE.search(t or ""))


def documentos(t: str) -> bool:
    return bool(_DOCUMENTOS_RE.search(t or ""))


def pago_partes(t: str) -> bool:
    return bool(_PAGO_PARTES_RE.search(t or ""))


def asistente(t: str) -> bool:
    return bool(_ASISTENTE_RE.search(t or ""))


def recomienda_amigo(t: str) -> bool:
    return bool(_RECOMIENDA_RE.search(t or ""))


def ciudad(t: str) -> bool:
    return bool(_CIUDAD_RE.search(t or ""))


# Ответ лида на опрос или отзыв: вопрос, жалоба или просьба — Ане отдельный алерт (сводка раз в день — остальное)
_QUEJA_RE = re.compile(
    r"\bno\s+me\s+gust[oó]\b|\bmal[oa]?\b|\bp[eé]sim[oa]\b|\bdecepci\w*|\bqueja\w*|\bno\s+(?:hubo|vale|sirvi[oó])\b|"
    r"\bfalt[oó]\b|\bnadie\s+me\b|\bmolest\w*|\bdevoluci[oó]n|\breembolso\b|\bno\s+(?:conoc[ií]|habl[eé])\s+con\b|"
    r"\bdesorganiz\w*|\bcaro\b|\bperd[ií]\b",
    re.IGNORECASE)
_PIDE_RE = re.compile(r"\?|\bpuedes\b|\bpodr[ií]as\b|\bme\s+(?:pasas|das|ayudas|mandas)\b|\bquisiera\b|\bnecesito\b|"
                      r"\bquiero\s+(?:saber|que|el|su|otro)\b|\bcu[aá]ndo\s+es\b",
                      re.IGNORECASE)


def opinion_urgente(t: str) -> bool:
    """В отзыве вопрос, жалоба или просьба — Ане сразу, не ждать сводки."""
    return bool(_QUEJA_RE.search(t or "") or _PIDE_RE.search(t or ""))
