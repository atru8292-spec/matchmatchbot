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
# противоречат друг другу) и их возраст; «где живут» (старая) заменена agency_women_location и выключена.
EXCLUIDOS = {"agency_languages", "event_women_languages", "service_women_ages", "service_women_location"}
# Факты одной ветки (решение владелицы 2026-10-26): ивентовый — только когда речь про ивент, агентский — про агентство.
SOLO_AGENCIA = {"agency_women_origin", "agency_women_location", "agency_clients_main", "agency_call_duration"}
SOLO_EVENTO = {"event_women_location", "event_women_profile"}
_FOTO_PIROPO_RE = re.compile(r"qu[eé]\s+(?:buena|bonita|linda|padre)s?\s+fotos?|qu[eé]\s+guap|\bguap[oa]\b|"
                             r"te\s+ves\s+(?:muy\s+)?(?:bien|guapo|genial)|sales\s+(?:muy\s+)?bien|"
                             r"(?:buenas|lindas|bonitas)\s+fotos", re.IGNORECASE)
GRACIAS_FOTOS = "¡Gracias por las fotos! 😊"
EN_LLAMADA = "Eso te lo platico en la llamada 😊"
# (7) деловое предложение — тишина, ручной режим и алерт Ане (решение владелицы 2026-10-26)
_NEGOCIO_RE = re.compile(r"colabora(?:r|ci[oó]n)|alianza|asociarnos|\bsocios?\b|partnership|patrocin|publicidad|"
                         r"anunciar(?:me|nos)?\s+(?:con|en)|promocionar|propuesta\s+(?:de\s+negocio|comercial)|"
                         r"ofrezco\s+(?:mis\s+)?servicios|te\s+ofrezco|les\s+ofrezco|franquicia|organizar\s+algo\s+similar|"
                         r"trabajar\s+(?:con|para)\s+ustedes|hacer\s+negocio|invertir\s+en\s+(?:tu|la|su)\s+agencia",
                         re.IGNORECASE)
# (2) возраст девушек — никогда (решение владелицы 2026-10-26)
_EDAD_MUJERES_RE = re.compile(r"(?:edad|a[nñ]os|mayores|j[oó]venes)[^.?!]{0,40}(?:mujeres|chicas|muchachas|ellas|invitadas)|"
                              r"(?:mujeres|chicas|muchachas|ellas|invitadas)[^.?!]{0,40}(?:edad|a[nñ]os|mayores|j[oó]venes)",
                              re.IGNORECASE)
# (6) перенос звонка; (6) просьба имени и почты
_REPROGRAMA_RE = re.compile(r"reprogram|reagend|cambiar\s+(?:la|el)\s+(?:llamada|cita|hora|horario|d[ií]a)|"
                            r"mover\s+(?:la\s+)?llamada|otro\s+d[ií]a|otra\s+hora|otro\s+horario|pospon|"
                            r"no\s+(?:puedo|voy\s+a\s+poder)\s+(?:ese|este|el)\s+d[ií]a|no\s+voy\s+a\s+poder\s+a\s+la\s+llamada",
                            re.IGNORECASE)
_PIDE_CONTACTO_RE = re.compile(r"nombre\s+completo|\bcorreo\b|e-?mail|\bgmail\b", re.IGNORECASE)
_PIDE_LINK_RE = re.compile(r"\blink\b|enlace|c[oó]mo\s+(?:pago|compro|me\s+inscribo|me\s+registro)|d[oó]nde\s+(?:pago|compro)|"
                           r"quiero\s+(?:ir|comprar|mi\s+boleto|el\s+boleto)|boleto", re.IGNORECASE)
_GENERICAS = {"anos", "edad", "entre", "desde", "hasta", "alred", "mayor", "menos", "cerca"}
# «ya estoy con alguien», «tengo esposa», «soy casado» (servicio.ya_sale_con_alguien их не ловит; templates не трогаем)
_CON_ALGUIEN_RE = re.compile(r"\b(?:ya\s+)?estoy\s+con\s+alguien|\btengo\s+(?:novia|pareja|esposa)\b|"
                             r"\b(?:soy|estoy)\s+casado\b", re.IGNORECASE)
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
_APLAZA_RE = re.compile(r"\bte\s+(?:confirmo|aviso|digo|escribo)\b|\b(?:lo|la)\s+consider|\b(?:d[eé]jame|voy\s+a)\s+consider|\bconsidero\s+la\s+oferta|\bdame\s+(?:oportunidad|chance|tiempo|unos\s+d[ií]as)|"
                        r"\b(?:ma[nñ]ana|luego|despu[eé]s|m[aá]s\s+adelante)\s+te\b|\bcoordinar\b|\bas[ei]ntarme\b", re.IGNORECASE)
_CONTRATO_RE = re.compile(r"contrato|documento|identificaci[oó]n|\bine\b|pasaporte|paquetes?|membres[ií]a|"
                          r"factura|anticipo|meses\s+sin\s+intereses|mensualidad|plazos|cuotas", re.IGNORECASE)
_PAGO_RE = re.compile(r"\bpag(?:o|ar|ue|u[eé]|os)\b|tarjeta|transferencia|dep[oó]sito|efectivo", re.IGNORECASE)
_MES_RE = re.compile(r"\b(enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|octubre|noviembre|"
                     r"diciembre)\b", re.IGNORECASE)
_NUM_RE = re.compile(r"\d[\d.,:]*\d|\d")
_SALUDO_RE = re.compile(r"^\W*(?:hola|buen[oa]s(?:\s+(?:d[ií]as|tardes|noches))?)\b[\s,!.¡]*", re.IGNORECASE)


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
        out.append(r)
    return out


async def conversar(context: dict, pool: list[dict], settings: dict, cost) -> tuple[dict, list[dict], list[str]]:
    """Разговор модели с инструментом поиска: (её JSON, найденные факты, запросы)."""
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


def sin_inventar(bubbles: list[str], fuentes: str, fichas: list[str] | None = None) -> tuple[list[str], list[str]]:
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
        return any(d in {_digitos(m) for m in _NUM_RE.findall(f)} and cs & _claves(f) for f in fichas)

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
            b = rag._drop_sentences(b, mal)
        if b and not re.fullmatch(r"[\W_]*", b):
            out.append(b.strip())
    return out, quitadas


# ───────────────────────── шаги кодом ─────────────────────────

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
    или пачка сообщений); после автоприветствия WhatsApp — нет (оно уже было)."""
    if rag._salientes(mem) or mem["ya_hecho"].get("auto_saludo"):
        return None
    texto = user_text or ""
    foto = "[фото" in texto
    vigente = interes.evento_vigente(settings)
    rid = "greeting_hola"
    if vigente and (servicio.es_codigo(texto) or rag.interes_de(texto) == "event" or lead.get("interest") == "event"):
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
    while prior and memory.autor(prior[-1]) == "lead" and (prior[-1].get("text") or "").strip() in lineas:
        prior.pop()                        # текущая пачка — отдельно, в mensaje_del_cliente
    nombres = {"lead": "cliente", "anna_bot": "anna", "anya_manual": "anya_manual", "auto_saludo": "saludo_automatico"}
    return [{"autor": nombres.get(memory.autor(m), memory.autor(m)), "texto": m.get("text") or ""}
            for m in prior[-HISTORIAL:] if memory.autor(m) != "sistema"]


def _evento(settings: dict, lead: dict | None = None, ruta: str = "") -> dict:
    card = interes.tarjeta_evento(settings)
    if card.get("hay_evento"):
        precio = render("[event_price_nonmember] MXN[event_promo]", settings)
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
SIN_HORARIO = "Déjame confirmarte el horario 🤍"


def pregunta_duracion(texto: str, mem: dict) -> bool:
    """«¿Cuánto tiempo dura la videollamada?» — или «¿cuánto dura?» сразу после приглашения на звонок."""
    t = texto or ""
    if not _DURACION_RE.search(t) or _NO_DURACION_RE.search(t):
        return False
    return bool(_LLAMADA_RE.search(t)) or (len(t.split()) <= 8 and any(_LLAMADA_RE.search(x) for x in rag._salientes(mem, 2)))


def duracion_texto(by_id: dict, settings: dict, ruta: str) -> str | None:
    """Факт базы о длительности звонка своей ветки (ивент — около 15 минут, агентство — 30 минут)."""
    rec = by_id.get("event_call_duration" if ruta == "evento" else "agency_call_duration")
    txt = render(rec.get("contenido_es") or "", settings) if rec else None
    m = re.search(r"(\d+)\s*-?\s*min", txt or "")
    return f"Dura unos {m.group(1)} minutos 😊" if m else txt      # коротко: число из факта


# (5) зачем фото — смысл Ани, одинаково в обеих ветках
PARA_QUE_FOTO = "Es para uso interno, así sé con quién estoy hablando 😊 No la comparto con nadie."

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


# (3), (4), (9), (13) фразы модели, которые не идут
_PROMESA_VACIA_RE = re.compile(r"\bte\s+(?:platico|cuento|explico|comento|digo)\s+(?:con\s+gusto\s+)?(?:c[oó]mo\s+funciona|"
                               r"qu[eé]\s+sigue|(?:todos?\s+)?(?:los\s+)?detalles|(?:un\s+poco\s+)?m[aá]s|todo)\b", re.IGNORECASE)
_GRACIAS_DATOS_RE = re.compile(r"gracias\s+por\s+(?:(?:los|tus|la|tu|toda\s+la|toda\s+tu)\s+)?(?:datos|informaci[oó]n|info\b|"
                               r"compartir|contarme|platicarme|responder)", re.IGNORECASE)
# «avísame / me avisas» (звонок — слот кодом, ивент — Аня), «me falta / necesito saber», «todo el proceso»,
# «gracias por tu mensaje» — роботно (прогон 2026-10-26)
_AVISAME_RE = re.compile(r"\bav[ií]same\b|\bme\s+avisas\b", re.IGNORECASE)
_FRASE_VACIA_RE = re.compile(r"\b(?:solo\s+)?me\s+falta(?:n|r[ií]a|r[ií]an)?\b|\bnecesito\s+saber\b|"
                             r"\btodo\s+el\s+proceso\b|\bgracias\s+por\s+tu\s+mensaje\b|\bte\s+pido\s+unos\s+datos\b", re.IGNORECASE)
_PERFECTO_RE = re.compile(r"^\s*¡?\s*perfecto\s*[!,.]*\s*", re.IGNORECASE)
_PIROPO_ANNA_RE = re.compile(r"\b(?:hola|oye|adi[oó]s)\s+(?:guap[ií]sima|guapa|hermosa|bonita|preciosa|linda|bella|chula|reina)\b|"
                             r"\b(?:guap[ií]sima|mamacita)\b|\bq(?:u[eé])?\s+(?:guapa|bonita|linda|hermosa|bella)\b|\bme\s+gustas\b|"
                             r"\b(?:eres|est[aá]s)\s+(?:muy\s+)?(?:guapa|bonita|linda|hermosa|preciosa|bella)\b|\btu\s+(?:sonrisa|mirada|forma\s+de\s+mirar)",
                             re.IGNORECASE)
_SIGUE_PIROPO_RE = re.compile(r"^\W*(?:muchas\s+)?gracias\W*$|halag|cumplido|piropo|qu[eé]\s+lindo|qu[eé]\s+amable|eres\s+(?:muy\s+)?(?:lindo|amable|"
                              r"tierno|un\s+amor)|me\s+(?:sonrojas|halagas)|gracias\s+por\s+(?:lo\s+de|el\s+cumplido|decir)|"
                              r"\bguap[oa]\b|\bbonit[oa]\b|\bhermos[oa]\b|\bcoquet", re.IGNORECASE)


def limpiar_frases(burbujas: list[str], texto: str) -> list[str]:
    """Пустые обещания («te platico cómo funciona», «te cuento los detalles») — вон; «gracias por los datos» —
    «¡Gracias! 😊»; «¡Perfecto!» в начале — «¡Listo!»; на комплимент Ане — без ответа на флирт."""
    piropo = bool(_PIROPO_ANNA_RE.search(texto or ""))
    out = []
    for b in burbujas:
        b = rag._drop_sentences(b, lambda x: bool(_PROMESA_VACIA_RE.search(x)) and not (
            "?" in x and _LLAMADA_RE.search(x)))
        b = rag._drop_sentences(b, lambda x: bool(_FRASE_VACIA_RE.search(x)))
        partes = rag._sentences(b) or [b]
        if any(_GRACIAS_DATOS_RE.search(p) for p in partes):
            b = " ".join("¡Gracias! 😊" if _GRACIAS_DATOS_RE.search(p) else p for p in partes)
        if _PERFECTO_RE.search(b):
            resto = _PERFECTO_RE.sub("", b, count=1).strip()
            b = rag._capitalize(resto) if re.search(r"\w", resto) else "¡Listo!"
        if piropo:
            b = rag._drop_sentences(b, lambda x: bool(_SIGUE_PIROPO_RE.search(x)))
        b = (b or "").strip()
        if b and not re.fullmatch(r"[\W_]*", b):
            out.append(b)
    return out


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


async def _slot_reprograma(lead: dict, texto: str) -> dict:
    """Перенос («otro día», «no puedo ese día»): следующий свободный слот (agenda.proximo_slot через _proponer),
    с 09:00 по Мехико; «otro día / ese día no» — со следующего дня."""
    now = agenda.ahora()
    desde = agenda._siguiente_dia(now) if re.search(r"otro\s+d[ií]a|ese\s+d[ií]a|este\s+d[ií]a|el\s+d[ií]a",
                                                    texto or "", re.IGNORECASE) else now
    return await agenda._proponer(lead, desde, now, hora_min=agenda.HORA_MIN_LEAD)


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
    evento_ctx = ruta == "evento" or interes.pregunta_evento(texto) or precio_evento_dicho(texto, settings)
    meta = {"modo": "agente", "fuentes": []}
    mem["modelo_agencia"] = True            # agenda: слот лиду с 09:00
    mem["datos_turno"] = rag.datos_de_texto(texto, mem)
    lead_turno = {**lead, **(mem.get("datos_turno") or {})}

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
    # (13) автоприветствие WhatsApp уже ответило на это «hola» — больше ничего
    if ya.get("auto_saludo") and not rag._salientes(mem) and not has_q(texto) and not mem["datos_turno"] \
            and "[фото" not in texto and (rag.is_bare_greeting(texto) or rag.es_charla(texto)):
        return {**rag._result([]), "sin_envio": True, "rag_meta": {**meta, "fuentes": ["auto_saludo"]}}
    rep = rag.pre_repeticion(mem, texto)
    if rep is not None and rep.get("action") == "silent":
        return rep
    # 3. После записи: имя и почта — её шаг кодом (как раньше).
    last = (mem.get("ultimo_mensaje_anna") or "").strip()
    if last.endswith(servicio.NOMBRE_EMAIL) or last.endswith(servicio.CORREO):
        r = rag.servicio_paso(lead, mem, texto)
        if r is not None:
            r["rag_meta"] = {**meta, "fuentes": ["nombre_email"], "literal": True}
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
        estado = {**prev, "espera_siguiente_evento": True}
    # (5) зачем фото — смысл Ани, обе ветки
    elif servicio.pregunta_para_que_foto(texto) and not _dijo(mem, PARA_QUE_FOTO):
        extra_codigo = [PARA_QUE_FOTO]
    # (2) длительность звонка: число своей ветки; факта нет — честное «déjame confirmarte el horario» и алерт
    duracion_sin_dato: list[str] = []
    if pregunta_duracion(texto, mem):
        d = duracion_texto(by_id, settings, ruta)
        if d:
            extra_codigo.append(d)
            # ивент: согласие на звонок — её «cual es tu nombre completo y tu email?» (как Аня, A14); время — Аня
            if ruta == "evento" and not lead_turno.get("email") and not _dijo(mem, servicio.NOMBRE_EMAIL) \
                    and (re.search(r"agend|me\s+parece\s+bien|\bva\b", texto, re.IGNORECASE)
                         or servicio.acepta_llamada(re.split(r"[,.!?¿]", texto.strip())[0], ofrecida=True)):
                extra_codigo.append(servicio.NOMBRE_EMAIL)
        else:
            extra_codigo.append(SIN_HORARIO)
            duracion_sin_dato = ["duración de la llamada"]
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
    cita = None
    if ruta != "evento" and not saludo:
        cita = await _agenda(agenda.paso(lead_turno, mem, texto, True))
        if cita is None and ("\n" in texto.strip() or precio_q):
            # пачка: «si» и «cuanto cuesta?» (или «si, cuanto cuesta?») — согласие на звонок не теряется из-за
            # вопроса рядом
            ofrecida = servicio.ofrecio_llamada(mem.get("ultimo_mensaje_anna")) or rag.invitacion_reciente(mem)
            lineas = [x.strip() for x in texto.split("\n") if x.strip()]
            lineas += [re.split(r"[,.!?¿]", texto.strip())[0].strip()]
            for linea in [x for x in lineas if x]:
                if servicio.acepta_llamada(linea, ofrecida=ofrecida):
                    cita = await _agenda(agenda.paso(lead_turno, mem, linea, True))
                    break
    if cita is None and _REPROGRAMA_RE.search(texto) and not saludo:
        if ruta == "evento":
            return rag._silent("перенос звонка (ивент): время назначаешь ты", kind=rag.FUERA_DE_BASE,
                               rag_meta={**meta, "fuentes": ["reprograma_evento"]})
        cita = await _agenda(_slot_reprograma(lead_turno, texto))
    cita_msgs = list((cita or {}).get("messages") or [])
    # (11) первый вопрос о цене услуги: её фраза и приглашение владелицы; согласие уже есть — слот; приглашали,
    # но лид не ответил, записан или отказался — только её фраза
    if precio == [servicio.PRECIO] and not cita_msgs and not lead.get("videocall_event_id") \
            and not invitacion_reciente(mem) and not _dijo(mem, INVITA_PRECIO) and not rag.lead_rechazo_llamada(mem):
        precio.append(INVITA_PRECIO)
    # (2) длительность звонка агентства, приглашение было и записи нет — сразу время (следующий шаг)
    if duracion_texto(by_id, settings, ruta) and pregunta_duracion(texto, mem) and ruta != "evento" and not cita_msgs \
            and not lead.get("videocall_event_id") and invitacion_reciente(mem) and not rag.lead_rechazo_llamada(mem):
        cita = await _agenda(agenda.slot_para_modelo(lead_turno, texto, agenda.HORA_MIN_LEAD))
        cita_msgs = list((cita or {}).get("messages") or [])
    codigo = list(saludo or []) + extra_codigo + precio + cita_msgs

    def cerrada(q: str) -> bool:
        """Вопрос, на который уже ответил её текст кодом: цена (её фраза или уточнение), способ оплаты услуги
        (уходит Ане алертом), перенос или время звонка (слот), длительность звонка, зачем фото, следующий ивент."""
        return bool((precio and servicio._PRICE_Q_RE.search(q)) or (pago_sin_respuesta and _PAGO_RE.search(q))
                    or (cita_msgs and (_REPROGRAMA_RE.search(q) or rag._CALL_RE.search(q)))
                    or (extra_codigo and (_DURACION_RE.search(q) and pregunta_duracion(texto, mem)))
                    or (PARA_QUE_FOTO in extra_codigo and servicio.pregunta_para_que_foto(q))
                    or (estado.get("espera_siguiente_evento") and (_FRECUENCIA_RE.search(q) or _NO_PUEDE_EVENTO_RE.search(q))))
    pendientes = [q for q in cobertura.sin_cubrir(texto, codigo) if not cerrada(q)]
    # (7) первое сообщение с анкетой без вопросов: её приветствие и следующий шаг, модель не нужна
    solo_datos = bool(saludo) and bool(mem["datos_turno"]) and not has_q(texto) and not riesgo_datos(texto)
    # без модели: её тексты уже отвечают на всё, что написал лид
    if codigo and not pendientes and (not mem["datos_turno"] or solo_datos) and "[фото" not in texto:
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
    context = _contexto(lead_turno, mem, texto, ruta, sig, codigo, settings)
    try:
        out, fichas, consultas = await conversar(context, _pool(recs, ruta, texto), settings, cost)
    except rag.TechFailure as e:
        return rag._silent(f"техническая ошибка: {e.motivo}", kind=rag.TECNICO, rag_meta=meta)
    meta.update(fuentes=[f["id"] for f in fichas] or ["agente"], busquedas=consultas, notas=[])
    if str(out.get("accion") or "").lower().startswith("silen"):
        return rag._silent(f"модель: {(out.get('motivo') or 'тема для Ани')[:120]} — ответь сама",
                           kind=rag.FUERA_DE_BASE, rag_meta=meta)

    usadas = {str(x) for x in (out.get("fuentes") or []) if isinstance(out.get("fuentes"), list)}
    if any(f.get("accion") == "silent" and f["id"] in usadas for f in fichas):
        return rag._silent("политика молчания по найденной записи", kind=rag.FUERA_DE_BASE, rag_meta=meta)
    crudas = out.get("bubbles")
    crudas = [crudas] if isinstance(crudas, str) else (crudas if isinstance(crudas, list) else [])
    burbujas = [str(b).strip() for b in crudas if str(b).strip()][:MAX_BURBUJAS]
    if saludo or rag._salientes(mem) or ya.get("auto_saludo"):
        # приветствие уже есть (её текст или раньше) — без второго «Hola» модели; на «hola» лида короткое
        # «Hola 😊» можно оставить, если больше ничего нет
        sin_hola = [x for x in (rag._capitalize(_SALUDO_RE.sub("", b, count=1).strip()) for b in burbujas)
                    if x and not re.fullmatch(r"[\W_]*", x)]
        burbujas = sin_hola if sin_hola or saludo or not rag.es_charla(texto) else burbujas
    burbujas = limpiar_frases(burbujas, texto)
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
    suyos = [x for x in suyos if x not in codigo]      # её текст, который код уже кладёт в этот ход, — один раз
    if not cita and out.get("acepta_llamada") and ruta != "evento" and not lead.get("videocall_event_id"):
        cita = await _agenda(agenda.slot_para_modelo(lead_fin, texto, agenda.HORA_MIN_LEAD))
        cita_msgs = list((cita or {}).get("messages") or [])
    # (1) пузырь модели, повторяющий её текст (анкету, FOTOS, приглашение), — не идёт: её текст кладёт код
    # только её тексты этого хода и уже сказанные (не все её фразы: «2 o 3», «te podemos ayudar…» — нормальный ответ)
    suyos_n = [antirepeticion.normalizar(x) for x in suyos + codigo + [x for x in servicio.TEXTOS if _dijo(mem, x)]]
    burbujas = [b for b in burbujas
                if not any(n and (n in antirepeticion.normalizar(b) or antirepeticion.normalizar(b) in n)
                           and len(antirepeticion.normalizar(b)) > 15 for n in suyos_n)]
    vistos: set[str] = set()                 # одинаковые пузыри в одном ответе — один раз
    burbujas = [b for b in burbujas if not (antirepeticion.normalizar(b) in vistos or vistos.add(antirepeticion.normalizar(b)))]
    # (2) возраст девушек — никогда: «Eso te lo platico en la llamada 😊» и алерт
    edad_q = [q for q in cobertura.preguntas(texto) if _EDAD_MUJERES_RE.search(q)] or (
        [texto] if _EDAD_MUJERES_RE.search(texto) and has_q(texto) else [])
    if edad_q:
        burbujas = [b for b in (rag._drop_sentences(b, lambda x: bool(re.search(r"\d|\ba[nñ]os\b|\bedad\b", x)))
                                for b in burbujas) if b.strip()]
        # своё «eso te lo explico en la llamada» модели — вон: одно её «Eso te lo platico en la llamada 😊» на всё
        burbujas = [b for b in (rag._drop_sentences(b, lambda x: bool(re.search(r"\bllamada\b", x, re.IGNORECASE)))
                                for b in burbujas) if b.strip() and not re.fullmatch(r"[\W_]*", b)]
        burbujas.append(EN_LLAMADA)
        out["sin_dato"] = list(out.get("sin_dato") or []) + ["edad de las mujeres: " + edad_q[0]]
    # (6) имя и почта уже есть — не просить снова; «me avisas» про звонок — слот кодом (агентство) или не идёт
    ya_contacto = bool(lead_fin.get("email")) or any(servicio.EMAIL_RE.search(m.get("text") or "")
                                                     for m in mem.get("prior") or [] if memory.autor(m) == "lead")
    if ya_contacto:
        burbujas = [b for b in (rag._drop_sentences(b, lambda x: bool(_PIDE_CONTACTO_RE.search(x))) for b in burbujas)
                    if b.strip() and not re.fullmatch(r"[\W_]*", b)]
    if any(rag._aplaza_llamada(b) for b in burbujas):
        burbujas = [b for b in (rag._drop_sentences(b, rag._aplaza_llamada) for b in burbujas) if b.strip()]
        if not cita and ruta != "evento" and not lead.get("videocall_event_id"):
            cita = await _agenda(agenda.slot_para_modelo(lead_fin, texto, agenda.HORA_MIN_LEAD))
            cita_msgs = list((cita or {}).get("messages") or [])
    # «avísame / me avisas» не про звонок — тоже не идёт (прогон 2026-10-26)
    burbujas = [b for b in (rag._drop_sentences(b, lambda x: bool(_AVISAME_RE.search(x))) for b in burbujas)
                if b.strip() and not re.fullmatch(r"[\W_]*", b)]
    # приглашение на звонок своими словами — не идёт; в агентстве вместо него её приглашение (раз в 3 ответа)
    def _invita(x: str) -> bool:
        return bool(rag._CALL_RE.search(x)) and ("?" in x or bool(rag._OFERTA_LLAMADA_RE.search(x)))
    if any(_invita(b) for b in burbujas) and not cita:
        burbujas = [b for b in (rag._drop_sentences(b, _invita) for b in burbujas) if b.strip()]
        if ruta != "evento" and not invitacion_reciente(mem) and not rag.lead_rechazo_llamada(mem) \
                and not any(x in suyos for x in (servicio.INVITACION, servicio.INVITACION_CORTA)):
            suyos.append(servicio.INVITACION if not _dijo(mem, servicio.INVITACION) else servicio.INVITACION_CORTA)
    # (8) ссылка на билет — после фото или когда лид прямо просит ссылку / как купить
    link = (settings.get("event_link") or "").strip()
    if link and not foto_lead and not _PIDE_LINK_RE.search(texto) and not rag.is_purchase(texto):
        burbujas = [b for b in (rag._drop_sentences(b, lambda x: link in x) for b in burbujas) if b.strip()]
    if "[фото" in texto:
        # фото лида: без комплиментов («¡Qué buena foto!»), коротко спасибо перед её приглашением (2026-10-26)
        burbujas = [b for b in (rag._drop_sentences(b, lambda x: bool(_FOTO_PIROPO_RE.search(x))) for b in burbujas)
                    if b.strip() and not re.fullmatch(r"[\W_]*", b)]
        if not burbujas and servicio.INVITACION in suyos + cita_msgs and not saludo:
            burbujas = [GRACIAS_FOTOS]
    if "[фото одобрено" in texto and ruta != "evento" and not saludo:
        # (3) фото лида в агентстве: «¡Gracias por las fotos! 😊» и её приглашение дословно (решение 2026-10-26)
        pregunta = has_q(re.sub(r"\[фото[^\]]*\]", " ", texto))
        resto = [b for b in (rag._drop_sentences(b, lambda x: bool(re.search(r"gracias|foto", x, re.IGNORECASE)))
                             for b in burbujas) if b.strip() and not re.fullmatch(r"[\W_]*", b)] if pregunta else []
        burbujas = [GRACIAS_FOTOS] + resto
        suyos = [x for x in suyos if x not in (servicio.FOTOS, servicio.ANKETA, servicio.INVITACION,
                                               servicio.INVITACION_CORTA) and not servicio.es_invitacion(x)]
        if not cita_msgs and not lead.get("videocall_event_id") and not invitacion_reciente(mem) \
                and not rag.lead_rechazo_llamada(mem):
            suyos.append(servicio.INVITACION if not _dijo(mem, servicio.INVITACION) else servicio.INVITACION_CORTA)
    if suyos and any(x == servicio.FOTOS for x in suyos):
        # перед её «Muchas gracias!…» — без своего спасибо и без своей просьбы о фото
        # и без своего вопроса: следующий вопрос — её просьба о фото (два вопроса подряд — анкета)
        burbujas = [b for b in (rag._drop_sentences(rag._drop_sentences(b, rag.pide_foto), lambda x: "?" in x)
                                for b in burbujas)
                    if b.strip() and not rag._GRACIAS_INI_RE.search(b) and not antirepeticion.es_reaccion_corta(b)]
    # её ответ кодом в этом ходе (длительность, зачем фото, не может на ивент) — модель ту же тему не повторяет
    if extra_codigo:
        tema = re.compile(r"minut|dura" if any("minutos" in x or x == SIN_HORARIO for x in extra_codigo) else
                          r"uso\s+interno|con\s+qui[eé]n|comparto|para\s+qu[eé]|invitar\s+mujeres" if PARA_QUE_FOTO in extra_codigo
                          else r"cada\s+mes|oportunidad|pr[oó]xim|siguiente|no\s+pasa\s+nada|avis", re.IGNORECASE)
        burbujas = [b for b in (rag._drop_sentences(b, lambda x: bool(tema.search(x))) for b in burbujas)
                    if b.strip() and not re.fullmatch(r"[\W_]*", b)]
    burbujas = limpiar_frases(burbujas, texto)
    # вопросы анкеты своими словами — вон: анкету задаёт её текст (код ниже), уже заданную — не переспрашиваем
    def _pide_datos(x: str) -> bool:
        return "?" in x and bool(antirepeticion.slots_preguntados(x) & {"age", "is_single", "profession"})
    burbujas = [b for b in (rag._drop_sentences(b, _pide_datos) for b in burbujas)
                if b.strip() and not re.fullmatch(r"[\W_]*", b)]
    # фото уже просили в последних ответах и фото нет — модель снова не просит
    if not foto_lead and any(rag.pide_foto(t) for t in rag._salientes(mem, 2)):
        burbujas = [b for b in (rag._drop_sentences(b, rag.pide_foto) for b in burbujas)
                    if b.strip() and not re.fullmatch(r"[\W_]*", b)]
    # (6) следующий шаг после ответа, когда его нет: агентство — анкета, фото, приглашение; ивент — недостающие
    # данные; интерес не ясен — её уточнение
    ruta_paso = "evento" if ruta == "evento" or (ruta != "servicio" and evento_ctx) else ruta
    if not saludo and not cita_msgs and not tiene_paso(burbujas + suyos + extra_codigo) \
            and not _DUDA_EVENTO_RE.search(texto) and not _APLAZA_RE.search(texto) \
            and not (rag.es_charla(texto) and not datos_ahora):
        suyos += [x for x in siguiente_suyo(lead_fin, mem, texto, ruta_paso, datos_ahora) if x not in suyos + codigo]

    # 6. Запрет выдумок: только найденные факты, карточка ивента, профиль, история, её тексты.
    fuentes = _fuentes_texto(fichas, context["evento_actual"], lead_fin, mem, codigo + suyos + cita_msgs + [texto])
    base = [f.get("texto") or "" for f in fichas] + [render(r_.get("contenido_es") or "", settings) or ""
                                                     for r_ in _pool(recs, ruta, texto)]
    burbujas, quitadas = sin_inventar(burbujas, fuentes, base)
    # (3) цена ивента из настроек — в любом ответе про ивент, и когда интерес ещё не определён
    burbujas, sumas = sin_suma(burbujas, settings, "evento" if evento_ctx else ruta)
    quitadas += sumas
    if quitadas:
        meta["notas"].append(f"вырезано без источника: {quitadas}")
    # повтор пузыря из последних ответов бота — не отправляем
    recientes = {antirepeticion.normalizar(t) for t in rag._salientes(mem, 3)}
    burbujas = [b for b in burbujas if antirepeticion.normalizar(b) not in recientes]
    presupuesto = max(0, rag.MAX_EMOJI_TOTAL - rag.emoji_count(list(saludo or []) + extra_codigo + suyos + cita_msgs))
    burbujas = rag.keep_emojis(burbujas, total=presupuesto)
    if saludo and burbujas:
        burbujas = [" ".join(burbujas)]          # после её приветствия — ответ одним сообщением

    sin_dato = [str(q) for q in (out.get("sin_dato") or []) if str(q).strip()] + pago_sin_respuesta + duracion_sin_dato
    if quitadas and cobertura.preguntas(texto):
        sin_dato += [q for q in cobertura.preguntas(texto) if not cobertura.cubierta(q, " ".join(burbujas))]
    mensajes = list(saludo or []) + extra_codigo + burbujas + suyos + cita_msgs
    if not mensajes:
        if not cobertura.preguntas(texto) and rag.es_charla(texto):
            return {**rag._result([]), "sin_envio": True, "rag_meta": meta}
        mensajes = [NO_SE]
        sin_dato = sin_dato or rag._preguntas_lead(texto) or [texto or "[сообщение лида]"]
    # страховка: вопрос с известной темой, на который ответ не отвечает
    for q in cobertura.preguntas(texto):
        if cobertura.temas_de(q) and not cobertura.cubierta(q, " ".join(mensajes)):
            sin_dato.append(q)
    sin_dato = [q for q in rag.unir_preguntas(sin_dato) if not cobertura.es_cortesia(q)]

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
