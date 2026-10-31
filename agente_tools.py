"""Режим agency_mode='agent' (решение владелицы 2026-10-31): агент как в n8n.

Модель (gpt-4.1) сама читает переписку и решает, что ответить и что сделать, вызывая инструменты (function calling):
buscar_info, texto_anya, guardar_dato, horarios_libres, reservar, enviar_link, llamar_a_anya. Инструкция —
anna_prompt_agente_tools.md (свод docs/ANNA_RULES.md одной инструкцией).

Код ничего не пишет за модель: не приклеивает фраз, не вырезает куски, не подставляет шаблоны. Он только:
- до модели — как в режиме model (agente.py): первое приветствие дословно, возврат (её фраза и ручной режим), тишина
  после оплаты, сценарии-блоки, опасные темы, «ya estoy con alguien», низкооплачиваемая профессия, повтор вопросов,
  второй вопрос о цене услуги — тишина и алерт;
- проверяет действия в инструментах (reservar: анкета и фото или соцсеть, слот свободен, лид ясно согласился);
- проверяет готовый ответ: выдуманные цифры, даты, ссылки и @аккаунты бота (данные лида — источник), плейсхолдеры,
  обещание времени или записи без успешного reservar, утверждения без опоры на buscar_info или её текст, повтор своего
  ответа из последних 3 ходов, искажённый текст Ани, разговор о системе. Не прошло — модель получает причину и
  переписывает (до MAX_REESCRITURAS раз), не вышло — тишина и Аня.
После ответа — фильтры по данным (не холост — её «Suerte! 😍», возраст вне рамок — её сценарий, низкий доход — тишина).
Старый режим agency_mode='model' (agente.py) не меняется: откат — ключом.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta
from pathlib import Path

import agenda
import agente
import ai
import ai_conversation as rag
import antirepeticion
import booking
import interes
import knowledge
import memory
import servicio

logger = logging.getLogger(__name__)

PROMPT_PATH = Path(__file__).resolve().parent / "anna_prompt_agente_tools.md"
MAX_PASOS = 8                  # вызовов модели с инструментами за ход (без переписываний)
MAX_REESCRITURAS = 2           # переписать ответ после проверки
MAX_BURBUJAS = 5
HISTORIAL = 40

# её тексты дословно (servicio.py, agente.py, agenda.py — решения владелицы); список — несколько пузырей
def _textos() -> dict[str, list[str]]:
    return {
        "bienvenida": [servicio.bienvenida_tras_saludo()],
        "anketa": [servicio.ANKETA],
        "anketa_evento": ["Platicame de ti - como te llamas, eres soltero? tu edad? a que te dedicas?"],
        "fotos": [servicio.FOTOS],
        "cuantas_fotos": [servicio.CUANTAS_FOTOS],
        "para_que_foto": [servicio.PARA_QUE_FOTO],
        "para_que_foto_evento": ["es para uso interno, para conocer a cada asistente del evento"],
        "invitacion": [servicio.INVITACION],
        "invitacion_corta": [servicio.INVITACION_CORTA],
        "invitacion_evento": [agenda.INVITA_EVENTO],
        "invitacion_precio": [agente.INVITA_PRECIO],
        "para_que_llamada": list(servicio.PARA_QUE_LLAMADA),
        "como_funciona": list(servicio.COMO_FUNCIONA),
        "precio": [servicio.PRECIO],
        "caro": [servicio.CARO],
        "catalogo": [servicio.CATALOGO],
        "no_puede_evento": [agente.NO_PUEDE_EVENTO],
        "fuera_ciudad": [servicio.FUERA_SIN_CIUDAD],
        "extranjeros": ["Claro, también ayudamos a hombres de otros países 😊"],
        "nombre_email": [servicio.NOMBRE_EMAIL],
        "suerte": [servicio.SUERTE],
        "pregunta_preferencia": [interes.PREGUNTA_PREFERENCIA],
        "duracion_cual": [agente.DURACION_CUAL],
        "link_luego": [agenda.LINK_LUEGO],
    }


def _f(nombre: str, desc: str, props: dict | None = None, req: list[str] | None = None) -> dict:
    return {"type": "function", "function": {"name": nombre, "description": desc, "parameters": {
        "type": "object", "properties": props or {}, "required": req or []}}}


TOOLS = [
    _f("buscar_info", "Busca hechos en la base de Match Match (agencia, evento, mujeres, políticas, frases de Anna).",
       {"pregunta": {"type": "string"}}, ["pregunta"]),
    _f("texto_anya", "Texto de Anna palabra por palabra para un paso. Nombres: " + ", ".join(sorted(_textos())) +
       ", precio_evento, boleto.", {"nombre": {"type": "string"}}, ["nombre"]),
    _f("guardar_dato", "Guarda un dato que el cliente te dio.",
       {"campo": {"type": "string", "enum": ["soltero", "edad", "profesion", "nombre", "email", "instagram",
                                             "preferencia_horario"]},
        "valor": {"type": "string", "description": "soltero: si/no; edad: número; lo demás tal cual"}},
       ["campo", "valor"]),
    _f("horarios_libres", "Horas libres reales para la llamada según lo que él quiere.",
       {"dia": {"type": "string", "description": "YYYY-MM-DD o vacío"},
        "desde_hora": {"type": "integer", "description": "hora 0-23 en SU zona, o vacío"},
        "hasta_hora": {"type": "integer"},
        "zona": {"type": "string", "description": "zona IANA si dio la hora de otro lugar (America/Tijuana…), o vacío"},
        "tipo": {"type": "string", "enum": ["agencia", "evento"]}}),
    _f("reservar", "Agenda la llamada en un slot (ISO que devolvió horarios_libres o la hora exacta que él dijo).",
       {"slot": {"type": "string"}, "tipo": {"type": "string", "enum": ["agencia", "evento"]}}, ["slot"]),
    _f("enviar_link", "Después de que te dio su email: lo invita a la llamada y devuelve los datos para mandarle."),
    _f("llamar_a_anya", "Silencio: Anna contesta ella (temas delicados o sin respuesta posible).",
       {"motivo": {"type": "string"}}, ["motivo"]),
]


class Turno:
    """Что модель сделала в этом ходе инструментами."""

    def __init__(self, lead: dict, mem: dict, texto: str, ruta: str, settings: dict, recs: list[dict], cost):
        self.lead, self.mem, self.texto, self.ruta, self.settings, self.recs, self.cost = \
            lead, mem, texto, ruta, settings, recs, cost
        self.fichas: list[dict] = []
        self.suyos: list[str] = []            # её тексты, выданные модели
        self.datos: dict = {}
        self.red: str | None = None
        self.preferencia: str | None = None
        self.slots: list[datetime] = []
        self.textos_slot: list[str] = []
        self.reserva: dict | None = None      # agenda-информация успешной записи
        self.reserva_extra: dict = {}
        self.link: dict | None = None
        self.silencio: str | None = None
        self.consultas: list[str] = []
        self.saludo: list[str] = []
        self.registro: list[dict] = []        # вызовы инструментов и их ответы — для самопроверки
        self.revisiones = 0
        self.reescrituras = 0
        self.problemas: list[tuple[str, str]] = []
        self.variantes: list[tuple[int, dict]] = []

    # ── инструменты ──
    async def buscar_info(self, pregunta: str = "") -> dict:
        self.consultas.append(pregunta)
        if not pregunta.strip():
            return {"fichas": [], "nota": "Pregunta vacía."}
        fichas = await agente.buscar(pregunta, agente._pool(self.recs, self.ruta, self.texto), self.settings, self.cost)
        self.fichas += fichas
        return {"fichas": fichas} if fichas else {"fichas": [], "nota": "No hay ficha para esto: no lo inventes."}

    async def texto_anya(self, nombre: str = "") -> dict:
        n = (nombre or "").strip().lower()
        if n == "precio_evento":
            t = agente.render(agente.PRECIO_EVENTO, self.settings)
            out = [t] if t and interes.evento_vigente(self.settings) else []
        elif n == "boleto":
            out = [agente.render(x, self.settings) or "" for x in agente.boleto_textos(self.settings)]
            out = [x for x in out if x]
        else:
            out = _textos().get(n, [])
        if not out:
            return {"error": f"No existe el texto «{nombre}». Nombres: {', '.join(sorted(_textos()))}, precio_evento, boleto."}
        no = self._paso_no_toca(n, out)
        if no:
            return {"error": no}
        self.suyos += out
        return {"textos": out, "nota": "Ponlos tal cual, cada uno como mensaje aparte."}

    def _paso_no_toca(self, n: str, textos: list[str]) -> str | None:
        """Её текст шага — когда шаг наступил (проверка действия, решение владелицы 2026-10-31): FOTOS — когда данные
        есть, а фото нет; приглашение — после данных и фото; анкета — пока данных нет; «nombre_email» — после записи.
        Тот же текст в последних трёх ответах — не повторять."""
        # только то, что он точно сказал (профиль и guardar_dato): эвристика «ответ после вопроса» принимала «soltero» за
        # профессию (её переписка, ход 4)
        lead = self._lead_q()
        datos_faltan = [agente.NOMBRE_FALTA[k] for k in agente.faltan_datos(lead)]
        foto = bool(lead.get("photo_received"))
        if n == "fotos" and datos_faltan:
            return "Todavía no: primero faltan sus datos (" + ", ".join(datos_faltan) + "). Pídelos tú, corto."
        if n == "fotos" and foto:
            return "Ya tienes sus fotos (o su Instagram)."
        if n in ("invitacion", "invitacion_corta", "invitacion_evento") and agenda.falta_calificacion(lead):
            return "Todavía no lo invites: primero faltan " + ", ".join(
                agente.NOMBRE_FALTA[k] for k in agenda.falta_calificacion(lead)) + "."
        if n in ("invitacion", "invitacion_corta") and agente.quiso_llamada(self.mem, self.texto):
            return "Él ya pidió la llamada: no lo invites, ofrécele una hora de horarios_libres."
        if n in ("anketa", "anketa_evento") and not datos_faltan:
            return "Ya tienes sus datos: no se los pidas."
        if n == "suerte" and not (self.datos.get("is_single") is False or lead.get("is_single") is False):
            return "«Suerte!» es solo cuando no está soltero o ya sale con alguien."
        if n == "nombre_email" and not (self.reserva or lead.get("videocall_event_id")):
            return "Primero agenda la llamada (reservar)."
        recientes = antirepeticion.normalizar(agente.turno_bot(self.mem, 3))
        if all(antirepeticion.normalizar(x) in recientes for x in textos):
            return "Ya lo mandaste hace poco: no lo repitas. Dilo de otra forma o contesta otra cosa."
        return None

    async def guardar_dato(self, campo: str = "", valor: str = "") -> dict:
        v = str(valor or "").strip()
        if campo == "soltero":
            self.datos["is_single"] = not re.match(r"^\W*no\b", v, re.IGNORECASE) and v.lower() not in ("false", "0")
        elif campo == "edad":
            m = re.search(r"\d{2}", v)
            if not m:
                return {"error": "La edad debe ser un número."}
            self.datos["age"] = int(m.group(0))
        elif campo == "profesion" and v:
            self.datos["profession"] = v
        elif campo == "nombre" and v:
            self.datos["name"] = v
        elif campo == "email":
            m = servicio.EMAIL_RE.search(v)
            if not m:
                return {"error": "No parece un email."}
            self.datos["email"] = m.group(0)
        elif campo == "instagram":
            # только настоящий ник или ссылка, которые он прислал (не «pendiente», не «foto»)
            red = agente.red_social(v if v.startswith(("@", "http", "instagram", "www")) else "@" + v) \
                if re.fullmatch(r"@?[A-Za-z0-9_.]{3,30}|(?:https?://)?(?:www\.)?\S+\.com/\S+", v) else None
            if not red or v.lower().strip("@") in ("pendiente", "foto", "fotos", "instagram", "si", "no") \
                    or not (red in self.texto or red.lstrip("@") in self.texto):
                return {"error": "Guarda solo el @ o el link que él mandó en este mensaje."}
            self.red = red
            self.datos["photo_received"] = True
        elif campo == "preferencia_horario" and v:
            self.preferencia = v
        else:
            return {"error": "Campo o valor no válido."}
        return {"ok": True}

    def _lead_q(self) -> dict:
        lead = {**self.lead, **{k: v for k, v in self.datos.items() if k != "email"}}
        if self.datos.get("email"):
            lead["email"] = self.datos["email"]
        return lead

    def tipo(self, pedido: str | None = None) -> str:
        if pedido in ("agencia", "evento"):
            return pedido
        return agente.tipo_llamada(self.ruta, self.mem)

    async def horarios_libres(self, dia: str = "", desde_hora=None, hasta_hora=None, zona: str = "",
                              tipo: str = "") -> dict:
        tipo = self.tipo(tipo)
        falta = agenda.falta_calificacion(self._lead_q())
        if falta:
            return {"error": "Todavía no hay horas: primero faltan " + ", ".join(agente.NOMBRE_FALTA[k] for k in falta) +
                    ". Pídelo tú («¡Claro! Para eso platícame un poco de ti…» o sus fotos)."}
        now = agenda.ahora()
        try:
            tz = agenda.ZoneInfo(zona) if zona else agenda.CDMX
        except Exception:
            tz = agenda.CDMX
        dia_dt = None
        if dia:
            try:
                d = datetime.strptime(dia[:10], "%Y-%m-%d")
                dia_dt = d.replace(tzinfo=agenda.CDMX)
            except ValueError:
                dia_dt = None
        h1 = h2 = None
        if isinstance(desde_hora, int) or (isinstance(desde_hora, str) and str(desde_hora).isdigit()):
            base = (dia_dt or now).astimezone(tz).replace(hour=int(desde_hora), minute=0, second=0, microsecond=0)
            h1 = base.astimezone(agenda.CDMX).hour
            fin = int(hasta_hora) if str(hasta_hora or "").isdigit() else int(desde_hora) + 1
            h2 = base.replace(hour=min(23, fin)).astimezone(agenda.CDMX).hour or 24
        schedules, _ = await agenda.horarios(tipo)
        dur = timedelta(minutes=booking.EVENTO_MIN) if tipo == "evento" else booking.DURATION
        franja = (dia_dt, h1, h2) if (dia_dt or h1 is not None) else None
        slots: list[datetime] = []
        desde = now
        en_pedido = True
        for _ in range(3):
            s = await agenda.proximo_slot(desde, now, None, franja, agenda.gcal.is_configured(), schedules,
                                          agenda.HORA_MIN_LEAD, dur)
            if s is None:
                break
            if franja and not ((dia_dt is None or s.date() == dia_dt.date())
                               and (h1 is None or h1 <= s.hour < (h2 or 24))):
                en_pedido = False if not slots else en_pedido
            slots.append(s)
            desde = s + timedelta(hours=1)
        self.slots += slots
        horario = agenda.horas_lead(booking._hours_text(schedules, now), agenda.HORA_MIN_LEAD)
        textos = [agenda.oferta_texto(s, tipo) for s in slots]
        self.textos_slot += textos + [f"Atiendo videollamadas de {horario}, hora de Ciudad de México"]
        return {"slots": [{"slot": s.isoformat(), "texto_oferta": t} for s, t in zip(slots, textos)],
                "en_lo_que_pidio": en_pedido if franja else None, "horario_atencion": f"{horario}, hora de Ciudad de México",
                "tipo": tipo}

    async def reservar(self, slot: str = "", tipo: str = "") -> dict:
        tipo = self.tipo(tipo)
        lead_q = self._lead_q()
        falta = agenda.falta_calificacion(lead_q)
        if falta:
            return {"ok": False, "razon": "Todavía faltan: " + ", ".join(agente.NOMBRE_FALTA[k] for k in falta) +
                    ". Dile que sí y que antes necesitas eso («¡Claro! Para eso platícame un poco de ti…»)."}
        if falta == []:
            return {"ok": False, "razon": "No cumple los requisitos; llama a llamar_a_anya."}
        dt = booking.parse_proposed(slot)
        if dt is None:
            return {"ok": False, "razon": "Slot no válido: usa uno de horarios_libres."}
        if not self._consintio(dt):
            return {"ok": False, "razon": "Él todavía no dijo que sí a esta hora: ofrécesela y espera su sí."}
        now = agenda.ahora()
        res = await booking.resolve_and_book(lead_q, dt.isoformat(), now, tipo=tipo)
        if res.outcome not in (booking.Outcome.BOOKED, booking.Outcome.RESCHEDULED, booking.Outcome.SAME):
            hours = agenda.horas_lead(res.hours_text, agenda.HORA_MIN_LEAD) if res.hours_text else None
            razon = {"out_of_hours": f"Fuera de horario. Atiendes de {hours}, hora de Ciudad de México.",
                     "busy": "Esa hora ya está ocupada: ofrécele otra de horarios_libres.",
                     "past": "Esa hora ya pasó.", "error": "No se pudo agendar: llama a llamar_a_anya."}
            return {"ok": False, "razon": razon.get(res.outcome.value, f"No se pudo ({res.outcome.value}).")}
        self.reserva = {"paso": res.outcome.value, "when": res.when.isoformat() if res.when else None,
                        "assignee": res.assignee, "tipo": tipo}
        self.reserva_extra = {"meet_link": res.meet_link, "event_id": res.event_id}
        conf = booking.message_for(res, con_link=False)
        self.suyos.append(conf)
        return {"ok": True, "texto_confirmacion": conf,
                "siguiente": "nombre_email" if not lead_q.get("email") else "enviar_link"}

    def _consintio(self, dt: datetime) -> bool:
        """Ясное «да»: он сам назвал это время, или бот предложил его в прошлом ответе и он согласился."""
        now = agenda.ahora()
        t = self.texto or ""
        tipo_t, dt_t = agenda.interpretar(t, now)
        if tipo_t == "exacta" and dt_t and abs((dt_t - dt).total_seconds()) < 60 and not agenda._RECHAZO_RE.search(t):
            return True
        last = self.mem.get("ultimo_mensaje_anna") or ""
        oferta = agenda.ofrecido(last, now)
        if oferta is None:
            # время, предложенное своими словами («¿Te va bien el lunes 26 de octubre a las 11:00 AM?»)
            tipo_o, oferta = agenda.interpretar(last, now)
            oferta = oferta if tipo_o == "exacta" else None
        return bool(oferta and abs((oferta - dt).total_seconds()) < 60 and agenda.consentimiento_claro(t))

    async def enviar_link(self) -> dict:
        lead = self._lead_q()
        email = lead.get("email")
        event_id = self.reserva_extra.get("event_id") or lead.get("videocall_event_id")
        if not event_id:
            return {"ok": False, "razon": "Todavía no hay llamada agendada."}
        if not email:
            return {"ok": False, "razon": "Falta su email: pídeselo (nombre_email)."}
        extra = lead.get("extra_data") if isinstance(lead.get("extra_data"), dict) else {}
        meet = self.reserva_extra.get("meet_link") or extra.get("videocall_meet")
        when = datetime.fromisoformat(self.reserva["when"]) if self.reserva and self.reserva.get("when") else \
            lead.get("videocall_at")
        evento = (self.reserva or {}).get("tipo") == "evento" or agente.tipo_llamada(self.ruta, self.mem) == "evento"
        if meet and isinstance(when, datetime):
            titulo = booking.titulo_evento(lead.get("name"), evento, lead.get("phone"))
            await agenda.invitar_lead(event_id, email, lead.get("phone"), booking.calendario_de(lead), titulo)
            texto = agenda.datos_llamada_texto(when, meet)
        else:
            texto = agenda.LINK_LUEGO
        self.link = {"nombre": lead.get("name"), "email": email, "meet": meet, "evento": evento}
        self.suyos.append(texto)
        return {"ok": True, "texto": texto, "nota": "Mándalo tal cual. Nada más."}

    async def llamar_a_anya(self, motivo: str = "") -> dict:
        self.silencio = motivo or "el agente pidió que Anna conteste"
        return {"ok": True, "nota": "Anna contesta. Responde con bubbles vacío."}


# ───────────────────────── состояние лида и контекст ─────────────────────────

def estado(lead: dict, mem: dict, texto: str, ruta: str) -> dict:
    calif = memory.calificacion(lead, mem.get("ya_hecho") or {}, texto, mem.get("ultimo_mensaje_anna"))
    tenemos = calif.get("tenemos") or {}
    foto = bool(lead.get("photo_received"))
    sabemos: dict = {}
    for k, nombre in (("name", "nombre"), ("age", "edad"), ("profession", "a_que_se_dedica"), ("email", "email")):
        if lead.get(k):
            sabemos[nombre] = lead[k]
        elif tenemos.get(k):
            sabemos[nombre] = "ya lo dijo (ver historial)"
    if lead.get("is_single") is True or tenemos.get("is_single"):
        sabemos["soltero"] = "sí"
    sabemos["fotos_o_instagram"] = "sí" if foto else "no"
    falta = [n for k, n in (("is_single", "si es soltero"), ("age", "edad"), ("profession", "a qué se dedica"))
             if not (lead.get(k) if k != "is_single" else lead.get("is_single") is True) and not tenemos.get(k)]
    if not foto:
        falta.append("fotos (o su Instagram)")
    reserva = agenda.reservado(lead, agenda.ahora())
    oferta = agenda.ofrecido(mem.get("ultimo_mensaje_anna") or "", agenda.ahora())
    pref = (lead.get("rag_estado") or {}).get("preferencia_horario") if isinstance(lead.get("rag_estado"), dict) else None
    return {"rama": {"evento": "evento", "servicio": "agencia"}.get(ruta, "sin_definir"), "sabemos": sabemos,
            "falta": falta, "llamada_agendada": reserva.isoformat() if reserva else None,
            "ya_pidio_la_llamada": agente.quiso_llamada(mem, texto),
            # твоя последняя предложенная хора и его «да» — тогда reservar(slot)
            "hora_que_le_ofreciste": oferta.isoformat() if oferta else None,
            "dijo_que_si_a_esa_hora": bool(oferta) and agenda.consentimiento_claro(texto),
            "preferencia_horario": pref}


def _textos_enviados(mem: dict) -> list[str]:
    out = []
    salientes = rag._salientes(mem)
    for n, ts in _textos().items():
        if any(antirepeticion.normalizar(t)[:60] in antirepeticion.normalizar(s) for t in ts for s in salientes if t):
            out.append(n)
    return out


RECIENTES = 20                 # последние сообщения целиком; раньше — пересказ (раз в 10 сообщений)
RESUMEN_CADA = 10


async def historial_y_resumen(lead: dict, mem: dict, texto: str, cost) -> tuple[list[dict], str | None, dict | None]:
    """(последние 20 сообщений целиком и ещё не пересказанные, пересказ более ранних, новое rag_estado или None).
    Пересказ делает gpt-4.1-mini, обновляется раз в 10 сообщений (экономия, решение владелицы 2026-10-31)."""
    viejo = agente.HISTORIAL
    agente.HISTORIAL = 10_000                # вся переписка (agente._historial режет до 20)
    try:
        todo = agente._historial(mem, texto)
    finally:
        agente.HISTORIAL = viejo
    if len(todo) <= RECIENTES:
        return todo, None, None
    antes, recientes = todo[:-RECIENTES], todo[-RECIENTES:]
    n = len(antes) // RESUMEN_CADA * RESUMEN_CADA
    estado_prev = lead.get("rag_estado") if isinstance(lead.get("rag_estado"), dict) else {}
    guardado = estado_prev.get("resumen") if isinstance(estado_prev.get("resumen"), dict) else {}
    nuevo = None
    if n and guardado.get("n") == n:
        resumen = guardado.get("texto")
    elif n:
        try:
            r = await rag._chat(MODELO_REVISION, "Resume en español, en 5 a 8 líneas, esta conversación de Anna (agencia "
                                "de matchmaking) con un cliente: qué preguntó, qué datos dio, qué se le contestó, qué "
                                "textos y pasos ya se mandaron. Solo hechos. JSON: {\"resumen\": \"...\"}",
                                {"conversacion": antes[:n]}, cost, max_tokens=300, temperature=0, retries=1)
            resumen = str((r or {}).get("resumen") or "")
        except Exception:
            logger.exception("agent: пересказ истории не получился — без него")
            resumen = guardado.get("texto")
        if resumen:
            nuevo = {**estado_prev, "resumen": {"n": n, "texto": resumen}}
    else:
        resumen = None
    return antes[n:] + recientes, resumen, nuevo


def contexto(lead, mem, texto, ruta, settings, saludo, historial=None, resumen=None) -> dict:
    return {
        "mensaje_del_cliente": (texto or "").replace("[фото одобрено]", "[foto recibida]"),
        "resumen_anterior": resumen,
        "historial": historial if historial is not None else agente._historial(mem, texto)[-HISTORIAL:],
        "estado_lead": estado(lead, mem, texto, ruta),
        "evento_actual": agente._evento(settings, lead, ruta),
        "textos_de_anna_ya_enviados": _textos_enviados(mem),
        "saludo_ya_enviado_en_este_turno": saludo or [],
        "ahora_cdmx": agenda.ahora().strftime("%A %Y-%m-%d %H:%M"),
    }


# ───────────────────────── проверка готового ответа ─────────────────────────

_PLACEHOLDER_RE = re.compile(r"\[[^\]\s][^\]]{1,40}\]|\{[^}]{1,40}\}|\bXX+\b|<[a-z_]+>")


def _fuentes(t: Turno, card: dict) -> tuple[str, list[str]]:
    """Источники ответа: найденные факты, её тексты (выданные и все), выдача инструментов, карточка ивента, история
    переписки (и данные лида — его ник и почта не «выдумка»)."""
    fichas = [f.get("texto") or "" for f in t.fichas]
    extra = list(t.suyos) + list(t.textos_slot) + [str(v) for v in (t.datos or {}).values()]
    if t.reserva:
        extra.append(booking.fmt_es(datetime.fromisoformat(t.reserva["when"])) if t.reserva.get("when") else "")
    texto = agente._fuentes_texto([], card, t._lead_q(), t.mem, extra + [t.texto])
    return texto, fichas


def revisar(t: Turno, burbujas: list[str], card: dict) -> list[str]:
    """Жёсткая защита кодом — то, что нельзя доверить модели (решение владелицы 2026-10-31): цифры, цены, даты, ссылки
    и @аккаунты не из инструментов, её текстов, карточки и переписки (данные лида — источник); плейсхолдеры; запись и
    время только через reservar и horarios_libres; её тексты дословно и не раньше времени; разговор о системе.
    Всё остальное (ответил ли, понял ли, повтор, тон, шаг) — самопроверка моделью (autoexamen)."""
    notas: list[str] = []
    fuentes, fichas = _fuentes(t, card)
    _, inv = agente.sin_inventar(burbujas, fuentes, fichas)
    if inv:
        notas.append(f"Estas frases tienen cifras, fechas, links o cuentas que no salen de ninguna fuente: {inv}.")
    ph = [b for b in burbujas if _PLACEHOLDER_RE.search(b)]
    if ph:
        notas.append(f"Hay marcadores sin llenar: {ph}.")
    if not t.reserva:
        prom = [x for b in burbujas for x in (rag._sentences(b) or [b]) if _promete(x, t) and not _es_oferta(x, t)]
        if prom:
            notas.append(f"Prometes hora o cita sin reservar: {prom}. La hora sale de horarios_libres y la cita solo "
                         "existe si reservar dijo que sí.")
    suyos_all = [x for ts in _textos().values() for x in ts] + t.suyos
    torcidos = [b for b in burbujas if b not in suyos_all and any(_casi(b, s_) for s_ in suyos_all)]
    if torcidos:
        notas.append(f"Estos mensajes parecen un texto de Anna cambiado: {torcidos}. Ponlo exactamente como lo da "
                     "texto_anya o escríbelo con tus palabras.")
    # её текст шага прямо в ответе, без texto_anya (скопирован из истории) — те же правила шага
    for b in burbujas:
        for n, ts in _textos().items():
            if b in ts and b not in t.suyos:
                no = t._paso_no_toca(n, [b])
                if no:
                    notas.append(f"«{b[:60]}»: {no}")
    sis = [b for b in burbujas if agente._SISTEMA_RE.search(b)]
    if sis:
        notas.append(f"No hables del sistema ni de bots: {sis}.")
    return notas


# ───────────────────────── самопроверка моделью (как Аня перед отправкой) ─────────────────────────

import os
MODELO_REVISION = os.environ.get("AGENT_REVISION_MODEL", "gpt-4.1-mini")
REVISION_PROMPT = """Eres Anna, fundadora de Match Match Agency (matchmaking boutique en CDMX), y revisas el borrador de
tu respuesta por WhatsApp antes de mandarla a un cliente (siempre hombre). Te doy la conversación, lo que sabes de él,
lo que devolvieron las herramientas (fichas de la base, horas libres, reservas, tus textos fijos) y el borrador.
Revisa solo esto:
1. ¿Contesta todo lo que preguntó o dijo en su último mensaje, y entendió lo que quiso decir? («¿qué?», «¿cómo?»
   = no te entendió: hay que explicarlo de otra forma, no repetir).
2. ¿Repite algo que ya dijo antes en la conversación (por el sentido, no por las palabras), o le pregunta algo que él
   ya contestó?
3. ¿Afirma algo de la agencia, el evento, las mujeres, precios, religión, registro, pagos, resultados o fechas que NO
   esté en las herramientas, en los textos fijos de Anna ni en la conversación?
4. ¿El paso hacia adelante es oportuno y suave? Las fotos se piden solo cuando ya dijo si es soltero, su edad y a qué
   se dedica; una hora solo después de sus datos y fotos (o su Instagram); sin presión; si él quiere saber más, basta
   con contestar.
5. ¿Suena como Anna en el chat? Corto, cálido, simple, español mexicano neutro, de tú, sin frases de oficina
   («me falta saber», «para avanzar», «quedo atenta», «cualquier duda»), sin halagos, máximo 2 emojis, máximo una
   pregunta, 1 a 3 mensajes (más solo si va un texto fijo de Anna).
Los textos fijos de Anna (vienen en «textos_fijos») están bien tal cual: no los critiques por su ortografía o estilo.
Marca solo problemas claros que el cliente notaría o que rompen estas reglas. No pidas añadir temas nuevos (el evento,
más horarios, más detalles) ni cambiar lo que ya está bien: ofrecer una sola hora está bien. Si está bien, ok.
Responde solo JSON:
{"ok": true} o {"ok": false, "problemas": [{"tipo": "no_contesta|repite|inventa|paso_temprano|tono",
"problema": "...", "como_arreglar": "..."}]}"""
# переписываем только из-за серьёзного (экономия и качество: замечания о стиле от mini часто спорные)
GRAVES = {"no_contesta", "repite", "inventa", "paso_temprano"}


def _sin_revision(t: Turno, burbujas: list[str]) -> bool:
    """Самопроверку пропускаем (экономия): в ответе только её тексты, данные звонка из enviar_link или короткая
    реакция без утверждений и вопросов."""
    suyos = set(t.suyos) | {x for ts in _textos().values() for x in ts}
    def corta(b: str) -> bool:
        return "?" not in b and "¿" not in b and not re.search(r"\d", b) and len(re.findall(r"\w+", b)) <= 4
    return all(b in suyos or corta(b) for b in burbujas)


async def autoexamen(t: Turno, ctx: dict, burbujas: list[str]) -> list[str]:
    """Проверка черновика gpt-4.1-mini. Сбой проверки — черновик считается хорошим (не тишина)."""
    datos = {"conversacion": ctx.get("historial"), "resumen_anterior": ctx.get("resumen_anterior"),
             "ultimo_mensaje_del_cliente": ctx.get("mensaje_del_cliente"), "lo_que_sabes_de_el": ctx.get("estado_lead"),
             "herramientas": t.registro[-12:], "textos_fijos": list(dict.fromkeys(t.suyos)),
             "evento_actual": ctx.get("evento_actual"), "borrador": burbujas}
    t.revisiones += 1
    try:
        res = await rag._chat(MODELO_REVISION, REVISION_PROMPT, datos, t.cost, max_tokens=400, temperature=0, retries=1)
    except Exception:
        logger.exception("agent: самопроверка упала — черновик идёт как есть")
        return []
    if not isinstance(res, dict) or res.get("ok") is True or res.get("ok") is None and not res.get("problemas"):
        return []
    out = []
    for p_ in res.get("problemas") or []:
        if isinstance(p_, dict) and str(p_.get("tipo") or "").strip() in GRAVES:
            out.append(f"{p_.get('problema', '')} → {p_.get('como_arreglar', '')}".strip(" →"))
        elif isinstance(p_, dict):
            t.notas_tono = getattr(t, "notas_tono", []) + [str(p_.get("problema") or "")]
    return out


_COMPROMISO_RE = re.compile(r"\bagend(?:o|amos|ado|ada|ar[eé]|aremos)\b|\bte\s+(?:anoto|apunto|registro|aparto|reservo)\b|"
                            r"\bte\s+(?:aviso|confirmo|digo|paso)\s+(?:la\s+)?hora\b|\bla\s+hora\s+te\s+la\b|"
                            r"\b(?:te|le)\s+(?:marco|llamo)\b|\bnos\s+vemos\s+el\b|"
                            r"(?:llamada|hora|horario|opci[oó]n|link).{0,40}\bte\s+(?:aviso|escribo|mando)\b|"
                            r"\bte\s+(?:aviso|escribo)\b.{0,40}(?:llamada|hora|horario)|"
                            r"\b(?:ya\s+)?(?:est[aá]|queda|qued[oó])\s+(?:agendad|confirmad|apartad|reservad)", re.IGNORECASE)
_HECHO_RE = re.compile(r"\b(?:ya\s+)?(?:est[aá]|queda|qued[oó])\s+(?:agendad|confirmad|apartad|reservad)|"
                       r"\bte\s+confirmo\s+la\s+(?:llamada|videollamada)|\bnos\s+vemos\s+el\b", re.IGNORECASE)


def _promete(x: str, t: "Turno | None" = None) -> bool:
    """Обещание записи или часа без reservar. Вопрос-предложение часа («¿Te queda el lunes a las 11?», «¿Qué día te
    queda mejor?») — не обещание. Квалифицированному лиду, которому уже предлагали время, «y te aparto la llamada» —
    можно; нельзя только сказать, что записан."""
    calificado = t is not None and agenda.falta_calificacion(t._lead_q()) is None and bool(
        t.slots or agenda.ofrecido(t.mem.get("ultimo_mensaje_anna") or "", agenda.ahora()))
    if calificado:
        return bool(_HECHO_RE.search(x))
    if _COMPROMISO_RE.search(x):
        return True
    return "?" not in x and agente.promete_llamada(x)


def _es_oferta(x: str, t: Turno) -> bool:
    """Предложение часа из horarios_libres (её «Estás disponible…» или своими словами с тем же днём и часом)."""
    nx = antirepeticion.normalizar(x)
    for s, txt in zip(t.slots, t.textos_slot):
        if antirepeticion.normalizar(txt)[:40] in nx:
            return True
        hora = booking._fmt_hour12(s.hour, s.minute)            # «11am»
        h12 = str(s.hour % 12 or 12)
        if str(s.day) in nx and (hora[:-2] in nx or h12 in nx):
            return True
    return False


def _casi(b: str, s: str) -> bool:
    import difflib
    nb, ns = antirepeticion.normalizar(b), antirepeticion.normalizar(s)
    return len(ns) > 25 and nb != ns and difflib.SequenceMatcher(None, nb, ns).ratio() >= 0.8


# ───────────────────────── разговор с инструментами ─────────────────────────

async def conversar(t: Turno, ctx: dict) -> dict:
    messages = [{"role": "system", "content": PROMPT_PATH.read_text(encoding="utf-8")},
                {"role": "user", "content": json.dumps(ctx, ensure_ascii=False, default=str)}]
    card = ctx["evento_actual"]
    out: dict = {}
    reescrituras = 0
    pasos = 0
    while True:
        msg = await agente._llamar_robusto(messages, TOOLS if pasos < MAX_PASOS else None, t.cost)
        pasos += 1
        calls = msg.get("tool_calls") or []
        if calls:
            messages.append({"role": "assistant", "content": msg.get("content"), "tool_calls": calls})
            for c in calls:
                nombre = c["function"].get("name")
                try:
                    args = json.loads(c["function"].get("arguments") or "{}")
                except (ValueError, TypeError):
                    args = {}
                fn = getattr(t, nombre, None) if nombre in {x["function"]["name"] for x in TOOLS} else None
                try:
                    res = await fn(**args) if fn else {"error": f"No existe la herramienta {nombre}."}
                except TypeError:
                    res = {"error": "Argumentos no válidos."}
                logger.info("agent [%s]: %s(%s) → %s", t.lead.get("phone"), nombre, args,
                            json.dumps(res, ensure_ascii=False, default=str)[:200])
                t.registro.append({"herramienta": nombre, "argumentos": args, "resultado": res})
                messages.append({"role": "tool", "tool_call_id": c.get("id"),
                                 "content": json.dumps(res, ensure_ascii=False, default=str)})
            if t.silencio:
                return {"bubbles": []}
            continue
        out = agente._json(msg)
        if out is None:
            if pasos > MAX_PASOS + MAX_REESCRITURAS + 1:
                raise rag.TechFailure("модель вернула битый ответ (не JSON)")
            messages.append({"role": "assistant", "content": msg.get("content") or ""})
            messages.append({"role": "user", "content": "Responde solo con el objeto JSON del formato indicado."})
            continue
        burbujas = _burbujas(out)
        duro = revisar(t, burbujas, card)
        # жёсткая защита — сначала; самопроверку моделью — только для того, что прошло защиту
        suave = [] if duro or _sin_revision(t, burbujas) else await autoexamen(t, ctx, burbujas)
        if not duro:
            t.variantes.append((len(suave), out))
        if not duro and not suave:
            return out
        if reescrituras >= MAX_REESCRITURAS:
            if t.variantes:
                # лучший вариант без нарушений защиты: меньше всего замечаний, при равенстве — последний (не тишина)
                return min(reversed(t.variantes), key=lambda v: v[0])[1]
            # защиту не прошёл ни один вариант: пузыри с нарушением не идут; ничего не осталось — Аня
            limpio = [b for b in burbujas if not revisar(t, [b], card)]
            if limpio:
                return {**out, "bubbles": limpio}
            t.silencio = "ответ не прошёл защиту после двух попыток: " + " ".join(duro)[:300]
            return {"bubbles": []}
        reescrituras += 1
        notas = duro + suave
        t.reescrituras += 1
        t.problemas += [("защита" if duro else "самопроверка", x) for x in notas]
        logger.info("agent [%s]: переписать (%s): %s", t.lead.get("phone"), "защита" if duro else "самопроверка", notas)
        t.notas_reescritura = getattr(t, "notas_reescritura", []) + notas
        messages.append({"role": "assistant", "content": msg.get("content") or ""})
        messages.append({"role": "user", "content": "Corrección: " + " ".join(notas) + " Reescribe la respuesta "
                                                    "completa (puedes usar herramientas). Mismo formato JSON."})


def _burbujas(out: dict) -> list[str]:
    b = out.get("bubbles")
    b = [b] if isinstance(b, str) else (b if isinstance(b, list) else [])
    return [str(x).strip() for x in b if str(x).strip()]


# ───────────────────────── ход ─────────────────────────

async def responder(lead: dict, user_text: str, cost, mem: dict) -> dict:
    settings = mem["settings"]
    texto = user_text or ""
    ya = mem.get("ya_hecho") or {}
    ruta = memory.ruta(lead, texto)
    meta = {"modo": "agent", "fuentes": []}
    mem["modelo_agencia"] = True
    mem["datos_turno"] = rag.datos_de_texto(texto, mem)
    lead_turno = {**lead, **(mem.get("datos_turno") or {})}
    if "[фото одобрено" in texto:
        lead_turno["photo_received"] = True

    # ── до модели: как в режиме model (agente.py), решения владелицы ──
    if rag.es_reembolso(texto):
        return await rag.reembolso_paso(meta)
    if ya.get("boleto_comprado") or ya.get("pago_avisado"):
        return {**rag._result([]), "sin_envio": True, "aviso_pagado": True,
                "rag_meta": {**meta, "fuentes": ["pagado_silencio"]}}
    if texto.strip() and "[фото" not in texto:
        try:
            top = await rag._verbatim_scenario((await rag._embed_batch([texto], cost))[0])
        except Exception:
            logger.exception("agent: поиск дословных сценариев упал")
            top = None
        if top:
            reply = ai._fixed_reply(top)
            reply["rag_meta"] = {**meta, "fuentes": [f"scenario:{top['id']}"]}
            return await rag._literal_checked(reply, lead, f"scenario:{top['id']}", meta)
    motivo = agente.peligro(lead, mem, texto, ruta)
    if motivo:
        return rag._silent(motivo, kind=rag.FUERA_DE_BASE, rag_meta={**meta, "fuentes": ["peligro"]})
    if rag.tema_fuera_de_base(texto) == "остались ли места":
        if settings.get("event_seats_available") == "1":
            return rag._result([rag.SEATS_YES], rag_meta={**meta, "fuentes": ["event_seats"], "literal": True})
        return rag._silent("лид спрашивает про места", kind=rag.FUERA_DE_BASE, rag_meta={**meta, "fuentes": ["seats"]})
    if servicio.ya_sale_con_alguien(texto) or agente._CON_ALGUIEN_RE.search(texto):
        return agente.suerte(meta)
    p_bajo = agente.bajo_ingreso((mem["datos_turno"] or {}).get("profession"), texto)
    if p_bajo:
        return rag._silent(f"низкооплачиваемая профессия ({p_bajo})", kind=rag.FUERA_DE_BASE, bajo_ingreso=p_bajo,
                           extracted=rag.con_datos({}, mem), rag_meta={**meta, "fuentes": ["bajo_ingreso"]})
    rep = rag.pre_repeticion(mem, texto)
    if rep is not None and rep.get("action") == "silent":
        return rep
    evento_ctx = ruta == "evento" or interes.pregunta_evento(texto)
    if servicio._PRICE_Q_RE.search(texto) and not evento_ctx and agente._dijo(mem, servicio.PRECIO):
        return rag._silent("лид второй раз спрашивает цену услуги — ответь сама",
                           kind=rag.FUERA_DE_BASE, rag_meta={**meta, "fuentes": ["precio_segunda_vez"]})

    try:
        recs = knowledge.usable(await knowledge.records(), settings, knowledge.today_cdmx())
    except Exception:
        logger.exception("agent: база знаний не прочиталась")
        recs = []
    mem["by_id"] = {r["id"]: r for r in recs}
    # первое приветствие — её текст дословно; на голое «hola» — только оно
    saludo = agente.saludo_inicial(lead_turno, mem, mem["by_id"], settings, texto)
    if saludo and (rag.is_bare_greeting(texto) or (not agente.has_q(texto) and not mem["datos_turno"]
                                                  and not agente.responde_auto(texto, mem))):
        return rag._result(saludo, extracted=rag.con_datos({}, mem),
                           rag_meta={**meta, "fuentes": ["saludo"], "literal": True})

    t = Turno(lead_turno, mem, texto, ruta, settings, recs, cost)
    t.saludo = list(saludo or [])
    historial, resumen, estado_resumen = await historial_y_resumen(lead, mem, texto, cost)
    ctx = contexto(lead_turno, mem, texto, ruta, settings, saludo, historial, resumen)
    try:
        out = await conversar(t, ctx)
    except rag.TechFailure as e:
        return rag._silent(f"техническая ошибка: {e.motivo}", kind=rag.TECNICO, rag_meta=meta)
    meta.update(fuentes=[f["id"] for f in t.fichas] or ["agent"], busquedas=t.consultas,
                notas=getattr(t, "notas_reescritura", []), revisiones=t.revisiones, reescrituras=t.reescrituras,
                problemas=t.problemas)
    extracted = rag.con_datos({k: v for k, v in t.datos.items() if k not in ("photo_received",)}, mem)
    if t.datos.get("photo_received"):
        extracted["photo_received"] = True
    if t.silencio:
        return rag._silent(f"агент: {t.silencio[:200]} — ответь сама", kind=rag.FUERA_DE_BASE,
                           extracted=extracted, rag_meta=meta)

    # ── фильтры по данным (решения владелицы) ──
    lead_fin = {**lead_turno, **{k: v for k, v in extracted.items() if v not in (None, "")}}
    age = lead_fin.get("age")
    if isinstance(age, str) and age.strip().isdigit():
        age = int(age.strip())
    if isinstance(age, int) and not (rag.MIN_AGE <= age <= rag.MAX_AGE):
        reply = await rag._scenario_reply(7 if age < rag.MIN_AGE else 8) or rag._result(
            list(ai._AGE_OUT_OF_RANGE_BUBBLES), "block")
        reply.update(extracted=extracted, rag_meta={**meta, "fuentes": ["filtro_edad"]})
        return reply
    if extracted.get("is_single") is False:
        return {**agente.suerte(meta), "extracted": extracted}
    p_bajo = agente.bajo_ingreso(lead_fin.get("profession") if isinstance(lead_fin.get("profession"), str) else None)
    if p_bajo and not lead.get("profession"):
        return rag._silent(f"низкооплачиваемая профессия ({p_bajo})", kind=rag.FUERA_DE_BASE, bajo_ingreso=p_bajo,
                           extracted=extracted, rag_meta=meta)

    mensajes = list(saludo or []) + _burbujas(out)
    extra: dict = {}
    if t.reserva:
        extra.update(agenda=t.reserva, funnel_stage="videocall_set")
    if t.link:
        extra.update(llamada_lista=True, llamada_datos={"nombre": t.link.get("nombre"), "email": t.link.get("email")},
                     llamada_evento=bool(t.link.get("evento")), meet_link=t.link.get("meet"))
    if t.red:
        extra["aviso_red_social"] = t.red
    if estado_resumen:
        extra["rag_estado"] = estado_resumen
    if t.preferencia:
        prev = extra.get("rag_estado") or (lead.get("rag_estado") if isinstance(lead.get("rag_estado"), dict) else {})
        extra["rag_estado"] = {**prev, "preferencia_horario": t.preferencia}
    if not mensajes:
        return {**rag._result([], extracted=extracted, **extra), "sin_envio": True, "rag_meta": meta}
    result = rag._result(mensajes, extracted=extracted, rag_meta=meta, **extra)
    sin_dato = [str(q) for q in (out.get("sin_dato") or []) if str(q).strip()]
    if sin_dato:
        result["sin_respuesta"] = sin_dato
    if interes.evento_vigente(settings):
        if not ya.get("video_enviado") and out.get("video_evento"):
            result["send_event_video"] = True
        if not ya.get("foto_enviada") and out.get("foto_evento"):
            result["send_event_photo"] = True
        await rag._attach_media_captions(result, lead)
    return result
