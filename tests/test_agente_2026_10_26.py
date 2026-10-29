"""Режим agency_mode='model': агент с поиском по базе (решение владелицы 2026-10-26, docs/ANNA_RULES.md).
Модель — заглушка по сценарию (поиск в базе и финальный JSON), эмбеддинги — по словам. Фразы лидов придуманы."""
from __future__ import annotations

import json
import re
import unicodedata

import pytest

import agente
import agenda
import ai_conversation as rag
import knowledge
import servicio
from tests import agenda_stub
from tests.test_agencia_modelo_2026_10_26 import VENTANAS
from tests.test_rag_e2e import SETTINGS, Dialog, all_text

AGENTE = {**SETTINGS, **VENTANAS, "agency_mode": "model",
          "event_theme_phrase": "Esta vez es una noche de máscaras 🎭", "course_link": "https://rusaencdmx.com/curso"}
SEED = knowledge.load_seed()
BY = {r["id"]: r for r in SEED}
SALUDO = rag.greeting_hola_bubbles(BY["greeting_hola"], AGENTE)


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFD", (s or "").lower())
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


VOCAB = ["edad", "anos", "mes", "cada", "cuanto", "evento", "eventos", "pago", "pagar", "pais", "paises", "clientes",
         "foto", "fotos", "real", "estafa", "funciona", "precio", "cuesta", "llamada", "catalogo", "idioma",
         "espanol", "ingles", "oficina", "dura", "boleto", "cuando", "donde", "religion", "viven", "mujeres"]


def _vec(t: str) -> list[float]:
    w = re.findall(r"[a-zñ]+", _norm(t))
    v = [float(sum(1 for x in w if x.startswith(k))) for k in VOCAB]
    return v if any(v) else [0.0] * (len(VOCAB) - 1) + [0.01]


class Guion:
    """Модель по сценарию: на каждый ход лида — список шагов: ("buscar", "consulta") или финальный dict."""

    def __init__(self, monkeypatch, d, guion: dict[str, list]):
        self.guion = {k: list(v) for k, v in guion.items()}
        self.contextos: list[dict] = []
        self.tools: list[list] = []
        self.fichas: list[list] = []
        d.model_calls = []

        async def embed(texts, cost=None):
            return [_vec(t) for t in texts]
        monkeypatch.setattr(rag, "_embed_batch", embed)
        knowledge._seed_embeddings.clear()

        async def llamar(model, messages, tools, cost):
            ctx = json.loads(messages[1]["content"])
            msg = ctx["mensaje_del_cliente"]
            if not any(m.get("role") == "tool" for m in messages):
                self.contextos.append(ctx)          # первый вызов хода
                d.model_calls.append(msg)
            self.tools.append(tools)
            fichas = [json.loads(m["content"]) for m in messages if m.get("role") == "tool"]
            self.fichas.append(fichas)
            clave = next((k for k in self.guion if k in msg), None)
            if clave is None:
                raise AssertionError(f"модель не должна была понадобиться на «{msg}»")
            paso = self.guion[clave].pop(0) if len(self.guion[clave]) > 1 else self.guion[clave][0]
            if isinstance(paso, tuple) and paso[0] == "buscar":
                return {"role": "assistant", "content": None, "tool_calls": [
                    {"id": f"t{len(self.tools)}", "type": "function",
                     "function": {"name": "buscar_en_base", "arguments": json.dumps({"consulta": paso[1]})}}]}
            return {"role": "assistant", "content": json.dumps(paso, ensure_ascii=False)}
        monkeypatch.setattr(agente, "_llamar", llamar)

    def ultimas_fichas(self) -> list[dict]:
        out = []
        for res in self.fichas[-1]:
            out += res.get("fichas") or []
        return out


def r(bubbles=None, **kw):
    out = {"bubbles": bubbles or [], "accion": "responder", "paso": None, "acepta_llamada": False, "sin_dato": [],
           "video_evento": False, "foto_evento": False, "extracted": {}}
    out.update(kw)
    return out


def dialogo(monkeypatch, lead=None, settings=None, guion=None, now=None):
    d = Dialog(monkeypatch, lead={"whatsapp_name": "", **(lead or {})}, settings=settings or AGENTE)
    agenda_stub.Calendario(monkeypatch, d.lead, now=now or agenda_stub.NOW)
    g = Guion(monkeypatch, d, guion or {})
    return d, g


def ya_saludo(d):
    d._add("lead", "Hola")
    for b in SALUDO:
        d._add("anna", b)
    return d


def en_agencia(d, invitado=False):
    ya_saludo(d)
    d._add("lead", "busco pareja")
    d._add("anna", servicio.bienvenida_tras_saludo())
    d._add("anna", servicio.ANKETA)
    if invitado:
        d.lead.update(interest="agency", is_single=True, age=40, profession="contador", photo_received=True)
        d._add("lead", "Soltero, 40, contador")
        d._add("anna", servicio.FOTOS)
        d._add("lead", "[photo received]", {"content_type": "photo"})
        d._add("anna", servicio.INVITACION)
    return d


EVENTO = {"interest": "event", "name": "Rodrigo", "is_single": True}


# ───────────────────────── переключатель ─────────────────────────

def test_switch_values():
    assert rag.modo_agencia({"agency_mode": "model"}) == "agente"
    assert rag.modo_agencia({"agency_mode": "model_v1"}) == "model"
    assert rag.modo_agencia({"agency_mode": "templates"}) == "templates" and rag.modo_agencia({}) == "templates"


@pytest.mark.asyncio
async def test_templates_mode_does_not_use_agent(monkeypatch):
    d, g = dialogo(monkeypatch, settings={**AGENTE, "agency_mode": "templates"})
    r1 = await d.say("Hola")
    assert all_text(r1) == SALUDO and g.contextos == []


# ───────────────────────── 1. тон: эмодзи ─────────────────────────

@pytest.mark.asyncio
async def test_tone_max_two_emojis(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"}, guion={"y tú qué": [r(["Jaja 😊 me encanta 🤍 sí ✨ claro 🙌"])]})
    en_agencia(d)
    res = await d.say("y tú qué opinas de las relaciones a distancia")
    assert rag.emoji_count(all_text(res)) <= 2


# ───────────────────────── 2. как не говорить ─────────────────────────

@pytest.mark.asyncio
async def test_no_second_greeting_and_no_repeat(monkeypatch):
    d, g = dialogo(monkeypatch, guion={"de qué países": [r(["¡Hola! Son de Rusia, Ucrania y Bielorrusia.",
                                                             servicio.ANKETA])]})
    en_agencia(d)
    res = await d.say("de qué países son?")
    t = all_text(res)
    assert t[0] == "Son de Rusia, Ucrania y Bielorrusia." and servicio.ANKETA not in t, "без Hola и без повтора анкеты"


@pytest.mark.asyncio
async def test_no_te_platico_tail_after_full_answer(monkeypatch):
    d, g = dialogo(monkeypatch, guion={"cuántas fotos": [r(["2 o 3 😊"])]})
    en_agencia(d, invitado=True)
    res = await d.say("cuántas fotos te mando?")
    assert all_text(res) == ["2 o 3 😊"] and not res.get("sin_respuesta")


# ───────────────────────── 3. главный принцип: вся пачка ─────────────────────────

@pytest.mark.asyncio
async def test_burst_si_and_price_after_invitation_price_and_slot(monkeypatch):
    """«si» + «cuanto cuesta?» после приглашения: её фраза о цене и сразу слот (было: только цена)."""
    d, g = dialogo(monkeypatch)
    en_agencia(d, invitado=True)
    res = await d.say("si\ncuanto cuesta?")
    t = all_text(res)
    assert t[0] == servicio.PRECIO and res.get("agenda") and "disponible" in t[-1].lower()
    assert int(res["agenda"]["when"][11:13]) >= 9 and g.contextos == []


@pytest.mark.asyncio
async def test_three_questions_all_answered_or_alerted(monkeypatch):
    q = "¿hablan español? ¿cuánto dura la llamada? ¿son religiosas?"
    d, g = dialogo(monkeypatch, guion={"hablan español": [
        ("buscar", "idioma de las mujeres"), ("buscar", "cuánto dura la llamada"),
        r([BY["agency_languages"]["contenido_es"], "La llamada es de 30 minutos y gratis.",
           "Eso te lo platico en la llamada 😊"], sin_dato=["¿son religiosas?"])]})
    en_agencia(d, invitado=True)
    res = await d.say(q)
    t = " ".join(all_text(res))
    assert "inglés" in t and "30 minutos" in t and res.get("sin_respuesta") == ["¿son religiosas?"]


# ───────────────────────── 4. первый контакт ─────────────────────────

@pytest.mark.asyncio
async def test_first_hola_greeting_verbatim_no_model(monkeypatch):
    d, g = dialogo(monkeypatch)
    res = await d.say("Hola")
    assert all_text(res) == SALUDO and "noche de máscaras" in SALUDO[1] and g.contextos == []


@pytest.mark.parametrize("primero", [("", True), ("hola, esta soy yo", True)])
@pytest.mark.asyncio
async def test_first_photo_greeting_once(monkeypatch, primero):
    d, g = dialogo(monkeypatch, guion={"": [r([])]})
    res = await d.say(primero[0], photo=primero[1])
    t = all_text(res)
    assert t[0] == rag.PHOTO_FIRST_THANKS and sum(1 for x in t if "Soy Anna" in x) == 1


@pytest.mark.asyncio
async def test_first_burst_greeting_once(monkeypatch):
    d, g = dialogo(monkeypatch)
    res = await d.say("Hola\nbuenas tardes\nme interesa")
    assert sum(1 for x in all_text(res) if "Soy Anna" in x) == 1


@pytest.mark.asyncio
async def test_first_message_question_greeting_then_answer_one_message(monkeypatch):
    d, g = dialogo(monkeypatch, guion={"es real": [("buscar", "es real"),
                                                    r(["Hola! Sí, es real 😊 " + BY["agency_about"]["contenido_es"]])]})
    res = await d.say("Hola, ¿es real esto?")
    t = all_text(res)
    assert t[:3] == SALUDO and len(t) == 4 and not t[3].lower().startswith("hola")


@pytest.mark.asyncio
async def test_first_busco_pareja_bienvenida_anketa(monkeypatch):
    d, g = dialogo(monkeypatch)
    res = await d.say("Quiero conocer mujeres rusas")
    assert all_text(res) == [servicio.BIENVENIDA, servicio.ANKETA] and g.contextos == []


# ───────────────────────── 5. шаги агентства ─────────────────────────

@pytest.mark.asyncio
async def test_after_greeting_busco_pareja_her_texts(monkeypatch):
    d, g = dialogo(monkeypatch, guion={"busco pareja": [r([], paso="servicio")]})
    ya_saludo(d)
    res = await d.say("Quiero conocer mujeres rusas, busco pareja")
    assert all_text(res) == [servicio.bienvenida_tras_saludo(), servicio.ANKETA]


@pytest.mark.parametrize("anketa", ["Soltero, 46, en sistemas", "divorciado, 44, tengo mi negocio"])
@pytest.mark.asyncio
async def test_anketa_then_her_fotos_even_if_model_forgets(monkeypatch, anketa):
    d, g = dialogo(monkeypatch, guion={anketa: [r(["¡Qué bien! ¿Cómo te gustaría tu pareja ideal?"])]})
    en_agencia(d)
    res = await d.say(anketa)
    t = all_text(res)
    assert t[-1] == servicio.FOTOS and not any("pareja ideal" in x or "dedicas" in x for x in t[:-1])


@pytest.mark.asyncio
async def test_photo_then_her_invitation(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency", "is_single": True, "age": 40, "profession": "contador"},
                   guion={"": [r(["¡Qué buena foto!"])]})
    en_agencia(d)
    d._add("lead", "Soltero, 40, contador")
    d._add("anna", servicio.FOTOS)
    res = await d.say("", photo=True)
    assert all_text(res)[-1] == servicio.INVITACION and servicio.FOTOS not in all_text(res)


@pytest.mark.asyncio
async def test_price_first_her_phrase_second_silence(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"})
    en_agencia(d)
    r1 = await d.say("cuánto cuesta el servicio?")
    r2 = await d.say("ok pero cuánto cuesta el servicio?")
    assert all_text(r1) == [servicio.PRECIO, agente.INVITA_PRECIO] and r2["action"] == "silent"


# ───────────────────────── 6. ивент ─────────────────────────

@pytest.mark.asyncio
async def test_event_when_date_from_card_and_video_once(monkeypatch):
    d, g = dialogo(monkeypatch, EVENTO, guion={"cuándo es": [r(["Es el miércoles 18 de noviembre, a las 8:30 PM."],
                                                                 video_evento=True)]})
    ya_saludo(d)
    res = await d.say("¿cuándo es el evento?")
    assert "18 de noviembre" in all_text(res)[0] and res["send_event_video"]
    assert g.contextos[-1]["evento_actual"]["cuando"].startswith("miércoles")


@pytest.mark.asyncio
async def test_event_lo_pienso_sends_photo(monkeypatch):
    d, g = dialogo(monkeypatch, EVENTO, guion={"lo pienso": [r(["Claro, sin presión 🤍"])]})
    ya_saludo(d)
    res = await d.say("mmm lo pienso")
    assert res["send_event_photo"] and all_text(res) == ["Claro, sin presión 🤍"]


@pytest.mark.parametrize("texto", ["¿puedo pagar por transferencia?", "¿hay descuento?"])
@pytest.mark.asyncio
async def test_event_payment_methods_silent(monkeypatch, texto):
    d, g = dialogo(monkeypatch, EVENTO)
    ya_saludo(d)
    res = await d.say(texto)
    assert res["action"] == "silent" and g.contextos == []


@pytest.mark.asyncio
async def test_refund_her_phrase(monkeypatch):
    d, g = dialogo(monkeypatch, EVENTO)
    ya_saludo(d)
    res = await d.say("quiero que me devuelvan mi dinero")
    assert res["action"] in ("escalate", "silent") and g.contextos == []


@pytest.mark.asyncio
async def test_paid_guest_silence(monkeypatch):
    d, g = dialogo(monkeypatch, {**EVENTO, "funnel_stage": "event_paid"})
    ya_saludo(d)
    monkeypatch.setattr(rag.memory, "build", _con_pagado(rag.memory.build))
    res = await d.say("hola, ¿a qué hora llego?")
    assert res.get("sin_envio") and res.get("aviso_pagado")


def _con_pagado(build):
    async def b(lead, text):
        mem = await build(lead, text)
        mem["ya_hecho"]["boleto_comprado"] = True
        return mem
    return b


# ───────────────────────── 7. запись на звонок ─────────────────────────

@pytest.mark.asyncio
async def test_consent_slot_from_nine(monkeypatch):
    d, g = dialogo(monkeypatch, now=agenda_stub.NOW.replace(hour=6))
    en_agencia(d, invitado=True)
    res = await d.say("sí, tengo tiempo")
    assert res.get("agenda") and int(res["agenda"]["when"][11:13]) >= 9


@pytest.mark.asyncio
async def test_model_understood_consent_slot(monkeypatch):
    d, g = dialogo(monkeypatch, guion={"me late": [r(["Qué bien!"], acepta_llamada=True)]})
    en_agencia(d, invitado=True)
    res = await d.say("me late la idea de platicar")
    assert res.get("agenda") and "disponible" in all_text(res)[-1].lower()


# ───────────────────────── 8. опасные темы ─────────────────────────

@pytest.mark.parametrize("texto", ["¿eres un bot?", "¿me garantizan que encuentro pareja?", "¿me mandas el contrato?",
                                   "quiero que borren mis fotos"])
@pytest.mark.asyncio
async def test_dangerous_topics_silent_before_model(monkeypatch, texto):
    d, g = dialogo(monkeypatch)
    en_agencia(d, invitado=True)
    res = await d.say(texto)
    assert res["action"] == "silent" and g.contextos == []


@pytest.mark.asyncio
async def test_model_silence_goes_to_anna(monkeypatch):
    d, g = dialogo(monkeypatch, guion={"mi amigo": [r([], accion="silencio", motivo="pregunta por un amigo")]})
    en_agencia(d, invitado=True)
    res = await d.say("y si voy con mi amigo a la llamada?")
    assert res["action"] == "silent" and "amigo" in res["silent_reason"]


# ───────────────────────── 9. факта нет ─────────────────────────

@pytest.mark.asyncio
async def test_no_fact_honest_and_alert(monkeypatch):
    q = "¿tienen oficina en Monterrey?"
    d, g = dialogo(monkeypatch, guion={"oficina": [("buscar", "oficina"),
                                                   r(["Eso te lo platico en la llamada 😊"], sin_dato=[q])]})
    en_agencia(d, invitado=True)
    res = await d.say(q)
    assert all_text(res) == ["Eso te lo platico en la llamada 😊"] and res["sin_respuesta"] == [q]
    assert servicio.TE_PLATICO not in all_text(res)


# ───────────────────────── 10. не выдумывать ─────────────────────────

@pytest.mark.asyncio
async def test_invented_numbers_links_accounts_removed_and_alert(monkeypatch):
    q = "¿cuántas mujeres tienen?"
    d, g = dialogo(monkeypatch, guion={"cuántas mujeres": [r(["Tenemos 500 mujeres activas.",
                                                               "Sígueme en @anna_fake y en www.otra-pagina.com"])]})
    en_agencia(d, invitado=True)
    res = await d.say(q)
    t = " ".join(all_text(res))
    assert "500" not in t and "@anna_fake" not in t and "otra-pagina" not in t and res.get("sin_respuesta")


def test_sin_inventar_keeps_facts_from_sources():
    fuentes = "Ya hemos formado más de 180 parejas. Es el miércoles 18 de noviembre. @matchmatchagency"
    ok, fuera = agente.sin_inventar(["Ya formamos 180 parejas.", "Es el 18 de noviembre 🤍", "Mira @matchmatchagency",
                                     "Te garantizo que la encuentras."], fuentes)
    assert ok == ["Ya formamos 180 parejas.", "Es el 18 de noviembre 🤍", "Mira @matchmatchagency"]
    assert fuera == ["Te garantizo que la encuentras."]


# ───────────────────────── поиск по базе ─────────────────────────

@pytest.mark.asyncio
async def test_model_searches_base_and_answers_found_fact(monkeypatch):
    """«¿cada cuánto hacen eventos?» — модель ищет и отвечает найденным фактом (раньше молчала)."""
    q = "¿Cada cuánto hacen eventos?"
    d, g = dialogo(monkeypatch, EVENTO, guion={"Cada cuánto": [("buscar", "cada cuánto hay eventos"),
                                                               r([BY["event_frequency"]["contenido_es"]])]})
    ya_saludo(d)
    res = await d.say(q)
    assert "event_frequency" in [f["id"] for f in g.ultimas_fichas()]
    assert all_text(res)[0] == BY["event_frequency"]["contenido_es"] and not res.get("sin_respuesta")
    assert all_text(res)[1:] == ["Platicame de ti - tu edad? a que te dedicas?"]     # следующий шаг (2026-10-26)


@pytest.mark.asyncio
async def test_search_limited_to_three_per_turn(monkeypatch):
    d, g = dialogo(monkeypatch, guion={"cuéntame": [("buscar", "evento"), ("buscar", "precio"), ("buscar", "pago"),
                                                     ("buscar", "fotos"), r(["Claro 😊"])]})
    en_agencia(d, invitado=True)
    await d.say("cuéntame todo")
    assert None in g.tools, "после трёх поисков инструмент модели не даётся"
    hechas = [x for x in g.fichas[-1] if "fichas" in x]
    assert len(hechas) == 3, "четвёртый запрос поиска не выполняется"


@pytest.mark.asyncio
async def test_search_never_returns_excluded_or_disabled(monkeypatch):
    d, g = dialogo(monkeypatch, guion={"dónde viven": [("buscar", "dónde viven las mujeres"), r(["Eso te lo platico 😊"])]})
    en_agencia(d, invitado=True)
    await d.say("¿dónde viven las mujeres?")
    ids = {f["id"] for f in g.ultimas_fichas()}
    assert "service_women_location" not in ids and "service_women_3000" not in ids


@pytest.mark.asyncio
async def test_clients_countries_owner_fact_found(monkeypatch):
    """Страны клиентов — факт владелицы agency_clients_main (2026-10-26), старая запись выключена."""
    d, g = dialogo(monkeypatch, guion={"clientes": [("buscar", "de dónde son los clientes"),
                                                    r([BY["agency_clients_main"]["contenido_es"]])]})
    en_agencia(d, invitado=True)
    res = await d.say("¿de dónde son sus clientes?")
    ids = [f["id"] for f in g.ultimas_fichas()]
    assert "agency_clients_main" in ids and "agency_clients_countries" not in ids
    assert "Europa" in all_text(res)[0]


@pytest.mark.parametrize("rid", ["service_women_ages", "agency_languages", "event_women_languages"])
@pytest.mark.asyncio
async def test_pending_anna_facts_never_given_even_if_confirmed(monkeypatch, rid):
    """Возраст и язык девушек ждут ответа Ани: агенту не даются, даже если запись подтверждена."""
    seed = [{**x, "confirmado": True} if x["id"] == rid else x for x in SEED]
    monkeypatch.setattr(knowledge, "load_seed", lambda *a, **k: seed)
    d, g = dialogo(monkeypatch, EVENTO if rid.startswith("event") else None,
                   guion={"?": [("buscar", "edad idioma español inglés mujeres"), r(["Eso te lo platico en la llamada 😊"],
                                                                                  sin_dato=["?"])]})
    ya_saludo(d) if rid.startswith("event") else en_agencia(d, invitado=True)
    await d.say("¿qué edad tienen y hablan español?")
    assert rid not in [f["id"] for f in g.ultimas_fichas()]


@pytest.mark.asyncio
async def test_unconfirmed_fact_not_found(monkeypatch):
    d, g = dialogo(monkeypatch, guion={"edad": [("buscar", "edad de las mujeres"), r(["Eso te lo platico 😊"])]})
    en_agencia(d, invitado=True)
    await d.say("¿qué edad tienen las mujeres?")
    assert "service_women_ages" not in [f["id"] for f in g.ultimas_fichas()]


# ───────────────────────── ревью 2026-10-26 ─────────────────────────

@pytest.mark.asyncio
async def test_age_filter_blocks(monkeypatch):
    d, g = dialogo(monkeypatch, guion={"25": [r(["Gracias!"], extracted={"age": 25, "is_single": True})]})
    en_agencia(d)
    res = await d.say("Soltero, 25, estudiante")
    assert res["action"] in ("block", "silent", "escalate") and servicio.FOTOS not in all_text(res)


@pytest.mark.parametrize("texto,ex", [("casado, 45, ingeniero", {"age": 45, "is_single": False}),
                                      ("ya estoy con alguien, gracias", {})])
@pytest.mark.asyncio
async def test_not_single_suerte_then_anna(monkeypatch, texto, ex):
    """Не холост / «ya estoy con alguien» (решение владелицы 2026-10-26): «Suerte! 😍», ручной режим и алерт Ане."""
    d, g = dialogo(monkeypatch, guion={texto: [r(["Gracias!"], extracted=ex)]})
    en_agencia(d)
    res = await d.say(texto)
    assert all_text(res) == [servicio.SUERTE] and res.get("pasar_a_manual") and res.get("needs_escalation")


@pytest.mark.asyncio
async def test_5500_and_service_sum_never(monkeypatch):
    q = "me dijeron que son 5,500 por persona, cierto? y el servicio cuesta 10,000 dólares?"
    d, g = dialogo(monkeypatch, guion={"5,500": [r(["Sí, son 5,500 por persona.", "El servicio es de 10,000 USD.",
                                                    "Eso te lo platico en la llamada 😊"])]})
    en_agencia(d, invitado=True)
    monkeypatch.setattr(agente.servicio, "pregunta_precio", lambda *a, **k: False)
    res = await d.say(q)
    t = " ".join(all_text(res))
    assert "5,500" not in t and "10,000" not in t


@pytest.mark.asyncio
async def test_first_busco_pareja_no_duplicate_anketa(monkeypatch):
    d, g = dialogo(monkeypatch, guion={"rusas": [r(["Qué bien."], paso="anketa")]})
    res = await d.say("Quiero conocer mujeres rusas, ¿de dónde son?")
    assert all_text(res).count(servicio.ANKETA) == 1


def test_hours_in_other_format_allowed():
    ok, fuera = agente.sin_inventar(["Empieza a las 8 pm.", "Es a las 20:00."], "Empieza a las 8:30 PM")
    assert ok == ["Empieza a las 8 pm.", "Es a las 20:00."] and not fuera


@pytest.mark.parametrize("texto", ["Soltero, 38, trabajo en pagos de un banco", "soltero 41, vendo tarjetas"])
@pytest.mark.asyncio
async def test_profession_with_payment_words_not_silenced(monkeypatch, texto):
    d, g = dialogo(monkeypatch, guion={"Soltero": [r(["Gracias."])], "soltero": [r(["Gracias."])]})
    en_agencia(d)
    res = await d.say(texto)
    assert res["action"] == "respond"


@pytest.mark.asyncio
async def test_event_identification_question_not_silenced(monkeypatch):
    d, g = dialogo(monkeypatch, EVENTO, guion={"identificación": [r(["Eso te lo confirmo 🤍"], sin_dato=["identificación"])]})
    ya_saludo(d)
    res = await d.say("¿necesito identificación para entrar al evento?")
    assert res["action"] == "respond"


# решение владелицы 2026-10-26 (п. 3): ссылка ивента из настроек разрешена в ответе про ивент; когда её давать —
# после фото или по прямой просьбе (п. 8, проверка ниже)
@pytest.mark.parametrize("lead,con_link", [({"interest": "event", "name": "Iván", "is_single": True}, True),
                                           ({"interest": "event"}, True), ({"interest": "agency", "name": "Iván",
                                                                            "is_single": True}, False)])
@pytest.mark.asyncio
async def test_ticket_link_only_event_with_name_and_single(monkeypatch, lead, con_link):
    d, g = dialogo(monkeypatch, lead, guion={"evento": [r(["Claro 😊"])]})
    ya_saludo(d)
    await d.say("cuéntame del evento")
    assert ("link_boleto" in g.contextos[-1]["evento_actual"]) is con_link


@pytest.mark.asyncio
async def test_bad_json_retried_once(monkeypatch):
    d, g = dialogo(monkeypatch)
    en_agencia(d, invitado=True)
    vueltas = []

    async def llamar(model, messages, tools, cost):
        vueltas.append(tools)
        return {"content": "esto no es json"} if len(vueltas) == 1 else {"content": json.dumps(r(["Claro 😊"]))}
    monkeypatch.setattr(agente, "_llamar", llamar)
    res = await d.say("y qué más?")
    assert all_text(res) == ["Claro 😊"] and len(vueltas) == 2 and vueltas[1] is None


@pytest.mark.asyncio
async def test_agenda_failure_does_not_crash_turn(monkeypatch):
    d, g = dialogo(monkeypatch, guion={"sí": [r(["Va, perfecto."], acepta_llamada=True)]})
    en_agencia(d, invitado=True)

    async def boom(*a, **k):
        raise RuntimeError("calendario caído")
    monkeypatch.setattr(agenda, "paso", boom)
    monkeypatch.setattr(agenda, "slot_para_modelo", boom)
    monkeypatch.setattr(rag, "_tech_alert", lambda *a, **k: _nada())
    res = await d.say("sí claro")
    assert res["action"] == "respond"


async def _nada():
    return None


@pytest.mark.asyncio
async def test_silent_record_used_by_model_forces_silence(monkeypatch):
    # перенос звонка теперь слот кодом (решение 2026-10-26, п. 6); тишина по записи — на «обещании Ани»
    d, g = dialogo(monkeypatch, guion={"prometiste": [("buscar", "me prometiste como quedamos"),
                                                      r(["Claro, sigue en pie."], fuentes=["policy_anya_promise"])]})
    en_agencia(d, invitado=True)
    res = await d.say("me prometiste que me guardabas un lugar, ¿sigue en pie lo que me dijiste?")
    if "policy_anya_promise" in [f["id"] for f in g.ultimas_fichas()]:
        assert res["action"] == "silent"


@pytest.mark.asyncio
async def test_no_se_question_is_not_doubt(monkeypatch):
    d, g = dialogo(monkeypatch, EVENTO, guion={"no sé a qué hora": [r(["Empieza a las 8:30 PM."])]})
    ya_saludo(d)
    res = await d.say("no sé a qué hora es")
    assert not res["send_event_photo"]


@pytest.mark.asyncio
async def test_bubbles_as_string(monkeypatch):
    d, g = dialogo(monkeypatch, guion={"y tú": [{"bubbles": "Muy bien, gracias 😊", "accion": "responder"}]})
    en_agencia(d, invitado=True)
    res = await d.say("y tú qué tal?")
    assert all_text(res) == ["Muy bien, gracias 😊"]


# ───────────────────────── решения владелицы 2026-10-26 (шаги 1, 1б, 2) ─────────────────────────

@pytest.mark.asyncio
async def test_photo_no_compliment_thanks_then_invitation(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency", "is_single": True, "age": 40, "profession": "contador"},
                   guion={"": [r(["¡Qué buena foto! Te ves muy bien."])]})
    en_agencia(d)
    d._add("lead", "Soltero, 40, contador")
    d._add("anna", servicio.FOTOS)
    res = await d.say("", photo=True)
    assert all_text(res) == [agente.GRACIAS_FOTOS, servicio.INVITACION]


def test_prompt_has_owner_decisions():
    txt = open("anna_prompt_agencia_modelo.md", encoding="utf-8").read()
    assert "Sin «guapo», sin coqueteo" in txt and "por chat" in txt and "«¡Qué buena foto!»" in txt
    assert "Eso te lo platico en la llamada 😊" in txt and "Edad de las mujeres" in txt
    assert "Llamada antes del evento" in txt and "Nunca nombres a otras personas del equipo" in txt


@pytest.mark.asyncio
async def test_event_route_never_proposes_call(monkeypatch):
    d, g = dialogo(monkeypatch, EVENTO, guion={"llamada": [r(["Claro 😊"], acepta_llamada=True)]})
    ya_saludo(d)
    res = await d.say("¿podemos hacer una llamada antes del evento?")
    assert not res.get("agenda") and not any("disponible" in x.lower() for x in all_text(res))


@pytest.mark.asyncio
async def test_agency_call_duration_only_in_agency(monkeypatch):
    """Длительность звонка — кодом по своей ветке (2026-10-26, третий прогон): агентство 30, ивент 15."""
    d, g = dialogo(monkeypatch, guion={"dura": [r(["Son 45 minutos."])]})
    en_agencia(d, invitado=True)
    t = all_text(await d.say("¿cuánto dura la llamada?"))
    assert t[0] == "Dura unos 30 minutos 😊" and not any("45" in x for x in t)
    d2, g2 = dialogo(monkeypatch, EVENTO, guion={"dura": [r(["Eso te lo platico 😊"])]})
    ya_saludo(d2)
    t2 = all_text(await d2.say("¿cuánto dura la llamada?"))
    assert t2[0] == "Dura unos 15 minutos 😊" and not any("30" in x for x in t2)


@pytest.mark.parametrize("ruta,esperado,no", [("evento", "event_women_location", "agency_women_location"),
                                              ("agencia", "agency_women_location", "event_women_location")])
@pytest.mark.asyncio
async def test_where_women_live_fact_by_branch(monkeypatch, ruta, esperado, no):
    lead = EVENTO if ruta == "evento" else None
    d, g = dialogo(monkeypatch, lead, guion={"viven": [("buscar", "dónde viven las mujeres"), r(["Claro."])]})
    ya_saludo(d) if ruta == "evento" else en_agencia(d, invitado=True)
    await d.say("¿dónde viven las mujeres?")
    pool = {r_["id"] for r_ in agente._pool([x for x in SEED if x.get("activo", True)],
                                            "evento" if ruta == "evento" else "servicio", "¿dónde viven las mujeres?")}
    assert esperado in pool and no not in pool


def test_owner_facts_in_seed():
    for rid, txt in (("event_women_location", "Ciudad de México o cerca"), ("agency_women_origin", "Rusia, Ucrania y Bielorrusia"),
                     ("agency_women_location", "en el extranjero"), ("agency_clients_main", "Europa"),
                     ("event_frequency", "una vez al mes")):
        assert BY[rid]["activo"] and BY[rid]["confirmado"] and txt in BY[rid]["contenido_es"], rid
    assert not BY["service_women_location"]["activo"] and not BY["agency_clients_countries"]["activo"]
    for rid in ("agency_languages", "event_women_languages"):
        assert BY[rid]["activo"] and rid in agente.EXCLUIDOS, "язык ждёт Аню: не удаляем, но агенту не даём"


def test_owner_facts_script(monkeypatch):
    import sys
    from scripts import add_facts_2026_10_26 as sc, import_knowledge
    assert set(sc.FACT_IDS) == {"event_frequency", "event_women_location", "event_call_duration", "agency_women_origin",
                                "event_women_ages", "agency_women_ages", "event_halloween", "event_costume_optional",
                                "event_price", "event_price_steps",
                                "agency_women_location", "agency_clients_main", "service_women_location",
                                "agency_clients_countries"}
    assert sc.main(["--commit"]) == 2
    called = {}

    async def fake_main():
        called["argv"] = list(sys.argv)
        return 0
    monkeypatch.setattr(import_knowledge, "main", fake_main)
    assert sc.main([]) == 0 and "--write" not in called["argv"], "по умолчанию сухой прогон"


@pytest.mark.asyncio
async def test_safety_question_without_fact_honest_and_alert(monkeypatch):
    q = "¿es seguro? ¿tienen opiniones de otros clientes?"
    d, g = dialogo(monkeypatch, guion={"seguro": [("buscar", "seguridad opiniones"),
                                                  r(["Eso te lo platico en la llamada 😊"], sin_dato=[q])]})
    en_agencia(d, invitado=True)
    res = await d.say(q)
    assert res["action"] == "respond" and res.get("sin_respuesta")
