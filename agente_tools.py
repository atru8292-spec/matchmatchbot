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
  переписывает (до MAX_REESCRITURAS раз), не вышло — короткий честный ответ и шаг вперёд кодом (respaldo), без тишины.
Экономия (2026-11-01): факты под его вопрос, свободные часы и уместные тексты Ани — заранее в контексте (preparar),
инструменты — несколько за один вызов, самопроверка — только на ходах с фактами, вопросом лида или шагом вперёд.
После ответа — фильтры по данным (не холост — её «Suerte! 😍», возраст вне рамок — её сценарий, низкий доход — тишина).
Старый режим agency_mode='model' (agente.py) не меняется: откат — ключом.
"""
from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime, timedelta
from pathlib import Path

import agenda
import agente
import ai
import ai_conversation as rag
import antirepeticion
import booking
import guion_evento
import interes
import knowledge
import memory
import servicio
import situaciones
import tg_keyboards
from phones import is_tg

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
        "invitacion_evento": [agenda.LINK_EVENTO, agenda.INVITA_EVENTO],
        "invitacion_precio": [agente.INVITA_PRECIO],
        "para_que_llamada": list(servicio.PARA_QUE_LLAMADA),
        "como_funciona": list(servicio.COMO_FUNCIONA),
        "precio": [servicio.PRECIO],
        # «caro» (servicio.CARO, «…te platico del costo?») агенту не даём: на сомнение и «es caro» в агентстве — факт про
        # подбор и около 180 пар и один шаг, без звонка о цене (решение владелицы 2026-11-03)
        "catalogo": [servicio.CATALOGO],
        # «дорого» / «подорожало?» / «нет денег» про ивент — по её перепискам (разбор 2026-11-26, ок владелицы)
        # без «ah ok ok»: так Аня отвечала про подбор, на «дорого» про ивент — сразу что входит (владелица 2026-11-26)
        "caro_evento": ["te entiendo. en el boleto vienen la bebida de bienvenida y las botanas, y conoces en "
                        "persona hasta 40 mujeres eslavas solteras que buscan algo serio, todas en una noche"],
        "precio_subio": ["el precio original es [event_price_old] MXN, pero ahorita esta en [precio_plano]"],
        "sin_dinero": ["uff que lastima. si cambia algo, aqui estoy"],
        # её ответ на «фото девушек заранее?» для ивента — дословно из её переписки (опечатки исправлены, 2026-11-26);
        # время звонка после — horarios_libres (её «puedes miercoles a las 10:30am?»)
        "catalogo_evento": ["por temas de seguridad, no podemos compartir fotos de ningun asistente del evento, ni de "
                            "las mujeres ni de los hombres",
                            "pero podemos agendar una video llamada y te enseño fotos de los eventos anteriores"],
        "no_puede_evento": [agente.NO_PUEDE_EVENTO],
        "fuera_ciudad": [servicio.FUERA_SIN_CIUDAD],
        "extranjeros": ["Claro, también ayudamos a hombres de otros países"],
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
                                             "preferencia_horario", "busca"]},
        "valor": {"type": "string", "description": "soltero: si/no; edad: número; busca: lo que quiere en una "
                                                    "chica (edad, hijos, religión…); lo demás tal cual"}},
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
        self.separado: str | None = None       # «separado», «divorciado»: как холост, Ане — пометка (2026-11-01)
        self.listos: dict[str, list[str]] = {}  # её тексты шага, выданные заранее в контексте (экономия вызова)
        self.email_nuevo = False               # почта пришла в этом сообщении (после записи — сразу данные звонка)
        self.reserva_fallo: str | None = None  # он сказал «да» на час, запись кодом не прошла — причина
        self.respuesta_lista: list[str] = []
        self.busca: list[str] = []
        self.su_hora: datetime | None = None   # записан кодом по его «да»: ответ — её тексты, без модели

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
            out = sin_link_vacio(_textos().get(n, []), self.settings)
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
        if n in ("anketa", "anketa_evento") and getattr(self, "escribe_otro", False):
            return "Escribe otra persona por el cliente: pregunta por el cliente con tus palabras (¿él es soltero?…)."
        if n in ("anketa", "anketa_evento") and not datos_faltan:
            return "Ya tienes sus datos: no se los pidas."
        if n in ("anketa", "anketa_evento") and agente.anketa_pedida(self.mem):
            return "Ya le pediste sus datos antes: si falta algo, pregúntalo con tus palabras (solo lo que falta)."
        if n in ("anketa", "anketa_evento"):
            no = anketa_bloqueada(self)
            if no:
                return no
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
            soltero = not re.match(r"^\W*no\b", v, re.IGNORECASE) and v.lower() not in ("false", "0")
            if not soltero and not _DICE_NO_SOLTERO_RE.search(self.texto or ""):
                # «не холост» = прощание «Suerte!»: только если он сам это сказал (стенд 2026-11-26: на «es real esto?»
                # модель сохранила «no», и лид получил «Suerte!»)
                return {"error": "Guarda soltero: no solo si él dijo que no es soltero, que está casado o que tiene pareja."}
            self.datos["is_single"] = soltero
            m = _ESTADO_CIVIL_RE.search(v)
            if m and self.datos["is_single"]:
                self.separado = self.separado or m.group(0).lower()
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
            # фото не засчитываем: соцсеть вместо фото подтверждает человек (решение 2026-11-27, agente.revision_red)
            self.red = red
        elif campo == "preferencia_horario" and v:
            self.preferencia = v
        elif campo == "busca" and v:
            self.busca.append(v[:200])               # что ему важно в девушке (задача 2 владелицы 2026-11-03)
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
                    ". Pregúntale solo eso, con tus palabras y sin prometer hora (si ya le pediste sus datos en tu "
                    "mensaje anterior, no se los vuelvas a pedir)."}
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
        if franja is None and not zona and agenda.interpretar(self.texto or "", now)[0] == "vaga":
            # модель не передала день, а он написал «¿qué tal mañana en la tarde?» — ищем там (L034 #5, 2026-11-02)
            franja = agenda.franja_de(self.texto or "", now)
            if franja:
                dia_dt, h1, h2 = franja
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
                    ". Dile que sí y que antes necesitas eso («claro! para eso platicame un poco de ti…»)."}
        if falta == []:
            return {"ok": False, "razon": "No cumple los requisitos; llama a llamar_a_anya."}
        dt = booking.parse_proposed(slot)
        if dt is None:
            return {"ok": False, "razon": "Slot no válido: usa uno de horarios_libres."}
        if not self._consintio(dt):
            return {"ok": False, "razon": "Él todavía no dijo que sí a esta hora: ofrécesela y espera su sí."}
        now = agenda.ahora()
        if now < dt < now + agenda.MIN_RESERVA:
            return {"ok": False, "razon": "Esa hora ya está muy cerca (falta menos de una hora): dile que esa ya no "
                                          "alcanza y ofrécele la siguiente de horarios_libres."}
        res = await booking.resolve_and_book(lead_q, dt.isoformat(), now, tipo=tipo)
        if res.outcome not in (booking.Outcome.BOOKED, booking.Outcome.RESCHEDULED, booking.Outcome.SAME):
            hours = agenda.horas_lead(res.hours_text, agenda.HORA_MIN_LEAD) if res.hours_text else None
            razon = {"out_of_hours": f"Fuera de horario. Atiendes de {hours}, hora de Ciudad de México.",
                     "busy": "Esa hora ya está ocupada: ofrécele otra de horarios_libres.",
                     "past": "Esa hora ya pasó.", "error": "No se pudo agendar: llama a llamar_a_anya."}
            if res.outcome == booking.Outcome.ERROR:
                # календарь не ответил: ручной режим и алерт команде, как в agenda._reservar (аудит 2026-12-11: лиду
                # «te escribo en un ratito», а команда ничего не знала)
                self.agenda_error = True
            return {"ok": False, "razon": razon.get(res.outcome.value, f"No se pudo ({res.outcome.value}).")}
        self.reserva = {"paso": res.outcome.value, "when": res.when.isoformat() if res.when else None,
                        "assignee": res.assignee, "tipo": tipo}
        self.reserva_extra = {"meet_link": res.meet_link, "event_id": res.event_id}
        conf = booking.message_for(res, con_link=False)
        self.suyos.append(conf)
        if lead_q.get("email"):
            return {"ok": True, "texto_confirmacion": conf, "siguiente": "enviar_link"}
        pregunta = nombre_email_texto(lead_q, self.mem, self.texto)
        self.suyos.append(pregunta)
        return {"ok": True, "texto_confirmacion": conf, "siguiente_texto_de_anna": pregunta,
                "nota": "Manda texto_confirmacion y siguiente_texto_de_anna tal cual, cada uno aparte."}

    def _consintio(self, dt: datetime) -> bool:
        """Ясное «да»: он сам назвал это время, или бот предложил его в прошлом ответе и он согласился."""
        now = agenda.ahora()
        t = self.texto or ""
        tipo_t, dt_t = agenda.interpretar(t, now)
        if tipo_t == "exacta" and dt_t and abs((dt_t - dt).total_seconds()) < 60 and not agenda._RECHAZO_RE.search(t) \
                and not agenda._DUDA_RE.search(t) and "?" not in t and "¿" not in t:
            return True
        oferta = si_a_la_hora(self)
        return bool(oferta and abs((oferta - dt).total_seconds()) < 60)

    def _oferta(self) -> datetime | None:
        """Час, который бот предложил последним ответом (её «Estás disponible…» или своими словами)."""
        now = agenda.ahora()
        last = self.mem.get("ultimo_mensaje_anna") or ""
        oferta = agenda.ofrecido(last, now)
        if oferta is None and _OFERTA_PROPIA_RE.search(last) and not _habla_evento(last, self):
            # время, предложенное своими словами («¿Te va bien el lunes 26 de octubre a las 11:00 AM?»); час ивента —
            # не предложение звонка (ревью 2026-11-01)
            tipo_o, oferta = agenda.interpretar(last, now)
            oferta = oferta if tipo_o == "exacta" else None
        return oferta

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
        guardado = booking.tipo_guardado(lead)
        evento = (self.reserva or {}).get("tipo") == "evento" or (
            guardado == "evento" if guardado else agente.tipo_llamada(self.ruta, self.mem) == "evento")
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
    rama = {"evento": "evento", "servicio": "agencia"}.get(ruta, "sin_definir")
    whatsapp = _whatsapp(lead, mem, texto, rama)
    if whatsapp.get("numero"):
        sabemos["whatsapp"] = whatsapp["numero"]
    return {"rama": rama, "sabemos": sabemos, **({"whatsapp": whatsapp} if whatsapp else {}),
            "falta": falta, "llamada_agendada": reserva.isoformat() if reserva else None,
            "ya_pidio_la_llamada": agente.quiso_llamada(mem, texto),
            # твоя последняя предложенная хора и его «да» — тогда reservar(slot)
            "hora_que_le_ofreciste": oferta.isoformat() if oferta else None,
            "dijo_que_si_a_esa_hora": bool(oferta) and agenda.consentimiento_claro(texto),
            "preferencia_horario": pref}


def _whatsapp(lead: dict, mem: dict, texto: str, rama: str) -> dict:
    """Номер лида из Telegram (решение владелицы 2026-11-26: номер — пораньше, чтобы лид не
    потерялся). WhatsApp-лиду — {} (номер и так есть). Просим своими словами: первый раз —
    в первом ответе, когда уже понятно, что ему интересно; второй и последний — при записи на
    звонок. Кнопку «Compartir mi número» под сообщением ставит код (tg_keyboards)."""
    if not is_tg(lead.get("phone") or ""):
        return {}
    # номер текстом — только в ответ на её просьбу (иначе дата/сумма сошли бы за номер)
    pidio = tg_keyboards.asks_phone(mem.get("ultimo_mensaje_anna") or "")
    numero = tg_keyboards.contact_phone(lead) or (tg_keyboards.phone_in_text(texto) if pidio else None)
    if numero:
        return {"numero": numero}
    veces = sum(1 for s in rag._salientes(mem) if tg_keyboards.asks_phone(s))
    ya = mem.get("ya_hecho") or {}
    # пора: её приветствие уже ушло (ответ после шаблона) или уже понятно, что ему интересно
    pronto = bool(ya.get("presentacion") or ya.get("auto_saludo")) or rama != "sin_definir"
    return {"falta": True, "veces_que_lo_pediste": veces, "pidelo_ahora": veces == 0 and pronto}


def nombre_email_texto(lead: dict, mem: dict, texto: str | None) -> str:
    """Её вопрос про имя и почту при записи. Лид из Telegram без номера, номер просили не больше
    раза — с WhatsApp: второй и последний раз (решение владелицы 2026-11-26)."""
    w = _whatsapp(lead, mem, texto or "", "agencia")
    if w.get("falta") and w.get("veces_que_lo_pediste", 0) < 2:
        return servicio.NOMBRE_EMAIL_WHATSAPP
    return servicio.NOMBRE_EMAIL


def _norm(x: str) -> str:
    x = rag._EMOJI_RE.sub("", (x or "").lower())
    x = x.translate(str.maketrans("áéíóúü", "aeiouu"))
    return re.sub(r"[^\w]+", " ", x).strip()


def _repite(frase: str, visto: str) -> bool:
    """Фраза уже сказана выше: ≥6 слов и ≥85% её слов уже были в том пузыре."""
    w = _norm(frase).split()
    if len(w) < 6:
        return False
    vs = set(visto.split())
    return sum(1 for x in w if x in vs) / len(w) >= 0.85


def sin_repetir(mensajes: list) -> list:
    """Одна и та же фраза дважды в одном ответе (её описание ивента и пересказ модели тем же текстом, стенд
    2026-11-26) — повтор выкидываем: пузырь целиком, если весь он уже был выше, иначе только повторную фразу."""
    out, vistas = [], []
    for m in mensajes:
        if not isinstance(m, str):
            out.append(m)
            continue
        frases = [f for f in re.split(r"(?<=[.!?])\s+", m) if f.strip()]
        nuevas = [f for f in frases if not any(_repite(f, v) for v in vistas)]
        if not nuevas:
            continue
        nm = m if len(nuevas) == len(frases) else " ".join(nuevas)
        out.append(nm)
        vistas.append(_norm(m))
    return out or mensajes


def emoji_reciente(mem: dict) -> bool:
    return any(rag._EMOJI_RE.search(x or "") for x in (_turnos_bot(mem) or [[]])[0])


def sin_emoji_seguido(burbujas: list, mem: dict, literales: set | None = None) -> list:
    """В прошлом ответе бота уже был смайлик — в этом ответе модели без смайликов (жалоба владелицы
    2026-11-26: «смайликами общается»). Её тексты дословно (literales) не трогаем; пузырь из одних смайликов
    убираем, но ответ пустым не делаем."""
    if not emoji_reciente(mem):
        return burbujas
    literales = literales or set()
    out = []
    for b in burbujas:
        if isinstance(b, str) and b not in literales:
            b = re.sub(r"[ \t]{2,}", " ", rag._EMOJI_RE.sub("", b)).strip()
            if not b:
                continue
        out.append(b)
    return out or burbujas


_SI_RE = re.compile(r"^\W*(?:s[ií]+|sip|claro|as[ií]\s+es|correcto|exacto|afirmativo|yes)\b(?!\s+(?:pero|aunque))",
                    re.IGNORECASE)
# вопрос именно о нём: «eres soltero?», «estás soltero?», «… soltero?» (не «noche para solteros, quieres ir?»)
_PREGUNTA_SOLTERO_RE = re.compile(r"\b(?:eres|est[aá]s)\s+solter[oa]\b|\bsolter[oa]\s*\?", re.IGNORECASE)


_DICE_NO_SOLTERO_RE = re.compile(r"\bno\b|casad|novia|pareja|esposa|comprometid|relaci[oó]n|vivo\s+con|"
                                 r"estoy\s+con\s+alguien|saliendo\s+con", re.IGNORECASE)
_NIEGA_SOLTERO_RE = re.compile(r"\bno\b|casad|novia|pareja|esposa|relaci[oó]n|comprometid|vivo\s+con|mujer",
                               re.IGNORECASE)


def _ultima_pregunta(texto: str) -> str:
    """Последнее предложение-вопрос текста («…eres soltero? tu edad? a que te dedicas?» — вся анкета)."""
    preguntas = [s for s in re.split(r"(?<=[.!])\s+|\n+", texto or "") if "?" in s]
    return preguntas[-1] if preguntas else ""


def si_a_soltero(texto: str, ultimo_bot: str) -> bool:
    """Короткое «si» (до 6 слов, без «no») сразу после её вопроса «eres soltero?»."""
    t = (texto or "").strip()
    if not t or len(re.findall(r"\w+", t)) > 6 or _NIEGA_SOLTERO_RE.search(t):
        return False
    return bool(_SI_RE.match(t)) and bool(_PREGUNTA_SOLTERO_RE.search(_ultima_pregunta(ultimo_bot)))


# Слова, которые не имя и не профессия, даже если стоят на их месте в ответе
_NO_DATO = {"si", "sí", "sip", "no", "nop", "nel", "claro", "ok", "va", "gracias", "hola", "jaja", "bien", "listo",
            "soltero", "soltera", "divorciado", "separado", "viudo", "casado", "anna", "ana", "aqui", "aquí"}
# вежливость, приветствие, «занят» — не имя и не профессия (ревью 2026-11-26: «Buenas tardes» → имя)
_CORTESIA_RE = re.compile(r"\b(?:buen[oa]s?|tardes|noches|d[ií]as|hola|gracias|muy|estoy|ahorita|momento|luego|"
                          r"despu[eé]s|ocupad|junta|perd[oó]n|disculp|saludos|gusto|igualmente|claro|bueno|bien|"
                          r"escribo|aviso|mañana|hoy|ahora|porque|para\s+qu[eé])\b", re.IGNORECASE)
_NO_PROFESION_RE = re.compile(r"\b(?:solter|casad|divorciad|separad|viud|novia|esposa|pareja|hijos?|años|edad|"
                              r"foto|instagram|llamada|evento|boleto|precio|cuesta)\w*", re.IGNORECASE)
_PREFIJO_PROF_RE = re.compile(r"^\W*(?:y\s+)?(?:soy|trabajo\s+(?:como|de|en)|me\s+dedico\s+a|me\s+dedico\s+al?|"
                              r"a\s+(?:la|el)|de|en)\s+", re.IGNORECASE)
_PREFIJO_NOMBRE_RE = re.compile(r"^\W*(?:hola[\s,!]*)?(?:soy|me\s+llamo|mi\s+nombre\s+es)?\s*", re.IGNORECASE)
_NOMBRE_RE = re.compile(r"[A-Za-zÁÉÍÓÚÑáéíóúñ]{2,15}(?:\s+[A-Za-zÁÉÍÓÚÑáéíóúñ]{2,15})?")
_NUM_RE = re.compile(r"\b\d+\b")


def respuestas_sueltas(texto: str, mem: dict, ya: dict) -> dict:
    """Ответ на только что заданный вопрос анкеты, разобранный по местам: имя, «si» (холост), профессия — то, чего
    datos_de_texto не понял (он берёт только явные формы: «me llamo», «soy abogado»). Порядок её анкеты:
    имя → холост → возраст → профессия, поэтому первый кусок — имя, последний — профессия. Осторожно: непонятное
    не пишем (решит модель). Возраст здесь не трогаем — его ведёт edad_suelta (диапазон 28–76: ошибочный возраст
    молча заблокировал бы лида). ya — что уже известно (профиль + разбор этого хода)."""
    preguntas = set()
    for x in memory.turno_preguntado(mem):          # «gracias!» на номер — ответ на анкету ходом раньше (2026-12-02)
        preguntas |= antirepeticion.slots_preguntados(x)
    t = re.sub(r"\[[^\]]*\]", " ", texto or "").strip()
    if not preguntas or not t or "?" in t or len(re.findall(r"\w+", t)) > 25:
        return {}
    out: dict = {}
    partes = [p.strip(" .!-") for p in re.split(r"[,;\n]+|\.\s+|\s+y\s+(?=[a-záéíóúñ])", t) if p.strip(" .!-")]
    usadas = set()
    niega = _NIEGA_SOLTERO_RE.search(t)
    if "is_single" in preguntas and ya.get("is_single") is not True and not niega:
        for i, p in enumerate(partes):
            if re.fullmatch(r"(?:s[ií]+|sip|claro|soltero)(?:\s+soy\s+soltero)?", p, re.IGNORECASE) \
                    or (i == 0 and _SI_RE.match(p)):
                out["is_single"] = True
                usadas.add(i)
                break
    # имя: первый кусок, если остальные куски похожи на ответы анкеты (si / число / профессия) или спрошено одно имя
    otros_son_respuestas = len(partes) >= 2 and any(
        _NUM_RE.search(p) or _SI_RE.match(p) or p.lower() in _NO_DATO for p in partes[1:])
    if "name" in preguntas and not ya.get("name") and (otros_son_respuestas or preguntas == {"name"}):
        p0 = _PREFIJO_NOMBRE_RE.sub("", partes[0]).strip()
        if 0 not in usadas and _NOMBRE_RE.fullmatch(p0) and p0.lower() not in _NO_DATO \
                and not _CORTESIA_RE.search(p0) and not rag.datos_de_texto(p0, {}).get("profession") \
                and p0.lower() != str(ya.get("profession") or "").lower():
            out["name"] = p0.title()
            usadas.add(0)
    # профессия: ответ только на «a que te dedicas?» (коротко) или последний кусок явной анкеты из ≥3 ответов
    solo_profesion = preguntas == {"profession"} and len(re.findall(r"\w+", t)) <= 6
    anketa_clara = len(partes) >= 3 and otros_son_respuestas
    if "profession" in preguntas and not ya.get("profession") and (solo_profesion or anketa_clara) \
            and not _CORTESIA_RE.search(t):
        resto = [p for i, p in enumerate(partes) if i not in usadas and not _NUM_RE.fullmatch(p)
                 and p.lower() not in _NO_DATO]
        if resto:
            prof = _NUM_RE.sub("", _PREFIJO_PROF_RE.sub("", resto[-1])).strip(" ,.")
            prof = re.sub(r"^\W*(?:s[ií]|tengo|años)\b\W*", "", prof, flags=re.IGNORECASE).strip()
            if _parece_profesion(prof) and not _NO_ES_PROFESION_RE.search(t) and t not in tg_keyboards.INTEREST_LABELS:
                out["profession"] = prof
    return out


# отказ, смех, «ок», кнопки — не профессия (аудит 2026-12-11: «prefiero no decir», «jajaja», «okey» записывались, и
# профессию никто не проверял)
_NO_ES_PROFESION_RE = re.compile(
    r"\b(?:prefiero|privad[oa]|secreto|confidencial|no\s+(?:te\s+)?(?:voy|quiero|puedo)\s+(?:a\s+)?decir|no\s+(?:te\s+)?digo|"
    r"ja(?:ja)+|je(?:je)+|ji(?:ji)+|ok(?:ey|ay)?|mm+|dale|perfecto|vale|sale|nada|ninguno|depende|da\s+igual|"
    r"qu[eé]\s+te\s+importa|para\s+qu[eé])\b", re.IGNORECASE)


def _parece_profesion(prof: str) -> bool:
    return 3 <= len(prof) <= 60 and bool(re.search(r"[a-záéíóúñ]{3}", prof, re.IGNORECASE)) \
        and len(re.findall(r"\w+", prof)) <= 6 and not _NO_PROFESION_RE.search(prof) and prof.lower() not in _NO_DATO \
        and not _NO_ES_PROFESION_RE.search(prof) and not _CORTESIA_RE.search(prof) \
        and prof not in tg_keyboards.INTEREST_LABELS


# «¿tienen fotos de ellas?» — тоже про каталог (живой прогон 2026-11-29: ушло про фото ивентов и ссылка на сайт)
_FOTOS_CHICAS_RE = re.compile(r"\bfotos?\s+(?:de\s+)?(?:las|unas|algunas)?\s*(?:chicas|mujeres|muchachas|candidatas)|"
                             r"\bfotos?\s+de\s+ellas\b|\bverlas\b|"
                             r"\bver\s+(?:a\s+)?(?:las|unas)\s+(?:chicas|mujeres)|\bcat[aá]logo\b", re.IGNORECASE)
_COMO_FUNCIONA_SERV_RE = re.compile(r"c[oó]mo\s+funciona\w*\b[^?]{0,40}(?:b[uú]squeda|servicio|agencia|personaliz|"
                                    r"matchmak)|(?:b[uú]squeda|servicio|agencia)\s+personalizad\w*[^?]{0,20}c[oó]mo\s+"
                                    r"funciona", re.IGNORECASE)
_CARO_RE = re.compile(r"\bcar[oa]\b|costos[oa]|elevad|muy\s+alto|mucho\s+dinero|no\s+pagar[ií]a", re.IGNORECASE)
_SUBIO_RE = re.compile(r"\bsubi[oó]\b|le\s+subieron|subieron\s+el\s+precio|antes\s+(?:costaba|era)|la\s+vez\s+pasad",
                       re.IGNORECASE)
_SIN_DINERO_RE = re.compile(r"no\s+(?:tengo|hay)\s+(?:el\s+)?(?:dinero|presupuesto|lana|plata)|plata\s+no\s+hay|"
                            r"no\s+me\s+alcanza|no\s+tengo\s+para", re.IGNORECASE)
SIN_VENTA_CLAVES = ("caro_evento", "precio_subio", "sin_dinero")


def _precio_plano(settings: dict) -> str | None:
    """Цена билета без зачёркнутой старой: «$6,000 MXN» (зачёркнутая — только в шаблоне цены, владелица 2026-11-26)."""
    raw = re.sub(r"[^\d]", "", str(settings.get("event_price_nonmember") or ""))
    return f"${int(raw):,} MXN" if raw else None
_DONDE_RE = re.compile(r"\bd[oó]nde\s+(?:es|ser[aá]|va\s+a\s+ser|queda|est[aá])\b|\bdirecci[oó]n\b|\bubicaci[oó]n\b",
                       re.IGNORECASE)
_PRECIO_RE = re.compile(r"\bcu[aá]nto\s+(?:cuesta|sale|vale|es|cobran)|\bprecios?\b|\bcostos?\b", re.IGNORECASE)


def textos_por_pregunta(texto: str, tipo: str, settings: dict) -> dict:
    """Её готовые тексты на частые вопросы, по словам лида (не по поиску по базе): «как работает подбор»,
    «фото девушек», «сколько стоит» пока интерес не ясен (что такое ивент и подбор и цена каждого). Если по
    переписке ясно, про что он (ветка ивента или подбора), — подсказки про обе цены нет: модель отвечает про своё."""
    out: dict = {}
    if _COMO_FUNCIONA_SERV_RE.search(texto):
        out["como_funciona"] = _textos()["como_funciona"]
    ev = interes.evento_vigente(settings) and tipo != "agencia"
    if ev and _SIN_DINERO_RE.search(texto):
        out["sin_dinero"] = _textos()["sin_dinero"]
    elif ev and _SUBIO_RE.search(texto) and (settings.get("event_price_old") or "").strip():
        r = agente.render(_textos()["precio_subio"][0].replace("[precio_plano]", _precio_plano(settings) or ""), settings)
        if r and _precio_plano(settings):
            out["precio_subio"] = [r]
    elif ev and _CARO_RE.search(texto):
        out["caro_evento"] = _textos()["caro_evento"]
    if _DONDE_RE.search(texto) and interes.evento_vigente(settings):
        lugar = agente.render("Es en [event_address].", settings)
        if lugar:
            out["donde_evento"] = [lugar]           # её факт event_location: первый раз — только это
    if _FOTOS_CHICAS_RE.search(texto):
        clave = "catalogo" if tipo == "agencia" or not interes.evento_vigente(settings) else "catalogo_evento"
        out[clave] = _textos()[clave]
    if _PRECIO_RE.search(texto) and tipo == "sin_definir" and interes.evento_vigente(settings) \
            and not any(k in out for k in SIN_VENTA_CLAVES):
        precio_ev = _precio_plano(settings)
        if precio_ev:
            # просто «сколько стоит», из переписки не ясно, про что: как Аня — про ивент и его цену (в её переписках
            # обе цены сразу — ни разу); зачёркнутая старая цена — только в шаблоне цены (владелица 2026-11-26)
            out["precio_generico"] = [
                f"el evento es una noche para conocer en persona a mujeres eslavas solteras, el boleto cuesta {precio_ev}"]
    return out


# «Где живут» и «сколько им лет» в агентстве — её факты из базы дословно (владелица 2026-11-28: «сказать, в базе 10к,
# подберем под предпочтения»; модель пересказывала своими словами и теряла 10,000, отсылала «детали на звонке»).
_DONDE_VIVEN_RE = re.compile(r"d[oó]nde\s+viven|viven\s+(?:en|aqu[ií]|ac[aá])|est[aá]n\s+(?:en|aqu[ií])\s+m[eé]xico|"
                             r"son\s+de\s+(?:aqu[ií]|m[eé]xico)", re.IGNORECASE)
_EDADES_RE = re.compile(r"qu[eé]\s+edad(?:es)?|cu[aá]ntos\s+años\s+tienen|de\s+qu[eé]\s+edad", re.IGNORECASE)


_DETALLES_LLAMADA_RE = re.compile(r"[^.!?]*\b(?:detalles|m[aá]s)\b[^.!?]*\bllamada\b[^.!?]*[.!?]?\s*|"
                                  r"[^.!?]*\bllamada\b[^.!?]*\b(?:detalles|m[aá]s)\b[^.!?]*[.!?]?\s*", re.IGNORECASE)


def con_hecho_idioma(t: "Turno", burbujas: list) -> list:
    """Вопрос про язык: её факт дословно, своих фраз про язык модель не добавляет («hablamos español» — про нас, не
    про девушек; «todas hablan inglés» — без факта). Остальное в ответе остается."""
    hecho = next((t.listos[k][0] for k in HECHO_IDIOMA.values() if t.listos.get(k)), None)
    if not hecho:
        return burbujas
    lengua = re.compile(r"espa[nñ]ol|ingl[eé]s|\bruso\b|idioma|\bhabla", re.IGNORECASE)
    norm = antirepeticion.normalizar
    clave = norm(hecho)[:40]
    out, puesto = [], False
    for b in burbujas:
        if not isinstance(b, str):
            out.append(b)
            continue
        frases = [f for f in re.split(r"(?<=[.!?])\s+", b) if f.strip()]
        if clave in norm(b):
            # факт модель вставила сама — рядом её фразы про язык («si, hablamos español») убираем (прогон 2026-11-29)
            puesto = True
            out.append(" ".join(f for f in frases if not lengua.search(f) or norm(f)[:30] in norm(hecho)))
            continue
        quedan = [f for f in frases if not lengua.search(f)]
        if len(quedan) < len(frases) and not puesto:
            out.append(hecho)
            puesto = True
        if quedan:
            out.append(" ".join(quedan))
    if not puesto:
        out.insert(0, hecho)
    return out


def con_hecho_literal(t: "Turno", burbujas: list) -> list:
    """«Где живут»: модель обрезала факт (10,000 и подбор) и отсылала «детали на звонке» — тогда кодом ее факт целиком
    вместо пузыря про то, где живут; отсылку к звонку убираем (вопрос шага остается)."""
    hecho = (t.listos.get("agency_women_location") or [None])[0]
    if not hecho or any(isinstance(b, str) and "10,000" in b for b in burbujas):
        return burbujas
    out, puesto = [], False
    for b in burbujas:
        if isinstance(b, str) and not puesto and re.search(r"\bviven\b|pa[ií]ses|m[eé]xico", b, re.IGNORECASE):
            resto = _DETALLES_LLAMADA_RE.sub(" ", re.sub(r"^.*?(?:mudarse|pa[ií]ses)[^.!?]*[.!?]?\s*", "", b,
                                                          flags=re.IGNORECASE)).strip()
            out.append(hecho)
            if resto and resto.lower() not in hecho.lower():
                out.append(resto)
            puesto = True
            continue
        out.append(b)
    return out


# вопрос про язык девушек (живой прогон 2026-11-29: «¿hablan español?» → «si, hablamos español» — про себя, а не про них)
_IDIOMA_RE = re.compile(r"\bhabla(?:n)?\s+(?:espa[nñ]ol|ingl[eé]s|ruso)|\bidioma|\bno\s+hablo\s+(?:ruso|ingl[eé]s)|"
                        r"c[oó]mo\s+nos\s+(?:vamos\s+a\s+)?comunica|(?:saber|aprender)\s+ruso", re.IGNORECASE)
# её решение 2026-11-03: язык в агентстве — agency_women_language, на ивенте — event_women_language, каждый в своей ветке
HECHO_IDIOMA = {"agencia": "agency_women_language", "evento": "event_women_language"}


async def textos_de_base(texto: str, tipo: str) -> dict:
    """Факты дословно: агентство — «где живут», «сколько лет», язык; ивент — язык (остальное у ивента своё)."""
    rama = "evento" if tipo == "evento" else "agencia"
    claves = [] if tipo == "evento" else \
        [k for k, rx in (("agency_women_location", _DONDE_VIVEN_RE), ("agency_women_ages", _EDADES_RE))
         if rx.search(texto or "")]
    if _IDIOMA_RE.search(texto or ""):
        claves.append(HECHO_IDIOMA[rama])
    if not claves:
        return {}
    try:
        por_id = {r.get("id"): r for r in await knowledge.records()}
    except Exception:
        logger.exception("agent: факты агентства не прочитались")
        return {}
    return {k: [por_id[k]["contenido_es"]] for k in claves if (por_id.get(k) or {}).get("contenido_es")}


# Слова «про дело»: ивент, подбор, цена, девушки, звонок, его данные… Нет ни одного — он пишет не про дело.
_DE_NEGOCIO_RE = re.compile(
    r"evento|boleto|precio|cuest|costo|pago|pagar|chica|mujer|eslava|rusa|agencia|servicio|b[uú]squeda|busco|pareja|"
    r"novia|esposa|cita|llamada|video|foto|soltero|casad|divorciad|edad|años|trabaj|dedic|profesi|cancun|cdmx|"
    r"d[oó]nde|cu[aá]ndo|c[oó]mo\s+funciona|lugar|fecha|hora|inscrib|registr|n[uú]mero|whats|correo|email|instagram|"
    r"se\s+puede|puedo|vivo|pa[ií]s|ciudad|extranjer|argentin|gracias|tiempo|anya|anna|\bbot\b|real|fake|estafa",
    re.IGNORECASE)
# вопросы про ивент без слова «evento»: как одеться, что взять, что входит, сколько длится, на каком языке
_SOBRE_EVENTO_SIN_PALABRA_RE = re.compile(r"vestid|ropa|llevar|hay\s+que|incluye|dura\b|tarda|idioma|hablan|necesit",
                                          re.IGNORECASE)
# вопрос лично к Ане (2-е лицо ед. ч.)
_A_ELLA_RE = re.compile(r"\b(?:tienes|t[uú]|est[aá]s|vas|haces|eres|te\s+gusta|quieres|andas|sales)\b", re.IGNORECASE)
# чистый ответ на вопрос бота («si», «claro», «ok», «no») — не болтовня: дальше обычный шаг
_RESPUESTA_CORTA_RE = re.compile(r"^\W*(?:s[ií]+|sip|claro|va|dale|perfecto|de\s+acuerdo|listo|sale|por\s+supuesto|ok|okay|"
                                 r"no|nop|nel)\W*$", re.IGNORECASE)


def charla(texto: str) -> bool:
    """Сообщение не про дело: короткое, без слов про ивент/подбор/данные/звонок, без цифр и без вопроса о нас
    («jaja ok», «me retiro de molestarte», «buenas noches», «👍»)."""
    t = re.sub(r"\[[^\]]*\]", " ", texto or "").strip()
    if not t or re.search(r"\d", t) or _DE_NEGOCIO_RE.search(t) or _RESPUESTA_CORTA_RE.match(t) \
            or _OBJECION_RE.search(t) or _SOBRE_EVENTO_SIN_PALABRA_RE.search(t):
        return False
    # вопрос — болтовня, только если лично к Ане («tienes planes?», «que haces?»); о девушках/ивенте — по делу
    if "?" in t and not _A_ELLA_RE.search(t):
        return False
    return len(re.findall(r"\w+", t)) <= 10


def sin_venta(t: "Turno", burbujas: list) -> list:
    """Из ответа на «не про дело» — без вопросов-данных, просьбы номера и приглашений (остальное — как написала
    модель). Ничего не осталось — ответ как есть."""
    falta = set(agente.faltan_datos(t._lead_q())) & set(_DATOS)
    out = []
    for b in burbujas:
        if not isinstance(b, str):
            out.append(b)
            continue
        if tg_keyboards.asks_phone(b):
            continue                                   # просьба номера — пузырь целиком («…asi te tengo agendado»)
        frases = [f for f in _FRASE_RE.split(b) if f.strip()]      # и после смайлика — новая фраза
        sep = " "
        if len(frases) == 1 and "," in b:
            frases, sep = [f.strip() for f in b.split(",") if f.strip()], ", "   # «jaja ok, eres soltero?» — по запятой
        keep = [f for f in frases if not (_pide_datos(f, falta) or rag.pide_foto(f) or _es_oferta(f, t))]
        if len(keep) == len(frases):
            out.append(b)                                  # выкидывать нечего — пузырь как был
        elif keep:
            out.append(sep.join(keep))
    return out or burbujas


def sin_redoblar_datos(t: "Turno", burbujas: list) -> list:
    """Данные спросили в прошлом ответе (или уже дважды за разговор), он на это ничего не дал и звонок не просит (шутит,
    прощается, спрашивает своё) — вопрос анкеты из ответа модели убираем кодом, без переписывания; если шага не
    осталось — её лёгкий вопрос о нём (живой стенд 2026-11-26: «me retiro de molestarte» → «eres soltero?»; живой
    прогон 2026-11-27: «eres soltero?» в третий раз). Просит звонок — спросить недостающее можно (её правило)."""
    falta = set(agente.faltan_datos(t._lead_q())) & set(_DATOS)
    dio_algo = any(k in (t.mem.get("datos_turno") or {}) or k in t.datos for k in _DATOS)
    previo = (_turnos_bot(t.mem) or [[]])[0]
    if not falta or dio_algo or agente.quiso_llamada(t.mem, t.texto) \
            or not (any(_pide_datos(b, falta) for b in previo) or ya_no_pedir_datos(t, falta)):
        return burbujas
    out = []
    for b in burbujas:
        if isinstance(b, str) and _pide_datos(b, falta):
            # только вопросы-данные; остальной текст пузыря оставляем
            resto = " ".join(f for f in re.split(r"(?<=[.!?])\s+", b)
                             if f.strip() and not _pide_datos(f, falta)).strip()
            if resto:
                out.append(resto)
            continue
        out.append(b)
    # лёгкий вопрос «что для тебя важно в паре» кодом больше не дописываем (владелица 2026-11-29: у Ани такой
    # фразы нет — «если нет, убери»): ответ на его сообщение и всё
    return out or burbujas


# ── Вернуть к воронке (владелица 2026-11-29, «А и Б», «только чтобы без багов»): лёгкий вопрос убран, взамен —
# Б: три его вопроса с первой анкеты и ни одного данного — один раз позвать на звонок и спросить недостающее;
# А: вопрос по связке с его же вопросом (про возраст девушек — его возраст, «как это работает» — его работа),
# не чаще раза в два ответа, каждая фраза — один раз за разговор. Только агентство (у ивента свой путь), только на
# его вопрос, только если в ответе ещё нет вопросов; не на болтовню, прощание, после записи на звонок.
LLAMADA_EMBUDO = "si quieres, lo platicamos mejor en una llamada. para agendarla, "
_LIGADA = {"age": "para buscarte a alguien de tu edad, cuántos años tienes?",
           "profession": "para mostrarte mujeres que vayan contigo, a qué te dedicas?"}
_TEMA_LIGADO = {
    # про возраст девушек, не «¿qué edad tienes tú?» (Ане) и не «mayores de edad» (ревью 2026-11-29)
    "age": re.compile(r"qu[eé]\s+edades|qu[eé]\s+edad\s+tienen|cu[aá]ntos\s+a[nñ]os\s+tienen|"
                      r"de\s+qu[eé]\s+edad(?:es)?\s+(?:son|hay)|\bj[oó]venes\b", re.IGNORECASE),
    # «как это работает» про подбор, не «¿cómo funciona el pago / la llamada / el boleto?» (ревью 2026-11-29)
    "profession": re.compile(r"c[oó]mo\s+funciona(?!\s+(?:el\s+|la\s+|lo\s+)?(?:pago|llamada|videollamada|boleto|evento|"
                             r"transferencia|link|enlace))|qu[eé]\s+tipo\s+de\s+(?:mujer|chica)|c[oó]mo\s+(?:eligen|"
                             r"escogen|seleccionan)|compatib|a\s+qui[eé]n(?:es)?\s+(?:me\s+)?presentan", re.IGNORECASE),
}


# просьба его данных и без «?» («cuéntame tu edad y a qué te dedicas.») — slots_preguntados без «?» её не видит
_PIDE_DATO_RE = re.compile(r"\btu\s+edad\b|cu[aá]ntos\s+a[nñ]os\s+tienes|a\s+qu[eé]\s+te\s+dedicas|\b(?:eres|est[aá]s)\s+soltero|"
                           r"plat[ií]came\s+(?:un\s+poco\s+)?de\s+ti|cu[eé]ntame\s+(?:un\s+poco\s+)?de\s+ti", re.IGNORECASE)


def _es_pregunta(texto: str) -> bool:
    """Явный вопрос: «?» или «¿» (has_q считает вопросом и «como tú digas», «es bueno» — ревью 2026-11-29)."""
    return "?" in (texto or "") or "¿" in (texto or "")


def _preguntas_desde_anketa(t: "Turno") -> int:
    """Сколько его сообщений с вопросом с тех пор, как бот впервые спросил данные (вместе с этим сообщением)."""
    prior = list(t.mem.get("prior") or [])
    while prior and memory.autor(prior[-1]) == "lead":
        prior.pop()          # его последние сообщения (этот залп, с пометками фото/голоса) — считаем как одно ниже
    inicio = next((i for i, m in enumerate(prior) if memory.autor(m) in ("anna_bot", "anya_manual", "auto_saludo")
                   and _pide_datos(m.get("text") or "", set(_DATOS))), None)
    if inicio is None:
        return 0
    n = sum(1 for m in prior[inicio + 1:] if memory.autor(m) == "lead" and _es_pregunta(m.get("text") or ""))
    return n + (1 if _es_pregunta(t.texto or "") else 0)


def vuelta_al_embudo(t: "Turno", burbujas: list, sin_venta: bool) -> list:
    """Добавить к ответу шаг обратно к анкете (Б — звонок, А — вопрос по связке) или вернуть ответ как есть."""
    lead = t._lead_q()
    if sin_venta or not burbujas or t.respuesta_lista or t.link or t.reserva or lead.get("videocall_event_id"):
        return burbujas
    if t.ruta == "evento" or lead.get("interest") == "event" or t.tipo() == "evento":
        return burbujas
    texto = t.texto or ""
    if not _es_pregunta(texto) or _DESPIDE_RE.search(texto) or agente.quiso_llamada(t.mem, texto):
        return burbujas                                   # просит звонок — недостающее спросит её правило
    falta = [k for k in _DATOS if k in set(agente.faltan_datos(lead))]
    if not falta or any(k in (t.mem.get("datos_turno") or {}) or k in t.datos for k in _DATOS):
        return burbujas
    if any(isinstance(b, str) and ("?" in b or _PIDE_DATO_RE.search(b) or _pide_datos(b, set(_DATOS)) or rag.pide_foto(b))
           for b in burbujas):
        return burbujas          # в ответе уже есть вопрос или просьба (данные, фото — и без «?») — второй не добавляем
    salientes = " ".join(antirepeticion.normalizar(x) for x in rag._salientes(t.mem, 60))
    veces = datos_pedidos_veces(t, set(falta))
    # Б: три его вопроса с первой анкеты и ничего о себе — один раз за разговор; её правило «анкету не больше двух
    # раз» в силе: звонок с анкетой — только если данные спрашивали не больше одного раза
    if veces < 2 and antirepeticion.normalizar(LLAMADA_EMBUDO)[:40] not in salientes and _preguntas_desde_anketa(t) >= 3:
        partes = [p for k, p in agenda._PARTES_ANKETA if k in falta]
        return burbujas + [LLAMADA_EMBUDO + " ".join(partes)]
    # А: вопрос по связке — не сразу после вопроса о данных (в двух прошлых ответах его не было) и не больше одного
    # такого вопроса сверх её двух раз
    if veces >= 3 or any(_pide_datos(b, set(falta)) for turno in (_turnos_bot(t.mem) or [])[:2] for b in turno):
        return burbujas
    for k in falta:
        frase = _LIGADA.get(k)
        if frase and _TEMA_LIGADO[k].search(texto) and antirepeticion.normalizar(frase)[:30] not in salientes:
            return burbujas + [frase]
    return burbujas


# Живая проверка 2026-11-28: «y para ti que es lo mas importante en una pareja?» трижды за диалог (модель брала его из
# подсказки самопроверки), и на «¿y cómo pago?» — «es para uso interno…» (ответ на «зачем мои данные»). Кодом:
_PARA_QUE_PREG_RE = re.compile(r"por\s*qu[eé]|para\s+qu[eé]|necesari|privad|para\s+que\s+(?:es|lo|la|quieres)|"
                               r"comparte|seguridad|confian", re.IGNORECASE)
_PARA_QUE_FRASES = ("para uso interno", "para que podamos invitar mujeres para ti", "no la comparto con nadie")


# Ветка ивента (владелица 2026-11-28 по живой проверке): «подумаю» — не рассказ про агентство, а показать ивент;
# на вопрос про ивент — не только дата и место, а что там: ее факты event_what и event_attendees из базы знаний.
DUDA_FOTOS = ["claro, sin prisa 🤍", "te dejo unas fotos de eventos pasados para que veas el ambiente"]
DUDA_VIDEO = ["claro, sin prisa 🤍", "te dejo un video del evento para que veas cómo es"]
_PREGUNTA_EVENTO_RE = re.compile(r"\bcu[aá]ndo\b|\bd[oó]nde\b|\bqu[eé]\s+(?:es|hay|incluye)\b|\bc[oó]mo\s+es\b|"
                                 r"\bde\s+qu[eé]\s+se\s+trata\b|\binfo", re.IGNORECASE)


def duda_evento(texto: str, ruta: str, ya: dict, settings: dict) -> tuple[list[str], dict] | None:
    """«mmm lo pienso» в ветке ивента: спокойно и показать ивент — фото прошлых ивентов, если были — видео."""
    t = (texto or "").strip()
    if ruta != "evento" or "?" in t or len(t) > 60 or not agente._DUDA_EVENTO_RE.search(t) \
            or not interes.evento_vigente(settings):
        return None
    if not ya.get("foto_enviada"):
        return list(DUDA_FOTOS), {"send_event_photo": True}
    if not ya.get("video_enviado"):
        return list(DUDA_VIDEO), {"send_event_video": True}
    return ["claro, sin prisa 🤍"], {}


# Что рассказать на вопрос про ивент: её факты по порядку, каждый — один раз за разговор
VALOR_EVENTO = ("event_what", "event_attendees", "event_includes", "event_same_intention")
_QUE_HAY_RE = re.compile(r"qu[eé]\s+(?:hay|incluye|se\s+hace)|c[oó]mo\s+es\b|de\s+qu[eé]\s+se\s+trata",
                         re.IGNORECASE)


async def con_valor_evento(t: "Turno", burbujas: list) -> list:
    """Вопрос про ивент в ветке ивента: после даты и места — что там (ее факты из базы), то, что еще не звучало
    (до двух фактов). Свой повтор уже сказанного факта модель не шлет (тест владелицы 2026-11-29: на «que hay en el
    evento?» повторила «es una noche para conocer…» и больше ничего)."""
    if t.ruta != "evento" or not interes.evento_vigente(t.settings) or not burbujas:
        return burbujas
    if not (interes.pregunta_evento(t.texto or "") or _PREGUNTA_EVENTO_RE.search(t.texto or "")):
        return burbujas
    try:
        import knowledge
        por_id = {r.get("id"): r for r in await knowledge.records()}
    except Exception:
        logger.exception("agent: факты ивента не прочитались — без рассказа")
        return burbujas
    norm = antirepeticion.normalizar
    antes = norm(" ".join(x for turno in (_turnos_bot(t.mem) or []) for x in turno))
    hechos = [((por_id.get(k) or {}).get("contenido_es") or "").strip() for k in VALOR_EVENTO]
    hechos = [h for h in hechos if h]
    dichos = [h for h in hechos if norm(h)[:40] in antes]
    # модель повторила факт, который уже звучал раньше, — этот пузырь (или предложение) убираем
    if dichos:
        limpias = []
        for b in burbujas:
            if not isinstance(b, str):
                limpias.append(b)
                continue
            frases = [f for f in re.split(r"(?<=[.!?])\s+", b)
                      if f.strip() and not any(norm(h)[:40] in norm(f) for h in dichos)]
            if frases:
                limpias.append(" ".join(frases))
        burbujas = limpias or burbujas
    if any(guion_evento.TARJETA_INICIO in (x or "") for x in rag._salientes(t.mem)):
        return burbujas      # карточка с описанием ивента уже была — не пересказываем (аудит 2026-12-11)
    ahora = norm(" ".join(b for b in burbujas if isinstance(b, str)))
    nuevos = [h for h in hechos if h not in dichos and norm(h)[:40] not in ahora][:2]
    if not nuevos:
        return burbujas
    valor = " ".join(nuevos)
    # после даты и места; их нет в ответе модели (на кнопку «El evento» дату ставит код перед ним) — первым, до ее
    # вопроса «platicame de ti…» (было после вопроса: тест владелицы 2026-11-29)
    i = next((n + 1 for n, b in enumerate(burbujas) if isinstance(b, str)
              and re.search(r"\d|diciembre|enero|cdmx|canc[uú]n", b, re.IGNORECASE)), 0)
    return burbujas[:i] + [valor] + burbujas[i:]


def sin_para_que_fuera(t: "Turno", burbujas: list) -> list:
    """Объяснение «зачем данные/фото» — только если он спросил зачем; иначе такой пузырь (предложение) убираем."""
    if _PARA_QUE_PREG_RE.search(t.texto or ""):
        return burbujas
    out = []
    for b in burbujas:
        if isinstance(b, str) and any(f in b.lower() for f in _PARA_QUE_FRASES):
            resto = " ".join(f for f in re.split(r"(?<=[.!?])\s+", b)
                             if f.strip() and not any(x in f.lower() for x in _PARA_QUE_FRASES)).strip()
            if resto:
                out.append(resto)
            continue
        out.append(b)
    return out or burbujas


# «что для тебя самое важное в паре» в любых словах модели (владелица 2026-11-29: у Ани такой фразы нет — убрать)
_LIGERA_RE = re.compile(r"(?:qu[eé]\s+es\s+)?lo\s+m[aá]s\s+importante\s+(?:para\s+ti\s+)?(?:en|de)\s+una\s+(?:pareja|relaci[oó]n)",
                        re.IGNORECASE)


def sin_ligera_repetida(t: "Turno", burbujas: list) -> list:
    """Вопрос «что для тебя важно в паре» не шлем совсем (владелица 2026-11-29: у Ани такой фразы нет): предложение с ним
    вырезаем, остальной текст пузыря оставляем. Раньше — не чаще раза в три ответа и не после ссылки (2026-11-28)."""
    out = []
    for b in burbujas:
        if isinstance(b, str) and _LIGERA_RE.search(b):
            resto = " ".join(f for f in re.split(r"(?<=[.!?])\s+", b) if f.strip() and not _LIGERA_RE.search(f)).strip()
            if resto:
                out.append(resto)
            continue
        out.append(b)
    return out or burbujas


def descripcion_evento(lead: dict, mem: dict, ruta: str, settings: dict) -> list[str]:
    """Её описание ивента (greeting_event без «Hola, soy Anna» и анкеты), с реальными датой и местом:
    лид после общего приветствия выбрал ивент, ивент впереди, описание ещё не звучало. Иначе []."""
    ya = mem.get("ya_hecho") or {}
    if ruta != "evento" or not interes.evento_vigente(settings) or not ya.get("presentacion"):
        return []
    if any(guion_evento.TARJETA_INICIO in (x or "") for x in rag._salientes(mem)):
        return []          # карточка ивента уже была (сценарий Риты) — описание не вставляем перед «gracias por las fotos!»
    out = [agente.render(b, settings) for b in rag._desc_evento(mem, mem.get("by_id") or {})]
    return [b.strip() for b in out if b and b.strip()]


# Фразы, отсылающие к странице/ссылке, — только если сама ссылка в этом ответе есть (2026-11-26:
# «en la pagina del boleto puedes ver fotos» без ссылки — «а что за ссылка?»)
# только страница/ссылка ивента: «link» звонка («te mando el link» — LINK_LUEGO) — законно (регресс 2026-11-26)
_PAGINA_RE = re.compile(r"\bp[aá]gina\b|\b(?:link|enlace|liga)\s+(?:del?|para\s+(?:el|tu))\s+(?:boleto|evento)\b",
                        re.IGNORECASE)


def sin_pagina_sin_link(mensajes: list) -> list:
    textos = [m for m in mensajes if isinstance(m, str)]
    if any(rag._URL_RE.search(m) for m in textos):
        return mensajes
    out = []
    for m in mensajes:
        if isinstance(m, str) and _PAGINA_RE.search(m):
            # кусок до смайлика — тоже отдельная фраза («…9 de diciembre 😊 en la pagina…»)
            partes = _FRASE_RE.split(m)
            m = " ".join(p for p in partes if p.strip() and not _PAGINA_RE.search(p)).strip()
            if not m:
                continue
        out.append(m)
    return out


_FRASE_RE = re.compile(r"(?<=[.!?])\s+|(?<=[\U0001F300-\U0001FAFF☀-➿❤️])\s+")


def sin_link_vacio(textos: list[str], settings: dict) -> list[str]:
    """Ссылки на билет еще нет в CRM — её строку со ссылкой ([event_link]) не даем (2026-12-10: модель
    получала пустой маркер, защита его отбрасывала, и модель сочиняла свой порядок и ссылку)."""
    if (settings.get("event_link") or "").strip():
        return list(textos)
    return [x for x in textos if "[event_link]" not in x]


# Спасибо за фото перед ссылкой на билет: без смайлика — в её приглашении уже ☺️ (не больше одного за ответ)
GRACIAS_FOTOS_EVENTO = "gracias por las fotos!"


async def evento_tras_fotos(t: "Turno") -> dict | None:
    """Фото пришло в этом сообщении (без вопроса рядом), ветка ивента: её приглашение из agente.invitar_evento —
    ссылка на билет и отдельно приглашение со временем звонка. Все проверки (анкета, уже звали, ссылку давали,
    отказался, хочет сразу билет) — там же. Иначе None."""
    texto = t.texto or ""
    if t.tipo() != "evento" or "[фото одобрено" not in texto or not interes.evento_vigente(t.settings):
        return None
    resto = re.sub(r"\[[^\]]*\]", " ", texto).strip()
    if resto and agente.has_q(resto):
        return None                                         # спросил что-то вместе с фото — отвечает модель
    cita = await agente.invitar_evento(t._lead_q(), t.mem, texto)
    if not cita or not cita.get("messages") or (cita.get("agenda") or {}).get("falta"):
        return None
    return cita


def manda_fotos(texto: str, pide_modelo: bool, video: bool, ya: dict) -> bool:
    """Слать ли фото прошлых ивентов в этом ответе. Модель решила сама — да. С первым видео — тоже, когда он сам
    спросил про ивент (2026-11-28); на нажатие кнопки «El evento» только видео (владелица 2026-11-29: «зачем фото
    кинул»). Уже слали — нет."""
    if ya.get("foto_enviada"):
        return False
    boton = (texto or "").strip() in tg_keyboards.INTEREST_LABELS
    # «что там будет?» — рассказать и показать (владелица 2026-11-28), даже если видео уже было
    return pide_modelo or (video and not boton) or bool(_QUE_HAY_RE.search(texto or ""))


def pregunta_al_final(result: dict) -> None:
    """Если после ответа уйдут видео/фото ивента — просьба о номере (с кнопкой) переезжает в
    after_media: она должна быть последней, под ней кнопка «поделиться» (2026-11-26)."""
    if not (result.get("send_event_video") or result.get("send_event_photo")):
        return
    msgs = list(result.get("messages") or [])
    if msgs and isinstance(msgs[-1], str) and tg_keyboards.asks_phone(msgs[-1]) and len(msgs) > 1:
        result["messages"] = msgs[:-1]
        result["after_media"] = list(result.get("after_media") or []) + [msgs[-1]]


# Её фраза о номере, если модель в нужный ход не попросила сама (страховка кодом, 2026-11-26)
PIDE_WHATSAPP = "y me pasas tu número? asi te tengo agendado 🤍"  # её выбор 2026-11-26: номер, не «WhatsApp»


def _textos_enviados(mem: dict) -> list[str]:
    out = []
    salientes = rag._salientes(mem)
    # 100 букв, не 60: фраза Риты после «Sí» начинается как её приглашение на звонок (2026-12-10). Сравниваем до
    # первого маркера ([event_link] и т.п.): в истории на его месте уже подставлено значение (ревью 2026-12-10)
    def clave(t: str) -> str:
        return antirepeticion.normalizar(t.split("[", 1)[0] or t)[:100]
    for n, ts in _textos().items():
        if any(clave(t) in antirepeticion.normalizar(s) for t in ts for s in salientes if t):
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
        "mensaje_del_cliente": (texto or "").replace(agente.RED_APROBADA, "[ya revisaste su Instagram y está bien; no mandó fotos]")
                                            .replace("[фото одобрено]", "[foto recibida]"),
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
# «separado», «divorciado», «viudo» о себе — не в браке, как холост (решение владелицы 2026-11-01); «divorciada» — о ней
_ESTADO_CIVIL_RE = re.compile(r"\b(?:separad|divorciad|viud)os?\b", re.IGNORECASE)
_NO_ESTADO_RE = re.compile(r"\bno\s+(?:soy|estoy)\s+(?:separad|divorciad|viud)", re.IGNORECASE)
# обещание часа на потом вместо конкретного часа (L015, 2026-11-01)
_HORA_LUEGO_RE = re.compile(r"\bte\s+(?:confirmo|aviso|escribo|digo|paso|mando)\b.{0,30}\ben\s+cuanto\b|"
                            r"\ben\s+cuanto\s+(?:tenga|est[eé]|sepa|revise|vea)\b|"
                            r"\b(?:te\s+)?(?:aviso|confirmo|digo|paso|mando)\s+(?:la|una|tu)\s+hora\b|"
                            r"\bprimera\s+hora\s+libre\b|\bcuando\s+tenga\s+(?:la|una)\s+hora\b|"
                            r"\bhora\s+exacta\b.{0,30}\b(?:te\s+)?(?:aviso|confirmo|digo|escribo)\b", re.IGNORECASE)
_GRACIAS_FOTO_RE = re.compile(r"gracias\s+(?:por\s+)?(?:las|tus|la|tu)\s+fotos?\b", re.IGNORECASE)
_OFICINA_DATOS_RE = re.compile(r"\bnecesito\s+saber\b|\bme\s+falta\s+saber\b|\bpara\s+(?:poder\s+)?avanzar\b",
                               re.IGNORECASE)
_DATOS = ("is_single", "age", "profession")
# обещания о том, что будет с его фото (приватность) — не из её текстов (её переписка 2026-11-01)
_PRIVACIDAD_RE = re.compile(r"\bno\s+(?:la|las|lo|los)\s+(?:comparto|compartimos|muestro|mostramos|publico)|"
                            r"\bsolo\s+(?:es\s+)?para\s+m[ií]\b|\bconfidencial|\bnadie\s+m[aá]s\s+(?:las?|los?)\s+ve",
                            re.IGNORECASE)
# подтверждение звонка своими словами — только после успешного reservar (L019 #5, решение владелицы 2026-11-01)
_CONFIRMA_RE = re.compile(r"\bnos\s+(?:escuchamos|vemos|hablamos|conectamos|llamamos|platicamos)\b|\bte\s+confirmo\b|"
                          r"\bquedamos\b|\bqueda\s+(?:entonces|as[ií]|confirmad)|"
                          r"\b(?:hablamos|platicamos)\s+(?:hoy|ma[nñ]ana|el\s+\w+)\s+a\s+las\b", re.IGNORECASE)

# день и час звонка до анкеты и фото (её переписка #7, 2026-11-01)
_PIDE_DIA_RE = re.compile(r"\bqu[eé]\s+d[ií]a\b|\ba\s+qu[eé]\s+hora\b|\bhoy\s+o\s+(?:ma[nñ]ana|prefieres|otro)\b|"
                          r"\bcu[aá]ndo\s+te\s+(?:queda|acomoda|va)\b|\bqu[eé]\s+horario\b", re.IGNORECASE)

_NO_ENTENDIO_RE = re.compile(r"\W*(?:qu[eé]|c[oó]mo|mande|perd[oó]n|no\s+entend[ií](?:\s+nada)?)\W*", re.IGNORECASE)
# религия и язык девушек без факта (ANNA_RULES 5, 2026-10-26) — не утверждать (B01, C23); язык ивента — ниже
_SIN_FICHA_RE = re.compile(r"\bcat[oó]lic\w*|\breligi[oó]n\w*|\breligios[oa]s?\b|\bortodox\w*|\bcristian\w*|"
                           r"\bhablan?\b[^.?!]{0,30}\b(?:espa[nñ]ol|ingl[eé]s|ruso)\b", re.IGNORECASE)
# язык девушек ивента — факт владелицы 2026-11-03 (event_women_language): пересказ своими словами проходит, если факт
# найден в этом ходе, сказано «la mayoría» (или «muchas», «casi», «varias») и нет новых подробностей («todas»,
# «perfecto», «nativo», другие языки). Факт агентства языков не называет — «hablan español» в агентстве по-прежнему
# без опоры
_IDIOMA_FICHA = "event_women_language"
_IDIOMA_RE = re.compile(r"\bhablan?\b[^.?!]{0,30}\b(?:espa[nñ]ol|ingl[eé]s|ruso)\b", re.IGNORECASE)
_IDIOMA_CUANTAS_RE = re.compile(r"\b(?:la\s+)?mayor[ií]a\b|\bmuchas\b|\bcasi\s+todas\b|\bvarias\b", re.IGNORECASE)
_IDIOMA_DE_MAS_RE = re.compile(r"(?<!casi\s)\btod[ao]s\b|\bperfect\w*|\bfluid\w*|\bnativ\w*|\bmuy\s+bien\b|"
                               r"\bsin\s+problema|\bfranc[eé]s\b|\balem[aá]n\b|\bitalian\w*|\bportugu[eé]s\b|"
                               r"\bchino\b|\bjapon[eé]s\b|\bucranian\w*", re.IGNORECASE)


_PROCESO_RE = re.compile(
    r"\b(?:se\s+puede|puedes|podemos|es|hacemos|se\s+hace|todo)\b[^.?!]{0,40}\b(?:en\s+l[ií]nea|online|a\s+distancia|"
    r"virtual(?:mente)?)\b|\bvisas?\b[^.?!]{0,40}\b(?:te\s+ayudamos|nosotros|se\s+tramita|no\s+hay\s+problema|incluid)|"
    r"\b(?:te\s+ayudamos|nos\s+encargamos)\b[^.?!]{0,30}\b(?:visa|mudanza|traerla|papeles)\b", re.IGNORECASE)
_APLAZA_RE = re.compile(r"\b(?:lo\s+vemos|lo\s+platicamos|te\s+lo\s+platico|lo\s+hablamos|vemos)\b[^.?!]{0,30}"
                        r"\bllamada\b|\ben\s+(?:la|nuestra)\s+llamada\b", re.IGNORECASE)
_HORA_EVENTO_Q_RE = re.compile(r"\ba\s+qu[eé]\s+hora\s+(?:empieza|comienza|inicia|es|arranca)|\bhora\s+de\s+(?:inicio|entrada)|"
                               r"\bqu[eé]\s+hora\s+(?:empieza|es\s+el\s+evento|comienza)", re.IGNORECASE)


# О девушках без факта (решение владелицы 2026-11-03, итог): выдумка — только конкретное утверждение: сколько их, что
# большинство или все такие. «puede haber chicas que…», «depende de cada chica», «algunas sí, otras no» с вопросом о
# нём — можно.
_GENERALIZA_RE = re.compile(
    r"\b(?:la\s+mayor[ií]a|casi\s+todas|todas|ninguna|muchas|pocas)\s+(?:de\s+(?:las|nuestras)\s+(?:chicas|mujeres)\s+)?"
    r"(?:son|es|tienen|tiene|hablan|habla|cocinan|cocina|miden|mide|quieren|quiere|buscan|busca|est[aá]n|est[aá]|van|"
    r"creen|cree|practican|practica|viven|vive|no\s+tienen|no\s+tiene)\b|"
    r"\b(?:las|nuestras)\s+(?:chicas|mujeres)\s+(?:son|tienen|miden|cocinan|practican)\s+(?:muy|bastante|todas|siempre)\b",
    re.IGNORECASE)
_RESERVA_RE = re.compile(r"\bpuede\s+haber\b|\bdepende\b|\balgun[oa]s\b|\bcada\s+(?:chica|una)\b", re.IGNORECASE)


def _sin_reserva(b: str) -> str:
    """Без предложений-оговорок («puede haber chicas religiosas, depende de cada una») без «большинства» и «всех»."""
    partes = re.split(r"(?<=[.!?])\s+", b or "")
    return " ".join(x for x in partes if not (_RESERVA_RE.search(x) and not _GENERALIZA_RE.search(x)))


def _sin_aplazar(b: str) -> str:
    """Без предложений «eso lo vemos en la llamada…»: упоминание темы, отложенное на звонок, — не утверждение
    (прогон 2026-11-03 S15a: «…incluyendo si para ti es importante la religión» резалось дважды)."""
    partes = re.split(r"(?<=[.!?])\s+", b or "")
    return " ".join(x for x in partes if not _APLAZA_RE.search(x))


def _idioma_de_ficha(b: str, fichas_ids: set[str]) -> bool:
    """Всё, что поймал _SIN_FICHA_RE, — про язык девушек ивента и опирается на найденный факт."""
    if _IDIOMA_FICHA not in fichas_ids or _IDIOMA_DE_MAS_RE.search(b) or not _IDIOMA_CUANTAS_RE.search(b):
        return False
    return all(_IDIOMA_RE.fullmatch(m.group(0)) for m in _SIN_FICHA_RE.finditer(b))

# «роботно» из прогона сценариев 2026-11-01 — замечание и переписать; не вышло — лучший вариант уходит (не тишина)
_TONO = [
    (re.compile(r"\bsi\s+tienes\s+(?:alguna\s+)?(?:otra\s+)?(?:duda|pregunta)|\bcualquier\s+(?:otra\s+)?(?:duda|cosa)|"
                r"\bo\s+tienes\s+(?:alguna\s+)?otra\s+(?:duda|pregunta)|\bcu[eé]ntame\s+si\s+tienes\s+alguna",
                re.IGNORECASE), "sin colas de «si tienes alguna duda»"),
    (re.compile(r"\bte\s+gustar[ií]a\s+(?:saber|conocer\s+m[aá]s|que\s+te\s+(?:cuente|platique|explique))|"
                r"\bqu[eé]\s+te\s+(?:har[ií]a|ayudar[ií]a\s+a)\s+decidir|\bquieres\s+que\s+te\s+(?:cuente|platique|explique)|"
                r"\bprefieres\s+que\s+te\s+(?:cuente|platique)|\bte\s+animas\b", re.IGNORECASE),
     "sin vender («¿te gustaría saber…?», «¿qué te haría decidirte?»): contesta y, si viene al caso, una pregunta ligera sobre él"),
    (re.compile(r"\b(?:seguir|continuar|seguimos|continuamos)\s+con\s+(?:el\s+proceso|tu\s+registro)|\btu\s+registro\b|\bcomo\s+siguiente\s+paso|\bentiendo\s+tu\s+duda|"
                r"^\W*perfecto\b", re.IGNORECASE), "sin frases de oficina («seguir con el proceso», «¡Perfecto!»)"),
    (re.compile(r"\bme\s+avisas\b|\bav[ií]same\b", re.IGNORECASE), "sin «me avisas»: corto y cálido"),
    (re.compile(r"\bte\s+aviso\s+(?:del|de\s+los|cuando|con\s+tiempo|en\s+cuanto)\b", re.IGNORECASE),
     "sin «te aviso…» sin fecha concreta: di lo que hay y un paso"),
    # личное лида (мама, дети, застенчивый) — без пластика, как Аня: «ah ok» или без комментария (решение 2026-11-03)
    (re.compile(r"\bqu[eé]\s+(?:bonito|lindo|padre|tierno)\s+que\b|\bme\s+(?:encanta|alegra)\s+(?:mucho\s+)?(?:que|saber)\b|"
                r"\bes\s+(?:muy\s+)?normal\s+(?:sentir|ser|estar)|\bno\s+te\s+preocupes\s+por\s+eso\b|"
                r"\beso\s+(?:habla|dice)\s+(?:muy\s+)?bien\s+de\s+ti\b|\bqu[eé]\s+(?:bonita|linda)\s+relaci[oó]n\b",
                re.IGNORECASE), "sin frases de plástico ante lo personal: «ah ok» o nada, y sigue con lo que falta"),
]
_HORA_TXT_RE = re.compile(r"\b\d{1,2}(?::\d{2})?\s*(?:a\.?\s?m|p\.?\s?m)\b", re.IGNORECASE)


_PIROPO_RE = re.compile(r"\b(?:lind[ao]|guap[ao]|hermos[ao]|bonit[ao]|bell[ao]|precios[ao]|mirada|sonrisa|me\s+encantas|"
                        r"que\s+ojos|chula)\b|😍|🥰|😘|❤", re.IGNORECASE)
_COMO_ESTAS_RE = re.compile(r"\bc[oó]mo\s+(?:est[aá]s|te\s+encuentras|te\s+va|has\s+estado|amaneciste)\b(?!\s+con\b)|"
                            r"\bqu[eé]\s+tal\s+(?:est[aá]s|tu\s+d[ií]a|todo)\b", re.IGNORECASE)
_BIEN_RE = re.compile(r"\bbien\b|\bexcelente\b|\bsuper\b|\bgenial\b", re.IGNORECASE)
# «на звонке» — не чаще одного раза в три ответа (решение владелицы 2026-11-03, задача 2)
LLAMADA_DIFIERE_RE = re.compile(
    r"\b(?:lo|eso\s+lo|los\s+detalles\s+(?:te\s+)?los)\s+(?:vemos|platicamos|hablamos|revisamos|vemos\s+bien)\b[^.?!]{0,25}"
    r"\bllamada\b|\bte\s+lo\s+(?:platico|cuento|explico)\s+en\s+(?:la|nuestra)\s+llamada\b|"
    r"\ben\s+(?:la|nuestra)\s+llamada\s+(?:te\s+)?(?:platico|platicamos|vemos|cuento|explico|lo\s+vemos)\b|"
    r"\bdetalles?\s+(?:te\s+los\s+)?(?:platico|vemos)\s+en\s+la\s+llamada\b|"
    # «podemos encontrarte una chica que cumpla…», «todos los criterios… en la llamada» — та же отговорка, та же частота
    r"\bpodemos\s+encontrarte\s+(?:a\s+)?una\s+chica\s+que\s+cumpla|\btodos\s+los\s+criterios\b", re.IGNORECASE)
_STOP = set("de la el en y a que los las un una es te tu mi por para con lo se no si mas muy o como del al su".split())


def _palabras(x: str) -> set[str]:
    return {w for w in antirepeticion.normalizar(x).split() if len(w) > 2 and w not in _STOP}


def difiere_a_llamada(b: str) -> bool:
    return bool(LLAMADA_DIFIERE_RE.search(b or ""))


def eco_tras_si(t: "Turno", b: str) -> bool:
    """Он ответил коротко («ok», «sí», «va»), а пузырь пересказывает прошлое сообщение бота (живой прогон 2026-11-29:
    на «ok» повторил «no tenemos catálogo… te muestro perfiles»)."""
    if not isinstance(b, str) or not _RESPUESTA_CORTA_RE.match((t.texto or "").strip()):
        return False
    limpio = lambda x: {w.strip(".,;:!?¿¡…'\"") for w in _palabras(x)} - {""}      # noqa: E731
    pb = limpio(b)
    if len(pb) < 4:
        return False
    return any(len(pb & limpio(x)) >= 0.5 * len(pb) for x in (_turnos_bot(t.mem) or [[]])[0])


_SI_CORTO_RE = re.compile(r"^\W*(?:s[ií]+|sip|claro|va|dale|perfecto|de\s+acuerdo|listo|sale|por\s+supuesto|ok|okay|"
                          r"me\s+parece|esta\s+bien|est[aá]\s+bien|bueno)\W*$", re.IGNORECASE)


def catalogo_si(t: "Turno") -> list[str] | None:
    """Её «no manejamos un catalogo… Que te parece si te enseño los perfiles…» — он согласился («ok», «sí»): её
    следующий шаг дословно, без модели (живой прогон 2026-11-29: на «ok» модель пересказала каталог своими словами).
    Нет данных — недостающее с причиной; нет фото — её просьба о фото; всё есть — её «estas disponible…?»."""
    if not _SI_CORTO_RE.match((t.texto or "").strip()):
        return None
    clave = antirepeticion.normalizar(servicio.CATALOGO)[:50]
    if not any(clave in antirepeticion.normalizar(x) for x in (_turnos_bot(t.mem) or [[]])[0]):
        return None
    lead = t._lead_q()
    if lead.get("videocall_event_id"):
        return None
    falta = [k for k in _DATOS if k in set(agente.faltan_datos(lead))]
    if falta:
        return ["para enseñártelos, " + " ".join(p for k, p in agenda._PARTES_ANKETA if k in falta)]
    if not lead.get("photo_received"):
        return [servicio.FOTOS]
    return [servicio.CATALOGO_LLAMADA]


def _tono_turno(t: "Turno", propios: list[str]) -> list[str]:
    """Роботное из прогонов (задача 3 владелицы 2026-11-03): «jaja gracias» без комплимента, «¿cómo estás?» без ответа,
    её приветствие своими словами второй раз, «обсудим на звонке» чаще раза в три ответа."""
    notas = []
    texto = t.texto or ""
    if any(re.match(r"^\W*jaja\w*\s+gracias", b, re.IGNORECASE) for b in propios) and not _PIROPO_RE.search(texto) \
            and not situaciones.cita_con_anna(texto):
        notas.append("No te hizo ningún cumplido: sin «jaja gracias»; contesta lo suyo.")
    if _COMO_ESTAS_RE.search(texto) and not any(_BIEN_RE.search(b) for b in propios + list(t.saludo)):
        notas.append("Te preguntó cómo estás: contesta corto como persona («muy bien, gracias»), y luego el paso.")
    presentados = [x for x in [servicio.BIENVENIDA, servicio.bienvenida_tras_saludo()] + list(t.saludo)
                   + [m.get("text") or "" for m in t.mem.get("prior") or [] if memory.autor(m) != "lead"]
                   if len(x or "") > 150]
    for b in propios:
        pb = _palabras(b)
        if len(pb) >= 8 and any(len(pb & _palabras(x)) >= 0.55 * len(pb) for x in presentados):
            notas.append(f"Ya te presentaste (agencia, mujeres de Rusia, Ucrania y Bielorrusia…): no lo repitas con otras "
                         f"palabras: «{b[:80]}». Contesta lo que preguntó.")
            break
    eco = [b for b in propios if eco_tras_si(t, b)]
    if eco:
        notas.append(f"Te contestó «{texto.strip()[:20]}» a lo que le dijiste: no le repitas lo mismo ({eco[0][:80]}). "
                     "Tómalo como un sí y sigue con el paso que falta, corto.")
    if _OBJECION_RE.search(texto) and any(re.search(r"\bllamada\b", b, re.IGNORECASE) for b in propios):
        notas.append("Ante una duda no lo mandes a la llamada: reconócelo corto, un dato si lo hay y un paso ligero.")
    if re.search(r"\bc[oó]mo\s+funciona", texto, re.IGNORECASE) and any(difiere_a_llamada(b) for b in propios):
        notas.append("Te preguntó cómo funciona: contéstalo (texto como_funciona o con tus palabras), no lo mandes a la llamada.")
    if any(difiere_a_llamada(b) for b in propios):
        antes = [x for turno in (_turnos_bot(t.mem) or [])[:2] for x in turno]
        if any(difiere_a_llamada(x) for x in antes):
            notas.append("Ya lo mandaste a la llamada hace poco: no otra vez. Di lo que sí sabes (fichas, textos de Anna) "
                         "o pregúntale qué es importante para él (por ejemplo «que edad te gustaria?», «y tu tienes "
                         "hijos?»), corto.")
    return notas


def tono(t: "Turno", burbujas: list[str]) -> list[str]:
    """Замечания о тоне кодом (её правила, ANNA_RULES 2): хвосты, продажа, канцелярит, «me avisas», Инстаграм без его
    вопроса, несколько часов в одном ответе."""
    suyos = {x for ts in _textos().values() for x in ts} | set(t.suyos) | {x for ts in t.listos.values() for x in ts}
    propios = [b for b in burbujas if b not in suyos]
    notas = [f"{msg}: «{b}»." for rx, msg in _TONO for b in propios if rx.search(b)]
    lead_ig = "instagram" in (t.texto or "").lower() or any(
        "instagram" in (m.get("text") or "").lower() for m in t.mem.get("prior") or [] if memory.autor(m) == "lead")
    notas += [f"No le ofrezcas Instagram, él no lo mencionó: «{b}»." for b in propios
              if re.search(r"\btu\s+instagram\b", b, re.IGNORECASE) and not lead_ig]
    notas += _tono_turno(t, propios)
    sin_rango = [re.sub(r"\bde\s+\d[^.?!]{0,15}?\s+a\s+(?:las\s+)?\d{1,2}(?::\d{2})?\s*(?:a\.?\s?m|p\.?\s?m)\b", " ", b,
                        flags=re.IGNORECASE) for b in propios]           # её часы работы «de 9am a 4pm» — не предложение
    horas = {antirepeticion.normalizar(h) for b in sin_rango for h in _HORA_TXT_RE.findall(b)}
    if len(horas) > 1 and not t.reserva:
        notas.append("Ofrece UNA sola hora (la primera libre), no varias.")
    return notas


def _habla_evento(b: str, t: "Turno") -> bool:
    """Пузырь рассказывает об ивенте (название, дата или тема из карточки). Предложение часа звонка — нет."""
    if t.slots and _es_oferta(b, t):
        return False
    nb = antirepeticion.normalizar(b)
    s = t.settings or {}
    tema = antirepeticion.normalizar(s.get("event_theme_phrase") or "")
    tema = " ".join(tema.split()[-3:]) if len(tema.split()) >= 3 else tema   # «…noche de mascaras» (V1 2026-11-03)
    marcas = ["connect night", interes.render_evento("[event_date]", s) or "", tema]
    return any(m and antirepeticion.normalizar(m) in nb for m in marcas if len(antirepeticion.normalizar(m)) >= 6)


def separar_pegados(t: "Turno", burbujas: list[str]) -> list[str]:
    """Её текст, приклеенный к своей фразе («¡Gracias por las fotos! 😊 tienes tiempo para una llamada…»), — два пузыря,
    её текст дословно (решение владелицы 2026-11-01: без лишних переписываний). Приклеен её конец («…cerca. Y por
    último, mándame unas fotos…», L016 #2) — её текст целиком."""
    suyos = [x for ts in _textos().values() for x in ts] + t.suyos + [x for ts in t.listos.values() for x in ts]
    suyos = sorted({x for x in suyos if len(x) > 15}, key=len, reverse=True)
    out: list[str] = []
    for b in burbujas:
        hecho = False
        if b not in suyos:
            for i in [m.end() for m in re.finditer(r"[.!?😊🤍][\s.!?😊🤍]*", b)]:
                cabeza, cola = b[:i].strip(), b[i:].strip()
                if not cola or len(cabeza) > 200:
                    continue
                nc = antirepeticion.normalizar(cola).rstrip(" ./:")
                for s_ in suyos:
                    ns = antirepeticion.normalizar(s_).rstrip(" ./:")
                    if nc == ns or (len(nc) >= 25 and ns.endswith(" " + nc)):
                        out += [cabeza, s_]
                        hecho = True
                        break
                if hecho:
                    break
        if not hecho:
            out.append(b)
    return out


_PRECIO_FRASE_RE = re.compile(r"\$|\bmxn\b|\busd\b|\bcuesta\b|\bprecio\b|\bboleto\b|\bentrada\b", re.IGNORECASE)
# «¿Tienes Instagram? Si prefieres, puedes pasarme tu cuenta» — его Инстаграм, когда он о нём не говорил (L019 #2)
_IG_SUYO_RE = re.compile(r"\binstagram\b|\btu\s+(?:cuenta|usuario|ig)\b", re.IGNORECASE)


def quitar_repetido(t: "Turno", burbujas: list[str]) -> list[str]:
    """Кодом, без переписываний (прогон 2026-11-02): фраза, которая уже есть в её приветствии этого ответа или в другом
    пузыре (L019 #1 — её BIENVENIDA второй раз кусками; C25 — её COMO_FUNCIONA и та же фраза своими словами), второй
    рассказ об ивенте после её приветствия ивента (A22, C32: иначе переписывания и «Eso te lo platico…» вместо ответа),
    предложение прислать его Инстаграм, когда он о нём не говорил. Её тексты не трогаем."""
    suyos = {x for ts in _textos().values() for x in ts} | set(t.suyos) | {x for ts in t.listos.values() for x in ts}

    def norm(x: str) -> str:
        return antirepeticion.normalizar(x).rstrip(" ./:")

    lead_ig = "instagram" in (t.texto or "").lower() or any(
        "instagram" in (m.get("text") or "").lower() for m in t.mem.get("prior") or [] if memory.autor(m) == "lead")
    saludo = [agente.render(x, t.settings) or x for x in t.saludo]     # метки [event_*] — как уйдут лиду
    ev_visto = any(_habla_evento(b, t) for b in saludo)
    out: list[str] = []
    for i, b in enumerate(burbujas):
        if b in suyos:
            out.append(b)
            continue
        resto = [norm(x) for x in out + saludo + [y for y in burbujas[i + 1:] if y in suyos]]
        if len(norm(b)) >= 20 and any(norm(b) in r for r in resto):
            continue
        if norm(b) and any(norm(y).startswith(norm(b)) for y in burbujas[i + 1:] if y in suyos):
            continue          # «muchas gracias!» и её «Muchas gracias! Y por último…» — двойное спасибо (прогон 2026-11-03)
        frases: list[str] = []
        repetidas = 0
        for f in rag._sentences(b) or [b]:
            nf = norm(f)
            if len(nf) >= 20 and any(nf in r for r in resto):
                repetidas += 1
                continue
            if _habla_evento(f, t):
                if ev_visto and not _PRECIO_FRASE_RE.search(f):     # цену, о которой спросил, не режем
                    continue
                ev_visto = True
            if not lead_ig and "@" not in f and _IG_SUYO_RE.search(f):
                continue
            frases.append(f)
        # от повтора остался обрывок («¡Hola!») — пузырь целиком не нужен
        resto_txt = " ".join(frases)
        if frases and not (repetidas and len(norm(resto_txt)) < 20 and not re.search(r"[\d$?]|mxn|usd", resto_txt,
                                                                                         re.IGNORECASE)):
            out.append(" ".join(frases))
    return out or burbujas


_EDAD_SUELTA_RE = re.compile(r"(?<![\d:$.,/])\b([2-7]\d)\b(?![:.,/]?\d)(?!\s*(?:%|mil\b|pesos|usd|d[oó]lares|hrs?\b|"
                             r"horas|am\b|pm\b|min|de\s+(?:la|enero|febrero|marzo|abril|mayo|junio|julio|agosto|"
                             r"septiembre|octubre|noviembre|diciembre)))", re.IGNORECASE)


def datos_tras_si(texto: str, lead: dict) -> dict:
    """«sí, 35, abogado» на «¿Quieres ir?»: возраст (голое число 28–76) и профессия (последний кусок, похожий на
    профессию). «Sí» здесь — «хочу пойти», не «холост»: холост ли, спросит её вопрос."""
    t = guion_evento.SI_INICIO_RE.sub("", re.sub(r"\[[^\]]*\]", " ", texto or ""), count=1)
    partes = [p.strip(" .!¡,-") for p in re.split(r"[,;\n]+|\.\s+|\s+y\s+(?=[a-záéíóúñ])", t) if p.strip(" .!¡,-")]
    out: dict = {}
    # возраст — отдельный кусок «35» / «tengo 35» / «35 años»; «el 28 puedo» — дата, не возраст (ревью 2026-12-11)
    edades = [int(m.group(1)) for p in partes
              if (m := re.fullmatch(r"(?:tengo\s+)?(\d{2})(?:\s+a[nñ]os)?", p, re.IGNORECASE))]
    if len(edades) == 1 and rag.MIN_AGE <= edades[0] <= rag.MAX_AGE and not lead.get("age"):
        out["age"] = edades[0]
    # профессия — только рядом с возрастом (явная анкета «sí, 35, abogado») и не слова согласия («me interesa mucho»)
    resto = [p for p in partes if not _NUM_RE.search(p)]
    if out.get("age") and resto and not lead.get("profession"):
        prof = _PREFIJO_PROF_RE.sub("", resto[-1]).strip(" ,.")
        if _parece_profesion(prof) and not _INTERES_RE.search(prof):
            out["profession"] = prof
    return out


_INTERES_RE = re.compile(r"\b(?:interes|gust|encant|quiero|vamos|voy|ir|estar[eé]|claro|ah[ií]|mucho|gracias)\w*",
                         re.IGNORECASE)


def edad_suelta(texto: str, mem: dict) -> int | None:
    """«si, soy soltero 36» на её вопрос о возрасте: голое число 28–76 — возраст (её переписка 2026-11-01: код не
    читал, модель не сохранила, и часы не давались)."""
    if not any("age" in antirepeticion.slots_preguntados(x) for x in memory.turno_preguntado(mem)):
        return None
    nums = _EDAD_SUELTA_RE.findall(re.sub(r"\[[^\]]*\]", " ", texto or ""))
    return int(nums[0]) if len(nums) == 1 and rag.MIN_AGE <= int(nums[0]) <= rag.MAX_AGE else None


# «Hola Anna! Sí, a las 11…»: приветствие и обращение перед «да» (L019 #5, 2026-11-01)
_SALUDO_INICIO_RE = re.compile(r"^\W*(?:(?:hola|buen[oa]s?(?:\s+(?:d[ií]as|tardes|noches))?|qu[eé]\s+tal|"
                               r"anna|ana)\b[\s,.!¡😊🤍]*)+", re.IGNORECASE)
_OFERTA_PROPIA_RE = re.compile(r"llamada|hablamos|platicamos|te\s+(?:queda|va|parece)|disponible", re.IGNORECASE)
_SI_DENTRO_RE = re.compile(r"\b(?:me\s+queda|me\s+parece\s+bien|perfecto|est[aá]\s+bien|de\s+acuerdo)\b", re.IGNORECASE)


def si_a_la_hora(t: "Turno") -> datetime | None:
    """Он ясно согласился на час, который бот предложил последним ответом: «sí», «perfecto», «me queda» (и после
    приветствия) или тот же час со словами согласия («a las 11:00 me queda perfecto»), без вопроса, сомнения и отказа.
    Возвращает этот час; иначе None (решение владелицы 2026-11-01: звонок подтверждается только успешной записью)."""
    oferta = t._oferta()
    texto = re.sub(r"\[[^\]]*\]", " ", t.texto or "").strip()
    if oferta is None or not texto or agenda._RECHAZO_RE.search(texto) or agenda._DUDA_RE.search(texto) \
            or "?" in texto or "¿" in texto:
        return None
    tipo, dt = agenda.interpretar(texto, agenda.ahora(), dia_base=oferta)
    if tipo == "vaga" or (tipo == "exacta" and not (dt and abs((dt - oferta).total_seconds()) < 60)):
        return None                       # «Va, a las 12 está bien»: другой час — не «да» на наш (ревью 2026-11-01)
    if agenda.consentimiento_claro(_SALUDO_INICIO_RE.sub("", texto)):
        return oferta
    if tipo == "exacta" and _SI_DENTRO_RE.search(texto):
        return oferta
    return None


def separado(texto: str) -> str | None:
    """«separado» / «divorciado» / «viudo» о себе в сообщении лида."""
    t = texto or ""
    m = _ESTADO_CIVIL_RE.search(t)
    return m.group(0).lower() if m and not _NO_ESTADO_RE.search(t) else None


# кнопка «поделиться номером» (tg_channel): это не ответ на вопрос про звонок
_NUMERO_RE = re.compile(r"^\s*\[compartió su número: [^\]]*\]\s*$")


def tras_numero(lead: dict, mem: dict) -> list[str] | None:
    """Лид поделился номером, а час из прошлого ответа еще не принял: спасибо и тот же час еще раз, без модели. Номер —
    не «да»: звонок записываем только на его согласие (тест Арины 2026-12-11: модель написала «te confirmo la
    videollamada», а звонка не было). Часа в прошлом ответе нет или он прошел — None (дальше как раньше)."""
    if lead.get("videocall_event_id"):
        return None
    ahora = agenda.ahora()
    for m in reversed((_turnos_bot(mem) or [[]])[0]):
        dt = agenda.ofrecido(m, ahora)
        if dt and dt > ahora + agenda.MIN_RESERVA:
            return [f"gracias! {agenda.reoferta_texto(dt)}"]
    return None


# Обещания, за которыми должно стоять действие системы (аудит 2026-12-11): лист ожидания, ссылка на звонок, «уточню»
_PROMESA_ESPERA_RE = re.compile(
    r"\bte\s+(?:aviso|escribo|apunto|anoto)\b.{0,40}\b(?:pr[oó]xim|siguiente)|"
    r"\b(?:pr[oó]xim[oa]|siguiente)\s+(?:evento|fecha)\b.{0,40}\bte\s+(?:aviso|escribo)\b|"
    r"\bte\s+(?:apunto|anoto)\s+en\s+la\s+lista\s+de\s+espera\b", re.IGNORECASE)
_PROMESA_LINK_RE = re.compile(r"\bte\s+(?:mando|env[ií]o|paso|comparto)\s+(?:el|la|tu)?\s*(?:link|enlace|liga)\b",
                              re.IGNORECASE)
_PROMESA_DATO_RE = re.compile(r"\bd[eé]jame\s+(?:confirmarlo|confirmar|checarlo|revisarlo|preguntar)\b.{0,30}"
                              r"\bte\s+(?:digo|aviso|escribo|confirmo)\b|\blo\s+(?:confirmo|reviso|checo)\s+y\s+te\s+"
                              r"(?:digo|aviso|escribo)\b", re.IGNORECASE)
ALERTA_LINK = "Бот пообещал прислать ссылку на звонок. Пришли ему ссылку"


def promesas(t: "Turno", mensajes: list, result: dict, user_text: str) -> None:
    """Обещание в ответе — действие системы: «te aviso del próximo» — лист ожидания (как её NO_PUEDO); «te mando el
    link» без отправленной ссылки — алерт команде; «déjame confirmarlo y te digo» — его вопрос в «бот ответил не на
    всё», чтобы ответил человек. Без этого обещали, и никто не делал (аудит 2026-12-11)."""
    textos = [m for m in mensajes if isinstance(m, str)]
    if t.ruta == "evento" and any(_PROMESA_ESPERA_RE.search(m) for m in textos):
        result["lista_espera"] = True
    if not t.link and any(_PROMESA_LINK_RE.search(m) for m in textos) \
            and not any(rag._URL_RE.search(m) for m in textos) \
            and (t.reserva or t._lead_q().get("videocall_event_id")):      # ссылка (на билет) в ответе есть — не алерт
        result["agenda_alerta"] = ALERTA_LINK
    if not result.get("sin_respuesta") and any(_PROMESA_DATO_RE.search(m) for m in textos) and (user_text or "").strip():
        result["sin_respuesta"] = [re.sub(r"\[[^\]]*\]", " ", user_text).strip()[:200]]


def _turnos_bot(mem: dict) -> list[list[str]]:
    """Ответы бота (и Ани, и приветствие) между сообщениями лида, последний — первым."""
    turnos: list[list[str]] = []
    abierto = False
    for m in reversed(mem.get("prior") or []):
        a = memory.autor(m)
        if a in ("anna_bot", "anya_manual", "auto_saludo"):
            if not abierto:
                turnos.append([])
                abierto = True
            turnos[-1].insert(0, m.get("text") or "")
        elif a == "lead":
            abierto = False
    return turnos


def _pide_datos(b: str, falta: set[str]) -> bool:
    """Пузырь просит его данные (анкету), которых ещё нет."""
    return bool(antirepeticion.slots_preguntados(b) & falta) or bool(
        re.search(r"plat[ií]came\s+(?:un\s+poco\s+)?de\s+ti", b, re.IGNORECASE))


def pregunta_corta(b: str, falta: set[str]) -> bool:
    """Короткий вопрос об одном-двух недостающих данных («eres soltero?»), не её анкета целиком."""
    if b in (servicio.ANKETA, *_textos()["anketa_evento"]) or re.search(r"plat[ií]came\s+de\s+ti\s+-", b, re.IGNORECASE):
        return False
    frases = [f for f in re.split(r"(?<=[.!?😊😉🤍])\s+", b) if antirepeticion.slots_preguntados(f) & falta]
    return bool(frases) and all(len(f) <= 70 and len(antirepeticion.slots_preguntados(f) & falta) <= 2 for f in frases)


def insiste_datos(t: "Turno", falta: set[str]) -> bool:
    """Данные спрашивали в каждом из двух прошлых ответов — третий раз подряд не спрашивать (без давления)."""
    todos = _turnos_bot(t.mem)
    turnos = todos[:2]
    if len(turnos) == 2 and all(any(_pide_datos(b, falta) for b in turno) for turno in turnos):
        return True
    return sum(1 for turno in todos[:6] if any(_pide_datos(b, falta) for b in turno)) >= 3   # потолок: 3 из 6 ответов


def datos_pedidos_veces(t: "Turno", falta: set[str]) -> int:
    """Сколько ответов бота (с приветствием) уже просили недостающие данные."""
    turnos = ([list(t.saludo)] if t.saludo else []) + _turnos_bot(t.mem)
    return sum(1 for turno in turnos if any(_pide_datos(b, falta) for b in turno))


def ya_no_pedir_datos(t: "Turno", falta: set[str]) -> bool:
    """Данные просили уже дважды, он их не дал и звонок не просил (ни сейчас, ни раньше) — больше не спрашивать,
    даже коротко. Звонок хочет — спросить недостающее можно: без данных запись не пройдет (ревью 2026-11-27)."""
    if not falta or any(k in (t.mem.get("datos_turno") or {}) or k in t.datos for k in _DATOS):
        return False
    return datos_pedidos_veces(t, falta) >= 2 and not agente.quiso_llamada(t.mem, t.texto)


def anketa_bloqueada(t: "Turno") -> str | None:
    """Анкету не спрашивать снова (решение владелицы 2026-11-01): уже ушла (в приветствии или в ответе) — снова только
    когда он сам просит звонок или прошло три ответа без неё; спросили уже дважды — больше не просить, ответить и
    ждать. Он в этом сообщении дал часть данных — спросить недостающее можно."""
    falta = set(agente.faltan_datos(t._lead_q())) & set(_DATOS)
    if not falta:
        return None
    if any(k in (t.mem.get("datos_turno") or {}) or k in t.datos for k in _DATOS):
        return None
    turnos = ([list(t.saludo)] if t.saludo else []) + _turnos_bot(t.mem)
    pidio = [i for i, turno in enumerate(turnos) if any(_pide_datos(b, falta) for b in turno)]
    if len(pidio) >= 2:
        return ("Ya le pediste sus datos dos veces: no se los vuelvas a pedir. Contesta lo suyo con calma y espera a "
                "que te los dé.")
    if pidio and pidio[0] < 3 and not rag._CALL_RE.search(t.texto or ""):
        return "Ya se los pediste hace poco: ahora no se los vuelvas a pedir, solo contesta lo suyo."
    return None


def foto_llego(t: "Turno") -> bool:
    """Фото пришло в этом сообщении лида или в прошлом (по вложению, не по словам). Одобренная Аней соцсеть — не фото."""
    if "[фото" in (t.texto or "") and agente.RED_APROBADA not in (t.texto or ""):
        return True
    previos = [m for m in t.mem.get("prior") or [] if memory.autor(m) == "lead"]
    lineas = {x.strip() for x in (t.texto or "").split("\n") if x.strip()}
    while previos and (previos[-1].get("text") or "").strip() in lineas:
        previos.pop()
    if not previos:
        return False
    m = previos[-1]
    return (m.get("meta") or {}).get("content_type") == "photo" or "[photo received]" in (m.get("text") or "") \
        or "[фото" in (m.get("text") or "")


def _fuentes(t: Turno, card: dict) -> tuple[str, list[str]]:
    """Источники ответа: найденные факты, её тексты (выданные и все), выдача инструментов, карточка ивента, история
    переписки (и данные лида — его ник и почта не «выдумка»)."""
    fichas = [f.get("texto") or "" for f in t.fichas]
    extra = list(t.suyos) + [x for ts in t.listos.values() for x in ts] + list(t.textos_slot) + [str(v) for v in (t.datos or {}).values()]
    if t.reserva:
        extra.append(booking.fmt_es(datetime.fromisoformat(t.reserva["when"])) if t.reserva.get("when") else "")
    texto = agente._fuentes_texto([], card, t._lead_q(), t.mem, extra + [t.texto])
    return texto, fichas


_WHATSAPP_RE = re.compile(r"\bwhats\s*app\b|\bwhatsap\b|\bwasap\b|\bwats\b", re.IGNORECASE)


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
    # пишет в Telegram — не «por whatsapp» (Рита 2026-12-07: «mándame tus fotos por aqui por whatsapp»)
    if is_tg(t.lead.get("phone") or ""):
        wa = [b for b in burbujas if _WHATSAPP_RE.search(b)]
        if wa:
            notas.append(f"Te escribe por Telegram, no por WhatsApp: {wa}. No menciones WhatsApp; di «por aquí».")
    agendado = bool(t._lead_q().get("videocall_event_id"))
    if not t.reserva:
        prom = [x for b in burbujas for x in (rag._sentences(b) or [b])
                if _promete(_sin_hora_evento(x, t), t) and (not _es_oferta(x, t) or _HECHO_RE.search(x))
                and not sobre_evento(x)]
        # «te confirmo la videollamada el viernes 11… a las 11:00» — день и час предложенные, но это подтверждение, а не
        # предложение: без reservar нельзя (тест Арины 2026-12-11: номер приняли за «да», звонок не записан)
        if agendado:      # записан — «nos vemos el martes 😊» можно; новый час или «ya quedó» без reservar — нет
            prom = [x for x in prom if (_HORA_TXT_RE.search(x) and not _hora_agendada(x, t)) or _CAMBIO_RE.search(x)]
        # «listo, agendado para el lunes…», «ya te agendé», «te espero el viernes», «te llega la invitación» — запись
        # состоялась, а reservar её не делал (аудит 2026-12-11: из 22 формулировок проходили 20). Не записан — всегда
        # нельзя; записан — нельзя, пока висит предложение другого часа (перенос: «listo, ya quedó», а время старое)
        hecho = [x for b in burbujas if not tg_keyboards.asks_phone(b) for x in (rag._sentences(b) or [b])
                 if "?" not in x and _RESERVA_HECHA_RE.search(x)
                 and not (sobre_evento(x) and not _LLAMADA_FRASE_RE.search(x))
                 and (not agendado or (_oferta_pendiente(t) and not _hora_agendada(x, t)))]
        prom = list(dict.fromkeys(prom + hecho))
        if prom:
            notas.append(f"Prometes hora o cita sin reservar: {prom}. La hora sale de horarios_libres y la cita solo "
                         "existe si reservar dijo que sí.")
    suyos_all = [x for ts in _textos().values() for x in ts] + t.suyos
    propios = [b for b in burbujas if b not in suyos_all]
    if not t.reserva:
        luego = [b for b in propios if _HORA_LUEGO_RE.search(b) and not _es_oferta(b, t) and not sobre_evento(b)]
        if luego:
            notas.append(f"No prometas la hora para después: {luego}. Llama ahora a horarios_libres y ofrécele UNA hora "
                         "concreta con su texto_oferta. Si horarios_libres dice que faltan datos, pregúntale "
                         "exactamente lo que falta.")
    if not t.reserva:
        conf = [b for b in propios if _CONFIRMA_RE.search(b) and not _es_oferta(b, t) and not sobre_evento(b)
                and not (agendado and not _CAMBIO_RE.search(b) and (not _HORA_TXT_RE.search(b) or _hora_agendada(b, t)))
                and any(_CONFIRMA_RE.search(x) and "?" not in x for x in (rag._sentences(b) or [b]))]
        conf += [b for b in propios if b not in conf and _CAMBIO_RE.search(b) and _HORA_TXT_RE.search(b)
                 and not _es_oferta(b, t)]                     # «ya quedó a las 5» без reservar (ревью 2026-11-03)
        if conf:
            notas.append(f"La llamada NO está agendada (reservar no dijo que sí): {conf}. No la confirmes. "
                         + (f"Dile con tus palabras: {t.reserva_fallo}" if t.reserva_fallo else
                            "Si dijo que sí a la hora que le ofreciste, llama a reservar; si no, ofrécele una hora."))
    # одно упоминание ивента и одна анкета на ответ, фото — не раньше данных (L016 #1, 2026-11-01)
    ev = [b for b in propios if _habla_evento(b, t)]      # её тексты (цена, билет) не считаются
    if len(ev) + (1 if any(_habla_evento(b, t) for b in t.saludo) else 0) > 1:
        notas.append(f"El evento ya se cuenta en otro mensaje de esta respuesta: {ev}. Cuéntalo una sola vez; si "
                     "falta algo (la hora, por ejemplo), dilo corto sin repetir el resto.")
    falta_d = set(agente.faltan_datos(t._lead_q())) & set(_DATOS)
    pide = [b for b in burbujas if _pide_datos(b, falta_d)] if falta_d else []
    if pide and (len(pide) > 1 or any(_pide_datos(b, falta_d) for b in t.saludo)):
        notas.append(f"Pides sus datos dos veces en la misma respuesta: {pide}. Pídelos una sola vez"
                     + (" (ya van en el saludo: no los pidas)." if t.saludo else "."))
    falta_c = agenda.falta_calificacion(t._lead_q())
    dia = [b for b in propios if falta_c and not _es_oferta(b, t)
           and any(_PIDE_DIA_RE.search(x) and "?" in x for x in (rag._sentences(b) or [b]))]
    if dia:
        notas.append(f"Todavía no preguntes día ni hora de la llamada: {dia}. Primero faltan "
                     + ", ".join(agente.NOMBRE_FALTA[k] for k in falta_c) + ".")
    fotos_antes = [b for b in burbujas if falta_d and rag.pide_foto(b) and b != servicio.FOTOS]
    if fotos_antes:
        notas.append(f"Pides fotos antes de sus datos: {fotos_antes}. Primero sus datos; las fotos después.")
    gracias = [b for b in burbujas if _GRACIAS_FOTO_RE.search(b)]
    if gracias and not foto_llego(t):
        notas.append(f"No te mandó fotos (no llegó ninguna foto): {gracias}. No le agradezcas fotos.")
    falta_d2 = set(agente.faltan_datos(t._lead_q())) & set(_DATOS)
    anketa = [b for b in burbujas if _pide_datos(b, falta_d2)]
    if anketa:
        no = anketa_bloqueada(t)
        # один короткий вопрос о недостающем — это следующий шаг (решение владелицы 2026-11-03), не повтор анкеты;
        # нельзя, только если данные спрашивали в каждом из двух прошлых ответов
        if no and (insiste_datos(t, falta_d2) or not all(pregunta_corta(b, falta_d2) for b in anketa)):
            notas.append(f"{anketa}: {no}")
    priv = [b for b in propios if _PRIVACIDAD_RE.search(b)]
    if priv:
        notas.append(f"No prometas qué haces con sus fotos: {priv}. Para «¿por qué?» usa para_que_foto tal cual "
                     f"(«{servicio.PARA_QUE_FOTO}»).")
    if t.link and t.suyos and t.suyos[-1] not in burbujas:
        notas.append(f"Mándale los datos de la llamada tal cual: «{t.suyos[-1]}». Nada más.")
    # «сколько стоит» без контекста — как Аня, про ивент; цена подбора тут — не то (живая проверка 2026-11-26)
    if "precio_generico" in t.listos and any("depende de tus necesidades" in b for b in burbujas) \
            and not any(re.search(r"6[,.]?000|boleto", b) for b in burbujas):
        notas.append(f"Preguntó el precio sin decir de qué: contesta como Anna, con el evento y su precio "
                     f"(«{t.listos['precio_generico'][0]}»), no con el precio de la búsqueda personalizada.")
    oficina = [b for b in propios if _OFICINA_DATOS_RE.search(b)]
    if oficina:
        notas.append(f"Suena a oficina: {oficina}. Pregunta como en un chat, por ejemplo «¿Eres soltero? ¿Cuántos años "
                     "tienes y a qué te dedicas?», sin «necesito saber» ni «para avanzar».")
    # тот же текст с маленькой буквы или без ударений — не «изменён» (Аня сама так пишет; лишние переписывания)
    suyos_norm = {_norm(s_) for s_ in suyos_all}
    torcidos = [b for b in burbujas if b not in suyos_all and _norm(b) not in suyos_norm
                and any(_casi(b, s_) for s_ in suyos_all)]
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
    sin_ficha = [b for b in propios if (m := _SIN_FICHA_RE.search(_sin_aplazar(_sin_reserva(b))))
                 and not any(antirepeticion.normalizar(m.group(0)) in antirepeticion.normalizar(f) for f in fichas)
                 and not _idioma_de_ficha(b, {f.get("id") for f in t.fichas})]
    if any(difiere_a_llamada(b) for b in propios) and any(
            difiere_a_llamada(x) for turno in (_turnos_bot(t.mem) or [])[:2] for x in turno):
        notas.append("Ya lo mandaste a la llamada en uno de tus dos mensajes anteriores: ahora no. Di lo que sí sabes o "
                     "pregúntale qué es importante para él, corto.")
    gen = [b for b in propios if _GENERALIZA_RE.search(b) and not any(_GENERALIZA_RE.search(f) for f in fichas)]
    if gen:
        notas.append(f"No afirmes cómo son las chicas sin ficha (cuántas, la mayoría, todas): {gen}. Puedes decir que "
                     "depende de cada chica y preguntarle qué prefiere él («y tu que prefieres?»), corto.")
    # онлайн, визы, переезд — без факта не утверждать (п. 15 владелицы, прогон 2026-11-03 S15b: «todo se puede en línea»)
    proceso = [b for b in propios if _PROCESO_RE.search(_sin_aplazar(b))
               and not any(_PROCESO_RE.search(f) for f in fichas)]
    if proceso:
        notas.append(f"No hay ficha sobre eso (en línea, visas, mudanza): {proceso}. No lo afirmes: dile que eso lo ven en "
                     f"la llamada según lo que busca (por ejemplo «{no_se(t)}»), con tus palabras.")
    if _HORA_EVENTO_Q_RE.search(t.texto or "") and (t.tipo() == "evento" or interes.pregunta_evento(t.texto or "")):
        inicio = (t.settings.get("event_start") or t.settings.get("event_time") or "").strip()
        if inicio and not any(_HORA_TXT_RE.search(b) or inicio.lower() in b.lower() for b in burbujas + list(t.saludo)):
            notas.append(f"Te preguntó a qué hora empieza el evento: contéstale la hora ({inicio}), corto.")
    if sin_ficha:
        notas.append(f"No hay ficha sobre religión o idioma de las mujeres: {sin_ficha}. No lo afirmes: pregúntale qué es "
                     "importante para él (por ejemplo «y para ti es importante la religion?»), o, si no lo mandaste a la "
                     f"llamada hace poco, que eso lo ven en la llamada según lo que busca («{no_se(t)}»); con tus palabras, "
                     "y ponlo en sin_dato. Lo demás que preguntó contéstalo igual.")
    largos_s = [b for b in t.saludo if len(b) > 200]
    largos_b = [b for b in burbujas if b in suyos_all and len(b) > 200 and b not in t.saludo]
    if largos_b and (largos_s or len(largos_b) > 1):
        notas.append("Ya va un texto largo de Anna en esta respuesta: no mandes otro; lo demás después (uno por respuesta).")
    if t.ruta != "evento" and not interes.pregunta_evento(t.texto or "") and any(
            (t.settings.get("event_link") or "~") in b for b in burbujas):
        notas.append("No le mandes la página del boleto: no preguntó por el evento.")
    if getattr(t, "su_hora", None) and not t.reserva:
        otra = [b for b in burbujas if _HORA_TXT_RE.search(b) and not _misma_hora(b, t.su_hora)
                and not _habla_evento(b, t)]
        if otra:
            notas.append(f"Pidió las {booking._fmt_hour12(t.su_hora.hour, t.su_hora.minute)} y está libre: agéndala "
                         f"(reservar) en vez de ofrecer otra hora: {otra}.")
    sis = [b for b in burbujas if agente._SISTEMA_RE.search(b)]
    if sis:
        notas.append(f"No hables del sistema ni de bots: {sis}.")
    # слово «perfil» лиду не говорим (правка владелицы 2026-08-12); в режиме agent запрет был только в промпте.
    # «perfiles» (её текст про каталог девушек) — можно
    perfil = [b for b in burbujas if _PERFIL_RE.search(b)]
    if perfil:
        notas.append(f"No digas «perfil»: {perfil}. Pide sus datos directo, sin «perfil».")
    return notas


# ───────────────────────── самопроверка моделью (как Аня перед отправкой) ─────────────────────────

# решение владелицы 2026-11-01: самопроверка на gpt-4.1 (mini давала вредные замечания)
MODELO_REVISION = os.environ.get("AGENT_REVISION_MODEL", "gpt-4.1")
REVISION_PROMPT = """Eres Anna, fundadora de Match Match Agency (matchmaking boutique en CDMX), y revisas el borrador de
tu respuesta por WhatsApp antes de mandarla a un cliente (siempre hombre). Te doy la conversación, lo que sabes de él,
lo que devolvieron las herramientas (fichas de la base, horas libres, reservas, tus textos fijos) y el borrador.
Revisa solo esto:
1. ¿Contesta todo lo que preguntó o dijo en su último mensaje, y entendió lo que quiso decir? («¿qué?», «¿cómo?»
   = no te entendió: hay que explicarlo de otra forma, no repetir).
2. ¿Repite algo que ya dijo antes en la conversación (por el sentido, no por las palabras), o le pregunta algo que él
   ya contestó?
3. ¿Afirma algo de la agencia, el evento, las mujeres, precios, religión, registro, pagos, resultados, fechas o qué
   se hace con sus fotos y datos (privacidad) que NO
   esté en las herramientas, en los textos fijos de Anna ni en la conversación?
4. ¿El paso hacia adelante es oportuno y suave? Las fotos se piden solo cuando ya dijo si es soltero, su edad y a qué
   se dedica; una hora solo después de sus datos y fotos (o su Instagram); sin presión; si él quiere saber más, basta
   con contestar. Qué es el evento, su fecha, su lugar y cómo inscribirse se pueden decir siempre, también antes de
   sus datos: eso no es un paso temprano, es contestar.
5. ¿Suena como Anna en el chat? Muy corto, cálido, simple, español mexicano neutro, de tú; ella escribe casi siempre
   con minúscula al inicio, sin «¿» ni «¡» y sin cuidar acentos; contesta solo lo que le preguntaron, sin detalles de
   más ni contar de sí misma si no se lo preguntan; sin frases de oficina («me falta saber», «para avanzar», «quedo
   atenta», «cualquier duda»), sin halagos ni frases de plástico ante algo personal («que bonito que…», «me encanta
   que…»), máximo 2 emojis, máximo una pregunta, 1 a 3 mensajes (más solo si va un texto fijo de Anna).
   «eso lo vemos en la llamada, podemos encontrarte una chica que cumpla con lo que buscas» no es inventar: es la
   regla de la dueña para lo que busca en una chica.
6. ¿Termina con UN paso suave hacia adelante, para que él sepa qué sigue (lo que falta de sus datos, fotos, la
   llamada o una hora, nombre y email, su número de teléfono, el link del boleto, o una pregunta sobre lo que es
   importante para él)? Sin paso es problema «sin_paso», salvo: la llamada ya está agendada y le mandaste los datos
   (ahí basta «nos vemos el …»), o solo agradeció/se despidió después de eso.
7. ¿Lo manda a la llamada («eso lo vemos en la llamada» y parecido) cuando ya lo hizo en uno de sus dos mensajes
   anteriores, o cuando las herramientas sí tienen algo que decir? Es «evasivo»: primero lo que sí se sabe, o una
   pregunta sobre él («que edad te gustaria?», «y tu tienes hijos?»). Ante «es caro», «no sé si funciona», «lo
   pienso», «no tengo tiempo»: reconocerlo corto y humano, un dato si lo hay y un paso ligero; no cerrar con la llamada.
Los textos fijos de Anna (vienen en «textos_fijos») están bien tal cual: no los critiques por su ortografía o estilo.
Marca solo problemas claros que el cliente notaría o que rompen estas reglas. No pidas añadir temas nuevos (el evento,
más horarios, más detalles) ni cambiar lo que ya está bien: ofrecer una sola hora está bien. Si está bien, ok.
Responde solo JSON:
{"ok": true} o {"ok": false, "problemas": [{"tipo": "no_contesta|repite|inventa|paso_temprano|sin_paso|evasivo|tono",
"problema": "...", "como_arreglar": "..."}]}"""
# переписываем только из-за серьёзного (экономия и качество: замечания о стиле от mini часто спорные)
GRAVES = {"no_contesta", "repite", "inventa", "paso_temprano", "sin_paso", "evasivo"}


_PASOS = ("fotos", "invitacion", "invitacion_corta", "invitacion_evento", "invitacion_precio", "nombre_email",
          "precio", "precio_evento", "boleto")


def _sin_revision(t: Turno, burbujas: list[str]) -> bool:
    """Самопроверка — только на ходах с фактами, вопросом лида или шагом вперёд (экономия, решение владелицы
    2026-11-01). Без неё: в ответе только её тексты или данные звонка; короткая реакция; ответ на данные без вопроса
    лида (повтор анкеты и «спасибо за фото» держит код)."""
    suyos = set(t.suyos) | {x for ts in _textos().values() for x in ts} | {x for ts in t.listos.values() for x in ts}
    propios = [b for b in burbujas if b not in suyos]
    if not propios:
        return True
    if agente.has_q(t.texto or ""):
        return False                                         # вопрос лида
    if any(re.search(r"\d", b) for b in propios) or (t.fichas and any(len(b) > 60 for b in propios)):
        return False                                         # факты своими словами
    pasos = {x for n in _PASOS for x in (_textos().get(n) or [])}
    if t.reserva or t.link or any(b in pasos for b in burbujas) or any(_es_oferta(b, t) for b in burbujas) \
            or any(antirepeticion.slots_preguntados(b) & {"photo", "email"} for b in propios):
        return False                                         # шаг вперёд
    return True


async def autoexamen(t: Turno, ctx: dict, burbujas: list[str]) -> list[str]:
    """Проверка черновика (MODELO_REVISION). Сбой проверки — черновик считается хорошим (не тишина)."""
    # короче, чем агенту (экономия): последние 12 сообщений и пересказ
    datos = {"conversacion": (ctx.get("historial") or [])[-12:], "resumen_anterior": ctx.get("resumen_anterior"),
             "ultimo_mensaje_del_cliente": ctx.get("mensaje_del_cliente"), "lo_que_sabes_de_el": ctx.get("estado_lead"),
             "herramientas": t.registro[-8:],
             "textos_fijos": [x for x in dict.fromkeys(t.suyos + [y for ts in t.listos.values() for y in ts])
                              if x in burbujas],
             "evento_actual": ctx.get("evento_actual"), "ahora_cdmx": ctx.get("ahora_cdmx"), "borrador": burbujas}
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


# Запись уже сделана (утверждение, не вопрос): ловим без reservar при любом часе в тексте (аудит 2026-12-11)
_RESERVA_HECHA_RE = re.compile(
    r"\bagend[eé]\b|\bagendad[oa]s?\b|\bte\s+(?:reserv[eé]|apart[eé]|anot[eé]|apunt[eé])\b|\bya\s+qued[oó]\b|"
    r"\bqued[oó]\s+(?:para|el|agendad|confirmad|apartad|reservad|lista)|"
    r"\b(?:ya\s+)?(?:est[aá]|queda)\s+(?:agendad|confirmad|apartad|reservad)|"
    r"\bte\s+confirmo\s+(?:la|tu)\s+(?:video\s*)?llamada|\b(?:video\s*)?llamada\s+(?:confirmada|agendada|reservada|apartada)|"
    r"\bte\s+espero\s+(?:el|ma[nñ]ana|hoy|a\s+las|en\s+la\s+(?:video\s*)?llamada)\b|"
    r"\bnos\s+vemos\s+(?:el|ma[nñ]ana|hoy|a\s+las|en\s+la\s+(?:video\s*)?llamada)\b|"
    r"\bte\s+(?:llega|llegar[aá]|mando|env[ií]o)\s+(?:la\s+)?invitaci[oó]n\b", re.IGNORECASE)


def _oferta_pendiente(t: "Turno") -> bool:
    """Час предложен (в этом ходе horarios_libres или прошлым ответом бота) и ещё не наступил."""
    if t.slots:
        return True
    ahora = agenda.ahora()
    return any((agenda.ofrecido(m, ahora) or ahora) > ahora for m in (_turnos_bot(t.mem) or [[]])[0])


def _promete(x: str, t: "Turno | None" = None) -> bool:
    """Обещание записи или часа без reservar. Вопрос-предложение часа («¿Te queda el lunes a las 11?», «¿Qué día te
    queda mejor?») — не обещание. Квалифицированному лиду, которому уже предлагали время, «y te aparto la llamada» —
    можно; нельзя только сказать, что записан. Просьба номера («asi te tengo agendado») — не обещание (стенд
    2026-11-26: из-за неё почти каждый ответ уходил на переписывание)."""
    if tg_keyboards.asks_phone(x):
        return False
    calificado = t is not None and agenda.falta_calificacion(t._lead_q()) is None and bool(
        t.slots or t._lead_q().get("videocall_event_id")
        or agenda.ofrecido(t.mem.get("ultimo_mensaje_anna") or "", agenda.ahora()))
    if calificado:
        return bool(_HECHO_RE.search(x))
    if _COMPROMISO_RE.search(x):
        return True
    return "?" not in x and agente.promete_llamada(x)


# Фраза про ивент, а не про звонок: «nos vemos en el evento», «te confirmo la hora del evento», «nos vemos el 9 en
# cancun» — правила «обещание звонка / часа без reservar» её не касаются (аудит 2026-11-26: ложные переписывания)
_EVENTO_FRASE_RE = re.compile(r"\bevento\b|\bboleto\b|slavic|connect\s+night|\bcanc[uú]n\b|\bpolanco\b", re.IGNORECASE)
_LLAMADA_FRASE_RE = re.compile(r"\bllamada\b|videollamada|video\s*llamada|\bzoom\b|\bmeet\b|\bhablamos\b|\bplaticamos\b|"
                               r"\bte\s+(?:marco|llamo|escribo)\b",
                               re.IGNORECASE)


def sobre_evento(x: str) -> bool:
    return bool(_EVENTO_FRASE_RE.search(x or "")) and not _LLAMADA_FRASE_RE.search(x or "")


def _sin_hora_evento(x: str, t: Turno) -> str:
    """Час начала ивента («8:30 PM») — факт карточки, не обещание звонка: «Es el 18 a las 8:30 PM… y una llamada
    breve» (L001, 2026-11-01)."""
    m = re.match(r"\s*(\d{1,2})(?::(\d{2}))?", str((t.settings or {}).get("event_start") or ""))
    if not m:
        return x
    rx = rf"\b{int(m.group(1))}(?::{m.group(2) or '00'})?" + r"\s*(?:p\.?\s?m\.?|de\s+la\s+noche|hrs?\b)?"
    return re.sub(rx, " ", x, flags=re.IGNORECASE)


_CAMBIO_RE = re.compile(r"\bya\s+qued|\bcambi|\bmov(?:í|i|emos)|\breagend|\bnueva\s+hora", re.IGNORECASE)


_HORA_PARTES_RE = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*([ap])\.?\s?m\b", re.IGNORECASE)
_DIAS_ES = ("lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo")
_MESES_ES = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
             "noviembre", "diciembre")
_MANANA_DIA_RE = re.compile(r"(?<!de la )(?<!en la )(?<!por la )\bmanana\b")      # «mañana» = завтра, не «утро»


def _hora_agendada(b: str, t: Turno) -> bool:
    """В тексте ровно тот день и час, на который звонок уже записан («nos vemos en la llamada a la 1pm» после записи
    на 13:00). Это не новая запись без reservar: Рита 2026-12-02, защита сказала модели «звонок не записан», и бот
    предложил тот же час заново («te ofrezco la llamada hoy a la 1pm, te queda bien?»). Каждый час в тексте должен
    совпасть с записью до минуты; день недели, «hoy», «mañana» и «2 de diciembre», если есть, тоже; прошедший звонок
    и слова переноса — не в счет."""
    lead = t._lead_q()
    when = lead.get("videocall_at")
    if isinstance(when, str):
        try:
            when = datetime.fromisoformat(when)
        except ValueError:
            return False
    if not (lead.get("videocall_event_id") and isinstance(when, datetime)) or _CAMBIO_RE.search(b):
        return False
    local = when.astimezone(booking.CDMX) if when.tzinfo else when.replace(tzinfo=booking.CDMX)
    ahora = agenda.ahora().astimezone(booking.CDMX)
    if local < ahora:
        return False
    horas = _HORA_PARTES_RE.findall(b)
    if not horas:
        return False
    for h, m, ap in horas:
        if int(h) % 12 + (12 if ap.lower() == "p" else 0) != local.hour or int(m or 0) != local.minute:
            return False
    nb = antirepeticion.normalizar(b)
    dias = {d for d in _DIAS_ES if re.search(rf"\b{d}\b", nb)}
    if dias and dias != {_DIAS_ES[local.weekday()]}:
        return False
    if _MANANA_DIA_RE.search(nb) and local.date() != (ahora + timedelta(days=1)).date():
        return False
    if re.search(r"\bhoy\b", nb) and local.date() != ahora.date():
        return False
    for d, mes in re.findall(r"\b(\d{1,2})\s+de\s+(" + "|".join(_MESES_ES) + r")\b", nb):
        if int(d) != local.day or _MESES_ES.index(mes) + 1 != local.month:
            return False
    return True


def _misma_hora(b: str, dt: datetime) -> bool:
    nb = antirepeticion.normalizar(b)
    h12 = str(dt.hour % 12 or 12)
    return bool(re.search(rf"\b{h12}(?::{dt.minute:02d})?\s*(?:pm|am|de\s+la)?\b", nb)) or f"{dt.hour}:{dt.minute:02d}" in nb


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

# ── следующий шаг в каждом ответе (задача 1 владелицы 2026-11-03) ──
_PREF_RE = re.compile(r"\bte\s+gustar[ií]a\b|\bimportante\s+para\s+ti\b|\blo\s+m[aá]s\s+importante\b|\bqu[eé]\s+buscas\b|"
                      r"\bprefieres\b|\btienes\s+hijos\b|\bqu[eé]\s+edad\b|\bqu[eé]\s+tipo\b|\bte\s+imaginas\b|\bbuscas\b",
                      re.IGNORECASE)
_INVITA_LLAMADA_RE = re.compile(r"\b(?:llamada|videollamada)\b[^?]{0,40}\?|\b(?:agendamos|hacemos|tienes\s+tiempo|te\s+parece)"
                                r"\b[^?]{0,40}\b(?:llamada|videollamada)\b", re.IGNORECASE)
PREGUNTA_LIGERA = "y para ti que es lo mas importante en una pareja?"
_PERFIL_RE = re.compile(r"\bperfil\b", re.IGNORECASE)

# Как оплатить / купить билет (ивент). Владелица 2026-11-27: «ссылка пусть отправляется, тут нет ограничений, пусть
# покупают»; живой прогон 2026-11-27: на «¿y cómo pago?» модель после переписываний ответила только «cuantos años tienes?».
_PAGO_EVENTO_RE = re.compile(
    r"\bc[oó]mo\s+(?:te\s+|le\s+|se\s+)?(?:pago|pagar|paga|compro|comprar|compra|hago\s+(?:el\s+)?pago)\b|"
    r"\bc[oó]mo\s+le\s+hago\s+para\s+(?:pagar|comprar)|\bd[oó]nde\s+(?:se\s+)?(?:pago|pagar|paga|compro|comprar|compra)\b|"
    r"\b(?:quiero|puedo|c[oó]mo\s+puedo|d[oó]nde\s+puedo)\s+(?:comprar|pagar)\b|"
    r"\b(?:comprar|pagar|apartar)\s+(?:mi\s+|el\s+|un\s+)?(?:boleto|lugar|entrada)\b|"
    r"\b(?:link|liga|enlace)\s+(?:para\s+(?:pagar|comprar)|de(?:l)?\s+(?:pago|boleto))\b|\bforma\s+de\s+pago\b",
    re.IGNORECASE)


_PAGO_SERVICIO_RE = re.compile(r"\bservicio\b|\bagencia\b|\bb[uú]squeda\b|personalizad|\bmembres[ií]a\b|\bcontrato\b",
                               re.IGNORECASE)


def pide_pago_evento(texto: str, lead: dict, ruta: str, settings: dict) -> bool:
    """Лид спрашивает, как оплатить / купить билет на ивент (ивент идет, ссылка задана). Про оплату подбора — нет:
    лид агентства без слов об ивенте сюда не попадает, и «¿cómo pago el servicio?» — тоже нет."""
    if not _PAGO_EVENTO_RE.search(texto or "") or not (settings.get("event_link") or "").strip():
        return False
    if _PAGO_SERVICIO_RE.search(texto or "") and not interes.pregunta_evento(texto or ""):
        return False
    if not interes.evento_vigente(settings):
        return False
    return ruta == "evento" or interes.pregunta_evento(texto or "") or (
        ruta != "servicio" and (lead or {}).get("interest") in ("event", "both"))


def con_link_boleto(mensajes: list, texto: str, lead: dict, ruta: str, settings: dict) -> list:
    """Спросил, как оплатить билет, а ссылки в ответе нет — её тексты про билет (со ссылкой) кодом, в конец."""
    if not pide_pago_evento(texto, lead, ruta, settings):
        return mensajes
    link = (settings.get("event_link") or "").strip()
    if any(isinstance(m, str) and (link in m or "[event_link]" in m) for m in mensajes):
        return mensajes
    boleto = [x for x in (agente.render(b, settings) for b in agente.boleto_textos(settings)) if x]
    boleto = [b for b in boleto if b not in mensajes]
    if mensajes and isinstance(mensajes[-1], str) and mensajes[-1].rstrip().endswith("?"):
        return mensajes[:-1] + boleto + mensajes[-1:]
    return mensajes + boleto
_DUDA_AGENCIA_RE = re.compile(r"\bcaro\b|\bno\s+s[eé]\s+si\s+(?:esto\s+)?funciona|\bfunciona\s+de\s+verdad|\bes\s+real\b|"
                              r"\bno\s+estoy\s+seguro|\bvale\s+la\s+pena", re.IGNORECASE)
_PASOS_TEXTO = ("anketa", "anketa_evento", "fotos", "invitacion", "invitacion_corta", "invitacion_evento",
                "invitacion_precio", "nombre_email", "pregunta_preferencia", "link_luego")


def tiene_paso(t: "Turno", burbujas: list[str]) -> bool:
    """В ответе есть следующий шаг: её текст шага, предложение часа, вопрос о недостающем (данные, фото, почта), вопрос
    о том, что ему важно, звонок, ссылка."""
    pasos = {x for n in _PASOS_TEXTO for x in _textos()[n]}
    lead = t._lead_q()
    faltan = set(agente.faltan_datos(lead)) | ({"photo"} if not lead.get("photo_received") else set()) \
        | ({"email"} if not lead.get("email") else set()) | ({"name"} if not lead.get("name") else set())
    # лид из Telegram без номера: просьба о WhatsApp — тоже шаг (решение владелицы 2026-11-26)
    pide_whatsapp = is_tg(lead.get("phone") or "") and not tg_keyboards.contact_phone(lead)
    for b in burbujas:
        if b in pasos or _es_oferta(b, t) or antirepeticion.slots_preguntados(b) & faltan or rag.pide_foto(b) \
                or ("?" in b and _PIDE_DIA_RE.search(b)) or rag._URL_RE.search(b) \
                or ("?" in b and (_PREF_RE.search(b) or _INVITA_LLAMADA_RE.search(b))) \
                or (pide_whatsapp and "?" in b and tg_keyboards.asks_phone(b)):
            return True
    return False


_DESPIDE_RE = re.compile(r"^\W*(?:bye|adi[oó]s|hasta\s+luego|nos\s+vemos|no\s+gracias|gracias,?\s+(?:bye|adi[oó]s))\W*$|\bno\s+me\s+interesa\b|\bya\s+no\s+(?:me\s+)?interesa", re.IGNORECASE)
_OBJECION_RE = re.compile(r"\bcaro\b|\bno\s+s[eé]\s+si\b|\bfunciona\b|\blo\s+(?:voy\s+a\s+)?pens|\bno\s+tengo\s+tiempo\b|"
                          r"\bahorita\s+no\b|\bm[aá]s\s+adelante\b|\bno\s+estoy\s+seguro\b", re.IGNORECASE)


def paso_exento(t: "Turno") -> bool:
    """Шаг не нужен: звонок записан и данные звонка отправлены, ответ — её тексты кодом (запись по его «да»), или он
    прощается / не интересуется (ревью 2026-11-03)."""
    lead = t._lead_q()
    return bool(t.link or t.respuesta_lista or (lead.get("videocall_event_id") and lead.get("email"))
                or _DESPIDE_RE.search(t.texto or ""))


async def paso_que_falta(t: "Turno", burbujas: list[str]) -> str | None:
    """Чего не хватает (тот же шаг, что у запасного ответа кодом), если в ответе шага нет и его не было в двух прошлых
    ответах (без давления: тот же вопрос каждый ход — нет)."""
    if paso_exento(t) or tiene_paso(t, burbujas):
        return None
    paso = [b for b in await _paso_respaldo(t) if b not in burbujas]
    recientes = [x for turno in (_turnos_bot(t.mem) or [])[:3] for x in turno]
    nrec = " ".join(antirepeticion.normalizar(x) for x in recientes)
    ligera = None      # «что для тебя важно в паре» убран (владелица 2026-11-29: у Ани такой фразы нет)
    if not paso:
        return ligera                                # на возражение — лёгкий вопрос о нём (D2 2026-11-03)
    if _OBJECION_RE.search(t.texto or "") and (paso[0] in t.textos_slot or _es_oferta(paso[0], t)):
        return None                                  # на возражение — не час звонка кодом (модель даёт лёгкий шаг)
    if antirepeticion.normalizar(paso[0])[:40] in nrec and not antirepeticion.slots_preguntados(paso[0]) & set(_DATOS):
        return ligera                                # тот же текст шага (час, фото) только что был — не повторять
    falta = antirepeticion.slots_preguntados(paso[0]) & set(_DATOS)
    if falta and insiste_datos(t, falta):
        return None
    if falta and ya_no_pedir_datos(t, falta):
        # спросили дважды и он не дал — без шага (лёгкий вопрос о нём убран 2026-11-29), не та же анкета
        return None
    # данные спрашивали в прошлом ответе, а он на это ничего не дал (шутит, спрашивает своё, предлагает час) — кодом
    # не дожимаем, ответ на его сообщение и всё (владелица 2026-11-26: «робот-хвост» анкеты в каждом ответе)
    dio_algo = any(k in (t.mem.get("datos_turno") or {}) or k in t.datos for k in _DATOS)
    if falta and not dio_algo and any(_pide_datos(b, falta) for b in ((_turnos_bot(t.mem) or [[]])[0])):
        # раньше — лёгкий вопрос о нём (2026-11-03); убран 2026-11-29: ответ на его сообщение, без шага
        return None
    return paso[0]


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
            # несколько инструментов за один вызов модели (экономия): сначала его данные, потом часы и запись
            orden = {"guardar_dato": 0, "buscar_info": 1, "texto_anya": 1, "horarios_libres": 2, "reservar": 3}
            for c in sorted(calls, key=lambda c: orden.get(c["function"].get("name"), 4)):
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
        burbujas = quitar_repetido(t, separar_pegados(t, _burbujas(out)))
        out = {**out, "bubbles": burbujas}
        duro = revisar(t, burbujas, card)
        # жёсткая защита — сначала; самопроверку моделью — только для того, что прошло защиту
        estilo = [] if duro else tono(t, burbujas)
        if not duro:
            falta_p = await paso_que_falta(t, list(t.saludo) + burbujas)
            if falta_p:
                estilo.append(f"Falta el siguiente paso: termina con UNO, suave y corto, según lo que falta (por ejemplo "
                              f"«{falta_p[:90]}»), sin presión ni colas.")
        suave = estilo + ([] if duro or _sin_revision(t, burbujas) else await autoexamen(t, ctx, burbujas))
        if not duro:
            t.variantes.append((len(suave), out))
        if not duro and not suave:
            return out
        if reescrituras >= MAX_REESCRITURAS:
            if t.variantes:
                # лучший вариант без нарушений защиты: меньше всего замечаний, при равенстве — последний (не тишина)
                return min(reversed(t.variantes), key=lambda v: v[0])[1]
            # защиту не прошёл ни один вариант: пузыри с нарушением не идут, вместо них — короткий честный ответ и
            # шаг вперёд кодом (решение владелицы 2026-11-01: без тишины)
            limpio = [b for b in burbujas if not revisar(t, [b], card)]
            t.problemas.append(("защита", "после переписываний — честный ответ кодом: " + " ".join(duro)[:200]))
            return await respaldo(t, limpio, out, card)
        reescrituras += 1
        notas = duro + suave
        t.reescrituras += 1
        t.problemas += [("защита" if duro else "самопроверка", x) for x in notas]
        logger.info("agent [%s]: переписать (%s): %s", t.lead.get("phone"), "защита" if duro else "самопроверка", notas)
        t.notas_reescritura = getattr(t, "notas_reescritura", []) + notas
        messages.append({"role": "assistant", "content": msg.get("content") or ""})
        messages.append({"role": "user", "content": "Corrección: " + " ".join(notas) + " Reescribe la respuesta "
                                                    "completa (puedes usar herramientas). Mismo formato JSON."})


NO_SE = "eso lo platicamos en la llamada, todos los criterios que son importantes para ti"   # решение 2026-11-03
NO_SE_AGENDADA = "eso lo platicamos en nuestra llamada"
NO_SE_EVENTO = "dejame confirmarlo y te digo"
NO_SE_PREGUNTA = "y tu que prefieres?"


def no_se(t: "Turno") -> str:
    """Без факта: подбор — «lo vemos en la llamada» (звонок назначен — «en nuestra llamada»), ивент — «dejame
    confirmarlo»."""
    if t.tipo() == "evento" and t.ruta == "evento":
        return NO_SE_EVENTO
    if any(difiere_a_llamada(x) for turno in (_turnos_bot(t.mem) or [])[:2] for x in turno):
        return NO_SE_PREGUNTA                       # «на звонке» уже было — встречный вопрос (2026-11-03)
    return NO_SE_AGENDADA if (t.reserva or t._lead_q().get("videocall_event_id")) else NO_SE
_PREGUNTA_DATO = {"is_single": "eres soltero?", "age": "cuantos años tienes?", "profession": "a que te dedicas?"}


async def _paso_respaldo(t: Turno) -> list[str]:
    """Следующий шаг кодом: недостающие данные (если анкету сейчас можно спросить), фото, один свободный час, почта."""
    lead = t._lead_q()
    falta = agenda.falta_calificacion(lead)
    if falta == []:
        return []
    if falta is None:
        if t.reserva or lead.get("videocall_event_id"):
            pregunta = nombre_email_texto(lead, t.mem, t.texto)
            return [] if lead.get("email") or t._paso_no_toca("nombre_email", [pregunta]) else [pregunta]
        if not t.slots:
            try:
                await t.horarios_libres()
            except Exception:
                logger.exception("agent: часы для запасного ответа не получились")
        return [t.textos_slot[0]] if t.slots and t.textos_slot else []
    datos = [k for k in falta if k in _DATOS]
    if datos:
        if anketa_bloqueada(t) and insiste_datos(t, set(datos)):
            return []
        if anketa_bloqueada(t):
            return [" ".join(_PREGUNTA_DATO[k] for k in datos[:2])]
        if not agente.anketa_pedida(t.mem):
            return [_textos()["anketa_evento"][0] if t.tipo() == "evento" else agenda.texto_anketa(datos)]
        if insiste_datos(t, set(datos)):
            return []
        return [" ".join(_PREGUNTA_DATO[k] for k in datos[:2])]
    if "photo" in falta:
        if not t._paso_no_toca("fotos", [servicio.FOTOS]):
            return [servicio.FOTOS]
        if not any(rag.pide_foto(x) for x in (_turnos_bot(t.mem) or [[]])[0]):
            return [agente.FOTOS_CORTA]
    return []


pregunto = agente.pregunto       # лид спросил или попросил (не просто «Si», «41»)


async def respaldo(t: Turno, limpio: list[str], out: dict, card: dict) -> dict:
    """Ни один вариант не прошёл жёсткую защиту: прошедшие пузыри, короткий честный ответ и шаг вперёд кодом. Тишина —
    только для опасных тем и решений владелицы (решение 2026-11-01)."""
    burbujas = list(limpio)
    sin_dato = [str(q) for q in (out.get("sin_dato") or []) if str(q).strip()]
    falta = set(agente.faltan_datos(t._lead_q())) & set(_DATOS)
    paso = [b for b in await _paso_respaldo(t) if b not in burbujas and not revisar(t, [b], card)
            and not (_pide_datos(b, falta) and any(_pide_datos(x, falta) for x in burbujas))]
    oferta = bool(paso) and paso[0] in t.textos_slot
    solo_paso = all(_pide_datos(b, falta) or rag.pide_foto(b) for b in burbujas)      # шаг без ответа на вопрос
    if (not burbujas or solo_paso) and agente.has_q(t.texto or "") and not oferta:
        burbujas.insert(0, no_se(t))
        sin_dato.append((t.texto or "")[:200])               # Ане — вопрос без ответа
    burbujas += paso
    if not burbujas:
        burbujas = ["claro"]
    return {**out, "bubbles": burbujas, "sin_dato": sin_dato}


async def preparar(t: Turno) -> dict:
    """До модели — то, за чем она обычно идёт в инструменты (экономия вызовов, решение владелицы 2026-11-01): факты под
    его вопрос, свободные часы (он квалифицирован и речь о звонке, день и час он не назвал) и её тексты шага, которые
    сейчас уместны."""
    extra: dict = {}
    texto = re.sub(r"\[фото[^\]]*\]", " ", t.texto or "").strip()
    if texto and (agente.has_q(texto) or interes.pregunta_evento(texto) or len(texto) > 80):
        try:
            r = await t.buscar_info(texto[:500])
            t.registro.append({"herramienta": "buscar_info", "argumentos": {"pregunta": texto[:500]}, "resultado": r})
            if r.get("fichas"):
                extra["fichas_para_su_mensaje"] = r["fichas"]
        except Exception:
            logger.exception("agent: поиск фактов заранее упал — модель поищет сама")
    if _DUDA_AGENCIA_RE.search(t.texto or "") and t.ruta != "evento" and not interes.pregunta_evento(t.texto or ""):
        # сомнение или «es caro» в агентстве — её факты про подбор и около 180 пар под рукой (решение владелицы 2026-11-03)
        ya = {f.get("id") for f in extra.get("fichas_para_su_mensaje") or []}
        add = [{"id": r["id"], "titulo": r.get("titulo"), "texto": agente.render(r.get("contenido_es") or "", t.settings) or ""}
               for r in t.recs if r["id"] in ("service_couples", "service_what") and r["id"] not in ya]
        if add:
            t.fichas += add
            extra["fichas_para_su_mensaje"] = list(extra.get("fichas_para_su_mensaje") or []) + add
    lead = t._lead_q()
    ultimo = t.mem.get("ultimo_mensaje_anna") or ""
    habla_llamada = agente.quiso_llamada(t.mem, t.texto) or bool(rag._CALL_RE.search(t.texto or "")) or any(
        inv in ultimo for inv in servicio.INVITACIONES)
    if agenda.falta_calificacion(lead) is None and not lead.get("videocall_event_id") and habla_llamada \
            and agenda.interpretar(t.texto or "", agenda.ahora())[0] == "nada":
        try:
            extra["horas_libres"] = await t.horarios_libres()
            t.registro.append({"herramienta": "horarios_libres", "argumentos": {}, "resultado": extra["horas_libres"]})
        except Exception:
            logger.exception("agent: часы заранее не получились — модель спросит сама")
    hora_si = si_a_la_hora(t) if agenda.falta_calificacion(lead) is None and not lead.get("videocall_event_id") \
        else None
    if hora_si:
        # он ясно сказал «да» на предложенный час — запись кодом, модель не забудет reservar (L019 #5, 2026-11-01)
        try:
            r = await t.reservar(slot=hora_si.isoformat())
            t.registro.append({"herramienta": "reservar", "argumentos": {"slot": hora_si.isoformat()}, "resultado": r})
        except Exception:
            logger.exception("agent: запись по его «да» упала — модель не подтверждает звонок")
            r = {"ok": False, "razon": "No se pudo agendar ahora."}
        if r.get("ok"):
            if r.get("siguiente") == "enviar_link":
                try:
                    l_ = await t.enviar_link()
                except Exception:
                    logger.exception("agent: данные звонка после записи не получились — только подтверждение")
                    l_ = {}
                t.respuesta_lista = [r["texto_confirmacion"]] + ([l_["texto"]] if l_.get("ok") else [])
            else:
                t.respuesta_lista = [r["texto_confirmacion"], r["siguiente_texto_de_anna"]]
        else:
            t.reserva_fallo = str(r.get("razon") or "")
            extra["no_se_pudo_agendar"] = {"razon": t.reserva_fallo, "nota": "Dijo que sí, pero la llamada NO quedó "
                                           "agendada: no se la confirmes; dile la razón y ofrécele otra hora."}
    tipo_h, su_dt = agenda.interpretar(t.texto or "", agenda.ahora())
    rango = re.search(r"\b(?:despu[eé]s|antes|entre|a\s+partir|desde)\b", t.texto or "", re.IGNORECASE)
    duda = "?" in (t.texto or "") or agenda._RECHAZO_RE.search(t.texto or "") or agenda._DUDA_RE.search(t.texto or "") \
        or re.search(r"\btengo\s+(?:junta|cita|trabajo|reuni)", t.texto or "", re.IGNORECASE)
    if tipo_h == "exacta" and su_dt and not rango and not duda and not hora_si and agenda.falta_calificacion(lead) is None \
            and not lead.get("videocall_event_id") and not t.reserva:
        # он назвал свой час (C18: «hoy a las 3» → бот предлагал 13:00): свободен — его, занят — честно и ближайший
        try:
            r = await t.horarios_libres(dia=su_dt.date().isoformat(), desde_hora=su_dt.hour)
            slots = r.get("slots") or []
            libre = bool(slots) and datetime.fromisoformat(slots[0]["slot"]) == su_dt
            if libre:
                t.su_hora = su_dt
                extra["su_hora"] = {"libre": True, "slot": slots[0]["slot"],
                                    "nota": "La hora que él dijo está libre: reservar con ese slot, sin ofrecer otra."}
            elif slots:
                extra["su_hora"] = {"libre": False, "mas_cercana": slots[0]["texto_oferta"],
                                    "nota": "La hora que él dijo no está libre: díselo honesto y ofrécele la más cercana."}
        except Exception:
            logger.exception("agent: его час не проверился — модель спросит сама")
    evento = t.tipo() == "evento"
    for n in ("anketa_evento" if evento else "anketa", "fotos", "invitacion_evento" if evento else "invitacion",
              "nombre_email"):
        ts = [nombre_email_texto(t.lead, t.mem, t.texto)] if n == "nombre_email" else sin_link_vacio(_textos()[n],
                                                                                                    t.settings)
        if t._paso_no_toca(n, ts) is None:
            t.listos[n] = ts
    if t.email_nuevo and (lead.get("videocall_event_id") or t.reserva) and not t.link:
        # почта после записи — сразу приглашение и её данные звонка (модель забывала enviar_link)
        try:
            r = await t.enviar_link()
            t.registro.append({"herramienta": "enviar_link", "argumentos": {}, "resultado": r})
            if r.get("ok"):
                extra["datos_de_la_llamada"] = {"texto": r["texto"], "nota": "Mándalo tal cual. Nada más."}
                if not agente.has_q(t.texto or "") and not t.respuesta_lista:
                    t.respuesta_lista = [r["texto"]]           # имя и почта без вопроса — её текст, без модели
        except Exception:
            logger.exception("agent: данные звонка заранее не получились — модель вызовет enviar_link")
    if not t.respuesta_lista:
        paso_cat = catalogo_si(t)
        if paso_cat:
            t.respuesta_lista = paso_cat
    if not t.respuesta_lista:
        # Ивент: пришли фото, анкета полная, на звонок не звали и ссылку не давали — её тексты дословно и по порядку,
        # без модели (владелица 2026-11-29: «сначала спасибо за фото, тут ссылка на билет, и следом отдельно про
        # звонок»; модель склеивала и путала порядок). Дальше на его ответ — снова модель, своими словами.
        try:
            cita = await evento_tras_fotos(t)
        except Exception:
            logger.exception("agent: приглашение ивента после фото не собралось — ответит модель")
            cita = None
        if cita:
            t.respuesta_lista = [GRACIAS_FOTOS_EVENTO] + list(cita["messages"])
    if re.search(r"por\s*qu[eé]|para\s+qu[eé]|necesari", t.texto or "", re.IGNORECASE) and any(
            rag.pide_foto(x) for x in (_turnos_bot(t.mem) or [[]])[0]):
        t.listos["para_que_foto"] = _textos()["para_que_foto_evento" if evento else "para_que_foto"]
    if servicio.pregunta_para_que_llamada(t.texto or ""):
        t.listos["para_que_llamada"] = _textos()["para_que_llamada"]     # её текст, не своими словами (C26)
    # частые вопросы — её текст кодом, а не через поиск по базе (поиск по «cuando_usar» их не находил, модель
    # отвечала мимо: стенд 2026-11-26)
    rama_t = {"evento": "evento", "servicio": "agencia"}.get(t.ruta, "sin_definir")
    t.listos.update(textos_por_pregunta(t.texto or "", rama_t, t.settings))
    t.listos.update(await textos_de_base(t.texto or "", rama_t))
    extra["textos_de_anna_para_este_paso"] = t.listos
    # то, что защита кодом всё равно не пропустит, — заранее (меньше переписываний)
    no = anketa_bloqueada(t)
    if no:
        extra["no_pidas_sus_datos_ahora"] = (no + " Si hace falta el paso, solo UNA pregunta corta de lo que falta "
                                             "(por ejemplo «eres soltero?»), nunca su cuestionario completo."
                                             if not insiste_datos(t, set(agente.faltan_datos(t._lead_q())) & set(_DATOS))
                                             else no)
    extra["llego_foto"] = foto_llego(t)
    extra.update(situacion_pistas(t))
    if _NO_ENTENDIO_RE.fullmatch((t.texto or "").strip()):
        extra["no_te_entendio"] = {"tu_ultimo_mensaje": (_turnos_bot(t.mem) or [[]])[0][-1:],
                                   "nota": "No entendió ESTE mensaje tuyo: dilo otra vez más simple y con otras "
                                           "palabras (lo mismo, no otro tema), empezando con «perdon, me explique mal»."}
    return extra


def sin_invertidos(t: "Turno", burbujas: list[str]) -> list[str]:
    """Аня пишет без «¿» и «¡» (816 её сообщений, решение владелицы 2026-11-03): у пузырей бота их убираем кодом, её
    тексты из servicio.py — как есть."""
    suyos = {x for ts in _textos().values() for x in ts} | set(t.suyos) | {x for ts in t.listos.values() for x in ts}
    return [b if b in suyos else re.sub(r"[ \t]{2,}", " ", b.replace("¿", "").replace("¡", "")).strip() for b in burbujas]


def _lead_dijo_antes(mem: dict, pred) -> bool:
    """Лид писал такое в прошлых ходах (до последнего ответа; текущая пачка в prior — в конце, её не считаем)."""
    prior = list(mem.get("prior") or [])
    while prior and memory.autor(prior[-1]) == "lead":
        prior.pop()
    return any(pred(m.get("text") or "") for m in prior if memory.autor(m) == "lead")


_DE_INSTAGRAM_RE = re.compile(r"\binstagram\b|\bte\s+vi\s+en\b|\bvi\s+tu\s+(?:publicaci|video|anuncio|perfil)",
                              re.IGNORECASE)
AUDIO_FALLO = "perdon, ahorita no puedo escuchar audios, me lo escribes? 😊"   # решение владелицы 2026-11-03


def situacion_silencio(texto: str, mem: dict) -> str | None:
    """Ситуации из живых переписок, где бот молчит и зовёт Аню (решения владелицы 2026-11-03): причина или None."""
    no_lead = situaciones.no_es_lead(texto)
    if no_lead:
        return f"не наш лид: {no_lead}"
    if situaciones.sexual(texto):
        return "сексуальное или навязчивое сообщение"
    if situaciones.contacto_chica(texto):
        return "просит контакт конкретной девушки"
    if situaciones.documentos(texto):
        return "фактура, IVA, договор или паспорт"
    if situaciones.pago_partes(texto):
        return "оплата, способ: частями, депозит или позже"
    if situaciones.ciudad(texto):
        return "отели, рестораны или советы по городу"
    if situaciones.cita_con_anna(texto) and _lead_dijo_antes(mem, situaciones.cita_con_anna):
        return "второй раз зовёт Аню на свидание или встретиться"
    return None


def situacion_pistas(t: "Turno") -> dict:
    """Подсказки модели по ситуациям, где она отвечает сама (решения владелицы 2026-11-03)."""
    texto = t.texto or ""
    extra: dict = {}
    if situaciones.cita_con_anna(texto):
        extra["te_invita_a_salir"] = ("Te invita a salir o a conocerte a ti: broma corta en tu estilo (aqui solo haces el "
                                      "match, el suyo esta entre las chicas que le vas a presentar) y sigue con lo suyo.")
    if situaciones.asistente(texto):
        t.tercero = not _lead_dijo_antes(t.mem, situaciones.asistente)
        extra["escribe_otra_persona"] = ("Escribe alguien por el cliente: háblale normal; los datos y fotos son del "
                                         "cliente; si dice su nombre, guardar_dato nombre.")
    if situaciones.recomienda_amigo(texto):
        extra["recomienda_a_un_amigo"] = "Quiere recomendarte a un amigo o darle el boleto: «gracias! 🤍 pasale mi numero y que me escriba»."
    if _DE_INSTAGRAM_RE.search(texto) and not t.lead.get("interest"):
        extra["no_sabe_que_busca"] = "Viene de Instagram sin decir qué busca: pregunta_preferencia."
    return extra


def _burbujas(out: dict) -> list[str]:
    b = out.get("bubbles")
    b = [b] if isinstance(b, str) else (b if isinstance(b, list) else [])
    return [str(x).strip() for x in b if str(x).strip()]


# ───────────────────────── ход ─────────────────────────

async def _edad_fuera(age: int, extracted: dict, meta: dict) -> dict:
    """Возраст вне 28–76: её сценарий-блок (7 — младше, 8 — старше)."""
    reply = await rag._scenario_reply(7 if age < rag.MIN_AGE else 8) or rag._result(
        list(ai._AGE_OUT_OF_RANGE_BUBBLES), "block")
    reply.update(extracted=extracted, rag_meta={**meta, "fuentes": ["filtro_edad"]})
    return reply



# Ответ на её «Estas saliendo con alguien?». Её «no» → текст про новых девушек и звонок, «sí» → suerte. Только
# короткий явный ответ: «no me interesa», «no gracias», «no tengo tiempo» — это отказ, а не «ни с кем не встречаюсь»,
# звать такого на звонок нельзя; «si, cuánto cuesta?» — интерес, а не «встречаюсь». Такие ведёт обычный путь.
_DOGON_STOP_RE = re.compile(r"interes|gracias|escrib|molest|tiempo|llam|cuest|cu[aá]nto|precio|caro|dinero|evento|"
                            r"info|quiero|busco|c[oó]mo", re.IGNORECASE)
_DOGON_NO_CORTO_RE = re.compile(r"^\W*(?:no|nop|nel|nada|todav[ií]a\s+no|a[uú]n\s+no|para\s+nada)"
                                r"(?:[\s,.!]+(?:no|todav[ií]a|a[uú]n|la\s+verdad|por\s+ahora|ahorita|con\s+nadie|"
                                r"nadie))*\W*$", re.IGNORECASE)
_DOGON_SOLTERO_RE = re.compile(r"\bcon\s+nadie\b|\bsigo\s+solter[oa]\b|\bestoy\s+solter[oa]\b|"
                               r"\bno\s+(?:estoy\s+)?saliendo\b", re.IGNORECASE)


def dogon_no(texto: str) -> bool:
    t = (texto or "").strip()
    if not t or "?" in t or _DOGON_STOP_RE.search(t):
        return False
    return bool(_DOGON_NO_CORTO_RE.match(t) or _DOGON_SOLTERO_RE.search(t))


def dogon_si(texto: str) -> bool:
    t = (texto or "").strip()
    if not t or "?" in t or _DOGON_STOP_RE.search(t) or len(t.split()) > 4:
        return False
    return bool(re.match(r"^\W*s[ií]\b", t, re.IGNORECASE))


async def responder(lead: dict, user_text: str, cost, mem: dict) -> dict:
    settings = mem["settings"]
    texto = user_text or ""
    ya = mem.get("ya_hecho") or {}
    ruta = memory.ruta(lead, texto)
    meta = {"modo": "agent", "fuentes": []}
    mem["modelo_agencia"] = True
    mem["datos_turno"] = rag.datos_de_texto(texto, mem)
    edad = edad_suelta(texto, mem) if not lead.get("age") and not (mem["datos_turno"] or {}).get("age") else None
    if edad:
        mem["datos_turno"] = {**(mem["datos_turno"] or {}), "age": edad}
    sep = separado(texto) if lead.get("is_single") is not True else None
    if sep:
        mem["datos_turno"] = {**(mem["datos_turno"] or {}), "is_single": True}      # не в браке — как холост
    if lead.get("is_single") is not True and si_a_soltero(texto, mem.get("ultimo_mensaje_anna") or ""):
        # «si» на её «eres soltero?» — холост; кодом, не ждём guardar_dato (живой тест 2026-11-26:
        # модель не сохранила «si», и бот спросил «eres soltero?» ещё раз)
        mem["datos_turno"] = {**(mem["datos_turno"] or {}), "is_single": True}
    # ответы на только что заданный вопрос анкеты («Juan, si, 35, abogado», «Carlos», «manejo camiones propios»):
    # имя / холост / профессия кодом, не ждём guardar_dato (этап 1 плана качества, 2026-11-26)
    sueltas = respuestas_sueltas(texto, mem, {**lead, **(mem["datos_turno"] or {})})
    if sueltas:
        mem["datos_turno"] = {**(mem["datos_turno"] or {}), **sueltas}
        if sueltas.get("profession"):
            mem["profesion_inferida"] = sueltas["profession"]
    lead_turno = {**lead, **(mem.get("datos_turno") or {})}
    if "[фото одобрено" in texto:
        lead_turno["photo_received"] = True

    # ── до модели: как в режиме model (agente.py), решения владелицы ──
    if rag.es_reembolso(texto):
        return await rag.reembolso_paso(meta)
    if ya.get("boleto_comprado") or ya.get("pago_avisado"):
        return {**rag._result([]), "sin_envio": True, "aviso_pagado": True,
                "rag_meta": {**meta, "fuentes": ["pagado_silencio"]}}
    if texto.strip() and not re.sub(r"\[voice message\]", "", texto).strip():
        # голосовое не расшифровалось (или пустое) — её просьба написать (решение владелицы 2026-11-03)
        return rag._result([AUDIO_FALLO], rag_meta={**meta, "fuentes": ["audio_fallo"], "literal": True})
    motivo = situacion_silencio(texto, mem)
    if motivo:
        return rag._silent(motivo, kind=rag.FUERA_DE_BASE, rag_meta={**meta, "fuentes": ["situacion"]})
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
            # и следующий шаг, как у Ани: её анкета, если данных нет и анкету ещё не спрашивали (2026-11-26)
            paso = [_textos()["anketa_evento"][0]] if agente.faltan_datos({**lead, **(mem["datos_turno"] or {})}) \
                and not agente.anketa_pedida(mem) else []
            return rag._result([rag.SEATS_YES] + paso, extracted=rag.con_datos({}, mem),
                               rag_meta={**meta, "fuentes": ["event_seats"], "literal": True})
        return rag._silent("лид спрашивает про места", kind=rag.FUERA_DE_BASE, rag_meta={**meta, "fuentes": ["seats"]})
    # её догон агентства «Hola! Como estas? / Estas saliendo con alguien?» (2026-11-28: в режиме agent этого не было,
    # ответ вёл старый servicio_paso): «no» — её текст про новых девушек и звонок, «sí» — suerte
    if (memory.ultima_respuesta(mem.get("prior") or []) or "").rstrip().endswith(servicio.DOGON[-1]):
        if dogon_no(texto):
            return rag._result(list(servicio.DOGON_NO), extracted=rag.con_datos({}, mem),
                               rag_meta={**meta, "fuentes": ["dogon"], "literal": True})
        if dogon_si(texto):
            return {**agente.suerte(meta), "extracted": rag.con_datos({}, mem)}
    if servicio.ya_sale_con_alguien(texto) or agente._CON_ALGUIEN_RE.search(texto):
        return agente.suerte(meta)
    duda = duda_evento(texto, ruta, ya, settings)
    if duda:
        return rag._result(duda[0], extracted=rag.con_datos({}, mem),
                           rag_meta={**meta, "fuentes": ["duda_evento"], "literal": True}, **duda[1])
    prof_turno = (mem["datos_turno"] or {}).get("profession")
    p_bajo = agente.bajo_ingreso(None if prof_turno == mem.get("profesion_inferida") else prof_turno, texto)
    if p_bajo:
        return rag._silent(f"низкооплачиваемая профессия ({p_bajo})", kind=rag.FUERA_DE_BASE, bajo_ingreso=p_bajo,
                           extracted=rag.con_datos({}, mem), rag_meta={**meta, "fuentes": ["bajo_ingreso"]})
    # возраст вне рамок и «не холост» уже в его сообщении — кодом до модели (экономия: ответ модели всё равно не уходит)
    d0 = mem["datos_turno"] or {}
    if isinstance(d0.get("age"), int) and not (rag.MIN_AGE <= d0["age"] <= rag.MAX_AGE):
        return await _edad_fuera(d0["age"], rag.con_datos({}, mem), meta)
    if d0.get("is_single") is False:
        return {**agente.suerte(meta), "extracted": rag.con_datos({}, mem)}
    rep = rag.pre_repeticion(mem, texto)
    if rep is not None and rep.get("action") == "silent":
        return rep
    evento_ctx = ruta == "evento" or interes.pregunta_evento(texto)
    if servicio._PRICE_Q_RE.search(texto) and not evento_ctx and agente._dijo(mem, servicio.PRECIO):
        return rag._silent("лид второй раз спрашивает цену услуги — ответь сама",
                           kind=rag.FUERA_DE_BASE, rag_meta={**meta, "fuentes": ["precio_segunda_vez"]})

    # «✨ Evento y servicio» (2026-12-10): у интереса «both» ветка подбора (решение 2026-10-26) — карточка ивента
    # с «Sí» тут рвалась: «Sí» уходил в ветку подбора, вопросы Риты не шли, ссылку на билет «both» не дает.
    # Её фраза про оба (дата ивента, если есть) и вопросы подбора; дальше звонок, где Аня расскажет и про ивент
    # Нажал второй раз, звонок уже записан или шага нет (все собрано) — общий путь, фразу не повторяем (ревью)
    if is_tg(lead.get("phone") or "") and _NUMERO_RE.match(texto):
        reoferta = tras_numero(lead_turno, mem)
        if reoferta:
            return rag._result(reoferta, extracted=rag.con_datos({}, mem),
                               rag_meta={**meta, "fuentes": ["tras_numero"], "literal": True})
    if is_tg(lead.get("phone") or "") and ya.get("presentacion") and texto.strip() == tg_keyboards.INTEREST_LABELS[2] \
            and not lead_turno.get("videocall_event_id") and not agente._dijo(mem, guion_evento.AMBOS_INICIO):
        siguiente = agente.siguiente_suyo(lead_turno, mem, texto, "servicio", bool(mem["datos_turno"]))
        if siguiente:
            mensajes = [guion_evento.ambos(settings)] + siguiente
            if _whatsapp(lead_turno, mem, texto, "agencia").get("pidelo_ahora") \
                    and not any(tg_keyboards.asks_phone(m) for m in mensajes) \
                    and sum(1 for m in mensajes if "?" in m) < 2:
                # её 🤍 — только если в прошлом ответе смайлика не было, как в общем пути
                mensajes.append(rag._EMOJI_RE.sub("", PIDE_WHATSAPP).strip() if emoji_reciente(mem) else PIDE_WHATSAPP)
            # ивента нет — «te aviso en cuanto la tengamos»: в «Следующий ивент», чтобы обещание выполнилось
            return rag._result(mensajes, extracted=rag.con_datos({"interest": "both"}, mem),
                               rag_meta={**meta, "fuentes": ["ambos_boton"], "literal": True},
                               lista_espera=not interes.evento_vigente(settings))

    # сценарий Риты для ивента в Telegram: карточка ивента и «Sí», вопросы по одному, лист ожидания (2026-12-07)
    if is_tg(lead.get("phone") or "") and ya.get("presentacion"):
        boton = texto.strip() == tg_keyboards.INTEREST_LABELS[0]
        if ruta == "evento" or boton:
            salientes_g = rag._salientes(mem)
            texto_g, datos_card = texto, {}
            if guion_evento.tarjeta_pendiente(salientes_g) and guion_evento.SI_INICIO_RE.match(texto) \
                    and not guion_evento.es_si(texto):
                # «sí, 35, abogado» на «¿Quieres ir?»: «да» и данные — данные не теряем (аудит 2026-12-11)
                datos_card = datos_tras_si(texto, lead_turno)
                if datos_card:
                    texto_g = guion_evento.SI
            g = guion_evento.paso({**lead_turno, **datos_card}, texto_g, salientes_g, settings, boton)
            if g:
                res = rag._result(g["mensajes"], extracted=rag.con_datos(datos_card, mem),
                                  rag_meta={**meta, "fuentes": ["guion_evento"], "literal": True},
                                  tg_keyboard=g["teclado"], lista_espera=g["espera"])
                if g["teclado"] == "si" and len(g["mensajes"]) > 1 and not ya.get("video_enviado"):
                    # видео ивента — к карточке, как раньше на кнопку «El evento» (владелица 2026-11-29); карточка
                    # Риты 2026-12-07 его потеряла. «¿Quieres ir?» с кнопкой «Sí» — последним, после видео
                    res["messages"] = g["mensajes"][:-1]
                    res["after_media"] = g["mensajes"][-1:]
                    res["send_event_video"] = True
                    await rag._attach_media_captions(res, lead)
                return res

    try:
        recs = knowledge.usable(await knowledge.records(), settings, knowledge.today_cdmx())
    except Exception:
        logger.exception("agent: база знаний не прочиталась")
        recs = []
    mem["by_id"] = {r["id"]: r for r in recs}
    # первое приветствие — её текст дословно; на голое «hola» — только оно
    saludo = agente.saludo_inicial(lead_turno, mem, mem["by_id"], settings, texto)
    # интерес, угаданный моделью интереса в этом же ходе («cómo funciona» → агентство), — ещё не его выбор
    sin_interes = not lead.get("interest") or bool(lead.get("_interes_nuevo"))
    if saludo and _DE_INSTAGRAM_RE.search(texto) and sin_interes and not interes.pregunta_evento(texto) \
            and not rag.interes_de(texto) == "event" and not re.search(r"\bbusco\s+pareja\b", texto, re.IGNORECASE):
        # пришёл из Инстаграма и не сказал, что ищет: её общее приветствие и её вопрос «ивент или подбор» (2026-11-03)
        base = rag.greeting_hola_bubbles(mem["by_id"].get("greeting_hola"), settings)
        return rag._result(base + [interes.PREGUNTA_PREFERENCIA.replace("¿", "")], extracted=rag.con_datos({}, mem),
                           rag_meta={**meta, "fuentes": ["saludo", "pregunta_preferencia"], "literal": True})
    if saludo and (rag.is_bare_greeting(texto) or (not agente.has_q(texto) and not mem["datos_turno"]
                                                  and not agente.responde_auto(texto, mem))):
        return rag._result(saludo, extracted=rag.con_datos({}, mem),
                           rag_meta={**meta, "fuentes": ["saludo"], "literal": True})

    if saludo and not set(agente.faltan_datos(lead_turno)) & set(_DATOS):
        # он уже дал все данные в этом сообщении — анкету из приветствия не спрашивать (A08, 2026-11-01)
        saludo = [b for b in saludo if not _pide_datos(b, set(_DATOS))]
    es_saludo = bool(saludo)
    if not saludo:
        # выбрал ивент после общего приветствия — её описание ивента дословно, первым (решение владелицы
        # 2026-11-26: «надо красиво сказать, что там знакомство»); модель видит его как уже отправленное
        saludo = descripcion_evento(lead_turno, mem, ruta, settings)
        if saludo:
            meta["fuentes"].append("descripcion_evento")
    t = Turno(lead_turno, mem, texto, ruta, settings, recs, cost)
    # его @ или ссылка на соцсеть вместо фото засчитывает только человек (решение 2026-11-27; с 2026-10-31 бот засчитывал
    # сам): бот молчит, Ане ник и кнопки «подходит / попросить фото» — кодом до модели (модель не тратим)
    ultimo_bot = (_turnos_bot(mem) or [[]])[0]
    red = agente.red_propia(texto)
    if red and agente.toca_revision_red(lead_turno, ultimo_bot):
        return agente.revision_red(red, rag.con_datos({}, mem), meta)
    t.escribe_otro = situaciones.asistente(texto) or _lead_dijo_antes(mem, situaciones.asistente)
    if saludo and t.escribe_otro:
        saludo = [b for b in saludo if not _pide_datos(b, set(_DATOS))]   # её анкета — про клиента, не ассистенту
    t.saludo = list(saludo or [])
    t.separado = sep
    t.email_nuevo = bool((mem.get("datos_turno") or {}).get("email")) and not lead.get("email")
    historial, resumen, estado_resumen = await historial_y_resumen(lead, mem, texto, cost)
    ctx = contexto(lead_turno, mem, texto, ruta, settings, saludo, historial, resumen)
    ctx.update(await preparar(t))
    try:
        out = {"bubbles": list(t.respuesta_lista)} if t.respuesta_lista else await conversar(t, ctx)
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
    if t.red and agente.toca_revision_red({**lead_turno, **extracted}, ultimo_bot):
        # ник без «@», который код не узнал, а модель сохранила (guardar_dato instagram): тоже на проверку человеку
        return agente.revision_red(t.red, extracted, meta)

    # ── фильтры по данным (решения владелицы) ──
    lead_fin = {**lead_turno, **{k: v for k, v in extracted.items() if v not in (None, "")}}
    age = lead_fin.get("age")
    if isinstance(age, str) and age.strip().isdigit():
        age = int(age.strip())
    if isinstance(age, int) and not (rag.MIN_AGE <= age <= rag.MAX_AGE):
        return await _edad_fuera(age, extracted, meta)
    if extracted.get("is_single") is False:
        return {**agente.suerte(meta), "extracted": extracted}
    prof_fin = lead_fin.get("profession") if isinstance(lead_fin.get("profession"), str) else None
    # угаданная кодом из неявного ответа — не повод блокировать (ревью 2026-11-26); явная/сохранённая моделью — да
    p_bajo = agente.bajo_ingreso(None if prof_fin and prof_fin == mem.get("profesion_inferida") else prof_fin)
    if p_bajo and not lead.get("profession"):
        return rag._silent(f"низкооплачиваемая профессия ({p_bajo})", kind=rag.FUERA_DE_BASE, bajo_ingreso=p_bajo,
                           extracted=extracted, rag_meta=meta)

    burb = _burbujas(out)
    # «не про дело», а также «дорого» / «нет денег» про ивент — без анкеты, номера и шага кодом (владелица 2026-11-26)
    # дал данные о себе («soy abogado») — это ответ на анкету, не болтовня
    es_charla = (not es_saludo) and ((charla(texto) and not (mem.get("datos_turno") or {}) and not t.datos)
                                     or any(k in t.listos for k in SIN_VENTA_CLAVES))
    if es_charla:
        # он пишет не про дело («jaja ok», «me retiro de molestarte») — ответить по-человечески, ничего не продавать
        # (владелица 2026-11-26: «чтобы продаваном не чувствовалось»): без анкеты, номера и шага кодом
        burb = sin_venta(t, burb)
    # сценарий Риты в процессе (карточка без «Sí», её вопрос или фото): шаг кодом и номер не добавляем, ответ кончается
    # её вопросом (аудит 2026-12-11)
    pend = guion_evento.pendiente({**lead_turno, **(t.datos or {})}, rag._salientes(mem)) \
        if is_tg(lead.get("phone") or "") and ruta == "evento" and not t.reserva and not t.link and not es_charla \
        else None
    if pend:
        # её вопрос заново — только если он спросил своё (вопрос «¿cuánto cuesta?» посреди анкеты) или прошлым ходом
        # мы его не задавали, и не больше двух ходов подряд (ревью 2026-12-11: «prefiero no decir» — тот же вопрос
        # каждый ход бесконечно)
        previos = [any(pend in x for x in turno) for turno in (_turnos_bot(mem) or [])[:2]]
        if (previos[:1] == [True] and not agente.has_q(texto)) or previos == [True, True]:
            pend = None
    if burb and not t.respuesta_lista and not es_charla and not pend:
        try:
            falta_p = await paso_que_falta(t, list(saludo or []) + burb)
        except Exception:
            logger.exception("agent: шаг кодом не посчитался")
            falta_p = None
        if falta_p and not revisar(t, [falta_p], interes.tarjeta_evento(settings)):
            burb.append(falta_p)                                   # модель так и не добавила шаг — кодом
    if not es_charla:
        burb = sin_redoblar_datos(t, burb)             # на болтовню — без лёгкого вопроса (владелица: не продавать)
    burb = sin_ligera_repetida(t, sin_para_que_fuera(t, burb))
    burb = await con_valor_evento(t, burb)
    burb = con_hecho_literal(t, burb)
    burb = con_hecho_idioma(t, burb)
    # страховка: самопроверка не убрала пересказ прошлого на «ok» — пузырь не шлем (её тексты дословно не трогаем)
    literales_eco = {x for ts in _textos().values() for x in ts} | set(t.suyos)
    burb = [b for b in burb if b in literales_eco or not eco_tras_si(t, b)]   # пусто — на «ok» молчим, это нормально
    burb = vuelta_al_embudo(t, burb, es_charla or es_saludo)   # вернуть к анкете: звонок или вопрос по связке
    if "precio_generico" in t.listos and any(re.search(r"6[,.]?000|boleto", b) for b in burb if isinstance(b, str)):
        # «сколько стоит» без контекста — как Аня, только ивент: цену подбора и «что интереснее» модель не добавляет
        # (живая проверка 2026-11-26: снова вышли обе цены)
        sin = [b for b in burb if not (isinstance(b, str) and ("depende de tus necesidades" in b
                                                               or interes.PREGUNTA_PREFERENCIA.replace("¿", "") in
                                                               b.replace("¿", "")))]
        burb = sin or burb
    literales = {x for ts in _textos().values() for x in ts} | set(t.suyos)
    mensajes = sin_repetir(sin_pagina_sin_link(list(saludo or []) + sin_emoji_seguido(sin_invertidos(t, burb), mem,
                                                                                         literales)))
    if mensajes and not t.link:
        antes = len(mensajes)
        mensajes = con_link_boleto(mensajes, texto, lead, ruta, settings)
        if len(mensajes) > antes:
            meta.setdefault("notas", []).append("boleto: link por código (preguntó cómo pagar)")
            mensajes = sin_ligera_repetida(t, mensajes)    # после ссылки на билет — без «что для тебя важно»
    rama = {"evento": "evento", "servicio": "agencia"}.get(ruta, "sin_definir")
    if mensajes and not es_saludo and not es_charla and not t.link and not _DESPIDE_RE.search(texto) \
            and _whatsapp(lead, mem, texto, rama).get("pidelo_ahora") \
            and not any(tg_keyboards.asks_phone(m) for m in mensajes if isinstance(m, str)) \
            and sum(1 for m in mensajes if isinstance(m, str) and "?" in m) < 2 \
            and not pend and not _oferta_pendiente(t) \
            and not any(isinstance(m, str) and agenda.ofrecido(m, agenda.ahora()) for m in mensajes):
        # с предложением часа номер не спрашиваем (тест Арины 2026-12-11): он ответил только номером, а «да» на час не
        # сказал; номер спросим следующим ходом (pidelo_ahora останется)
        # не больше двух вопросов за ход (аудит 2026-11-26): уже два — номер в следующий ход (pidelo_ahora останется)
        # не на прощании / «не интересно» и не когда звонок уже записан и данные отправлены
        # номер лида из Telegram — обязательно (решение владелицы 2026-11-26: «лида надо запомнить»):
        # модель не попросила сама — её фраза кодом, последней; кнопку «поделиться» поставит main
        # её 🤍 — только если в прошлом ответе смайлика не было (смайлики не подряд)
        mensajes.append(rag._EMOJI_RE.sub("", PIDE_WHATSAPP).strip() if emoji_reciente(mem) else PIDE_WHATSAPP)
        meta.setdefault("notas", []).append("whatsapp: pedido por código")
    if pend and mensajes and not t.respuesta_lista and not es_charla:
        # её вопрос — последним; свои вопросы модели о данных рядом с ним не шлем (их заменит её вопрос)
        mensajes = [m for m in (rag._drop_sentences(m, lambda x: _pide_datos(x, set(_DATOS)))
                                if isinstance(m, str) and m != pend else m for m in mensajes)
                    if not isinstance(m, str) or (m.strip() and not re.fullmatch(r"[\W_]*", m))] or mensajes
        ya_pide = any(isinstance(m, str) and (pend in m or (pend == guion_evento.FOTOS and rag.pide_foto(m)))
                      for m in mensajes)
        if not ya_pide:
            mensajes.append(pend)
    extra: dict = {}
    if pend == guion_evento.CARD_Q and mensajes and mensajes[-1] == pend:
        extra["tg_keyboard"] = "si"                       # «¿Quieres ir?» снова с кнопкой «Sí»
    if t.reserva:
        extra.update(agenda=t.reserva, funnel_stage="videocall_set")
    if getattr(t, "agenda_error", False) and not t.reserva:
        extra["agenda_error"] = True                       # main: ручной режим и алерт «запись не удалась»
    if t.link:
        extra.update(llamada_lista=True, llamada_datos={"nombre": t.link.get("nombre"), "email": t.link.get("email")},
                     llamada_evento=bool(t.link.get("evento")), meet_link=t.link.get("meet"))
    if getattr(t, "tercero", False):
        extra["aviso_tercero"] = True                      # Ане: пишет ассистент или родственник клиента
    if t.separado and lead.get("is_single") is not True:
        extra["aviso_separado"] = t.separado               # Ане — пометка, дальше обычный путь
    if estado_resumen:
        extra["rag_estado"] = estado_resumen
    if t.preferencia:
        prev = extra.get("rag_estado") or (lead.get("rag_estado") if isinstance(lead.get("rag_estado"), dict) else {})
        extra["rag_estado"] = {**prev, "preferencia_horario": t.preferencia}
    if t.busca:
        prev = extra.get("rag_estado") or (lead.get("rag_estado") if isinstance(lead.get("rag_estado"), dict) else {})
        extra["rag_estado"] = {**prev, "busca": list(dict.fromkeys(list(prev.get("busca") or []) + t.busca))[-10:]}
    # три вопроса подряд без ответа в фактах — Ане «подключись» (задача 2 владелицы 2026-11-03), без тишины
    prev = extra.get("rag_estado") or (lead.get("rag_estado") if isinstance(lead.get("rag_estado"), dict) else {})
    # «ℹ️ Бот ответил не на всё» — только если лид спрашивал или просил (решение 2026-10-26, как в rag): ответ
    # «Si» на «y eres soltero?» модель положила в sin_dato как «si es soltero», и команде ушел алерт (Рита 2026-12-02)
    sin_dato = [str(q) for q in (out.get("sin_dato") or []) if str(q).strip()] if pregunto(user_text) else []
    seguidos = (int(prev.get("sin_dato_seguidos") or 0) + 1) if sin_dato else 0
    if seguidos or prev.get("sin_dato_seguidos"):
        extra["rag_estado"] = {**prev, "sin_dato_seguidos": seguidos}
    if seguidos == 3:
        extra["muchas_sin_respuesta"] = seguidos                # один раз на серию, не каждый ход
    if not mensajes:
        return {**rag._result([], extracted=extracted, **extra), "sin_envio": True, "rag_meta": meta}
    result = rag._result(mensajes, extracted=extracted, rag_meta=meta, **extra)
    if sin_dato:
        result["sin_respuesta"] = sin_dato
    promesas(t, mensajes, result, user_text)
    if interes.evento_vigente(settings):
        if not ya.get("video_enviado") and out.get("video_evento"):
            result["send_event_video"] = True
        if manda_fotos(texto, bool(out.get("foto_evento")), bool(result.get("send_event_video")), ya):
            result["send_event_photo"] = True
        await rag._attach_media_captions(result, lead)
    pregunta_al_final(result)
    return result
