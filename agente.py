"""Режим agency_mode='model': агент (решение владелицы 2026-10-26).

Весь разговор (агентство, ивент, лид без интереса) пишет модель по своду правил docs/ANNA_RULES.md
(промпт anna_prompt_agencia_modelo.md). Нужный факт модель ищет сама инструментом buscar_en_base (поиск
по эмбеддингам в базе знаний, до MAX_BUSQUEDAS раз за ход), как playbook в n8n-версии.

Код только страхует:
- дословные тексты Ани в своих шагах (приветствие первого контакта один раз, BIENVENIDA, ANKETA, FOTOS,
  INVITACION, фраза о цене в первый раз, фраза возврата);
- опасные темы до модели (тишина, ручной режим, алерт Ане) и silencio от модели;
- запрет выдумок: цифры, ссылки, @аккаунты, месяцы и обещания, которых нет в найденных фактах, карточке
  ивента, профиле, истории и текстах Ани, вырезаются;
- запись на звонок (agenda: слот с 09:00 по Мехико), видео и фото ивента, тишина после оплаты;
- алерт Ане на вопросы, на которые нет ответа.

Режим templates и прежний режим model (теперь 'model_v1') этим модулем не пользуются.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime
from pathlib import Path

import agenda
import ai
import ai_conversation as rag
import antirepeticion
import booking
import cobertura
import cuestionario
import interes
import knowledge
import memory
import sender
import servicio

logger = logging.getLogger(__name__)

PROMPT_PATH = Path(__file__).resolve().parent / "anna_prompt_agencia_modelo.md"
MAX_BUSQUEDAS = 3              # поисков по базе за ход (решение владелицы 2026-10-26)
TOP_K = 4                      # фактов на один поиск
MIN_SCORE = 0.2
HISTORIAL = 20                 # сообщений истории модели (как n8n)
MAX_BURBUJAS = 3
MODELO: str | None = None      # модель агента; None — rag.MODEL (gpt-4.1). Для сравнения моделей в прогоне
# Не даём агенту (решения владелицы 2026-10-26): ждут ответа Ани — язык девушек (факты агентства и ивента
# противоречат друг другу; с 2026-11-03 вместо них event_women_language и agency_women_language) и их возраст; «где живут» (старая) заменена agency_women_location и выключена.
EXCLUIDOS = {"agency_languages", "event_women_languages", "service_women_ages", "service_women_location"}
# Факты одной ветки (решение владелицы 2026-10-26): ивентовый — только когда речь про ивент, агентский — про агентство.
# Возраст девушек (2026-10-27): ивент — от 29 до 50, агентство — под его возраст, база около 6000 (agency_about):
# числа только в своей ветке.
SOLO_AGENCIA = {"agency_women_origin", "agency_women_location", "agency_clients_main", "agency_call_duration",
                "agency_women_ages", "agency_about", "agency_women_language"}
SOLO_EVENTO = {"event_women_location", "event_women_profile", "event_women_ages", "event_women_language"}
# её «está muy caro» (про ивент) — не в ветке агентства (решение владелицы 2026-11-03)
NO_AGENCIA = {"obj_event_price"}
GRACIAS_FOTOS = "¡Gracias por las fotos! 😊"
# (7) деловое предложение — тишина, ручной режим и алерт Ане (решение владелицы 2026-10-26)
_NEGOCIO_RE = re.compile(r"colabora(?:r|ci[oó]n)|alianza|asociarnos|\bsocios?\b|partnership|patrocin|publicidad|"
                         r"anunciar(?:me|nos)?\s+(?:con|en)|promocionar|propuesta\s+(?:de\s+negocio|comercial)|"
                         r"ofrezco\s+(?:mis\s+)?servicios|te\s+ofrezco|les\s+ofrezco|franquicia|organizar\s+algo\s+similar|"
                         r"trabajar\s+(?:con|para)\s+ustedes|hacer\s+negocio|invertir\s+en\s+(?:tu|la|su)\s+agencia",
                         re.IGNORECASE)
# (2) возраст девушек — никогда (решение владелицы 2026-10-26)
_EDAD_MUJERES_RE = re.compile(r"(?:edad|a[nñ]os|mayores|j[oó]venes)[^.?!]{0,40}(?:mujeres|chicas|muchachas|ellas|invitadas)|"
                              r"(?:mujeres|chicas|muchachas|ellas|invitadas)[^.?!]{0,60}(?:edad|a[nñ]os|mayores|j[oó]venes)",
                              re.IGNORECASE)
# (6) перенос звонка; (6) просьба имени и почты
_REPROGRAMA_RE = re.compile(r"reprogram|reagend|cambiar\s+(?:la|el)\s+(?:llamada|cita|hora|horario|d[ií]a)|"
                            r"mover\s+(?:la\s+)?llamada|otro\s+d[ií]a|otra\s+hora|otro\s+horario|pospon|"
                            r"no\s+(?:puedo|voy\s+a\s+poder)\s+(?:ese|este|el)\s+d[ií]a|no\s+voy\s+a\s+poder\s+a\s+la\s+llamada",
                            re.IGNORECASE)
_PIDE_LINK_RE = re.compile(r"\blink\b|enlace|c[oó]mo\s+(?:pago|compro|me\s+inscribo|me\s+registro)|d[oó]nde\s+(?:pago|compro)|"
                           r"quiero\s+(?:ir|comprar|mi\s+boleto|el\s+boleto)|boleto", re.IGNORECASE)
_GENERICAS = {"anos", "edad", "entre", "desde", "hasta", "alred", "mayor", "menos", "cerca"}
# «ya estoy con alguien», «tengo esposa», «soy casado» (servicio.ya_sale_con_alguien их не ловит; templates не трогаем)
_CON_ALGUIEN_RE = re.compile(r"\b(?:ya\s+)?estoy\s+con\s+alguien|\btengo\s+(?:novia|pareja|esposa)\b|"
                             r"\b(?:soy|estoy)\s+casado\b", re.IGNORECASE)
# лид говорит, что ивент ему не интересен, ему — подбор (живой прогон 2026-10-29, L039: цену ивента назвали вместо услуги)
_NO_EVENTO_RE = re.compile(r"\bno\s+(?:tanto\s+|mucho\s+|me\s+interesa(?:n)?\s+)?(?:en\s+)?(?:los\s+|el\s+|un\s+)?eventos?\b|"
                           r"\bm[aá]s\s+(?:lo\s+)?personalizad", re.IGNORECASE)
_AGENCIA_RE = re.compile(r"servicio|agencia|b[uú]squeda|personalizad|matchmak", re.IGNORECASE)
TIPOS_FUERA = {"base_script", "style", "style_pair"}     # приветствия шлёт код, стиль — в промпте

TOOLS = [{
    "type": "function",
    "function": {
        "name": "buscar_en_base",
        "description": ("Busca en la base de conocimiento de Match Match (servicio, agencia, evento, políticas, "
                        "frases aprobadas de Anna). Devuelve hasta 4 fichas. Úsala antes de dar cualquier dato."),
        "parameters": {"type": "object",
                       "properties": {"consulta": {"type": "string",
                                                   "description": "Qué buscas, en español simple."}},
                       "required": ["consulta"]},
    },
}]

PASOS = ("servicio", "anketa", "fotos", "invitacion", "precio")
NO_SE = "Déjame confirmarlo y te escribo en un ratito 🤍"      # все пузыри модели вырезаны проверкой
_DUDA_EVENTO_RE = re.compile(r"\blo\s+(?:voy\s+a\s+)?pens|\blo\s+pienso|^\W*(?:mmm+\W*)?no\s+s[eé]\W*$|\btal\s+vez\b|"
                             r"\bno\s+estoy\s+seguro|\bme\s+lo\s+pienso|\blo\s+checo|\bdeja(?:me)?\s+ver", re.IGNORECASE)
_APLAZA_RE = re.compile(r"\bte\s+(?:confirmo|confirmar[eé]|aviso|digo|escribo)\b|\bpospon\w*|\bm[aá]s\s+adelante\b|\bd[eé]jame\s+(?:ver|pensarlo|checarlo)\b|\blo\s+(?:pienso|voy\s+a\s+pensar|checo)\b|\b(?:lo|la)\s+consider|\b(?:d[eé]jame|voy\s+a)\s+consider|\bconsidero\s+la\s+oferta|\bdame\s+(?:oportunidad|chance|tiempo|unos\s+d[ií]as)|"
                        r"\b(?:ma[nñ]ana|luego|despu[eé]s|m[aá]s\s+adelante)\s+te\b|\bcoordinar\b|\bas[ei]ntarme\b", re.IGNORECASE)
_CONTRATO_RE = re.compile(r"contrato|documento|identificaci[oó]n|\bine\b|pasaporte|paquetes?|membres[ií]a|"
                          r"factura|anticipo|meses\s+sin\s+intereses|mensualidad|plazos|cuotas", re.IGNORECASE)
_PAGO_RE = re.compile(r"\bpag(?:o|ar|ue|u[eé]|os)\b|tarjeta|transferencia|dep[oó]sito|efectivo", re.IGNORECASE)
_MES_RE = re.compile(r"\b(enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|octubre|noviembre|"
                     r"diciembre)\b", re.IGNORECASE)
_NUM_RE = re.compile(r"\d[\d.,:]*\d|\d")
_SALUDO_PALABRAS_RE = re.compile(r"\b(?:hola|buen[oa]s|d[ií]as|tardes|noches|qu[eé]\s+tal|saludos|me\s+interesa)\b", re.IGNORECASE)


# ───────────────────────── вызов модели с инструментом ─────────────────────────

async def _llamar(model: str, messages: list[dict], tools: list[dict] | None, cost: rag.Cost) -> dict:
    """Один вызов chat/completions; tools=None — модель должна дать финальный JSON. Возвращает message."""
    body = {"model": model, "messages": messages, "response_format": {"type": "json_object"}}
    if model.startswith("gpt-5"):
        body["max_completion_tokens"] = rag.GPT5_MAX_COMPLETION_TOKENS
        body["reasoning_effort"] = rag.GPT5_REASONING_EFFORT
    else:
        body["temperature"] = rag.TEMPERATURE
        body["max_tokens"] = 700
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "auto"
    r = await ai._openai_post("https://api.openai.com/v1/chat/completions", body,
                              timeout=90 if model.startswith("gpt-5") else 60, max_retries=0)
    data = r.json()
    cost.add(model, data.get("usage"))
    return data["choices"][0]["message"]


async def _llamar_robusto(messages: list[dict], tools, cost) -> dict:
    """Основная модель (до TECH_ATTEMPTS попыток), затем запасная; всё упало — TechFailure."""
    last = None
    for m, intentos in ((MODELO or rag.MODEL, rag.TECH_ATTEMPTS), (rag.FALLBACK_MODEL, rag.FALLBACK_ATTEMPTS)):
        for i in range(intentos):
            try:
                return await _llamar(m, messages, tools, cost)
            except Exception as e:
                last = e
                logger.warning("agente: %s попытка %d/%d: %s", m, i + 1, intentos, rag.motivo_tecnico(e))
                if not rag._retryable(e):
                    break
                if i + 1 < intentos:
                    await rag._sleep(rag.RETRY_PAUSES[min(i, len(rag.RETRY_PAUSES) - 1)])
    raise rag.TechFailure(rag.motivo_tecnico(last) if last else "OpenAI не ответил")


def render(texto: str, settings: dict) -> str | None:
    """Метки фактов реальными значениями ([event_date], [event_link], [course_link]…). Значения нет — None."""
    out = texto or ""
    for k in sorted(set(re.findall(r"\[([a-z_]+)\]", out))):
        if k.startswith("event_"):
            v = sender.event_token_value(k, settings or {})
        else:
            v = (settings.get(k) or "").strip() or None
        if v is None:
            return None
        out = out.replace(f"[{k}]", v)
    return re.sub(r"[ \t]{2,}", " ", out).strip()


async def buscar(consulta: str, pool: list[dict], settings: dict, cost) -> list[dict]:
    """Поиск фактов под вопрос (эмбеддинги, как сейчас в базе): top-k, метки подставлены."""
    vec = (await rag._embed_batch([consulta], cost))[0]

    async def embed(texts):
        return await rag._embed_batch(texts, cost)
    found = await knowledge.search(vec, pool, embed, top_k=TOP_K, min_score=MIN_SCORE)
    out = []
    for r in found:
        txt = render(r.get("contenido_es") or "", settings)
        if not txt and r.get("accion") != "silent_escalate":
            continue
        ficha = {"id": r["id"], "titulo": r.get("titulo"), "texto": txt or ""}
        if r.get("como_responder"):
            ficha["como_responder"] = render(r["como_responder"], settings) or r["como_responder"]
        if r.get("cuando_usar") and r.get("accion") == "silent_escalate":
            ficha["cuando_usar"] = r["cuando_usar"]
        if r.get("literal"):
            ficha["literal"] = True
        if r.get("accion") == "silent_escalate":
            ficha["accion"] = "silent"
        out.append(ficha)
    return out


def _pool(recs: list[dict], ruta: str = "", texto: str = "") -> list[dict]:
    """Факты для поиска: без приветствий и стиля, без EXCLUIDOS; ивентовые — только когда речь про ивент,
    агентские — про агентство (лид без интереса — агентство, вопрос об ивенте — и ивент)."""
    evento = ruta == "evento" or interes.pregunta_evento(texto)
    agencia = ruta != "evento" or bool(_AGENCIA_RE.search(texto or ""))
    out = []
    for r in recs:
        if r["id"] in EXCLUIDOS or r.get("tipo") in TIPOS_FUERA:
            continue
        if not evento and (r["id"] in SOLO_EVENTO or r.get("tipo") == "event"):
            continue
        if not agencia and r["id"] in SOLO_AGENCIA:
            continue
        if ruta == "servicio" and r["id"] in NO_AGENCIA and not interes.pregunta_evento(texto):
            continue
        out.append(r)
    return out


async def conversar(context: dict, pool: list[dict], settings: dict, cost,
                    registro: list[dict] | None = None) -> tuple[dict, list[dict], list[str]]:
    """Разговор модели с инструментом поиска: (её JSON, найденные факты, запросы). registro — сюда кладутся
    сообщения разговора (для одного повтора с поправкой, rehacer)."""
    messages = [{"role": "system", "content": PROMPT_PATH.read_text(encoding="utf-8")},
                {"role": "user", "content": json.dumps(context, ensure_ascii=False, default=str)}]
    vistas: dict[str, dict] = {}
    consultas: list[str] = []
    msg: dict = {}
    for _ in range(MAX_BUSQUEDAS + 1):
        msg = await _llamar_robusto(messages, TOOLS if len(consultas) < MAX_BUSQUEDAS else None, cost)
        calls = msg.get("tool_calls") or []
        if not calls:
            break
        messages.append({"role": "assistant", "content": msg.get("content"), "tool_calls": calls})
        for c in calls:
            if len(consultas) >= MAX_BUSQUEDAS:
                res = {"error": "Ya no hay más búsquedas en este turno: contesta con lo que tienes."}
            else:
                try:
                    q = str(json.loads(c["function"].get("arguments") or "{}").get("consulta") or "").strip()
                except (ValueError, TypeError):
                    q = ""
                consultas.append(q)
                fichas = await buscar(q, pool, settings, cost) if q else []
                for f in fichas:
                    vistas[f["id"]] = f
                res = {"fichas": fichas} if fichas else {"fichas": [], "nota": "No hay ficha para esto."}
            messages.append({"role": "tool", "tool_call_id": c.get("id"),
                             "content": json.dumps(res, ensure_ascii=False)})
    out = _json(msg)
    if out is None:
        # битый или обрезанный ответ — одна повторная просьба без инструмента (ревью 2026-10-26)
        messages.append({"role": "assistant", "content": msg.get("content") or ""})
        messages.append({"role": "user", "content": "Responde solo con el objeto JSON del formato indicado."})
        out = _json(await _llamar_robusto(messages, None, cost))
    if out is None:
        raise rag.TechFailure("модель вернула битый ответ (не JSON)")
    if registro is not None:
        registro.extend(messages)
    return out, list(vistas.values()), consultas


def _json(msg: dict) -> dict | None:
    try:
        out = json.loads(msg.get("content") or "")
    except (ValueError, TypeError):
        return None
    return out if isinstance(out, dict) else None


# ───────────────────────── запрет выдумок ─────────────────────────

def _digitos(s: str) -> str:
    return re.sub(r"\D", "", s)


def sin_suma(bubbles: list[str], settings: dict, ruta: str) -> tuple[list[str], list[str]]:
    """5,500 — никогда; суммы и валюты — только цена ивента в ветке ивента (как в режиме rag)."""
    out, quitadas = [], []
    for b in bubbles:
        if rag._5500_RE.search(rag._TOKEN_RE.sub(" ", b)) or rag.suma_no_evento(
                b, settings if ruta == "evento" else None):
            quitadas.append(b)
        else:
            out.append(b)
    return out, quitadas


def _claves(t: str) -> set[str]:
    return cobertura._claves(t) - _GENERICAS


def sin_inventar(bubbles: list[str], fuentes: str, fichas: list[str] | None = None,
                 entero: bool = False) -> tuple[list[str], list[str]]:
    """(пузыри, вырезанные предложения): предложения с цифрой, ссылкой, @аккаунтом, месяцем, которых нет
    в источниках, и с обещанием результата — вырезаются (решение владелицы 2026-10-26). fichas — тексты
    найденных фактов: число из факта годится, только если предложение про ту же тему (общее значимое слово:
    рамки возраста лида не годятся для ответа о возрасте девушек)."""
    fichas = fichas or []
    todo = fuentes + "\n" + "\n".join(fichas)
    f_low = todo.lower()
    f_dig = {_digitos(m) for m in _NUM_RE.findall(fuentes)}
    f_dig |= {d.lstrip("0") for d in f_dig}
    for h, _m in re.findall(r"\b(\d{1,2}):(\d\d)\b", fuentes):
        h = int(h)                          # «8:30 PM» / «20:00» — час тоже из источника: 8, 20, 800, 2000
        for x in {h, h % 12 or 12, h + 12 if h < 12 else h}:
            f_dig |= {str(x), f"{x}00"}

    def de_ficha(d: str, s: str) -> bool:
        cs = _claves(s)
        # та же тема: общее значимое слово или оба про возраст девушек (2026-10-27: 29–50 на ивенте)
        edad = bool(_EDAD_MUJERES_RE.search(s))
        return any(d in {_digitos(m) for m in _NUM_RE.findall(f)} and (cs & _claves(f) or (edad and _EDAD_MUJERES_RE.search(f)))
                   for f in fichas)

    def mal(s: str) -> bool:
        for n in _NUM_RE.findall(s):
            d = _digitos(n)
            if d and d not in f_dig and d.lstrip("0") not in f_dig and not de_ficha(d, s):
                return True
        for u in rag._URL_RE.findall(s):
            if rag._norm_url(u) not in {rag._norm_url(x) for x in rag._URL_RE.findall(todo)}:
                return True
        for nick in rag._NICK_RE.findall(s):
            if nick.lower() not in f_low:
                return True
        for mes in _MES_RE.findall(s):
            if mes.lower() not in f_low:
                return True
        return bool(rag._PROMESA_RE.search(s))

    out, quitadas = [], []
    for b in bubbles:
        partes = rag._sentences(b) or [b]
        malas = [p for p in partes if mal(p)]
        if malas:
            quitadas += malas
            # entero — пузырь целиком, без обрывка (после повтора генерации, решение владелицы 2026-10-29)
            b = "" if entero else rag._drop_sentences(b, mal)
        if b and not re.fullmatch(r"[\W_]*", b):
            out.append(b.strip())
    return out, quitadas


# ───────────────────────── шаги кодом ─────────────────────────

# просьба без «?»: «cuéntame más», «explícame cómo funciona», «no entiendo» (ревью 2026-12-02)
_PIDE_MAS_RE = re.compile(r"\b(?:cu[eé]ntame|expl[ií]came|inf[oó]rmame|plat[ií]came|no\s+entiendo)\b", re.IGNORECASE)


def pregunto(texto: str | None) -> bool:
    """Лид о чем-то спросил или попросил, а не просто ответил («Si», «41», «Abogado»): только тогда «ℹ️ Бот ответил
    не на всё» (решение 2026-10-26; Рита 2026-12-02: «Si» на «y eres soltero?» ушел команде как вопрос без ответа)."""
    t = texto or ""
    return rag.pregunta_real(t) or has_q(t) or bool(_PIDE_MAS_RE.search(t))


def has_q(t: str) -> bool:
    return rag.has_question(t)


def _dijo(mem: dict, texto: str) -> bool:
    """Её текст уже звучал в диалоге — от бота или Ани вручную (эхо из WhatsApp), без регистра и знаков (2026-10-26)."""
    n = antirepeticion.normalizar(texto)
    if not n:
        return False
    for t in rag._salientes(mem):
        nt = antirepeticion.normalizar(t)
        if n in nt or (len(n) > 40 and n[:40] in nt):
            return True
    return False


def invitacion_reciente(mem: dict) -> bool:
    """Приглашение на звонок в последних трёх ответах — от бота или Ани вручную."""
    return rag.invitacion_reciente(mem) or any(servicio.es_invitacion(t) for t in rag._salientes(mem, 3))


def anketa_texto(lead: dict, mem: dict) -> list[str]:
    """Её анкета без того, что уже есть в профиле или истории: всё нет — ANKETA; часть — её вопросы о недостающем;
    анкету уже задавали (бот или Аня) — ничего."""
    if _dijo(mem, servicio.ANKETA):
        return []
    llenos = rag._slots_llenos(lead, mem)
    falta = [k for k in ("is_single", "age", "profession") if k not in llenos]
    if not falta:
        return []
    if len(falta) == 3:
        return [servicio.ANKETA]
    preguntas = [q for q in servicio.preguntas_faltantes(falta) if not _dijo(mem, q)]
    return preguntas[:1]


def datos_completos(lead: dict) -> bool:
    return lead.get("is_single") is True and bool(lead.get("age")) and bool(lead.get("profession"))


def saludo_inicial(lead: dict, mem: dict, by_id: dict, settings: dict, user_text: str) -> list[str] | None:
    """Первое сообщение бота лиду — её приветствие дословно, один раз за диалог (и когда первым пришло фото
    или пачка сообщений). Автоответ WhatsApp ответом бота не считается (решение владелицы 2026-10-27): на «hola»
    после него — её приветствие; лид сразу ответил на вопрос автоответа — без приветствия, следующий шаг."""
    if rag._salientes(mem):
        return None
    texto = user_text or ""
    if mem["ya_hecho"].get("auto_saludo") and responde_auto(texto, mem):
        return None
    foto = "[фото" in texto
    vigente = interes.evento_vigente(settings)
    rid = "greeting_hola"
    if vigente and (servicio.es_codigo(texto) or rag.interes_de(texto) == "event" or lead.get("interest") == "event"
                    or interes.pregunta_evento(texto)):
        rid = "greeting_event"
    elif rag.interes_de(texto) == "agency" or lead.get("interest") == "agency":
        rid = "greeting_service"
    rec = by_id.get(rid) or by_id.get("greeting_hola")
    mem["saludo_id"] = rid
    if rid == "greeting_service":
        out = [servicio.BIENVENIDA, servicio.ANKETA]
    elif rid == "greeting_event" and rec:
        out = [b.strip() for b in rec["contenido_es"].split("\n\n") if b.strip()]
    else:
        out = rag.greeting_hola_bubbles(rec, settings)
    if foto:
        out = [rag.PHOTO_FIRST_THANKS] + out
    return out


_SI_AUTO_RE = re.compile(r"^\W*(?:s[ií]+|claro|as[ií]\s+es|correcto|exacto|efectivamente|por\s+supuesto)\b", re.IGNORECASE)


def texto_auto(mem: dict) -> str:
    return " ".join(m.get("text") or "" for m in mem.get("prior") or [] if memory.autor(m) == "auto_saludo")


def responde_auto(texto: str, mem: dict) -> bool:
    """Лид ответил на вопрос автоответа («sí», «soy soltero, 40»), а не просто поздоровался."""
    if rag.is_bare_greeting(texto):
        return False
    return bool(mem.get("datos_turno")) or bool(_SI_AUTO_RE.search(re.sub(r"^\W*(?:hola|buen[oa]s\s*\w*)\W*", "", texto,
                                                                        flags=re.IGNORECASE)))


def servicio_explicado(mem: dict) -> bool:
    return _dijo(mem, servicio.bienvenida_tras_saludo()) or any(
        "agencia boutique" in antirepeticion.normalizar(t) for t in rag._salientes(mem))


def paso_servicio(lead: dict, mem: dict, user_text: str, ruta: str, saludo) -> bool:
    """Шаг «что за услуга» (решение владелицы 2026-10-26): ветка агентства, без её приветствия в этом ходе, услугу
    ещё не объясняли (ни бот, ни Аня), лид говорит, что ищет пару, или спрашивает, как это работает. Метка модели
    сама по себе её тексты не добавляет."""
    if ruta == "evento" or saludo or servicio_explicado(mem):
        return False
    t = user_text or ""
    return rag.interes_de(t) == "agency" or servicio.pregunta_como_funciona(t)


def textos_de_paso(paso: str | None, lead: dict, mem: dict, user_text: str, ruta: str, saludo=None) -> list[str]:
    """Её дословные тексты по шагу и страховка кодом: «что за услуга» — BIENVENIDA и анкета без известного; анкета
    полная, фото нет — FOTOS; фото есть, приглашения не было — INVITACION. Каждый — один раз за диалог."""
    foto = bool(lead.get("photo_received")) or "[фото одобрено" in (user_text or "")
    evento = ruta == "evento"
    out: list[str] = []
    if paso_servicio(lead, mem, user_text, ruta, saludo):
        out.append(servicio.bienvenida_tras_saludo())
        out += anketa_texto(lead, mem)
    elif paso == "anketa" and not evento and not saludo and rag.siguiente_paso(lead, mem, user_text) == "datos":
        out += anketa_texto(lead, mem)
    if paso == "precio" and not evento and not _dijo(mem, servicio.PRECIO):
        out.append(servicio.PRECIO)
    if not evento:
        if datos_completos(lead) and not foto and not _dijo(mem, servicio.FOTOS) and (
                paso == "fotos" or bool(mem.get("datos_turno"))):
            out.append(servicio.FOTOS)
        elif datos_completos(lead) and foto and (paso == "invitacion" or "[фото одобрено" in (user_text or "")):
            if not invitacion_reciente(mem) and not rag.lead_rechazo_llamada(mem):
                if not _dijo(mem, servicio.INVITACION):
                    out.append(servicio.INVITACION)
                elif not _dijo(mem, servicio.INVITACION_CORTA):
                    out.append(servicio.INVITACION_CORTA)
    return out


def peligro(lead: dict, mem: dict, user_text: str, ruta: str) -> str | None:
    """Опасная тема до модели (решения владелицы): причина для алерта или None."""
    t = user_text or ""
    sa = rag._sin_acento(t)
    if servicio.BOT_PREGUNTA_RE.search(t):
        return "лид спрашивает, бот ли это"
    if servicio.QUEJA_RE.search(t):
        return "жалоба или юридическое"
    if servicio.BORRAR_FOTO_RE.search(t):
        return "просит удалить фото"
    # «¿cuánto tiempo dura la llamada?» — не «сроки»: длительность звонка отвечает код (2026-10-26)
    t_sin_dur = rag._drop_sentences(t, lambda x: bool(_DURACION_RE.search(x))) if pregunta_duracion(t, mem) else t
    if servicio.SIN_RESPUESTA_ANYA_RE.search(t_sin_dur or ""):
        return "гарантии, число знакомств, сроки или «если никто не понравится»"
    last = mem.get("ultimo_mensaje_anna") or ""
    # ответ на её анкету без вопроса («soltero, 38, trabajo en pagos de un banco», «vendo tarjetas») — это
    # профессия, а не оплата (ревью 2026-10-26)
    anketa = not has_q(t) and (cuestionario.es_compuesta(last) or last.endswith(servicio.ANKETA) or bool(
        re.search(r"\b(?:trabajo|me\s+dedico|soy|vendo)\b", t, re.IGNORECASE)))
    if anketa:
        return None
    if _NEGOCIO_RE.search(t):
        return "Деловое предложение (сотрудничество, реклама, партнёрство)"
    if _CONTRATO_RE.search(t) and ruta != "evento" and not interes.pregunta_evento(t):
        return "контракт, документы, пакеты или оплата частями"
    if rag._PAGO_METODO_RE.search(sa):
        return "оплата, способ: перевод, депозит, Oxxo или рассрочка"
    en_evento = bool(rag._PAGO_EN_EVENTO_RE.search(sa))
    if rag._SILENT_TOPIC_RE.search(t) and not (en_evento and not rag._DESCUENTO_RE.search(sa)):
        return "скидка, способ оплаты или возврат (решение владелицы)"
    if ruta != "evento" and _PAGO_RE.search(t) and not en_evento and not interes.pregunta_evento(t) \
            and not servicio._PRICE_Q_RE.search(t):
        return "оплата услуги"       # «cuánto y cómo pago» — цена по п. 5, способ оплаты — алерт Ане
    return None


# ───────────────────────── ход ─────────────────────────

def _historial(mem: dict, user_text: str) -> list[dict]:
    prior = list(mem.get("prior") or [])
    lineas = {x.strip() for x in (user_text or "").split("\n") if x.strip()} | {(user_text or "").strip()}
    while prior and memory.autor(prior[-1]) == "lead" and \
            (prior[-1].get("text") or "").strip().removeprefix("[AUDIO] ") in lineas:
        prior.pop()                        # текущая пачка — отдельно, в mensaje_del_cliente
    nombres = {"lead": "cliente", "anna_bot": "anna", "anya_manual": "anya_manual", "auto_saludo": "saludo_automatico"}
    return [{"autor": nombres.get(memory.autor(m), memory.autor(m)), "texto": m.get("text") or ""}
            for m in prior[-HISTORIAL:] if memory.autor(m) != "sistema"]


def _evento(settings: dict, lead: dict | None = None, ruta: str = "") -> dict:
    card = interes.tarjeta_evento(settings)
    if card.get("hay_evento"):
        # цена без зачёркнутой старой: зачёркнутая — только в её шаблоне цены (event_price), не в своих фразах
        # модели (владелица 2026-11-26: «ток в шаблоне эта зачеркнутая штука»)
        raw = re.sub(r"[^\d]", "", str(settings.get("event_price_nonmember") or ""))
        precio = f"${int(raw):,} MXN" if raw else render("[event_precio]", settings)
        link = (settings.get("event_link") or "").strip()
        lead = lead or {}
        # ссылка на билет — когда речь про ивент (решение владелицы 2026-10-26); когда её давать — промпт и код (п. 8)
        con_link = ruta == "evento"
        card = {**card, **({"precio": precio} if precio else {}),
                **({"link_boleto": link} if link and con_link else {})}
        card.pop("nota", None)
    return card


def _contexto(lead, mem, user_text, ruta, sig, ya_incluido, settings) -> dict:
    ya = mem.get("ya_hecho") or {}
    todo = rag._salientes(mem)
    perfil = {k: lead.get(k) for k in ("name", "age", "is_single", "profession", "email", "city", "interest")
              if lead.get(k) not in (None, "")}
    perfil.update({k: v for k, v in (mem.get("datos_turno") or {}).items() if v not in (None, "")})
    perfil["foto"] = bool(lead.get("photo_received")) or "[фото одобрено" in (user_text or "")
    enviados = sorted({u for t in todo for u in rag._URL_RE.findall(t)} | {n for t in todo for n in rag._NICK_RE.findall(t)})
    return {
        "mensaje_del_cliente": (user_text or "").replace("[фото одобрено]", "[foto recibida y aprobada]"),
        "historial": _historial(mem, user_text),
        "perfil_lead": perfil,
        "ruta": {"evento": "evento", "servicio": "agencia"}.get(ruta, "sin_definir"),
        "evento_actual": _evento(settings, lead, ruta),
        "pasos_hechos": {
            "saludo": bool(todo) or bool(ya.get("auto_saludo")),
            "servicio_explicado": _dijo(mem, servicio.bienvenida_tras_saludo()) or any("agencia boutique" in t for t in todo),
            "datos_pedidos": _dijo(mem, servicio.ANKETA),
            "fotos_pedidas": _dijo(mem, servicio.FOTOS),
            "invitacion_enviada": _dijo(mem, servicio.INVITACION) or _dijo(mem, servicio.INVITACION_CORTA),
            "precio_servicio_dicho": _dijo(mem, servicio.PRECIO),
            "video_evento_enviado": bool(ya.get("video_enviado")),
            "fotos_evento_enviadas": bool(ya.get("foto_enviada")),
            "link_boleto_enviado": bool(ya.get("enlace_enviado")),
            "llamada_agendada": bool(lead.get("videocall_event_id")),
        },
        "siguiente_paso": sig,
        "estado_lead": estado_lead(lead, mem, user_text, ruta),
        "ya_incluido": ya_incluido,
        "enlaces_y_cuentas_ya_enviados": enviados,
        "ahora_cdmx": agenda.ahora().strftime("%A %Y-%m-%d %H:%M"),
    }


def _fuentes_texto(fichas, card, lead, mem, extra: list[str]) -> str:
    """Источники вне фактов: карточка ивента (настройки), профиль, история, её тексты, сообщение лида."""
    partes = [json.dumps(card, ensure_ascii=False)]
    partes += [str(v) for v in lead.values() if isinstance(v, (str, int))]
    partes += [m.get("text") or "" for m in mem.get("prior") or []]
    partes += list(servicio.TEXTOS) + extra
    return "\n".join(partes)


def _siguiente(lead: dict, mem: dict, user_text: str, ruta: str) -> str:
    if ruta == "evento":
        return "evento: contesta lo que pregunta; datos para el boleto: nombre y si es soltero"
    return rag.siguiente_paso(lead, mem, user_text)


def precio_evento_dicho(texto: str, settings: dict) -> bool:
    """Лид называет цену ивента («$6000 para…») — речь про ивент, даже если интерес не определён."""
    p = _digitos(settings.get("event_price_nonmember") or "")
    return bool(p) and p in {_digitos(m) for m in _NUM_RE.findall(texto or "")}


def suerte(meta: dict) -> dict:
    """«Ya estoy con alguien» / не холост: её «Suerte! 😍», дальше тишина, ручной режим и алерт Ане."""
    return rag._result([servicio.SUERTE], pasar_a_manual=True, needs_escalation=True, funnel_stage="nurture",
                       rag_meta={**meta, "fuentes": ["suerte"], "literal": True})


# ───────────────────────── решения владелицы 2026-10-26 (третий прогон) ─────────────────────────

# (10) низкооплачиваемая профессия: тишина, ручной режим, алерт Ане и Арине. Средние и неясные (ingeniero,
# contador, empleado de oficina, sistemas, negocio propio) — разговор как обычно.
_BAJO_INGRESO = (
    (r"conductor(?:a)?\s+de\s+(?:autob[uú]s|cami[oó]n|uber|didi|taxi|tr[aá]iler|transporte|ruta|metrob[uú]s)", "conductor"),
    (r"ch[oó]fer", "chofer"), (r"taxista", "taxista"), (r"trailero", "trailero"), (r"camionero", "camionero"),
    (r"(?:manejo|trabajo\s+en|soy)\s+(?:un\s+|de\s+)?(?:uber|didi|taxi|cami[oó]n)", "conductor de uber o taxi"),
    (r"uber\s+driver|conductor\s+de\s+aplicaci[oó]n", "conductor de uber o taxi"),
    (r"meser[oa]", "mesero"), (r"bartender|barman|cantiner[oa]", "bartender"),
    (r"estudiante", "estudiante"),
    (r"vendedor(?:a)?(?!\s+(?:de\s+)?(?:bienes\s+ra[ií]ces|inmuebles|inmobiliari))", "vendedor"),
    (r"emplead[oa]\s+(?:de|en)\s+(?:una\s+)?(?:tienda|oxxo|supermercado|walmart)|dependiente|cajer[oa]", "empleado de tienda"),
    (r"repartidor|repartidor\s+de\s+rappi", "repartidor"),
    (r"guardia\s+de\s+seguridad|vigilante|velador|polic[ií]a\s+privad", "guardia de seguridad"),
    (r"alba[nñ]il", "albañil"), (r"obrer[oa]", "obrero"), (r"ayudante\s+general|cargador|empacador", "ayudante general"),
    (r"mensajer[oa]", "mensajero"), (r"conserje|intendente|intendencia", "conserje"), (r"jardinero", "jardinero"),
    (r"lavacoches|lava\s*autos|gasolinero|despachador\s+de\s+gasolina", "lavacoches o gasolinero"),
)
_BAJO_INGRESO_RE = [(re.compile(rf"\b{p}\b", re.IGNORECASE), n) for p, n in _BAJO_INGRESO]
# в тексте — только сразу о себе («soy chofer», «trabajo de mesero»), не «busco una mesera», «mi chofer me lleva»
_YO_SOY = (r"\b(?:soy|trabajo\s+(?:de|como|en)|me\s+dedico\s+a|chambeo\s+(?:de|como)|me\s+gano\s+la\s+vida\s+como)\s+"
           r"(?:(?:un|una|de|el|la|como)\s+){0,2}")
_BAJO_INGRESO_TEXTO_RE = [(re.compile(_YO_SOY + rf"(?:{p})\b", re.IGNORECASE), n) for p, n in _BAJO_INGRESO] + [
    (re.compile(r"\bmanejo\s+(?:un\s+)?(?:uber|didi|taxi|cami[oó]n|tr[aá]iler)\b", re.IGNORECASE), "conductor de uber o taxi"),
    (re.compile(r"\bestudio\s+(?:en\s+la\s+)?(?:universidad|prepa|la\s+carrera)\b", re.IGNORECASE), "estudiante")]
_NO_ES_TRABAJO_RE = re.compile(r"conductor(?:a)?\s+de\s+(?:tv|televisi[oó]n|radio|programa|noticias)", re.IGNORECASE)


def bajo_ingreso(profesion: str | None, texto: str = "") -> str | None:
    """Название низкооплачиваемой профессии из профессии лида или из его фразы о себе; иначе None."""
    p = profesion or ""
    if p and not _NO_ES_TRABAJO_RE.search(p):
        for rx, nombre in _BAJO_INGRESO_RE:
            if rx.search(p):
                return nombre
    t = texto or ""
    if t and not _NO_ES_TRABAJO_RE.search(t):
        for rx, nombre in _BAJO_INGRESO_TEXTO_RE:
            if rx.search(t):
                return nombre
    return None


# (2) длительность звонка
_DURACION_RE = re.compile(r"cu[aá]nto\s+(?:tiempo\s+)?(?:dura|durar[aá]|toma|tarda|lleva)|cu[aá]nto\s+tiempo\s+(?:es|ser[aá]|son|"
                          r"necesitas|necesitamos|ocupas|ocupamos|requiere|se\s+necesita)|"
                          r"duraci[oó]n|cu[aá]ntos\s+minutos|qu[eé]\s+tan\s+larga", re.IGNORECASE)
_LLAMADA_RE = re.compile(r"llamada|videollamada|video\s*llamada|\bcall\b|\bzoom\b|\bllamar", re.IGNORECASE)
_NO_DURACION_RE = re.compile(r"evento|encontrar|pareja|servicio|proceso|meses|boleto|fiesta|noche|conocer", re.IGNORECASE)


def pregunta_duracion(texto: str, mem: dict) -> bool:
    """«¿Cuánto tiempo dura la videollamada?» — или «¿cuánto dura?» сразу после приглашения на звонок."""
    t = texto or ""
    if not _DURACION_RE.search(t) or _NO_DURACION_RE.search(t):
        return False
    return bool(_LLAMADA_RE.search(t)) or (len(t.split()) <= 8 and any(_LLAMADA_RE.search(x) for x in rag._salientes(mem, 2)))





# (11) первый вопрос о цене услуги: её фраза и приглашение владелицы дословно
INVITA_PRECIO = "Si quieres, hacemos una llamada, te platico todo y así entiendo cuáles son tus preferencias 😊"

# (12) не может на ивент — текст владелицы дословно; вторая часть без того, что уже известно
NO_PUEDE_EVENTO = "No pasa nada, hacemos eventos más o menos cada mes, así que vas a tener otra oportunidad 😊"
NO_PUEDE_EVENTO_DATOS = "Para avisarte en cuanto tenga la fecha del siguiente, platicame de ti - "
_NO_PUEDE_EVENTO_RE = re.compile(
    r"no\s+(?:puedo|podr[eé]|voy\s+a\s+poder|alcanzo|llego)\s+(?:ir|asistir|ir\s+al\s+evento|a\s+ese|a\s+este|ese\s+d[ií]a|"
    r"esa\s+fecha|el\s+\d+|en\s+esa\s+fecha)|no\s+(?:estar[eé]|estoy|voy\s+a\s+estar)\s+(?:en\s+(?:la\s+)?(?:ciudad|cdmx|m[eé]xico)|"
    r"disponible)\s+(?:ese|esa|el|para)|ese\s+d[ií]a\s+no\s+(?:puedo|estoy)|esa\s+fecha\s+no\s+(?:puedo|me\s+queda)|"
    r"no\s+me\s+queda\s+(?:la\s+fecha|ese\s+d[ií]a)|no\s+voy\s+a\s+(?:estar|poder)\s+(?:ese|esa|el)|"
    r"no\s+(?:voy\s+a\s+estar|estar[eé]|estoy)\s+en\s+(?:la\s+)?(?:ciudad|cdmx|m[eé]xico)", re.IGNORECASE)
_FRECUENCIA_RE = re.compile(r"cada\s+cu[aá]nto|frecuencia|cu[aá]ndo\s+(?:es|ser[aá]|hay|har[aá]n)\s+(?:el\s+)?(?:pr[oó]ximo|"
                            r"siguiente|otro)|pr[oó]ximo\s+evento|siguiente\s+evento|otro\s+evento", re.IGNORECASE)


def no_puede_evento(texto: str, mem: dict, ruta: str) -> bool:
    """Лид не может прийти на текущий ивент (речь про ивент: путь ивента, слово «evento» или ивент в ответах бота)."""
    t = texto or ""
    if not _NO_PUEDE_EVENTO_RE.search(t) or re.search(r"llamada|\bhora\b|horario|videollamada", t, re.IGNORECASE):
        return False
    last = mem.get("ultimo_mensaje_anna") or ""
    if re.search(r"disponible[^?]*\d{1,2}:\d\d|llamada[^.!]*\?", last, re.IGNORECASE):
        return False                      # ответ на время звонка — перенос, не ивент
    return ruta == "evento" or interes.pregunta_evento(t) or bool(re.search(r"\bevento", t, re.IGNORECASE))


_PARTES = (("name", "como te llamas"), ("is_single", "eres soltero?"), ("age", "tu edad?"), ("profession", "a que te dedicas?"))


def _llenos(lead: dict) -> set[str]:
    """Что известно по профилю (с данными этого хода). Не «ответил что-то после вопроса» из журнала ходов:
    «soltero, pero vivo lejos» — возраст и работа ещё не известны (решение 2026-10-26)."""
    return {k for k in ("name", "age", "profession") if lead.get(k)} | ({"is_single"} if lead.get("is_single") is True else set())


def partes_faltantes(lead: dict, mem: dict, con_nombre: bool = True) -> str:
    """Её «como te llamas, eres soltero? tu edad? a que te dedicas?» без того, что уже известно; всё известно — ''."""
    llenos = _llenos(lead)
    partes = [p for k, p in _PARTES if k not in llenos and (con_nombre or k != "name")]
    if not partes:
        return ""
    if partes[0] == "como te llamas":
        partes[0] = "como te llamas," if len(partes) > 1 else "como te llamas?"
    return " ".join(partes)


def no_puede_evento_textos(lead: dict, mem: dict) -> list[str]:
    falta = partes_faltantes(lead, mem)
    return [NO_PUEDE_EVENTO + (" " + NO_PUEDE_EVENTO_DATOS + falta if falta else "")]


_PODEMOS_HABLAR_RE = re.compile(r"(?<!no\s)\b(?:podemos|puedo|podr[ií]amos)\s+(?:hablar|platicar|conversar)(?:\s+contigo)?\s*(?:un\s+rato\s*)?\?|"
                                r"\bse\s+puede\s+(?:hablar|platicar)\s*\?|¿\s*(?:platicamos|hablamos)(?:\s+un\s+rato)?\s*\?",
                                re.IGNORECASE)
# цена ивента (решение владелицы 2026-10-27): как в карточке Ани, токен подставит sender («~9000 MXN~ $6,000 MXN»)
PRECIO_EVENTO = "El boleto cuesta [event_precio]."
_PRECIO_SUBE_RE = re.compile(r"\b(?:va\s+a\s+subir|sube|subir[aá]|subiendo|aumenta\w*|m[aá]s\s+car[oa]\s+(?:despu[eé]s|luego|m[aá]s\s+adelante)|"
                             r"(?:el\s+)?precio\s+cambia|pr[oó]xima\s+etapa|siguiente\s+etapa)\b|\b[78][,.]?000\b|"
                             r"\bpreventa\s+(?:termina|acaba|dura|hasta)|\bsolo\s+(?:hasta|por)\s+(?:el|esta|una)", re.IGNORECASE)
_PIROPO_ANNA_RE = re.compile(r"\b(?:hola|oye|adi[oó]s)\s+(?:guap[ií]sima|guapa|hermosa|bonita|preciosa|linda|bella|chula|reina)\b|"
                             r"\b(?:guap[ií]sima|mamacita)\b|\bq(?:u[eé])?\s+guapa\b|\bq(?:u[eé])?\s+(?:bonita|linda|hermosa|bella)\s+(?:eres|est[aá]s|"
                             r"te\s+ves|mirada|sonrisa|ojos|cara)\b|\bme\s+gustas\b|"
                             r"\b(?:eres|est[aá]s)\s+(?:muy\s+)?(?:guapa|bonita|linda|hermosa|preciosa|bella)\b|\btu\s+(?:sonrisa|mirada|forma\s+de?\s+mirar)|"
                             r"\bleer\s+la\s+mente\b|\bme\s+encantas\b|\bqu[eé]\s+ojos\b|\bparaliza",
                             re.IGNORECASE)




def siguiente_suyo(lead: dict, mem: dict, texto: str, ruta: str, datos_ahora: bool) -> list[str]:
    """(6) Следующий шаг её текстом после ответа: агентство — недостающие вопросы анкеты (когда лид ответил на
    часть или анкету ещё не задавали), анкета полная — FOTOS, фото есть — INVITACION; ивент — недостающие части
    её анкеты ивента, когда лид дал часть данных. Всё один раз за диалог."""
    foto = bool(lead.get("photo_received")) or "[фото одобрено" in (texto or "")
    if ruta == "evento":
        preguntado = any(re.search(r"plat[ií]came\s+de\s+ti", t, re.IGNORECASE) for t in rag._salientes(mem))
        if not datos_ahora and preguntado:
            return []
        falta = partes_faltantes(lead, mem)
        q = "Platicame de ti - " + falta if falta else ""
        return [q] if q and not _dijo(mem, q) else []
    if ruta != "servicio" and not datos_ahora and not _dijo(mem, servicio.ANKETA) and not servicio_explicado(mem):
        # интерес не ясен (после приветствия): её уточнение один раз
        return [] if _dijo(mem, interes.PREGUNTA_PREFERENCIA) else [interes.PREGUNTA_PREFERENCIA]
    if not datos_completos(lead):
        preguntado = _dijo(mem, servicio.ANKETA) or any(
            _dijo(mem, q) for q in (servicio.P_SOLTERO, servicio.P_EDAD, servicio.P_PROFESION, servicio.P_EDAD_PROFESION))
        if not datos_ahora and preguntado:
            return []
        falta = [k for k in ("is_single", "age", "profession") if k not in _llenos(lead)]
        if len(falta) == 3:
            return [] if _dijo(mem, servicio.ANKETA) else [servicio.ANKETA]
        return [q for q in servicio.preguntas_faltantes(falta) if not _dijo(mem, q)][:1]
    if not foto:
        return [] if _dijo(mem, servicio.FOTOS) else [servicio.FOTOS]
    if lead.get("videocall_event_id") or invitacion_reciente(mem) or rag.lead_rechazo_llamada(mem):
        return []
    if not _dijo(mem, servicio.INVITACION):
        return [servicio.INVITACION]
    return [] if _dijo(mem, servicio.INVITACION_CORTA) else [servicio.INVITACION_CORTA]


def tiene_paso(msgs: list[str]) -> bool:
    """В ответе уже есть следующий шаг: вопрос, приглашение на звонок или просьба о фото."""
    return any("?" in m or servicio.es_invitacion(m) or rag.pide_foto(m) for m in msgs)


def riesgo_datos(texto: str) -> bool:
    """Данные, которые решает модель (возраст вне рамок, не холост): без модели нельзя."""
    r = cuestionario.analizar(re.sub(r"\[фото[^\]]*\]", " ", texto or ""), True)
    age = r.get("age")
    return bool((age and not (rag.MIN_AGE <= age <= rag.MAX_AGE)) or r.get("is_single") is False
                or re.search(r"\b(?:soy|estoy)\s+casado|\btengo\s+(?:novia|esposa|pareja)\b|comprometid", texto or "", re.IGNORECASE))


def saludo_con_datos(saludo: list[str], lead: dict, mem: dict, texto: str) -> list[str]:
    """(7) Лид прислал анкету первым сообщением: её приветствие без вопроса анкеты (или с недостающими частями)
    и следующий шаг — её просьба о фото."""
    evento = mem.get("saludo_id") == "greeting_event"
    out = [b for b in saludo if b != servicio.ANKETA and not (evento and b.lower().startswith("platícame de ti"))]
    falta = partes_faltantes(lead, mem, con_nombre=evento)
    if falta:
        out.append(("Platícame de ti: " if evento else "Platicame de ti - ") + falta)
    elif not (bool(lead.get("photo_received")) or "[фото" in (texto or "")):
        out.append(servicio.FOTOS)
    return out


async def _slot_reprograma(lead: dict, texto: str, llamada: str = "agencia") -> dict:
    """Перенос («otro día», «no puedo ese día»): следующий свободный слот (agenda.proximo_slot через _proponer),
    с 09:00 по Мехико; «otro día / ese día no» — со следующего дня."""
    now = agenda.ahora()
    desde = agenda._siguiente_dia(now) if re.search(r"otro\s+d[ií]a|ese\s+d[ií]a|este\s+d[ií]a|el\s+d[ií]a",
                                                    texto or "", re.IGNORECASE) else now
    return await agenda._proponer(lead, desde, now, hora_min=agenda.HORA_MIN_LEAD, tipo=llamada)


# ───────────────────────── звонок перед ивентом (решение владелицы 2026-10-27) ─────────────────────────

# отказ от звонка (не от предложенного часа: «no puedo a las 11» — другой слот)
_NO_LLAMADA_RE = re.compile(r"^\W*no\s+gracias\b|\bno\s+(?:hace\s+falta|es\s+necesari)|\bprefiero\s+no\b|\bsin\s+llamada|"
                            r"\bprefiero\s+(?:por\s+)?(?:escrito|mensaje|chat)\b|"
                            r"\bno\s+(?:quiero|necesito|me\s+interesa|tengo\s+tiempo\s+para)\s+(?:una\s+|la\s+)?(?:llamada|videollamada|video\s*llamada)",
                            re.IGNORECASE)
DURACION_CUAL = "¿Te refieres a la llamada antes del evento o a la de la búsqueda personalizada?"


def evento_invitado(mem: dict) -> bool:
    """Её приглашение на звонок перед ивентом или предложение времени для него уже звучали."""
    return any(_oferta_evento(t) for t in rag._salientes(mem))


def llamada_de(ruta: str, mem: dict) -> str | None:
    """Про какой звонок речь: ветка, иначе по истории (приглашение ивента или агентства), иначе None."""
    if ruta == "evento":
        return "evento"
    if ruta == "servicio":
        return "agencia"
    if evento_invitado(mem):
        return "evento"
    if invitacion_reciente(mem) or _dijo(mem, INVITA_PRECIO) or _dijo(mem, servicio.INVITACION):
        return "agencia"
    return None


def _oferta_evento(texto: str) -> bool:
    """Ход бота — её приглашение перед ивентом или время для этого звонка."""
    t = antirepeticion.normalizar(texto or "")
    return "breve video llamada" in (texto or "").lower() or _INVITA_EVENTO_CLAVE in t


# Узнаём её приглашение по первым 100 буквам, не 60: фраза Риты после «Sí» (guion_evento.INTRO, 2026-12-07)
# начинается теми же 60 буквами, и бот считал, что на звонок уже звал (тест Арины 2026-12-10)
_INVITA_EVENTO_CLAVE = antirepeticion.normalizar(agenda.INVITA_EVENTO)[:100]


def tipo_llamada(ruta: str, mem: dict) -> str:
    """Какой звонок записывать: по последнему предложению бота (ивент — «breve video llamada», агентство — «Estás
    disponible…»), иначе по истории и ветке. memory.ruta меняется от сообщения к сообщению (ревью 2026-10-27)."""
    last = mem.get("ultimo_mensaje_anna") or ""
    if _oferta_evento(last):
        return "evento"
    if "te queda bien entonces el" in last.lower():
        # переспрос времени — тип по предыдущему предложению
        return "evento" if any(_oferta_evento(t) for t in rag._salientes(mem, 4)) else "agencia"
    if agenda.ofrecido(last, agenda.ahora()) is not None or servicio.es_invitacion(last):
        return "agencia"
    return llamada_de(ruta, mem) or ("evento" if ruta == "evento" else "agencia")


def calificado_evento(lead: dict, texto: str) -> bool:
    """Ивент: холост, возраст в рамках, профессия есть (низкооплачиваемая — уже тишина), фото получено."""
    age = lead.get("age")
    if isinstance(age, str) and age.strip().isdigit():
        age = int(age.strip())
    foto = bool(lead.get("photo_received")) or "[фото одобрено" in (texto or "")
    return lead.get("is_single") is True and isinstance(age, int) and rag.MIN_AGE <= age <= rag.MAX_AGE \
        and bool(lead.get("profession")) and foto


async def invitar_evento(lead: dict, mem: dict, texto: str) -> dict | None:
    """После квалификации ивента — её приглашение дословно и время в окнах Риты; один раз, не записанному, не
    отказавшемуся и не тому, кто сразу хочет билет."""
    link = (mem.get("settings") or {}).get("event_link") or ""
    if (mem.get("ya_hecho") or {}).get("enlace_enviado") or (link and any(link in t for t in rag._salientes(mem))):
        return None                    # ссылку на билет уже дали — на звонок не зовём (ревью 2026-10-27)
    if ((lead.get("rag_estado") or {}) if isinstance(lead.get("rag_estado"), dict) else {}).get("espera_siguiente_evento"):
        return None                    # не может на этот ивент — звонок перед ним не к месту (прогон 2026-10-29, L028)
    if not calificado_evento(lead, texto) or evento_invitado(mem) or lead.get("videocall_event_id") \
            or rag.lead_rechazo_llamada(mem) or servicio.rechaza_llamada(texto) or rag.is_purchase(texto) \
            or _PIDE_LINK_RE.search(texto):
        return None
    oferta = await _agenda(agenda.slot_para_modelo(lead, texto_hora(texto, mem), agenda.HORA_MIN_LEAD, llamada="evento"))
    if not oferta:
        return None
    # спасибо за фото (ставит вызывающий) → ссылка на билет и подробности → отдельным сообщением её приглашение со
    # временем звонка (владелица 2026-11-29: «сначала спасибо за фото, тут ссылка, и следом отдельно про звонок»)
    resto = list(oferta.get("messages") or [])
    # вопрос со временем — отдельным сообщением, последним (Арина 2026-12-11: «про звонок надо отделять»)
    llamada = agenda.INVITA_EVENTO
    # ссылки на билет еще нет (раздел «Ивент» в CRM) — без строки про билет, сразу приглашение (2026-12-10)
    con_link = [agenda.LINK_EVENTO] if link.strip() else []
    return {**oferta, "messages": con_link + [llamada] + resto}


def boleto_textos(settings: dict) -> list[str]:
    """Ссылка на страницу билета из настроек (отказ от звонка или сразу хочет билет)."""
    return [rag.BUY_LINK, rag.BUY_PAGE] if (settings.get("event_link") or "").strip() else []


def _bloqueo(cita: dict | None) -> bool:
    """Шаг записи вернул «нет квалификации» вместо времени (agenda._calificacion)."""
    return ((cita or {}).get("agenda") or {}).get("paso") == "calificacion"


def _crudas(out: dict) -> list[str]:
    b = out.get("bubbles")
    b = [b] if isinstance(b, str) else (b if isinstance(b, list) else [])
    return [str(x).strip() for x in b if str(x).strip()]


def _calificacion_repetida(cita: dict | None) -> bool:
    return ((cita or {}).get("agenda") or {}).get("paso") == "calificacion_repetida"


def _silencio_calificacion(cita: dict, meta: dict, mem: dict) -> dict:
    """Лид снова просит звонок, а анкету или фото только что спросили — не повторяем (решение владелицы
    2026-10-28): тишина, ответит Аня."""
    falta = (cita.get("agenda") or {}).get("falta") or "анкета"
    return rag._silent(f"лид снова просит звонок, {falta} не заполнена и уже спрошена — ответь сама",
                       kind=rag.FUERA_DE_BASE, extracted=rag.con_datos({}, mem),
                       rag_meta={**meta, "fuentes": ["calificacion_repetida"]})


# ───────────────────────── состояние лида и звонок до квалификации (решение владелицы 2026-10-29) ─────────────────────────

# обещание записи, времени или звонка: «Agendamos la llamada», «Te aviso la hora en un momento», «te marco mañana»,
# «¿a qué hora te queda?», «a las 11» — до анкеты и фото к лиду не уходит (живой тест …8880 2026-10-28)
_PROMETE_RE = re.compile(
    r"\bagend(?:o|amos|emos|ar[eé]|aremos|ada|ado)\b|\bte\s+agendo\b|\bcoordinamos\b|\bquedamos\s+(?:el|para|a\s+las|ma[nñ]ana)\b|"
    r"\bte\s+(?:aviso|digo|confirmo|paso|mando|propongo|doy)\s+(?:la\s+|una\s+|el\s+)?(?:hora|horario|fecha|d[ií]a)\b|"
    r"\bte\s+(?:confirmo|contacto)\s+(?:ma[nñ]ana|luego|m[aá]s\s+tarde|en\s+un\s+(?:momento|rato|ratito))\b|"
    r"\b(?:te|le)\s+(?:llamo|marco)\b|\bte\s+reservo\b|\bte\s+(?:anoto|apunto|registro)\b|\b(?:anot|apunt)(?:o|amos)\b|"
    r"\b(?:la\s+hora|el\s+horario)\b.{0,30}\bte\s+(?:la|lo)\s+(?:confirmo|digo|paso|propongo|mando)|"
    r"\byo\s+me\s+adapto\b|"
    r"\b(?:hacemos|hagamos|haremos|tenemos|tendremos)\s+(?:la|una)\s+(?:llamada|videollamada|video\s*llamada)\b|"
    r"\b(?:qu[eé]\s+d[ií]a|a\s+qu[eé]\s+hora|qu[eé]\s+horario|cu[aá]ndo)\s+(?:te\s+)?(?:queda|acomoda|viene)\b|"
    r"\bcu[aá]ndo\s+puedes\s*\?|\best[aá]s\s+disponible(?!\s+para\s+(?:mandar|enviar|compartir))", re.IGNORECASE)
# час или день рядом со звонком («hablamos mañana a las 11 por videollamada») — тоже обещание; час ивента — нет
_HORA_RE = re.compile(r"\ba\s+las\s+\d|\b\d{1,2}(?::\d\d)?\s*(?:am|pm|a\.\s*m\.?|p\.\s*m\.?|hrs?)\b|\bma[nñ]ana\b|"
                      r"\b(?:lunes|martes|mi[eé]rcoles|jueves|viernes|s[aá]bado|domingo)\b", re.IGNORECASE)
_CHARLA_RE = re.compile(r"llamada|videollamada|\bte\s+marco\b", re.IGNORECASE)
_DATOS = ("is_single", "age", "profession")
NOMBRE_FALTA = {"is_single": "si es soltero", "age": "su edad", "profession": "a qué se dedica", "photo": "sus fotos"}
FOTOS_CORTA = "Me mandas fotos tuyas por aquí por favor"        # её фраза (образцы Ани), когда FOTOS уже звучал


_SISTEMA_RE = re.compile(r"\b(?:el|un|del|al|nuestro|mi)\s+sistema\b|\bbot\b|\bchatbot\b|\bautom[aá]tic", re.IGNORECASE)


def quiso_llamada(mem: dict, texto: str = "") -> bool:
    """Лид сам просил звонок или согласился на него раньше (и не отказывался)."""
    textos = [t for t in rag._lead_previos(mem)] + [texto or ""]
    return any(rag._CALL_RE.search(t) and not servicio.rechaza_llamada(t) and (
        servicio.acepta_llamada(re.split(r"[,.!?¿]", t.strip())[0], ofrecida=True) or "?" in t
        or re.search(r"\bme\s+interesa|\bhagamos|\bhacemos|\bcu[aá]ndo", t, re.IGNORECASE)) for t in textos)


# утверждение по существу (агентство, ивент, девушки, процесс, религия, регистрация, пары, результаты) — только с опорой
# на найденный факт, карточку ивента, текст Ани или историю (решение владелицы 2026-10-29, живой прогон: L021, L034)
_AFIRMA_RE = re.compile(r"agenci|evento|\bnoche\b|mujer|chica|muchach|\bellas\b|invitad|asisten|proceso|registr|"
                        r"formulario|religi|cat[oó]lic|cristian|\bfe\b|iglesia|pareja|matrimon|resultad|[eé]xito|"
                        r"selecci|base\b|boleto|p[aá]gina|\bpag[aoó]|cliente|organiz|garant|perfil|cat[aá]logo|"
                        r"servicio|b[uú]squeda|valores|familia", re.IGNORECASE)
_SIN_DATO_RE = re.compile(r"te\s+lo\s+platico|te\s+platico\s+(?:m[aá]s\s+)?en\s+la\s+llamada|d[eé]jame\s+confirm|"
                          r"te\s+(?:confirmo|digo|cuento)\s+(?:en\s+la\s+llamada|despu[eé]s)", re.IGNORECASE)
EN_LLAMADA = "Eso te lo platico en la llamada 😊"
# её фразы и смыслы из свода (ANNA_RULES, образцы и решения владелицы) — тоже опора (круг 3: «para qué la foto»)
FRASES_ANNA = ("es para que podamos invitar mujeres para ti", "es para uso interno, para conocer a cada asistente del evento",
               "es solo para uso interno, así sé con quién estoy hablando y no la comparto con nadie",
               "2 o 3 fotos", "hacemos eventos más o menos cada mes", "te puedo avisar del siguiente evento",
               "la llamada de la agencia es gratis y dura 45 minutos", "la llamada antes del evento dura unos 15 minutos",
               "también ayudamos a hombres de otros países", "te podemos ayudar con matchmaking personalizado")
_NIEGA_RE = re.compile(r"\bno\s+(?:tienes|necesitas|hay|hace\s+falta|es\s+necesari|se\s+necesita|pide|cobra|requier)|"
                       r"\bsin\s+(?:necesidad|registr|pagar|costo)|\bnada\s+de\b|\bnunca\b", re.IGNORECASE)


def _fuentes_apoyo(fichas: list[dict], context: dict, suyos: list[str], mem: dict, texto: str,
                   base: list[str] | None = None) -> list[str]:
    """Опора для утверждения: факты базы своей ветки (найденные и нет), карточка ивента, её тексты (и этого хода),
    сказанное раньше ботом или Аней. Промпт — не источник: в нём правила, а не факты (прогон 2026-10-29)."""
    out = [f.get("texto") or "" for f in fichas] + list(base or [])
    card = context.get("evento_actual") or {}
    out.append(" ".join(str(v) for v in card.values() if isinstance(v, (str, int))))      # карточка целиком
    out += list(servicio.TEXTOS) + list(suyos) + list(FRASES_ANNA)
    # история — только сказанное ботом или Аней: вопрос лида («¿ya has organizado varios eventos?») не опора
    out += rag._salientes(mem)
    return out


def _negado(t: str) -> set[str]:
    """Что именно отрицается: ключи слов в пределах четырёх слов после «no / sin / nunca»."""
    w = re.findall(r"\w+", cobertura._norm(t))
    out: set[str] = set()
    for i, x in enumerate(w):
        if x in ("no", "sin", "nunca"):
            out |= {y[:5] for y in w[i + 1:i + 5] if len(y) >= 4}
    return out


def sin_apoyo(burbujas: list[str], fuentes: list[str]) -> list[str]:
    """Предложения-утверждения по теме агентства или ивента, для которых нет источника: меньше половины значимых слов
    (и меньше двух) встречается в одном источнике. Вопросы, «te lo platico en la llamada» и короткие реакции — не
    утверждения."""
    fs = [f for f in fuentes if f]
    claves_f = [cobertura._claves(f) for f in fs]
    malas = []
    for b in burbujas:
        for x in rag._sentences(b) or [b]:
            if "?" in x or _SIN_DATO_RE.search(x) or not _AFIRMA_RE.search(x) or len(re.findall(r"\w+", x)) <= 4:
                continue
            k = cobertura._claves(x)
            if not k:
                continue
            # опора — один источник или два лучших вместе («El boleto cuesta 6,000 MXN, es una noche para conocer…» —
            # цена из карточки и описание из факта)
            idx = sorted(range(len(fs)), key=lambda i: len(k & claves_f[i]), reverse=True)[:2]
            mejor = len(k & set().union(*[claves_f[i] for i in idx])) if idx else 0
            # «no tienes que registrarte en la página» против факта «regístrate y paga en la página» — те же слова,
            # обратный смысл: отрицание должно быть и в источнике (L021)
            niega = bool(_NIEGA_RE.search(x)) and not (_negado(x) & set().union(*[_negado(fs[i]) for i in idx]))
            if mejor < 2 or mejor < 0.5 * len(k) or niega:
                malas.append(x)
    return malas


_COMUNES = {"es", "la", "el", "los", "las", "de", "del", "que", "y", "no", "se", "con", "a", "en", "un", "una", "por",
            "me", "te", "lo", "le", "mi", "tu", "su", "al", "o", "si", "sí", "ya", "muy", "más", "mas"}


def _palabras(t: str) -> set[str]:
    return {w for w in re.findall(r"\w+", cobertura._norm(t)) if w not in _COMUNES and not w.isdigit()}


def _parecida(x: str, y: str) -> bool:
    """Похоже по смыслу и словам: 60% слов короткой фразы есть в другой («Solo es para uso interno, así sé con quién
    platico» ~ «Solo es para uso interno, no se comparte con nadie», переписка 2026-10-30)."""
    a, b = _palabras(x), _palabras(y)
    return min(len(a), len(b)) >= 4 and len(a & b) >= 0.6 * min(len(a), len(b))


def _textos_suyos(mem: dict) -> list[str]:
    """Её тексты, которые ставит код (шаблоны, приветствия из базы, приглашения) — это не свои фразы модели."""
    by_id = mem.get("by_id") or {}
    return (list(servicio.TEXTOS) + [agenda.INVITA_EVENTO, INVITA_PRECIO, NO_PUEDE_EVENTO, GRACIAS_FOTOS, EN_LLAMADA]
            + [r_.get("contenido_es") or "" for k, r_ in by_id.items() if str(k).startswith("greeting")])


def repetidas(burbujas: list[str], mem: dict) -> list[str]:
    """Своя фраза из прошлых ответов бота (не её тексты и не вопрос о данных) — повтор: та же фраза в последних
    сообщениях или похожая по смыслу и словам в последних трёх ответах (решение владелицы 2026-10-31)."""
    suyos = [antirepeticion.normalizar(t) for t in _textos_suyos(mem) if t]
    propia = lambda x: not any(antirepeticion.normalizar(x) in t_ for t_ in suyos)  # noqa: E731
    previas = [x for t in rag._salientes(mem, 8) for x in (rag._sentences(t) or [t])
               if propia(x) and len(re.findall(r"\w+", x)) > 3]
    tres = [x for t in turno_bot(mem, 3).split("\n") if t.strip() for x in (rag._sentences(t) or [t])
            if propia(x) and not _SIN_DATO_RE.search(x)]
    return [x for b in burbujas for x in (rag._sentences(b) or [b])
            if len(re.findall(r"\w+", x)) > 3 and not ("?" in x and antirepeticion.slots_preguntados(x) & set(_DATOS))
            and not _SIN_DATO_RE.search(x)
            and (antirepeticion.es_repeticion(x, previas) or any(_parecida(x, y) for y in tres))]


_INVITA_PROPIA_RE = re.compile(r"siguiente\s+paso\s+es|podemos\s+(?:tener|hacer|agendar)|te\s+gustar[ií]a\s+(?:tener|hacer|una)|"
                               r"\btener\s+una\s+(?:llamada|videollamada)|\bhacer\s+una\s+(?:llamada|videollamada)", re.IGNORECASE)


def invita_propia(b: str) -> bool:
    """Своё приглашение модели на звонок, в том числе когда вопрос — отдельным предложением («…una llamada breve…
    ¿Te gustaría?», L001)."""
    if not rag._CALL_RE.search(b):
        return False
    return "?" in b or bool(rag._OFERTA_LLAMADA_RE.search(b) or _INVITA_PROPIA_RE.search(b))


_PRECIO_PROPIO_RE = re.compile(r"personalizad|depende|precio|cuest[ae]|costo|cobr|inversi|\bpag[aoó]|pagar", re.IGNORECASE)


def texto_hora(texto: str, mem: dict) -> str:
    """Пожелание лида по дню и времени — из этого сообщения или из прошлых его сообщений («¿Podemos mañana en la tarde?»
    до анкеты, L039): слот ищется в этом промежутке, когда дело доходит до времени."""
    ahora = agenda.ahora()
    for t in [texto or ""] + list(reversed(rag._lead_previos(mem)))[:8]:
        if agenda.franja_de(t, ahora) is not None and not servicio.rechaza_llamada(t) and not agenda._RECHAZO_RE.search(t):
            return t
    return texto or ""


# «¿qué sigue?», «¿qué más necesitas?» — на это отвечает её следующий шаг
_SIGUE_RE = re.compile(r"qu[eé]\s+sigue|c[oó]mo\s+sigue|siguiente\s+paso|qu[eé]\s+m[aá]s\s+(?:necesitas|ocupas)|"
                       r"qu[eé]\s+necesitas\s+(?:saber|de\s+m[ií])|y\s+ahora\s+qu[eé]|ahora\s+qu[eé]|"
                       r"(?:alg[uú]n|otro)\s+dato|algo\s+m[aá]s|^\W*qu[eé]\W*$", re.IGNORECASE)
# про время и сам звонок отвечает запись (agenda), не «te lo platico» (круг 3: «¿Qué tal mañana en la tarde?»)
_HORA_Q_RE = re.compile(r"cu[aá]ndo\s+(?:hacemos|hablamos|nos|me\s+llamas|te\s+(?:va|queda|viene|acomoda)|podr[ií]amos|"
                        r"es\s+la\s+llamada|quieres)|\bhora|horario|ma[nñ]ana|\btarde\b|\bhoy\b|\bd[ií]a\b|llamada|videollamada|"
                        r"llamas|hablamos|platicamos|\bpm\b|\bam\b", re.IGNORECASE)


def sin_contestar(texto: str, respuesta: list[str], cerrada) -> list[str]:
    """Вопросы лида по существу, на которые ответ (её тексты и модель) не отвечает (L001: «¿cómo se hace la selección y
    cuándo empiezo?» → только FOTOS)."""
    return [q for q in cobertura.sin_cubrir(texto, respuesta)
            if not cobertura.es_cortesia(q) and not _SIGUE_RE.search(q) and not _HORA_Q_RE.search(q) and not cerrada(q)
            and (cobertura.temas_de(q) or len(cobertura._claves(q)) >= 2)]


_GRACIAS_FOTO_RE = re.compile(r"gracias\s+(?:por\s+)?(?:las\s+|tus\s+|la\s+|tu\s+)?fotos?|gracias\s+por\s+mandarl", re.IGNORECASE)
_PIDE_ENVIO_RE = re.compile(r"\b(?:me\s+)?(?:las|los|la|lo)\s+(?:mandas|env[ií]as|pasas)\b|\bm[aá]ndame|\benv[ií]ame", re.IGNORECASE)
_HORA_FRASE_RE = re.compile(r"\bhora\b|horario|disponible|te\s+queda|te\s+acomoda|te\s+viene\s+bien", re.IGNORECASE)
# ник или ссылка на соцсеть лида (вместо фото, 2026-10-31)
_RED_RE = re.compile(r"(?:instagram\.com|facebook\.com|fb\.com|tiktok\.com)/[@\w./-]+|(?<![\w.])@[A-Za-z0-9_.]{2,30}\b")


# лид не понял ответ («¿Qué?», «no entiendo», «¿cómo?»), переписка 2026-10-30
_NO_ENTIENDE_RE = re.compile(r"^\W*(?:qu[eé]|c[oó]mo|mande|eh|perd[oó]n)\W*$|no\s+(?:te\s+)?entiend|no\s+entend[ií]|"
                             r"no\s+comprendo|a\s+qu[eé]\s+te\s+refieres|qu[eé]\s+quieres\s+decir", re.IGNORECASE)


def red_social(texto: str) -> str | None:
    """Ник или ссылка на соцсеть, которую лид прислал вместо фото; None — нет (почта — не ник)."""
    for m in _RED_RE.finditer(texto or ""):
        if not re.search(r"[\w.+-]$", (texto or "")[:m.start()]):
            return m.group(0)
    return None


_NUESTRAS_REDES_RE = re.compile(r"matchmatch|rusaencdmx|xooooooma|milahenderson", re.IGNORECASE)
# Аня нажала «Подходит» под его соцсетью (manager_bot): как одобренное фото, но фото не было — «gracias por las fotos» нельзя
RED_APROBADA = "[фото одобрено: соцсеть]"


def red_propia(texto: str) -> str | None:
    """Его ник или ссылка на соцсеть; наш аккаунт (пишет, что видел нас там) — не его (ревью 2026-11-26)."""
    red = red_social(texto)
    return None if red and _NUESTRAS_REDES_RE.search(red) else red


def toca_revision_red(lead: dict, ultimo_bot: list[str]) -> bool:
    """Соцсеть вместо фото: фото ещё нет, и бот только что просил фото (любой её фразой, rag.pide_foto) или анкета уже
    собрана (фото — следующий шаг). Звонок уже записан — не на проверку: он пишет про звонок, ник попутно (ревью)."""
    if lead.get("photo_received") or lead.get("videocall_event_id"):
        return False
    return any(rag.pide_foto(x) for x in ultimo_bot) or not faltan_datos(lead)


def revision_red(red: str, extracted: dict, meta: dict) -> dict:
    """Решение 2026-11-27 («инст надо подтвердить сначала человеку, чтобы продолжать»; с 2026-10-31 бот засчитывал
    фото сам): бот молчит, main ставит «отвечает человек» и шлёт Ане ник с кнопками «подходит» (= фото одобрено, бот
    продолжает) / «попросить фото». Данные этого сообщения сохраняются."""
    return rag._result([], extracted=extracted, rag_meta={**meta, "fuentes": ["red_social_revision"]},
                       revision_red_social=red)


def promete_llamada(x: str) -> bool:
    x = x or ""
    return bool(_PROMETE_RE.search(x) or rag._aplaza_llamada(x) or (_HORA_RE.search(x) and _CHARLA_RE.search(x))
                or agenda.ofrecido(x, agenda.ahora()) is not None)


def _promesas(burbujas: list[str]) -> list[str]:
    return [x for b in burbujas for x in (rag._sentences(b) or [b]) if promete_llamada(x)]


def turno_bot(mem: dict, n: int = 1) -> str:
    """Последние n ответов бота целиком (подряд идущие сообщения бота или Ани между сообщениями лида)."""
    turnos: list[list[str]] = []
    for m in reversed(mem.get("prior") or []):
        a = memory.autor(m)
        if a in ("anna_bot", "anya_manual"):
            if not turnos or turnos[-1] is None:
                turnos = [t for t in turnos if t is not None] + [[]]
            turnos[-1].insert(0, m.get("text") or "")
        elif a == "lead" and turnos and turnos[-1] is not None:
            if len(turnos) >= n:
                break
            turnos.append(None)
    return "\n".join(x for t in turnos if t for x in t)


def anketa_pedida(mem: dict) -> bool:
    """Её анкету (целиком или часть) уже задавали — бот или Аня."""
    return _dijo(mem, servicio.ANKETA) or any(_dijo(mem, q) for q in (
        servicio.P_SOLTERO, servicio.P_EDAD, servicio.P_PROFESION, servicio.P_EDAD_PROFESION)) or any(
        re.search(r"plat[ií]came\s+de\s+ti", t, re.IGNORECASE) for t in rag._salientes(mem))


def faltan_datos(lead: dict) -> list[str]:
    """Чего из анкеты нет (по читателю анкеты lead['_calif'] и профилю), без оговорок про запись."""
    sin_oferta = {k: v for k, v in lead.items() if k not in ("videocall_event_id", "_oferta_previa")}
    sin_oferta["_calif"] = {**(lead.get("_calif") or {}), "no_apto": False}
    return [k for k in (agenda.falta_calificacion(sin_oferta) or []) if k != "photo"]


def suyo_primera_vez(falta: list[str], mem: dict) -> list[str]:
    """Её текст, когда шаг наступает впервые: анкеты не было — её анкета (только недостающее); фото не просили — FOTOS."""
    datos = [k for k in falta if k != "photo"]
    if datos:
        return [] if anketa_pedida(mem) else [agenda.texto_anketa(datos)]
    if "photo" in falta and not _dijo(mem, servicio.FOTOS) and not any(rag.pide_foto(t) for t in rag._salientes(mem)):
        return [servicio.FOTOS]
    return []


def respaldo_calificacion(falta: list[str], mem: dict) -> list[str]:
    """Запасной ответ, когда модель дважды пообещала звонок до квалификации: «¡Claro! 😊» и только недостающее."""
    datos = [k for k in falta if k != "photo"]
    if datos:
        # её анкета дословно — только если её ещё не задавали; иначе её короткие вопросы о недостающем
        texto = " ".join(servicio.preguntas_faltantes(datos)) if anketa_pedida(mem) else agenda.texto_anketa(datos)
        return [agenda.CLARO, texto]
    if "photo" in falta:
        return [agenda.CLARO, FOTOS_CORTA if _dijo(mem, servicio.FOTOS) else servicio.FOTOS]
    return []


def estado_lead(lead: dict, mem: dict, texto: str, ruta: str) -> dict:
    """Коротко для модели (решение владелицы 2026-10-29): что о лиде известно, чего нет, что спрашивали в последнем
    ответе и какой следующий шаг, чтобы модель не гадала по истории."""
    calif = lead.get("_calif") or {}
    tenemos = calif.get("tenemos") or {}
    foto = bool(lead.get("photo_received")) or "[фото одобрено" in (texto or "")
    sabemos: dict = {}
    if lead.get("name"):
        sabemos["nombre"] = lead["name"]
    if lead.get("is_single") is True or tenemos.get("is_single"):
        sabemos["soltero"] = "sí"
    for k, nombre in (("age", "edad"), ("profession", "a_que_se_dedica")):
        if lead.get(k):
            sabemos[nombre] = lead[k]
        elif tenemos.get(k):
            sabemos[nombre] = "ya lo dijo (ver historial)"
    sabemos["fotos"] = "sí" if foto else "no"
    if lead.get("email"):
        sabemos["email"] = "sí"
    falta = [k for k in faltan_datos({**lead, "photo_received": foto})] + ([] if foto else ["photo"])
    ultimo = antirepeticion.slots_preguntados(turno_bot(mem))
    pregunto = [NOMBRE_FALTA[k] for k in (*_DATOS, "photo") if k in ultimo]
    agendada = agenda.reservado(lead, agenda.ahora())
    pend = agenda.falta_calificacion({**lead, "photo_received": foto})
    if agendada:
        llamada = f"ya agendada: {agendada.strftime('%Y-%m-%d %H:%M')} (hora CDMX)"
    elif pend is None and lead.get("_oferta_previa"):
        llamada = "ya se le propuso una hora en el historial"
    elif pend is None:
        llamada = "se puede: si la quiere, pon acepta_llamada: true y el sistema le propone la hora; tú no la propongas"
    elif not pend:
        llamada = "no: no cumple los requisitos (el sistema se encarga)"
    else:
        llamada = ("todavía no: primero falta " + ", ".join(NOMBRE_FALTA[k] for k in pend) +
                   ". No propongas hora, no digas que la agendas ni que le avisas la hora. Si la pide: sí, corto, y "
                   "di por qué preguntas, por ejemplo «¡Claro! Para eso platícame un poco de ti…», luego solo lo que falta.")
    if ruta == "evento":
        siguiente = _siguiente(lead, mem, texto, ruta)
    elif agendada:
        siguiente = "nombre completo y email" if not lead.get("email") else "nada: ya está agendado; contesta lo que pregunte"
    elif any(k in falta for k in _DATOS):
        faltan = ", ".join(NOMBRE_FALTA[k] for k in falta if k in _DATOS)
        if not anketa_pedida(mem):
            siguiente = "datos: el sistema pone la pregunta de Anna (paso: anketa); tú no la escribas"
        elif set(_DATOS) & ultimo:
            siguiente = "ya le preguntaste sus datos en tu último mensaje: esta vez solo contesta, no vuelvas a preguntar"
        else:
            siguiente = f"con tus palabras, corto y si viene al caso: pregúntale una o dos cosas de lo que falta ({faltan})"
    elif not foto:
        if not _dijo(mem, servicio.FOTOS):
            siguiente = "fotos: el sistema pone el texto de Anna (paso: fotos); tú no las pidas"
        elif "photo" in ultimo:
            siguiente = "ya le pediste fotos en tu último mensaje: esta vez solo contesta"
        else:
            siguiente = "con tus palabras, corto y si viene al caso: pídele unas fotos suyas"
    elif not (_dijo(mem, servicio.INVITACION) or _dijo(mem, servicio.INVITACION_CORTA)):
        siguiente = "invitación a la llamada: el sistema pone el texto de Anna (paso: invitacion)"
    else:
        siguiente = "llamada: si acepta, acepta_llamada: true (el sistema propone la hora)"
    return {"rama": {"evento": "evento", "servicio": "agencia"}.get(ruta, "sin_definir"), "sabemos": sabemos,
            "falta": [NOMBRE_FALTA[k] for k in falta], "preguntaste_en_tu_ultimo_mensaje": pregunto,
            "llamada": llamada, "siguiente": siguiente}


async def rehacer(mensajes: list[dict], out: dict, nota: str, cost) -> dict | None:
    """Один повтор генерации с поправкой (без поиска): модель переписывает ответ, зная, что звонок пока нельзя."""
    msgs = mensajes + [{"role": "assistant", "content": json.dumps(out, ensure_ascii=False)},
                       {"role": "user", "content": nota}]
    try:
        return _json(await _llamar_robusto(msgs, None, cost))
    except rag.TechFailure:
        return None


def nota_calificacion(falta: list[str], mem: dict) -> str:
    primera = suyo_primera_vez(falta, mem)
    que = ", ".join(NOMBRE_FALTA[k] for k in falta)
    pide = ("El sistema añade el texto de Anna con lo que falta: tú no lo preguntes." if primera else
            "En vez de la llamada pide con tus palabras, corto, lo que falta (una o dos cosas).")
    return (f"Corrección: todavía no puedes proponer hora, decir que agendas la llamada ni que le avisas la hora: "
            f"falta {que}. Reescribe tu respuesta: contesta lo que preguntó, di que sí y por qué preguntas antes "
            f"(«¡Claro! Para eso platícame un poco de ti…»), y "
            f"{pide} Mismo formato JSON.")


async def _agenda(coro) -> dict | None:
    """Шаг записи на звонок; его сбой не роняет ответ (без слота, Аня увидит техалерт)."""
    try:
        return await coro
    except Exception as e:
        logger.exception("agente: запись на звонок упала")
        await rag._tech_alert(f"agente: запись на звонок упала: {e!r}", None)
        return None


async def responder(lead: dict, user_text: str, cost, mem: dict) -> dict:
    settings = mem["settings"]
    texto = user_text or ""
    ya = mem.get("ya_hecho") or {}
    ruta = memory.ruta(lead, texto)
    evento_ctx = (ruta == "evento" or interes.pregunta_evento(texto) or precio_evento_dicho(texto, settings)) \
        and not (ruta != "evento" and _NO_EVENTO_RE.search(texto))      # «personalizado, no tanto eventos» — про агентство
    meta = {"modo": "agente", "fuentes": []}
    mem["modelo_agencia"] = True            # agenda: слот лиду с 09:00
    mem["datos_turno"] = rag.datos_de_texto(texto, mem)
    lead_turno = {**lead, **(mem.get("datos_turno") or {})}
    if "[фото одобрено" in texto:
        lead_turno["photo_received"] = True     # фото этого хода — для проверки квалификации перед звонком (agenda)
    # его @ или ссылка на Instagram вместо фото: засчитывает только человек (решение 2026-11-27, revision_red)
    red = red_propia(texto)
    if red and toca_revision_red(lead_turno, [turno_bot(mem)]):
        return revision_red(red, rag.con_datos({}, mem), meta)
    if any(agenda.ofrecido(t, agenda.ahora()) is not None or _oferta_evento(t) for t in rag._salientes(mem, 6)):
        # время или звонок перед ивентом уже предлагали (бот — только после квалификации, Аня — сама решила):
        # анкету и фото перед звонком не переспрашиваем
        lead_turno["_oferta_previa"] = True
    # что из анкеты уже известно — как человек: профиль, ответ в истории, «ya te dije», это сообщение
    # (memory.calificacion); проверка перед звонком (agenda.calificacion_pendiente) спрашивает только недостающее
    cal_turno = memory.calificacion(lead_turno, mem.get("ya_hecho") or {}, texto, mem.get("ultimo_mensaje_anna"))
    edad = lead_turno.get("age")
    edad = int(edad) if isinstance(edad, str) and edad.strip().isdigit() else edad
    lead_turno["_calif"] = {"tenemos": {k: bool(v) for k, v in (cal_turno.get("tenemos") or {}).items()},
                            # «две попытки анкеты — молчим» не применяем (2026-10-29): модель возвращается к недостающему
                            # сама и не в каждом ответе; повтор — только если всё недостающее спросили в прошлом ответе
                            "pasar": False,
                            "ultimo": mem.get("ultimo_mensaje_anna") or "",
                            # в этом сообщении он ответил на часть анкеты — спросить остальное, не молчать
                            "nuevo": any(k in (mem.get("datos_turno") or {}) for k in ("is_single", "age", "profession")),
                            # не холост или возраст вне рамок — фильтр, а не вопрос анкеты (ревью 2026-10-28)
                            "no_apto": lead_turno.get("is_single") is False or riesgo_datos(texto)
                                       or (isinstance(edad, int) and not rag.MIN_AGE <= edad <= rag.MAX_AGE)}

    # 0. Возврат — её фраза №42, ручной режим, алерт (обе ветки).
    if rag.es_reembolso(texto):
        return await rag.reembolso_paso(meta)
    # 0.1. Оплатил текущий ивент — бот молчит (без ручного режима и алерта).
    if ya.get("boleto_comprado") or ya.get("pago_avisado"):
        return {**rag._result([]), "sin_envio": True, "aviso_pagado": True,
                "rag_meta": {**meta, "fuentes": ["pagado_silencio"]}}
    # 1. Дословные сценарии-блоки (возраст вне рамок, casual, агрессия) — как раньше.
    if texto.strip() and "[фото" not in texto:
        try:
            top = await rag._verbatim_scenario((await rag._embed_batch([texto], cost))[0])
        except Exception:
            logger.exception("agente: поиск дословных сценариев упал")
            top = None
        if top:
            reply = ai._fixed_reply(top)
            reply["rag_meta"] = {**meta, "fuentes": [f"scenario:{top['id']}"]}
            return await rag._literal_checked(reply, lead, f"scenario:{top['id']}", meta)
    # 2. Опасные темы — тишина и Аня.
    motivo = peligro(lead, mem, texto, ruta)
    if motivo:
        return rag._silent(motivo, kind=rag.FUERA_DE_BASE, rag_meta={**meta, "fuentes": ["peligro"]})
    if rag.tema_fuera_de_base(texto) == "остались ли места":
        if settings.get("event_seats_available") == "1":
            return rag._result([rag.SEATS_YES], rag_meta={**meta, "fuentes": ["event_seats"], "literal": True})
        return rag._silent("лид спрашивает про места", kind=rag.FUERA_DE_BASE, rag_meta={**meta, "fuentes": ["seats"]})
    if servicio.ya_sale_con_alguien(texto) or _CON_ALGUIEN_RE.search(texto):
        return suerte(meta)
    # (10) низкооплачиваемая профессия в этом сообщении — тишина, ручной режим, алерт Ане и Арине (обе ветки)
    p_bajo = bajo_ingreso((mem["datos_turno"] or {}).get("profession"), texto)
    if p_bajo:
        return rag._silent(f"низкооплачиваемая профессия ({p_bajo})", kind=rag.FUERA_DE_BASE, bajo_ingreso=p_bajo,
                           extracted=rag.con_datos({}, mem), rag_meta={**meta, "fuentes": ["bajo_ingreso"]})
    # «sí» на вопрос автоответа «¿Eres soltero y estás buscando una relación seria…?» — холост (2026-10-27)
    if ya.get("auto_saludo") and not rag._salientes(mem) and not mem["datos_turno"] \
            and re.search(r"soltero", texto_auto(mem), re.IGNORECASE) and responde_auto(texto, mem) \
            and not re.search(r"\bno\b", texto, re.IGNORECASE):
        mem["datos_turno"] = {"is_single": True}
        lead_turno = {**lead_turno, **mem["datos_turno"]}
    rep = rag.pre_repeticion(mem, texto)
    if rep is not None and rep.get("action") == "silent":
        return rep
    # 3. После записи: имя и почта — её шаг кодом (как раньше).
    last = (mem.get("ultimo_mensaje_anna") or "").strip()
    if last.endswith((servicio.NOMBRE_EMAIL, servicio.NOMBRE_EMAIL_WHATSAPP)) or last.endswith(servicio.CORREO):
        r = rag.servicio_paso(lead, mem, texto)
        if r is not None:
            r["rag_meta"] = {**meta, "fuentes": ["nombre_email"], "literal": True}
            if r.get("llamada_lista") and tipo_llamada(ruta, mem) == "evento":
                r["llamada_evento"] = True          # звонок перед ивентом — пометка в алерте Ане и Арине
            if r.get("llamada_lista") and lead.get("videocall_event_id") and isinstance(lead.get("videocall_at"), datetime):
                # записан ботом: после почты — данные звонка со ссылкой Meet (как Аня, L032) или её «Listo, en un
                # ratito te mando el link 🤍» (решение владелицы 2026-10-27)
                extra = lead.get("extra_data") if isinstance(lead.get("extra_data"), dict) else {}
                meet = extra.get("videocall_meet")
                if meet:
                    r["messages"] = [agenda.datos_llamada_texto(lead["videocall_at"], meet)]
                    datos = r.get("llamada_datos") or {}
                    # в приглашении — полное имя, которое лид только что написал (название как у Ани, 2026-10-28)
                    guardado = booking.tipo_guardado(lead)         # тип брони важнее текущего интереса
                    titulo = booking.titulo_evento(datos.get("nombre") or lead.get("name"),
                                                   (guardado == "evento") if guardado else bool(r.get("llamada_evento")),
                                                   lead.get("phone"))
                    await agenda.invitar_lead(lead.get("videocall_event_id"), datos.get("email"),
                                              lead.get("phone"), booking.calendario_de(lead), titulo)
                else:
                    r["messages"] = [agenda.LINK_LUEGO]
                r["meet_link"] = meet
            return r

    try:
        recs = knowledge.usable(await knowledge.records(), settings, knowledge.today_cdmx())
    except Exception:
        logger.exception("agente: база знаний не прочиталась")
        recs = []
    by_id = {r["id"]: r for r in recs}
    mem["by_id"] = by_id

    # 4. Её тексты кодом в этом ходе: приветствие, цена (первый раз), запись на звонок.
    saludo = saludo_inicial(lead_turno, mem, by_id, settings, texto)
    if saludo and mem["datos_turno"]:
        saludo = saludo_con_datos(saludo, lead_turno, mem, texto)      # (7) без переспроса, сразу следующий шаг
    estado: dict = {}
    extra_codigo: list[str] = []
    # (12) не может прийти на ивент — текст владелицы, лид ждёт следующего ивента (rag_estado)
    if no_puede_evento(texto, mem, ruta) and not saludo:
        extra_codigo = no_puede_evento_textos(lead_turno, mem)
        prev = lead.get("rag_estado") if isinstance(lead.get("rag_estado"), dict) else {}
        # дата — чтобы рассылки ивента знали, ждет ли он ЭТОГО ивента или следующего (db.sql_en_espera, 2026-12-11)
        estado = {**prev, "espera_siguiente_evento": True, "espera_desde": datetime.now().astimezone().isoformat()}
    # (5) зачем фото — отвечает модель смыслом Ани (промпт; аудит 2026-10-29)
    # возраст девушек, ветка не ясна — сначала её уточнение (2026-10-27)
    edad_sin_ruta = any(_EDAD_MUJERES_RE.search(q) for q in cobertura.preguntas(texto)) and ruta not in ("evento", "servicio") and not evento_ctx \
        and not _AGENCIA_RE.search(texto) and not _dijo(mem, interes.PREGUNTA_PREFERENCIA)
    if edad_sin_ruta:
        extra_codigo.append(interes.PREGUNTA_PREFERENCIA)
    # (2) длительность звонка: число своей ветки; факта нет — честное «déjame confirmarte el horario» и алерт
    duracion_sin_dato: list[str] = []
    cual = llamada_de(ruta, mem)            # про какой звонок: ивент, агентство или неясно
    if pregunta_duracion(texto, mem):
        # длительность своей ветки отвечает модель по факту (аудит 2026-10-29); ветка не ясна — её уточнение;
        # факта нет — модель кладёт вопрос в sin_dato (алерт Ане)
        if not cual:
            extra_codigo.append(DURACION_CUAL)
        elif cual == "evento" and not lead_turno.get("email") and not _dijo(mem, servicio.NOMBRE_EMAIL) \
                and not agenda.ofrecido(mem.get("ultimo_mensaje_anna") or "", agenda.ahora()) \
                and (re.search(r"agend|me\s+parece\s+bien|\bva\b", texto, re.IGNORECASE)
                     or servicio.acepta_llamada(re.split(r"[,.!?¿]", texto.strip())[0], ofrecida=True)):
            # ивент: согласие на звонок без нашего слота (Аня звала сама) — её «cual es tu nombre completo y tu
            # email?», как Аня (A14)
            extra_codigo.append(servicio.NOMBRE_EMAIL)
    precio: list[str] = []
    pago_sin_respuesta: list[str] = []
    precio_q = bool(servicio._PRICE_Q_RE.search(texto))
    de_servicio = ruta == "servicio" or bool(_AGENCIA_RE.search(texto)) or not interes.evento_vigente(settings)
    if precio_q and not evento_ctx and de_servicio:
        if _dijo(mem, servicio.PRECIO):
            return rag._silent("лид второй раз спрашивает цену услуги — ответь сама",
                               kind=rag.FUERA_DE_BASE, rag_meta={**meta, "fuentes": ["precio_segunda_vez"]})
        precio = [servicio.PRECIO]
        if _PAGO_RE.search(texto) and not rag._PAGO_EN_EVENTO_RE.search(rag._sin_acento(texto)):
            pago_sin_respuesta = ["forma de pago del servicio"]      # способ оплаты услуги — Аня
    elif precio_q and not evento_ctx and not _dijo(mem, interes.PREGUNTA_PREFERENCIA):
        precio = [interes.PREGUNTA_PREFERENCIA]          # неясно, ивент или услуга — её уточнение
    elif precio_q and evento_ctx and interes.evento_vigente(settings) and render(PRECIO_EVENTO, settings):
        precio = [PRECIO_EVENTO]          # цена ивента: зачёркнутая и текущая, как в карточке Ани (2026-10-27)
    cita = None
    mem["texto_hora"] = texto_hora(texto, mem)        # пожелание по времени из прошлых сообщений (2026-10-29)
    # звонок перед ивентом (2026-10-27): запись — только после её приглашения (или когда уже записан)
    llamada = tipo_llamada(ruta, mem)
    last_bot = mem.get("ultimo_mensaje_anna") or ""
    # отказ от звонка перед ивентом — только в ответ на её приглашение или наше время (ревью 2026-10-27)
    rechazo_evento = llamada == "evento" and _oferta_evento(last_bot) and bool(_NO_LLAMADA_RE.search(texto)) \
        and not lead.get("videocall_event_id")
    if not saludo and not rechazo_evento and (llamada != "evento" or evento_invitado(mem) or lead.get("videocall_event_id")):
        cita = await _agenda(agenda.paso(lead_turno, mem, texto, True, llamada=llamada))
        if cita is None and ("\n" in texto.strip() or precio_q or pregunta_duracion(texto, mem)):
            # пачка: «si» и «cuanto cuesta?» (или «si, cuanto cuesta?», «Sí, me parece bien. ¿Cuánto dura?») —
            # согласие на звонок не теряется из-за вопроса рядом
            last_b = mem.get("ultimo_mensaje_anna") or ""
            ofrecida = servicio.ofrecio_llamada(last_b) or rag.invitacion_reciente(mem)
            hay_oferta = agenda.ofrecido(last_b, agenda.ahora()) is not None
            lineas = [x.strip() for x in texto.split("\n") if x.strip()]
            lineas += [re.split(r"[,.!?¿]", texto.strip())[0].strip()]
            lineas += [x.strip() for x in re.split(r"(?<=[.!?])\s+", texto) if x.strip()]
            # наше время уже предложено, а «sí» пришло с вопросом или сомнением — не записываем: ответ и переспрос
            # того же времени (решение владелицы 2026-10-27, «Si, cuánto dura la llamada?»)
            if not hay_oferta:
                for linea in [x for x in lineas if x]:
                    if servicio.acepta_llamada(linea, ofrecida=ofrecida):
                        cita = await _agenda(agenda.paso(lead_turno, mem, linea, True, llamada=llamada))
                        break
    reoferta: list[str] = []
    oferta_dt = agenda.ofrecido(last_bot, agenda.ahora())
    if cita is None and oferta_dt is not None and oferta_dt > agenda.ahora() and not rechazo_evento \
            and any(agenda._SI_RE.search(x) for x in re.split(r"(?<=[.!?,])\s+|\n", texto) if x.strip()) \
            and not agenda.consentimiento_claro(texto):
        reoferta = [agenda.reoferta_texto(oferta_dt)]
    hubo_llamada = bool(lead.get("videocall_event_id")) or evento_invitado(mem) or invitacion_reciente(mem) \
        or _dijo(mem, servicio.INVITACION) or _dijo(mem, INVITA_PRECIO) or agenda.ofrecido(last_bot, agenda.ahora()) is not None
    if cita is None and _REPROGRAMA_RE.search(texto) and not saludo and hubo_llamada and not estado.get("espera_siguiente_evento"):
        # перенос: следующий свободный слот (ивент — в окнах Риты, решение 2026-10-27)
        cita = await _agenda(_slot_reprograma(lead_turno, texto, llamada))
    if cita is None and rechazo_evento:
        # отказался от звонка перед ивентом — страница билета, звонок не навязываем
        extra_codigo += [x for x in boleto_textos(settings) if not _dijo(mem, x.replace("[event_link]", ""))]
    if cita is None and ruta == "evento" and not saludo and not estado.get("espera_siguiente_evento"):
        cita = await invitar_evento(lead_turno, mem, texto)
        if cita and "[фото одобрено" in texto:
            extra_codigo.insert(0, GRACIAS_FOTOS)
    if _calificacion_repetida(cita):
        filtro = (cita.get("agenda") or {}).get("falta") == "фильтр"
        if not filtro and not precio and not has_q(texto):
            return _silencio_calificacion(cita, meta, mem)
        # спросил ещё что-то — отвечаем на это, анкету не повторяем; не холост или возраст вне рамок — без времени,
        # дальше обычные фильтры (её «Suerte!», сценарий возраста)
        cita = None
    # согласие на звонок до анкеты и фото (2026-10-29): время не предлагаем и её шаг не приклеиваем — отвечает модель,
    # зная, чего не хватает (estado_lead, aviso)
    bloqueo = _bloqueo(cita)
    if bloqueo:
        cita = None
    elif cita is None and not saludo and ruta != "evento" and agenda.falta_calificacion(lead_turno) \
            and rag._CALL_RE.search(texto) and any(servicio.acepta_llamada(x.strip(), ofrecida=True)
                                                    for x in re.split(r"[.!?¿\n]", texto) if x.strip()):
        bloqueo = True       # сам просит звонок («Sí, hagamos la llamada. ¿Cuánto cuesta?») до анкеты — тоже модель
    cita_msgs = list((cita or {}).get("messages") or [])
    # (11) первый вопрос о цене услуги: её фраза и приглашение владелицы; согласие уже есть — слот; приглашали,
    # но лид не ответил, записан или отказался — только её фраза
    if precio == [servicio.PRECIO] and not cita_msgs and not bloqueo and not lead.get("videocall_event_id") \
            and not invitacion_reciente(mem) and not _dijo(mem, INVITA_PRECIO) and not rag.lead_rechazo_llamada(mem):
        precio.append(INVITA_PRECIO)
    # (2) длительность звонка агентства, приглашение было и записи нет — сразу время (следующий шаг)
    if cual == "agencia" and by_id.get("agency_call_duration") and pregunta_duracion(texto, mem) and not cita_msgs \
            and not reoferta \
            and not lead.get("videocall_event_id") and invitacion_reciente(mem) and not rag.lead_rechazo_llamada(mem):
        cita = await _agenda(agenda.slot_para_modelo(lead_turno, texto_hora(texto, mem), agenda.HORA_MIN_LEAD))
        if _bloqueo(cita) or _calificacion_repetida(cita):
            cita = None              # лид время не просил: без времени, дальше её следующий шаг
        cita_msgs = list((cita or {}).get("messages") or [])
    codigo = list(dict.fromkeys(list(saludo or []) + extra_codigo + precio + cita_msgs + reoferta))   # её текст — один раз

    def cerrada(q: str) -> bool:
        """Вопрос, на который уже ответил её текст кодом: цена (её фраза или уточнение), способ оплаты услуги
        (уходит Ане алертом), перенос или время звонка (слот), длительность звонка, зачем фото, следующий ивент."""
        pago_ivento = PRECIO_EVENTO in precio and bool(_PAGO_RE.search(q) or _PIDE_LINK_RE.search(q))
        return bool((precio and servicio._PRICE_Q_RE.search(q) and not pago_ivento) or (pago_sin_respuesta and _PAGO_RE.search(q))
                    or (cita_msgs and (_REPROGRAMA_RE.search(q) or rag._CALL_RE.search(q)) and not _DURACION_RE.search(q))
                    or (DURACION_CUAL in extra_codigo and (_DURACION_RE.search(q) and pregunta_duracion(texto, mem)))
                    or (edad_sin_ruta and bool(_EDAD_MUJERES_RE.search(q)))
                    or (estado.get("espera_siguiente_evento") and (_FRECUENCIA_RE.search(q) or _NO_PUEDE_EVENTO_RE.search(q))))
    pendientes = [q for q in cobertura.sin_cubrir(texto, codigo) if not cerrada(q)]
    # (7) первое сообщение с анкетой без вопросов: её приветствие и следующий шаг, модель не нужна
    solo_datos = bool(saludo) and bool(mem["datos_turno"]) and not has_q(texto) and not riesgo_datos(texto)
    # её greeting_hola не отвечает на сообщение по существу («$6000 para conocer una chica de afuera», «considero la
    # oferta…»): тогда отвечает и модель (прогон 2026-10-27)
    por_existir = bool(saludo) and mem.get("saludo_id") == "greeting_hola" and not solo_datos \
        and not rag.is_bare_greeting(texto) and not rag.es_charla(texto) and not responde_auto(texto, mem) \
        and len(re.findall(r"\w+", _SALUDO_PALABRAS_RE.sub(" ", re.sub(r"\[фото[^\]]*\]", " ", texto)))) > 3
    # без модели: её тексты уже отвечают на всё, что написал лид
    foto_sin_pregunta = "[фото" in texto and bool(cita_msgs) and not has_q(re.sub(r"\[фото[^\]]*\]", " ", texto))
    # цена ивента кодом, а «cómo pago / el link» — отвечает модель (страница билета)
    pago_evento = PRECIO_EVENTO in precio and bool(_PAGO_RE.search(texto) or _PIDE_LINK_RE.search(texto))
    # вопрос о длительности своей ветки — отвечает модель (аудит 2026-10-29), без модели не обходимся
    dur_modelo = bool(cual) and pregunta_duracion(texto, mem)
    if codigo and not bloqueo and not dur_modelo and not pendientes and not por_existir and not pago_evento \
            and (not mem["datos_turno"] or solo_datos or cita_msgs) \
            and ("[фото" not in texto or foto_sin_pregunta):
        if not saludo and not tiene_paso(codigo):
            codigo += siguiente_suyo(lead_turno, mem, texto, ruta, bool(mem["datos_turno"]))      # (6)
        extra = {k: v for k, v in (cita or {}).items() if k != "messages"}
        if estado:
            extra["rag_estado"] = estado
        res = {**rag._result(codigo, extracted=rag.con_datos({}, mem), **extra),
               "rag_meta": {**meta, "fuentes": ["codigo"], "literal": True}}
        if pago_sin_respuesta or duracion_sin_dato:
            res["sin_respuesta"] = pago_sin_respuesta + duracion_sin_dato      # способ оплаты услуги, нет факта — Аня
        return res

    # 5. Модель с поиском по базе.
    sig = _siguiente(lead_turno, mem, texto, ruta)
    # её объяснение услуги в этом ходе (шаг «что за услуга») — модель знает и не повторяет (решение владелицы 2026-10-29)
    servicio_turno = [servicio.bienvenida_tras_saludo()] + anketa_texto(lead_turno, mem) \
        if paso_servicio(lead_turno, mem, texto, ruta, saludo) else []
    context = _contexto(lead_turno, mem, texto, ruta, sig, codigo + servicio_turno, settings)
    if servicio_turno:
        context["aviso_servicio"] = ("El sistema ya manda la explicación del servicio de Anna y su pregunta de datos "
                                     "(ver ya_incluido). No repitas nada de eso. bubbles vacío, salvo que pregunte algo "
                                     "que ahí no está: entonces una o dos frases solo sobre eso.")
    # длительность звонка перед ивентом при неясной ветке (приглашение ивента в истории) — факт ивента нужен модели
    ruta_pool = "evento" if cual == "evento" and pregunta_duracion(texto, mem) else ruta
    falta_antes = agenda.falta_calificacion(lead_turno)
    if bloqueo and falta_antes:
        context["aviso"] = ("Quiere la llamada, pero todavía falta " + ", ".join(NOMBRE_FALTA[k] for k in falta_antes) +
                            ". No le propongas hora ni le digas que la agendas o que le avisas la hora. Dile que sí y por "
                            "qué le preguntas antes, por ejemplo «¡Claro! Para eso platícame un poco de ti…», y pide solo "
                            "lo que falta.")
    if _NO_ENTIENDE_RE.search(texto):
        context["aviso_no_entiende"] = ("No entendió tu último mensaje. Explícalo otra vez, corto y con otras palabras "
                                        "(no repitas tu frase), o contesta lo que de verdad preguntó antes.")
    registro: list[dict] = []
    try:
        out, fichas, consultas = await conversar(context, _pool(recs, ruta_pool, texto), settings, cost, registro)
    except rag.TechFailure as e:
        return rag._silent(f"техническая ошибка: {e.motivo}", kind=rag.TECNICO, rag_meta=meta)
    meta.update(fuentes=[f["id"] for f in fichas] or ["agente"], busquedas=consultas, notas=[])
    # (2026-10-29) звонок, запись или время до анкеты и фото: проверка блокирует, модель переписывает ответ с этим
    # знанием (один повтор); снова нарушила — запасной: «¡Claro! 😊» и только недостающее
    ex0 = out.get("extracted") if isinstance(out.get("extracted"), dict) else {}
    lead_q = {**lead_turno, **{k: v for k, v in rag.con_datos(ex0, mem).items() if v not in (None, "")}}
    falta_q = agenda.falta_calificacion(lead_q)
    respaldo: list[str] = []
    quiere_llamada = bloqueo or bool(out.get("acepta_llamada")) or (bool(rag._CALL_RE.search(texto)) and quiso_llamada({}, texto))
    fuentes_ap = _fuentes_apoyo(fichas, context, codigo + servicio_turno, mem, texto,
                                [render(r_.get("contenido_es") or "", settings) or "" for r_ in _pool(recs, ruta_pool, texto)])

    def revisar(o: dict) -> list[str]:
        """Что в ответе модели не так — до отправки, чтобы переписать, а не резать (решение владелицы 2026-10-29)."""
        if str(o.get("accion") or "").lower().startswith("silen"):
            return []
        b = _crudas(o)
        notas: list[str] = []
        if falta_q and _promesas(b):
            notas.append(nota_calificacion(falta_q, mem))
        _, inv = sin_inventar(b, _fuentes_texto(fichas, context["evento_actual"], lead_q, mem,
                                                codigo + servicio_turno + [texto]), fuentes_ap)
        sa = list(dict.fromkeys(inv + sin_apoyo(b, fuentes_ap)))
        if sa:
            notas.append(f"Estas frases no salen de las fichas, de evento_actual ni de los textos de Anna: {sa}. No las "
                         "digas. Si no tienes el dato, di con tus palabras que se lo platicas en la llamada y ponlo en sin_dato.")
        rep = repetidas(b, mem)
        if rep:
            notas.append(f"Esto ya lo dijiste antes en el chat: {rep}. No lo repitas.")
        if falta_q and any(invita_propia(x) for x in b):
            notas.append("Todavía no lo invites a la llamada: primero falta " + ", ".join(NOMBRE_FALTA[k] for k in falta_q) + ".")
        if servicio.PRECIO in precio and any(_PRECIO_PROPIO_RE.search(x) for x in b):
            notas.append("La frase de Anna sobre el precio ya va en este turno: no hables tú del precio ni del pago.")
        pend = sin_contestar(texto, b + codigo + servicio_turno, cerrada)
        if pend:
            notas.append(f"No contestaste lo que preguntó: {pend}. Contéstalo primero, corto; si no tienes el dato, di que "
                         "se lo platicas en la llamada y ponlo en sin_dato.")
        return notas

    notas_r = revisar(out)
    if notas_r:
        meta["notas"].append(f"ответ переписан: {notas_r}")
        if falta_q and _promesas(_crudas(out)):
            quiere_llamada = True
        out2 = await rehacer(registro, out, "Corrección. " + " ".join(notas_r) + " Mismo formato JSON.", cost)
        if out2 is not None:
            out = out2
        if falta_q and _promesas(_crudas(out)):
            # обещания из ответа вырежет проверка ниже; агентство — запасной вместо него (если это не повтор вопроса)
            meta["notas"].append("повтор снова обещает звонок — запасной ответ")
            if ruta != "evento":
                respaldo = respaldo_calificacion(falta_q, mem)
        ex0 = out.get("extracted") if isinstance(out.get("extracted"), dict) else {}
        lead_q = {**lead_turno, **{k: v for k, v in rag.con_datos(ex0, mem).items() if v not in (None, "")}}
        falta_q = agenda.falta_calificacion(lead_q)       # данные из переписанного ответа
        respaldo = respaldo_calificacion(falta_q, mem) if respaldo and falta_q else []
    if falta_q is not None:
        out = {**out, "acepta_llamada": False}       # время предлагает только код и только после квалификации
    if str(out.get("accion") or "").lower().startswith("silen"):
        return rag._silent(f"модель: {(out.get('motivo') or 'тема для Ани')[:120]} — ответь сама",
                           kind=rag.FUERA_DE_BASE, rag_meta=meta)

    usadas = {str(x) for x in (out.get("fuentes") or []) if isinstance(out.get("fuentes"), list)}
    if any(f.get("accion") == "silent" and f["id"] in usadas for f in fichas):
        return rag._silent("политика молчания по найденной записи", kind=rag.FUERA_DE_BASE, rag_meta=meta)
    crudas = out.get("bubbles")
    crudas = [crudas] if isinstance(crudas, str) else (crudas if isinstance(crudas, list) else [])
    burbujas = [str(b).strip() for b in crudas if str(b).strip()][:MAX_BURBUJAS]
    # (2026-10-29, аудит) второе «Hola», шаблонные хвосты, «¡Perfecto!», ответ на комплимент — инструкция модели,
    # код текст модели не правит
    ex_modelo = out.get("extracted") if isinstance(out.get("extracted"), dict) else {}
    extracted = rag.con_datos(ex_modelo, mem)
    lead_fin = {**lead_turno, **{k: v for k, v in extracted.items() if v not in (None, "")}}
    p_bajo = bajo_ingreso(ex_modelo.get("profession") if isinstance(ex_modelo.get("profession"), str) else None)
    if p_bajo:
        # (10) профессию разобрала модель
        return rag._silent(f"низкооплачиваемая профессия ({p_bajo})", kind=rag.FUERA_DE_BASE, bajo_ingreso=p_bajo,
                           extracted=extracted, rag_meta={**meta, "fuentes": meta["fuentes"] + ["bajo_ingreso"]})

    paso = out.get("paso") if out.get("paso") in PASOS else None
    if precio:
        paso = None if paso == "precio" else paso
    # (1) фильтры по данным этого сообщения — как в режиме rag: её №7/№8 (возраст), №9 (не холост), блок
    age = lead_fin.get("age")
    if isinstance(age, str) and age.strip().isdigit():
        age = int(age.strip())
    if isinstance(age, int) and not (rag.MIN_AGE <= age <= rag.MAX_AGE):
        reply = await rag._scenario_reply(7 if age < rag.MIN_AGE else 8) or rag._result(
            list(ai._AGE_OUT_OF_RANGE_BUBBLES), "block")
        reply.update(extracted=extracted, rag_meta={**meta, "fuentes": ["filtro_edad"]})
        return reply
    if extracted.get("is_single") is False:
        # не холост (решение владелицы 2026-10-26, как в HANDOFF, новее «блока»): «Suerte! 😍», Аня
        return {**suerte(meta), "extracted": extracted}
    suyos = precio + textos_de_paso(paso, lead_fin, {**mem, "datos_turno": mem["datos_turno"] or
                                                    {k: v for k, v in ex_modelo.items() if v}},
                                    texto, ruta, saludo)
    # (8) ивент: анкета есть, фото нет — её просьба о фото один раз (без «2 o 3»); ссылка — после фото
    foto_lead = bool(lead_fin.get("photo_received")) or "[фото одобрено" in texto
    datos_ahora = bool(mem.get("datos_turno")) or any(ex_modelo.get(k) not in (None, "")
                                                       for k in ("name", "is_single", "age", "profession"))
    if ruta == "evento" and (datos_ahora or paso == "fotos") and lead_fin.get("name") \
            and lead_fin.get("is_single") is True and not foto_lead \
            and not _dijo(mem, servicio.FOTOS) and not any(rag.pide_foto(t) for t in rag._salientes(mem)) \
            and not any(rag.pide_foto(b) for b in burbujas) and not _PIDE_LINK_RE.search(texto):
        suyos.append(servicio.FOTOS)
    # её текст, который код уже кладёт в этот ход, — один раз (цена кодом остаётся: она и есть этот текст)
    suyos = precio + [x for x in suyos[len(precio):] if x not in codigo]
    if not cita and out.get("acepta_llamada") and (ruta != "evento" or evento_invitado(mem)) \
            and not lead.get("videocall_event_id"):
        cita = await _agenda(agenda.slot_para_modelo(lead_fin, texto_hora(texto, mem), agenda.HORA_MIN_LEAD, llamada=llamada))
        cita_msgs = list((cita or {}).get("messages") or [])
    if not cita and ruta == "evento" and not saludo:
        # квалификация ивента закончилась в этом сообщении (данные разобрала модель) — её приглашение и время
        cita = await invitar_evento(lead_fin, mem, texto)
        cita_msgs = list((cita or {}).get("messages") or [])
    # (1) пузырь модели, повторяющий её текст (анкету, FOTOS, приглашение), — не идёт: её текст кладёт код
    # только её тексты этого хода и уже сказанные (не все её фразы: «2 o 3», «te podemos ayudar…» — нормальный ответ)
    # её текст, который в этом ходе ставит код, модель не дублирует (пузырь почти целиком — её текст)
    suyos_n = [antirepeticion.normalizar(x) for x in suyos + codigo + cita_msgs]

    def _repite_suyo(b: str) -> bool:
        nb = antirepeticion.normalizar(b)
        return len(nb) > 15 and any(n and (nb in n or (n in nb and len(n) >= 0.6 * len(nb))) for n in suyos_n)
    burbujas = [b for b in burbujas if not _repite_suyo(b)]
    vistos: set[str] = set()                 # одинаковые пузыри в одном ответе — один раз
    burbujas = [b for b in burbujas if not (antirepeticion.normalizar(b) in vistos or vistos.add(antirepeticion.normalizar(b)))]
    # (2) возраст девушек (подтверждено владелицей 2026-10-27): факты своей ветки, числа проверяет sin_inventar;
    # про возраст алерт не нужен
    if any(_EDAD_MUJERES_RE.search(q) for q in cobertura.preguntas(texto) or [texto]):
        out["sin_dato"] = [q for q in (out.get("sin_dato") or []) if not _EDAD_MUJERES_RE.search(str(q))
                           and not re.search(r"\bedad", str(q), re.IGNORECASE)]
    # «me avisas» про звонок — слот кодом (агентство, после квалификации) или не идёт
    if any(rag._aplaza_llamada(b) for b in burbujas):
        burbujas = [b for b in (rag._drop_sentences(b, rag._aplaza_llamada) for b in burbujas) if b.strip()]
        if not cita and ruta != "evento" and not lead.get("videocall_event_id") and falta_q is None:
            cita = await _agenda(agenda.slot_para_modelo(lead_fin, texto_hora(texto, mem), agenda.HORA_MIN_LEAD))
            cita_msgs = list((cita or {}).get("messages") or [])
    if _calificacion_repetida(cita):
        cita, cita_msgs = None, []  # анкету или фото только что спросили — ответ модели без повтора
    if _bloqueo(cita):
        cita, cita_msgs, quiere_llamada = None, [], True   # страховка: её шаг к ответу модели не приклеиваем
    # приглашение на звонок своими словами — не идёт; в агентстве вместо него её приглашение (раз в 3 ответа)
    def _invita(x: str) -> bool:
        return bool(rag._CALL_RE.search(x)) and ("?" in x or bool(rag._OFERTA_LLAMADA_RE.search(x)))
    if any(_invita(b) for b in burbujas) and not cita:
        burbujas = [b for b in (rag._drop_sentences(b, _invita) for b in burbujas) if b.strip()]
        # её приглашение — только после анкеты и фото (2026-10-29)
        if ruta != "evento" and falta_q is None and not invitacion_reciente(mem) and not rag.lead_rechazo_llamada(mem) \
                and not any(x in suyos for x in (servicio.INVITACION, servicio.INVITACION_CORTA)):
            suyos.append(servicio.INVITACION if not _dijo(mem, servicio.INVITACION) else servicio.INVITACION_CORTA)
    # (8) ссылка на билет — когда лид прямо просит ссылку / как купить или отказался от звонка (2026-10-27)
    link = (settings.get("event_link") or "").strip()
    if link and not rechazo_evento and not _PIDE_LINK_RE.search(texto) and not rag.is_purchase(texto):
        burbujas = [b for b in (rag._drop_sentences(b, lambda x: link in x) for b in burbujas) if b.strip()]
    if "[фото" in texto:
        # фото лида: коротко спасибо перед её приглашением (2026-10-26)
        if not burbujas and servicio.INVITACION in suyos + cita_msgs and not saludo:
            burbujas = [GRACIAS_FOTOS]
    red_ok = RED_APROBADA in texto
    if "[фото одобрено" in texto and ruta != "evento" and not saludo:
        # (3) фото лида в агентстве: «¡Gracias por las fotos! 😊» и её приглашение дословно (решение 2026-10-26);
        # вместо фото — его соцсеть, которую одобрила Аня: спасибо пишет модель (не «por las fotos»), дальше так же
        if not red_ok:
            pregunta = has_q(re.sub(r"\[фото[^\]]*\]", " ", texto))
            resto = [b for b in (rag._drop_sentences(b, lambda x: bool(re.search(r"gracias|foto", x, re.IGNORECASE)))
                                 for b in burbujas) if b.strip() and not re.fullmatch(r"[\W_]*", b)] if pregunta else []
            burbujas = [GRACIAS_FOTOS] + resto
        suyos = [x for x in suyos if x not in (servicio.FOTOS, servicio.ANKETA, servicio.INVITACION,
                                               servicio.INVITACION_CORTA) and not servicio.es_invitacion(x)]
        if not cita_msgs and not lead.get("videocall_event_id") and not rag.lead_rechazo_llamada(mem) \
                and agenda.falta_calificacion(lead_fin) is None and (quiere_llamada or quiso_llamada(mem, texto)) \
                and not red_ok:   # вместо фото — ник: дальше её приглашение на звонок (решение владелицы 2026-10-31)
            # уже просил звонок (или согласился раньше) — после фото сразу время, без её приглашения (прогон 2026-10-29, L039)
            cita = await _agenda(agenda.slot_para_modelo(lead_fin, texto_hora(texto, mem), agenda.HORA_MIN_LEAD))
            cita_msgs = list((cita or {}).get("messages") or []) if not _bloqueo(cita) else []
        if not cita_msgs and not lead.get("videocall_event_id") and not invitacion_reciente(mem) \
                and not rag.lead_rechazo_llamada(mem):
            suyos.append(servicio.INVITACION if not _dijo(mem, servicio.INVITACION) else servicio.INVITACION_CORTA)
    if suyos and any(x == servicio.FOTOS for x in suyos):
        # её просьба о фото идёт в этом ходе — своя просьба модели о фото её не дублирует
        burbujas = [b for b in (rag._drop_sentences(b, rag.pide_foto) for b in burbujas)
                    if b.strip() and not re.fullmatch(r"[\W_]*", b)]
    # её ответ кодом в этом ходе (длительность, зачем фото, не может на ивент) — модель ту же тему не повторяет
    if NO_PUEDE_EVENTO in extra_codigo:
        tema = re.compile(r"cada\s+mes|oportunidad|pr[oó]xim|siguiente|no\s+pasa\s+nada|avis", re.IGNORECASE)
        burbujas = [b for b in (rag._drop_sentences(b, lambda x: bool(tema.search(x))) for b in burbujas)
                    if b.strip() and not re.fullmatch(r"[\W_]*", b)]
    # вопросы анкеты своими словами (решение владелицы 2026-10-29): впервые анкету задаёт её текст; потом модель
    # может вернуться к недостающему своими словами — только к недостающему, не в каждом ответе (в прошлом ответе
    # данные не спрашивали) и не после записи
    en_ultimo = antirepeticion.slots_preguntados(turno_bot(mem))
    anketa_ahora = any(x == servicio.ANKETA or x.startswith("Platicame de ti") or x in (
        servicio.P_SOLTERO, servicio.P_EDAD, servicio.P_PROFESION, servicio.P_EDAD_PROFESION) for x in suyos + codigo)

    def _pide_datos(x: str) -> bool:
        # впервые анкету задаёт её текст: свой вопрос о данных модели до неё или рядом с ней не идёт; дальше — что и
        # когда спрашивать, решает модель по estado_lead (аудит 2026-10-29)
        s_ = antirepeticion.slots_preguntados(x) & set(_DATOS)
        return "?" in x and bool(s_) and (not anketa_pedida(mem) or anketa_ahora)
    burbujas = [b for b in (rag._drop_sentences(b, _pide_datos) for b in burbujas)
                if b.strip() and not re.fullmatch(r"[\W_]*", b)]
    # длинная просьба о фото своими словами («Solo me faltan unas fotos tuyas para poder avisarte…») — её FOTOS
    if any(rag.pide_foto(x) and len(x.split()) > 9 for b in burbujas for x in (rag._sentences(b) or [b])):
        burbujas = [b for b in (rag._drop_sentences(b, lambda x: rag.pide_foto(x) and len(x.split()) > 9)
                                for b in burbujas) if b.strip() and not re.fullmatch(r"[\W_]*", b)]
        if not foto_lead and not _dijo(mem, servicio.FOTOS) and servicio.FOTOS not in suyos:
            suyos.append(servicio.FOTOS)
    # лид откладывает («te confirmo mañana», «lo considero», «déjame ver») — тепло и коротко: одна фраза без
    # вопроса, без анкеты и уточнения интереса
    aplaza = bool(_APLAZA_RE.search(texto) or _DUDA_EVENTO_RE.search(texto)) and not has_q(texto)
    if aplaza:
        suyos = [x for x in suyos if x not in (servicio.ANKETA, servicio.P_SOLTERO, servicio.P_EDAD, servicio.P_PROFESION,
                                               servicio.P_EDAD_PROFESION, interes.PREGUNTA_PREFERENCIA)]
    # возраст девушек при неясной ветке: сначала её уточнение — без ответа модели про возраст и без анкеты
    if edad_sin_ruta:
        burbujas = [b for b in (rag._drop_sentences(b, lambda x: bool(_EDAD_MUJERES_RE.search(x) or re.search(
            r"\bedad", x, re.IGNORECASE))) for b in burbujas) if b.strip() and not re.fullmatch(r"[\W_]*", b)]
        suyos = [x for x in suyos if x not in (servicio.ANKETA, servicio.P_SOLTERO, servicio.P_EDAD, servicio.P_PROFESION,
                                               servicio.P_EDAD_PROFESION, servicio.FOTOS)]
    # (6) следующий шаг после ответа, когда его нет: агентство — анкета, фото, приглашение; ивент — недостающие
    # данные; интерес не ясен — её уточнение
    ruta_paso = "evento" if ruta == "evento" or (ruta != "servicio" and evento_ctx) else ruta
    if not saludo and not cita_msgs and not reoferta and not tiene_paso(burbujas + suyos + extra_codigo) \
            and not aplaza and not (rag.es_charla(texto) and not datos_ahora and not _PODEMOS_HABLAR_RE.search(texto)):
        suyos += [x for x in siguiente_suyo(lead_fin, mem, texto, ruta_paso, datos_ahora) if x not in suyos + codigo]

    # 6. Запрет выдумок: только найденные факты, карточка ивента, профиль, история, её тексты.
    fuentes = _fuentes_texto(fichas, context["evento_actual"], lead_fin, mem, codigo + suyos + cita_msgs + [texto])
    base = [f.get("texto") or "" for f in fichas] + [render(r_.get("contenido_es") or "", settings) or ""
                                                     for r_ in _pool(recs, ruta_pool, texto)]
    burbujas, quitadas = sin_inventar(burbujas, fuentes, base, entero=True)
    # (3) цена ивента из настроек — в любом ответе про ивент, и когда интерес ещё не определён
    burbujas, sumas = sin_suma(burbujas, settings, "evento" if evento_ctx else ruta)
    quitadas += sumas
    if evento_ctx:
        # «что входит» — только из факта event_includes (B02: «incluye la entrada, la organización…» — выдумка)
        inc = render((by_id.get("event_includes") or {}).get("contenido_es") or "", settings) or ""
        inc_claves = _claves(inc) - {"inclu"}
        mal_inc = lambda x: bool(re.search(r"\bincluy|\bincluid", x, re.IGNORECASE)) and not (_claves(x) & inc_claves)  # noqa: E731
        quitadas += [x for b in burbujas for x in (rag._sentences(b) or [b]) if mal_inc(x)]
        burbujas = [b for b in (rag._drop_sentences(b, mal_inc) for b in burbujas) if b.strip() and not re.fullmatch(r"[\W_]*", b)]
    if evento_ctx or PRECIO_EVENTO in precio:
        # цена ивента: 9000 — только зачёркнутой рядом с 6000; без «va a subir», этапов 7000/8000 и сроков (2026-10-27);
        # код уже дал цену — модель цену не повторяет
        def mal_precio(x: str) -> bool:
            if PRECIO_EVENTO in precio and re.search(r"\d[\d,.]*\s*(?:mxn|pesos)|\$|cuesta|precio", x, re.IGNORECASE) \
                    and not re.search(r"https?://|p[aá]gina|se\s+paga|pagas|comprar|compras", x, re.IGNORECASE):
                return True          # цену уже дал код; про оплату и страницу — оставляем
            if re.search(r"9[,.]?000", x) and not (re.search(r"6[,.]?000", x) and "~" in x):
                return True
            return bool(_PRECIO_SUBE_RE.search(x))
        quitadas += [x for b in burbujas for x in (rag._sentences(b) or [b]) if mal_precio(x)]
        burbujas = [b for b in (rag._drop_sentences(b, mal_precio) for b in burbujas) if b.strip() and not re.fullmatch(r"[\W_]*", b)]
        if PRECIO_EVENTO in precio:
            # «Son 6,000 MXN y se paga en la página…» — цену уже дал код: остаётся «Se paga en la página…»
            burbujas = [rag._capitalize(re.sub(r"^\W*(?:son|cuesta|es\s+de|el\s+(?:boleto|evento)\s+cuesta)\s+\$?[\d,.]+\s*(?:mxn|pesos)?"
                                               r"\s*(?:,\s*|y\s+)?", "", b, flags=re.IGNORECASE)) for b in burbujas]
    if ruta == "evento" and not _AGENCIA_RE.search(texto):
        # «6,000 mujeres en la base» — факт агентства; в ветке ивента 6000 — только цена билета (2026-10-27)
        mal6 = lambda x: bool(re.search(r"6[,.]?000", x)) and bool(re.search(r"mujer|chica|base", x, re.IGNORECASE))  # noqa: E731
        quitadas += [x for b in burbujas for x in (rag._sentences(b) or [b]) if mal6(x)]
        burbujas = [b for b in (rag._drop_sentences(b, mal6) for b in burbujas) if b.strip() and not re.fullmatch(r"[\W_]*", b)]
    if quitadas:
        meta["notas"].append(f"вырезано без источника: {quitadas}")

    # «ℹ️ Бот ответил не на всё» — только если лид спрашивал или просил: «Si» на «y eres soltero?» модель положила
    # в sin_dato как «si es soltero» (Рита 2026-12-02)
    del_modelo = [str(q) for q in (out.get("sin_dato") or []) if str(q).strip()] if pregunto(texto) else []
    sin_dato = del_modelo + pago_sin_respuesta + duracion_sin_dato
    if quitadas and cobertura.preguntas(texto):
        sin_dato += [q for q in cobertura.preguntas(texto) if not cobertura.cubierta(q, " ".join(burbujas))]
    pregunta_al_final = [interes.PREGUNTA_PREFERENCIA] if edad_sin_ruta and interes.PREGUNTA_PREFERENCIA in extra_codigo else []
    extra_codigo = [x for x in extra_codigo if x not in pregunta_al_final]
    if reoferta:
        # время переспрашивает код — модель своё время и «¿te parece?» не предлагает
        burbujas = [b for b in (rag._drop_sentences(b, lambda x: bool(re.search(r"disponible|te\s+queda|horario|\ba\s+las\s+\d", x,
                                                                                  re.IGNORECASE))) for b in burbujas)
                    if b.strip() and not re.fullmatch(r"[\W_]*", b)]
    # (2026-10-29, после повтора генерации) что осталось — не уходит целым пузырём, без обрывков:
    # утверждение без опоры на факт или её текст; своя фраза из прошлых ответов
    malas = set(sin_apoyo(burbujas, fuentes_ap)) | set(repetidas(burbujas, mem))
    if malas:
        meta["notas"].append(f"не ушло (без опоры или повтор): {sorted(malas)}")
        burbujas = [b for b in burbujas if not any(x in malas for x in (rag._sentences(b) or [b]))]
    # своё приглашение на звонок до анкеты и фото — не уходит, и когда вопрос отдельным предложением (L001)
    if falta_q:
        burbujas = [b for b in burbujas if not invita_propia(b)]
    # её фраза о цене в этом ходе — модель цену своими словами не пересказывает (L003)
    if servicio.PRECIO in suyos + codigo:
        burbujas = [b for b in (rag._drop_sentences(b, lambda x: bool(_PRECIO_PROPIO_RE.search(x))) for b in burbujas)
                    if b.strip() and not re.fullmatch(r"[\W_]*", b)]
    # её объяснение услуги в этом ходе: модель добавляет только то, чего в нём нет (решение владелицы 2026-10-29);
    # её «¿Qué te interesa más…?» рядом с объяснением услуги — противоречие (круг 3, L021)
    if servicio.bienvenida_tras_saludo() in suyos + codigo:
        precio = [x for x in precio if x != interes.PREGUNTA_PREFERENCIA]
        suyos = [x for x in suyos if x != interes.PREGUNTA_PREFERENCIA]
        if not [q for q in cobertura.sin_cubrir(texto, suyos + codigo) if not cerrada(q)]:
            burbujas = []
        else:
            bien = cobertura._claves(servicio.BIENVENIDA)
            burbujas = [b for b in burbujas
                        if len(cobertura._claves(b) & bien) < 0.5 * max(1, len(cobertura._claves(b)))][:2]
    # её текст с благодарностью в этом ходе («Muchas gracias!…», «¡Gracias por las fotos!») — своего короткого
    # «¡Gracias!» / «¡Gracias, Carlos!» нет (L001, L015)
    if any(rag._GRACIAS_INI_RE.search(x) for x in extra_codigo + suyos + cita_msgs):
        corta = lambda x: bool(rag._GRACIAS_INI_RE.search(x)) and len(re.findall(r"\w+", x)) <= 6  # noqa: E731
        burbujas = [b for b in (rag._drop_sentences(b, corta) for b in burbujas) if b.strip() and not re.fullmatch(r"[\W_]*", b)]
    # «¡Gracias por las fotos!» без фото в этом ходе — неправда (круг 3: лид написал «ya te las mandé» без фото)
    if "[фото" not in texto:
        burbujas = [b for b in (rag._drop_sentences(b, lambda x: bool(_GRACIAS_FOTO_RE.search(x))) for b in burbujas)
                    if b.strip() and not re.fullmatch(r"[\W_]*", b)]
    # её FOTOS в этом ходе — своя просьба модели прислать («¿Me las mandas por aquí?») не нужна
    if servicio.FOTOS in suyos + codigo:
        burbujas = [b for b in (rag._drop_sentences(b, lambda x: bool(_PIDE_ENVIO_RE.search(x))) for b in burbujas)
                    if b.strip() and not re.fullmatch(r"[\W_]*", b)]
    # время или её часы ставит код — модель о часе и «¿te acomoda?» не пишет (круг 3, L021, L019)
    if cita_msgs or reoferta:
        burbujas = [b for b in (rag._drop_sentences(b, lambda x: bool(_HORA_FRASE_RE.search(x))) for b in burbujas)
                    if b.strip() and not re.fullmatch(r"[\W_]*", b)]
    # вопрос лида без ответа рядом с её шагом: сначала «Eso te lo platico en la llamada 😊», Ане — алерт (L001)
    sin_resp = sin_contestar(texto, burbujas + suyos + codigo + cita_msgs + reoferta, cerrada)
    if sin_resp and (suyos or cita_msgs) and not any(_SIN_DATO_RE.search(b) for b in burbujas):
        burbujas.append(EN_LLAMADA)
        sin_dato += sin_resp
    # (2026-10-29) обещание звонка, записи или времени от модели — до квалификации и рядом со временем кода не идёт
    if falta_q is not None or cita_msgs or reoferta:
        burbujas = [b for b in (rag._drop_sentences(b, promete_llamada) for b in burbujas)
                    if b.strip() and not re.fullmatch(r"[\W_]*", b)]
    # хочет звонок, а анкеты или фото нет: следующий шаг — её текст, если шаг впервые; модель не спросила сама —
    # запасной (только недостающее); в прошлом ответе это уже спрашивали — без повтора
    if falta_q and quiere_llamada:
        suyos = [x for x in suyos if x != INVITA_PRECIO]     # он уже просит звонок — её приглашение не к месту
    if falta_q and not saludo and not (set(falta_q) & en_ultimo):
        # в прошлом ответе это уже спросили — без запасного и без повтора (ответ модели без обещаний)
        if respaldo:
            burbujas, suyos = respaldo, [x for x in suyos if x not in respaldo]
        elif quiere_llamada and ruta != "evento":
            primera = [x for x in suyo_primera_vez(falta_q, mem) if x not in suyos]
            if primera:
                burbujas = [b for b in (rag._drop_sentences(b, lambda x: "?" in x) for b in burbujas)
                            if b.strip() and not re.fullmatch(r"[\W_]*", b)]
                suyos += primera
            elif not tiene_paso(burbujas + suyos + extra_codigo):
                r_ = respaldo_calificacion(falta_q, mem)
                if burbujas:
                    suyos += r_[1:]
                else:
                    burbujas = r_
    if cita_msgs:
        # время уже предлагается — её приглашение рядом не нужно (прогон 2026-10-29, L039)
        suyos = [x for x in suyos if not servicio.es_invitacion(x) and x not in (servicio.INVITACION, servicio.INVITACION_CORTA)]
    # «el sistema te va a proponer…» — Аня не говорит о системе (свод, раздел 1; прогон 2026-10-29, L035)
    burbujas = [b for b in (rag._drop_sentences(b, lambda x: bool(_SISTEMA_RE.search(x))) for b in burbujas)
                if b.strip() and not re.fullmatch(r"[\W_]*", b)]
    # её «cual es tu nombre completo y tu email?» — после ответа модели (длительность отвечает модель)
    al_final = [x for x in extra_codigo if x == servicio.NOMBRE_EMAIL]
    extra_codigo = [x for x in extra_codigo if x not in al_final]
    mensajes = list(dict.fromkeys(list(saludo or []) + extra_codigo + burbujas + suyos + cita_msgs + pregunta_al_final
                                  + reoferta + al_final))
    if not mensajes:
        if not cobertura.preguntas(texto) and (rag.es_charla(texto) or not has_q(texto)):
            return {**rag._result([]), "sin_envio": True, "rag_meta": meta}
        mensajes = [NO_SE]
        sin_dato = sin_dato or rag._preguntas_lead(texto) or [texto or "[сообщение лида]"]
    # страховка: вопрос с известной темой, на который ответ не отвечает
    for q in cobertura.preguntas(texto):
        if cobertura.temas_de(q) and not cobertura.cubierta(q, " ".join(mensajes)):
            sin_dato.append(q)
    sin_dato = [q for q in rag.unir_preguntas(sin_dato) if not cobertura.es_cortesia(q)]
    if burbujas:
        # возраст девушек — факт своей ветки (2026-10-27): ответ есть — алерт не нужен
        sin_dato = [q for q in sin_dato if not _EDAD_MUJERES_RE.search(q)]

    extra = {k: v for k, v in (cita or {}).items() if k != "messages"}
    if estado:
        extra["rag_estado"] = estado          # (12) ждёт следующего ивента
    result = rag._result(mensajes, extracted=extracted, rag_meta=meta, **extra)
    if sin_dato:
        result["sin_respuesta"] = sin_dato
    # 7. Видео и фото ивента — один раз.
    if interes.evento_vigente(settings):
        fecha = sender.event_token_value("event_date", settings) or ""
        if not ya.get("video_enviado") and (out.get("video_evento") or (
                evento_ctx and fecha and fecha.lower() in " ".join(burbujas).lower())):
            result["send_event_video"] = True
        if not ya.get("foto_enviada") and (out.get("foto_evento") or (evento_ctx and _DUDA_EVENTO_RE.search(texto))):
            result["send_event_photo"] = True
        await rag._attach_media_captions(result, lead)
    return result
