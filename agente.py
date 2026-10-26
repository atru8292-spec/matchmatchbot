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


def sin_inventar(bubbles: list[str], fuentes: str) -> tuple[list[str], list[str]]:
    """(пузыри, вырезанные предложения): предложения с цифрой, ссылкой, @аккаунтом, месяцем, которых нет
    в источниках, и с обещанием результата — вырезаются (решение владелицы 2026-10-26)."""
    f_low = fuentes.lower()
    f_dig = {_digitos(m) for m in _NUM_RE.findall(fuentes)}
    f_dig |= {d.lstrip("0") for d in f_dig}
    for h, _m in re.findall(r"\b(\d{1,2}):(\d\d)\b", fuentes):
        h = int(h)                          # «8:30 PM» / «20:00» — час тоже из источника: 8, 20, 800, 2000
        for x in {h, h % 12 or 12, h + 12 if h < 12 else h}:
            f_dig |= {str(x), f"{x}00"}

    def mal(s: str) -> bool:
        for n in _NUM_RE.findall(s):
            d = _digitos(n)
            if d and d not in f_dig and d.lstrip("0") not in f_dig:
                return True
        for u in rag._URL_RE.findall(s):
            if rag._norm_url(u) not in {rag._norm_url(x) for x in rag._URL_RE.findall(fuentes)}:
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
    return rag._bot_ya_dijo(mem, texto)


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
    if rid == "greeting_service":
        out = [servicio.BIENVENIDA, servicio.ANKETA]
    elif rid == "greeting_event" and rec:
        out = [b.strip() for b in rec["contenido_es"].split("\n\n") if b.strip()]
    else:
        out = rag.greeting_hola_bubbles(rec, settings)
    if foto:
        out = [rag.PHOTO_FIRST_THANKS] + out
    return out


def textos_de_paso(paso: str | None, lead: dict, mem: dict, user_text: str, ruta: str) -> list[str]:
    """Её дословные тексты по шагу модели и страховка кодом: анкета полная, фото нет — FOTOS; фото есть,
    приглашения не было — INVITACION. Каждый — один раз за диалог."""
    foto = bool(lead.get("photo_received")) or "[фото одобрено" in (user_text or "")
    evento = ruta == "evento"
    out: list[str] = []
    if paso == "servicio" and not _dijo(mem, servicio.bienvenida_tras_saludo()):
        out.append(servicio.bienvenida_tras_saludo())
        if not datos_completos(lead) and not _dijo(mem, servicio.ANKETA):
            out.append(servicio.ANKETA)
    if paso == "anketa" and not datos_completos(lead) and not _dijo(mem, servicio.ANKETA):
        out.append(servicio.ANKETA)
    if paso == "precio" and not evento and not _dijo(mem, servicio.PRECIO):
        out.append(servicio.PRECIO)
    if not evento:
        if datos_completos(lead) and not foto and not _dijo(mem, servicio.FOTOS) and (
                paso == "fotos" or bool(mem.get("datos_turno"))):
            out.append(servicio.FOTOS)
        elif datos_completos(lead) and foto and (paso == "invitacion" or "[фото одобрено" in (user_text or "")):
            if not rag.invitacion_reciente(mem) and not rag.lead_rechazo_llamada(mem):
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
    if servicio.SIN_RESPUESTA_ANYA_RE.search(t):
        return "гарантии, число знакомств, сроки или «если никто не понравится»"
    last = mem.get("ultimo_mensaje_anna") or ""
    # ответ на её анкету без вопроса («soltero, 38, trabajo en pagos de un banco», «vendo tarjetas») — это
    # профессия, а не оплата (ревью 2026-10-26)
    anketa = not has_q(t) and (cuestionario.es_compuesta(last) or last.endswith(servicio.ANKETA) or bool(
        re.search(r"\b(?:trabajo|me\s+dedico|soy|vendo)\b", t, re.IGNORECASE)))
    if anketa:
        return None
    if _CONTRATO_RE.search(t) and ruta != "evento" and not interes.pregunta_evento(t):
        return "контракт, документы, пакеты или оплата частями"
    if rag._PAGO_METODO_RE.search(sa):
        return "оплата, способ: перевод, депозит, Oxxo или рассрочка"
    en_evento = bool(rag._PAGO_EN_EVENTO_RE.search(sa))
    if rag._SILENT_TOPIC_RE.search(t) and not (en_evento and not rag._DESCUENTO_RE.search(sa)):
        return "скидка, способ оплаты или возврат (решение владелицы)"
    if ruta != "evento" and _PAGO_RE.search(t) and not en_evento and not interes.pregunta_evento(t):
        return "оплата услуги"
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
        # ссылка на билет — путь ивента, имя и «холост» известны (conv; ревью 2026-10-26)
        con_link = ruta == "evento" and bool(lead.get("name")) and lead.get("is_single") is True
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
    partes = [f.get("texto") or "" for f in fichas] + [json.dumps(card, ensure_ascii=False)]
    partes += [str(v) for v in lead.values() if isinstance(v, (str, int))]
    partes += [m.get("text") or "" for m in mem.get("prior") or []]
    partes += list(servicio.TEXTOS) + extra
    return "\n".join(partes)


def _siguiente(lead: dict, mem: dict, user_text: str, ruta: str) -> str:
    if ruta == "evento":
        return "evento: contesta lo que pregunta; datos para el boleto: nombre y si es soltero"
    return rag.siguiente_paso(lead, mem, user_text)


def suerte(meta: dict) -> dict:
    """«Ya estoy con alguien» / не холост: её «Suerte! 😍», дальше тишина, ручной режим и алерт Ане."""
    return rag._result([servicio.SUERTE], pasar_a_manual=True, needs_escalation=True, funnel_stage="nurture",
                       rag_meta={**meta, "fuentes": ["suerte"], "literal": True})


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
    precio: list[str] = []
    if ruta != "evento" and servicio.pregunta_precio(texto, "servicio" if ruta == "servicio" else ruta):
        if _dijo(mem, servicio.PRECIO):
            return rag._silent("лид второй раз спрашивает цену услуги — ответь сама",
                               kind=rag.FUERA_DE_BASE, rag_meta={**meta, "fuentes": ["precio_segunda_vez"]})
        precio = [servicio.PRECIO]
    cita = None
    if ruta != "evento" and not saludo:
        cita = await _agenda(agenda.paso(lead_turno, mem, texto, True))
        if cita is None and "\n" in texto.strip():
            # пачка: «si» и «cuanto cuesta?» — согласие на звонок не теряется из-за вопроса рядом
            ofrecida = servicio.ofrecio_llamada(mem.get("ultimo_mensaje_anna")) or rag.invitacion_reciente(mem)
            for linea in [x.strip() for x in texto.split("\n") if x.strip()]:
                if servicio.acepta_llamada(linea, ofrecida=ofrecida):
                    cita = await _agenda(agenda.paso(lead_turno, mem, linea, True))
                    break
    cita_msgs = list((cita or {}).get("messages") or [])
    codigo = list(saludo or []) + precio + cita_msgs
    pendientes = cobertura.sin_cubrir(texto, codigo)
    # без модели: её тексты уже отвечают на всё, что написал лид
    if codigo and not pendientes and not mem["datos_turno"] and "[фото" not in texto:
        extra = {k: v for k, v in (cita or {}).items() if k != "messages"}
        return {**rag._result(codigo, extracted=rag.con_datos({}, mem), **extra),
                "rag_meta": {**meta, "fuentes": ["codigo"], "literal": True}}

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
    ex_modelo = out.get("extracted") if isinstance(out.get("extracted"), dict) else {}
    extracted = rag.con_datos(ex_modelo, mem)
    lead_fin = {**lead_turno, **{k: v for k, v in extracted.items() if v not in (None, "")}}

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
                                    texto, ruta)
    suyos = [x for x in suyos if x not in codigo]      # её текст, который код уже кладёт в этот ход, — один раз
    if not cita and out.get("acepta_llamada") and ruta != "evento" and not lead.get("videocall_event_id"):
        cita = await _agenda(agenda.slot_para_modelo(lead_fin, texto, agenda.HORA_MIN_LEAD))
        cita_msgs = list((cita or {}).get("messages") or [])
    if "[фото" in texto:
        # фото лида: без комплиментов («¡Qué buena foto!»), коротко спасибо перед её приглашением (2026-10-26)
        burbujas = [b for b in (rag._drop_sentences(b, lambda x: bool(_FOTO_PIROPO_RE.search(x))) for b in burbujas)
                    if b.strip() and not re.fullmatch(r"[\W_]*", b)]
        if not burbujas and servicio.INVITACION in suyos + cita_msgs and not saludo:
            burbujas = [GRACIAS_FOTOS]
    if suyos and any(x == servicio.FOTOS for x in suyos):
        # перед её «Muchas gracias!…» — без своего спасибо и без своей просьбы о фото
        # и без своего вопроса: следующий вопрос — её просьба о фото (два вопроса подряд — анкета)
        burbujas = [b for b in (rag._drop_sentences(rag._drop_sentences(b, rag.pide_foto), lambda x: "?" in x)
                                for b in burbujas)
                    if b.strip() and not rag._GRACIAS_INI_RE.search(b) and not antirepeticion.es_reaccion_corta(b)]

    # 6. Запрет выдумок: только найденные факты, карточка ивента, профиль, история, её тексты.
    fuentes = _fuentes_texto(fichas, context["evento_actual"], lead_fin, mem, codigo + suyos + cita_msgs + [texto])
    burbujas, quitadas = sin_inventar(burbujas, fuentes)
    burbujas, sumas = sin_suma(burbujas, settings, ruta)
    quitadas += sumas
    if quitadas:
        meta["notas"].append(f"вырезано без источника: {quitadas}")
    # повтор пузыря из последних ответов бота — не отправляем
    recientes = {antirepeticion.normalizar(t) for t in rag._salientes(mem, 3)}
    burbujas = [b for b in burbujas if antirepeticion.normalizar(b) not in recientes]
    presupuesto = max(0, rag.MAX_EMOJI_TOTAL - rag.emoji_count(list(saludo or []) + suyos + cita_msgs))
    burbujas = rag.keep_emojis(burbujas, total=presupuesto)
    if saludo and burbujas:
        burbujas = [" ".join(burbujas)]          # после её приветствия — ответ одним сообщением

    sin_dato = [str(q) for q in (out.get("sin_dato") or []) if str(q).strip()]
    if quitadas and cobertura.preguntas(texto):
        sin_dato += [q for q in cobertura.preguntas(texto) if not cobertura.cubierta(q, " ".join(burbujas))]
    mensajes = list(saludo or []) + burbujas + suyos + cita_msgs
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
    result = rag._result(mensajes, extracted=extracted, rag_meta=meta, **extra)
    if sin_dato:
        result["sin_respuesta"] = sin_dato
    # 7. Видео и фото ивента — один раз.
    if interes.evento_vigente(settings):
        evento_ctx = ruta == "evento" or interes.pregunta_evento(texto)
        fecha = sender.event_token_value("event_date", settings) or ""
        if not ya.get("video_enviado") and (out.get("video_evento") or (
                evento_ctx and fecha and fecha.lower() in " ".join(burbujas).lower())):
            result["send_event_video"] = True
        if not ya.get("foto_enviada") and (out.get("foto_evento") or (evento_ctx and _DUDA_EVENTO_RE.search(texto))):
            result["send_event_photo"] = True
        await rag._attach_media_captions(result, lead)
    return result
