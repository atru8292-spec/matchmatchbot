"""Режим agency_mode='agent' (решение владелицы 2026-10-31): агент с инструментами как в n8n. Модель — заглушка по
сценарию: шаги ("tool", имя, аргументы) и финальный dict; календарь — заглушка. Код только проверяет действия и ответ."""
from __future__ import annotations

import json

import pytest

import agenda
import agente
import agente_tools as at
import ai_conversation as rag
import knowledge
import servicio
from tests import agenda_stub
from tests.test_agente_2026_10_26 import AGENTE, SALUDO, _vec
from tests.test_rag_e2e import Dialog, all_text

AJ = {**AGENTE, "agency_mode": "agent"}


class Guion:
    """На ход лида (ключ — подстрока его сообщения) — шаги модели: ("tool", имя, аргументы) или финальный dict."""

    def __init__(self, monkeypatch, guion: dict[str, list]):
        self.guion = {k: list(v) for k, v in guion.items()}
        self.contextos: list[dict] = []
        self.correcciones: list[str] = []

        async def embed(texts, cost=None):
            return [_vec(x) for x in texts]
        monkeypatch.setattr(rag, "_embed_batch", embed)
        knowledge._seed_embeddings.clear()

        async def llamar(model, messages, tools, cost):
            ctx = json.loads(messages[1]["content"])
            if len(messages) == 2:
                self.contextos.append(ctx)
            if messages[-1]["role"] == "user" and messages[-1]["content"].startswith("Corrección"):
                self.correcciones.append(messages[-1]["content"])
            clave = next((k for k in self.guion if k in ctx["mensaje_del_cliente"]), None)
            if clave is None:
                raise AssertionError(f"модель не должна была понадобиться на «{ctx['mensaje_del_cliente']}»")
            paso = self.guion[clave].pop(0) if len(self.guion[clave]) > 1 else self.guion[clave][0]
            if isinstance(paso, tuple):
                _, nombre, args = paso
                return {"role": "assistant", "content": None, "tool_calls": [
                    {"id": f"t{len(messages)}", "type": "function",
                     "function": {"name": nombre, "arguments": json.dumps(args)}}]}
            return {"role": "assistant", "content": json.dumps(paso, ensure_ascii=False)}
        monkeypatch.setattr(agente, "_llamar", llamar)


def fin(bubbles=None, **kw):
    return {"bubbles": bubbles or [], **kw}


def dialogo(monkeypatch, lead=None, guion=None):
    d = Dialog(monkeypatch, lead={"whatsapp_name": "", **(lead or {})}, settings=AJ)
    agenda_stub.Calendario(monkeypatch, d.lead, now=agenda_stub.NOW)
    return d, Guion(monkeypatch, guion or {})


def agencia(d):
    d._add("lead", "Hola")
    for b in SALUDO:
        d._add("anna", b)
    d._add("lead", "busco pareja")
    d._add("anna", servicio.bienvenida_tras_saludo())
    d._add("anna", servicio.ANKETA)
    return d


def _cal():
    return agenda_stub.Calendario.ultimo


CALIF = {"interest": "agency", "is_single": True, "age": 36, "profession": "abogado", "photo_received": True}


def test_switch():
    assert rag.modo_agencia({"agency_mode": "agent"}) == "agent"
    assert rag.modo_agencia({"agency_mode": "model"}) == "agente"


# ── вне модели ──

@pytest.mark.asyncio
async def test_bare_hola_greeting_code(monkeypatch):
    d, g = dialogo(monkeypatch)
    assert all_text(await d.say("Hola")) == SALUDO and not g.contextos


@pytest.mark.asyncio
async def test_refund_and_second_price_silent(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"})
    agencia(d)
    d._add("anna", servicio.PRECIO)
    assert (await d.say("¿y cuánto cuesta el servicio?"))["action"] == "silent"
    res = await d.say("quiero mi reembolso")
    assert rag.REEMBOLSO_FRASE in all_text(res) or res["action"] in ("silent", "respond")


# ── инструменты ──

@pytest.mark.asyncio
async def test_texto_anya_exact_and_distorted_rewritten(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"}, {"soltero": [
        ("tool", "guardar_dato", {"campo": "soltero", "valor": "si"}), ("tool", "texto_anya", {"nombre": "fotos"}),
        fin(["Muchas gracias! Y por último, mándame unas fotos tuyas por favor"]),
        fin([servicio.FOTOS])]})
    agencia(d)
    res = await d.say("si soltero, 40, contador")
    assert all_text(res) == [servicio.FOTOS] and g.correcciones and "texto de Anna cambiado" in g.correcciones[0]


@pytest.mark.asyncio
async def test_instagram_counts_as_photo_and_alerts(monkeypatch):
    d, g = dialogo(monkeypatch, {**CALIF, "photo_received": False}, {"@juan": [
        ("tool", "guardar_dato", {"campo": "instagram", "valor": "@juan.abogado36"}),
        ("tool", "texto_anya", {"nombre": "invitacion"}),
        fin(["¡Gracias! 😊", servicio.INVITACION])]})
    agencia(d)
    d._add("anna", servicio.FOTOS)
    res = await d.say("@juan.abogado36")
    assert all_text(res) == ["¡Gracias! 😊", servicio.INVITACION]
    assert res["aviso_red_social"] == "@juan.abogado36" and res["extracted"]["photo_received"] is True


@pytest.mark.asyncio
async def test_reservar_before_qualification_refused_model_explains(monkeypatch):
    puente = "¡Claro! Para eso platícame un poco de ti, ¿a qué te dedicas?"
    d, g = dialogo(monkeypatch, {"interest": "agency", "is_single": True, "age": 36}, {"hagamos": [
        ("tool", "reservar", {"slot": agenda_stub.NOW.replace(hour=11).isoformat()}), fin([puente])]})
    agencia(d)
    res = await d.say("Si, hagamos la llamada")
    assert all_text(res) == [puente] and not _cal().created


@pytest.mark.asyncio
async def test_horarios_libres_respects_wish_and_booking_needs_yes(monkeypatch):
    manana = agenda_stub.NOW.date().replace(day=27).isoformat()
    d, g = dialogo(monkeypatch, CALIF, {"tarde": [
        ("tool", "horarios_libres", {"dia": manana, "desde_hora": 12, "hasta_hora": 19}),
        ("tool", "reservar", {"slot": "2026-10-27T12:00:00-06:00"}),
        fin(["Estás disponible martes 27 de octubre a las 12:00 PM, hora de Ciudad de México?"])],
        "sí": [("tool", "reservar", {"slot": "2026-10-27T12:00:00-06:00"}),
               ("tool", "texto_anya", {"nombre": "nombre_email"}),
               fin(["¡Listo! Te confirmo la videollamada: martes 27 de octubre a las 12:00 PM (hora de CDMX).",
                    servicio.NOMBRE_EMAIL])]})
    agencia(d)
    d._add("anna", servicio.INVITACION)
    r1 = await d.say("claro, ¿mañana en la tarde?")
    assert all_text(r1)[-1].startswith("Estás disponible martes 27") and not _cal().created   # без «да» — не записано
    r2 = await d.say("sí")
    assert _cal().created and all_text(r2)[-1] == servicio.NOMBRE_EMAIL and r2["agenda"]["paso"] == "booked"


@pytest.mark.asyncio
async def test_promise_without_reservar_rewritten(monkeypatch):
    d, g = dialogo(monkeypatch, CALIF, {"llamada": [fin(["Agendamos la llamada, te aviso la hora en un momento."]),
                                                    fin(["Claro 😊 ¿Qué día te queda mejor?"])]})
    agencia(d)
    d._add("anna", servicio.INVITACION)
    t = all_text(await d.say("ok la llamada"))
    assert t == ["Claro 😊 ¿Qué día te queda mejor?"] and "sin reservar" in g.correcciones[0]


@pytest.mark.asyncio
async def test_enviar_link_after_email(monkeypatch):
    when = agenda_stub.NOW.replace(day=27, hour=12)
    lead = {**CALIF, "videocall_event_id": "ev1", "videocall_at": when}
    d, g = dialogo(monkeypatch, lead, {"carlos": [
        ("tool", "guardar_dato", {"campo": "nombre", "valor": "Carlos Pérez"}),
        ("tool", "guardar_dato", {"campo": "email", "valor": "carlos.prueba@ejemplo.com"}),
        ("tool", "enviar_link", {}), fin([agenda.LINK_LUEGO])]})
    agencia(d)
    d._add("anna", servicio.NOMBRE_EMAIL)
    res = await d.say("Carlos Pérez, carlos.prueba@ejemplo.com")
    assert all_text(res) == [agenda.LINK_LUEGO] and res["llamada_lista"]
    assert res["extracted"]["email"] == "carlos.prueba@ejemplo.com"


@pytest.mark.asyncio
async def test_llamar_a_anya_silent(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"}, {"amigo": [("tool", "llamar_a_anya", {"motivo": "amigo"})]})
    agencia(d)
    res = await d.say("¿puedo ir con un amigo a la llamada?")
    assert res["action"] == "silent"


# ── проверки ──

@pytest.mark.asyncio
async def test_invented_claim_rewritten_then_silent(monkeypatch):
    mentira = "Sí, en la base hay varias católicas, como tú buscas."
    d, g = dialogo(monkeypatch, {"interest": "agency"}, {"católicas": [fin([mentira])]})
    agencia(d)
    res = await d.say("¿Tienen mujeres católicas?")
    assert res["action"] == "silent" and len(g.correcciones) == 2 and mentira not in all_text(res)


@pytest.mark.asyncio
async def test_invented_number_rewritten(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"}, {"parejas": [fin(["Ya formamos 500 parejas."]),
                                                                    fin(["Eso te lo platico en la llamada 😊"])]})
    agencia(d)
    assert all_text(await d.say("¿cuántas parejas han formado?")) == ["Eso te lo platico en la llamada 😊"]


@pytest.mark.asyncio
async def test_repeat_own_answer_rewritten(monkeypatch):
    prev = "Solo es para uso interno, no se comparte con nadie."
    nuevo = "Perdón, me expliqué mal 😊 Si prefieres, mándame tu Instagram en vez de fotos."
    d, g = dialogo(monkeypatch, {**CALIF, "photo_received": False},
                   {"Qué": [fin(["Solo es para uso interno, así sé con quién platico."]), fin([nuevo])]})
    agencia(d)
    d._add("anna", servicio.FOTOS)
    d._add("lead", "¿Puedo enviarte mi Instagram?")
    d._add("anna", prev)
    assert all_text(await d.say("¿Qué?")) == [nuevo] and "ya lo dijiste" in g.correcciones[0]


@pytest.mark.asyncio
async def test_lead_nick_not_cut(monkeypatch):
    d, g = dialogo(monkeypatch, {**CALIF, "photo_received": False}, {"@juan": [
        ("tool", "guardar_dato", {"campo": "instagram", "valor": "@juan.abogado36"}), fin(["¡Gracias! Ya vi @juan.abogado36 😊"])]})
    agencia(d)
    assert all_text(await d.say("@juan.abogado36")) == ["¡Gracias! Ya vi @juan.abogado36 😊"]


@pytest.mark.asyncio
async def test_not_single_suerte(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"}, {"novia": [
        ("tool", "guardar_dato", {"campo": "soltero", "valor": "no"}), fin(["Ok"])]})
    agencia(d)
    assert all_text(await d.say("pues tengo novia pero quiero conocer")) == [servicio.SUERTE]


# ── её переписка в режиме agent (живой прогон 2026-10-31) ──

@pytest.mark.asyncio
async def test_fotos_refused_while_data_missing(monkeypatch):
    puente = "¡Claro! Para eso platícame un poco de ti, ¿eres soltero, cuántos años tienes y a qué te dedicas?"
    d, g = dialogo(monkeypatch, {"interest": "agency"}, {"hagamos": [
        ("tool", "texto_anya", {"nombre": "fotos"}), fin([puente])]})
    agencia(d)
    d._add("lead", "De qué países son las chicas?")
    d._add("anna", "Son de Rusia, Ucrania y Bielorrusia.")
    assert all_text(await d.say("Si, hagamos la llamada")) == [puente]


@pytest.mark.asyncio
async def test_her_text_copied_without_tool_also_checked(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency", "is_single": True, "age": 36},
                   {"36": [fin(["¿A qué te dedicas?", servicio.FOTOS]), fin(["¿A qué te dedicas?"])]})
    agencia(d)
    assert all_text(await d.say("si, soy soltero 36")) == ["¿A qué te dedicas?"] and "faltan sus datos" in g.correcciones[0]


@pytest.mark.asyncio
async def test_her_text_not_repeated_within_three_turns(monkeypatch):
    nuevo = "Te pregunto por tus fotos 😊 Si prefieres, me pasas tu Instagram."
    d, g = dialogo(monkeypatch, {**CALIF, "photo_received": False}, {"Qué": [
        ("tool", "texto_anya", {"nombre": "para_que_foto"}), fin([nuevo])]})
    agencia(d)
    d._add("anna", servicio.FOTOS)
    d._add("lead", "¿Por qué es necesario?")
    d._add("anna", servicio.PARA_QUE_FOTO)
    d._add("lead", "¿Puedo enviarte mi Instagram?")
    d._add("anna", "Claro, pásamelo 😊")
    assert all_text(await d.say("¿Qué?")) == [nuevo]


@pytest.mark.asyncio
async def test_instagram_offer_is_not_a_nick(monkeypatch):
    d, g = dialogo(monkeypatch, {**CALIF, "photo_received": False}, {"Instagram": [
        ("tool", "guardar_dato", {"campo": "instagram", "valor": "pendiente"}), fin(["Claro, pásamelo 😊"])]})
    agencia(d)
    d._add("anna", servicio.FOTOS)
    res = await d.say("¿Puedo enviarte mi Instagram?")
    assert all_text(res) == ["Claro, pásamelo 😊"] and not res["extracted"].get("photo_received") and not res.get("aviso_red_social")


# ── круг на 11 диалогах (живой прогон 2026-10-31) ──

@pytest.mark.asyncio
async def test_no_hours_before_photo(monkeypatch):
    d, g = dialogo(monkeypatch, {**CALIF, "photo_received": False}, {"avísame": [
        ("tool", "horarios_libres", {}), fin(["¡Claro! Antes mándame unas fotos tuyas por aquí 😊"])]})
    agencia(d)
    res = await d.say("perfecto, avísame cuando tengas hora")
    assert all_text(res) == ["¡Claro! Antes mándame unas fotos tuyas por aquí 😊"] and not _cal().created


@pytest.mark.asyncio
async def test_thanks_for_photos_without_photo_rewritten(monkeypatch):
    d, g = dialogo(monkeypatch, {**CALIF, "photo_received": False}, {"mandé": [
        fin(["¡Gracias por las fotos! 😊"]), fin(["Creo que no me llegaron, ¿me las mandas otra vez por aquí?"])]})
    agencia(d)
    d._add("anna", servicio.FOTOS)
    assert all_text(await d.say("ya te mandé las fotos")) == ["Creo que no me llegaron, ¿me las mandas otra vez por aquí?"]


@pytest.mark.asyncio
async def test_te_aviso_promise_rewritten(monkeypatch):
    d, g = dialogo(monkeypatch, {**CALIF, "photo_received": False}, {"listo": [
        fin(["En cuanto tenga una opción para la llamada te aviso."]), fin(["¿Me mandas unas fotos tuyas por aquí?"])]})
    agencia(d)
    assert all_text(await d.say("listo")) == ["¿Me mandas unas fotos tuyas por aquí?"]


@pytest.mark.asyncio
async def test_her_hours_from_tool_are_a_source(monkeypatch):
    d, g = dialogo(monkeypatch, CALIF, {"7 pm": [
        ("tool", "horarios_libres", {"desde_hora": 19, "hasta_hora": 21}),
        fin(["A esa hora no puedo, atiendo videollamadas de 9am a 4pm 😊 ¿Te queda el lunes 26 a las 11:00 AM?"])]})
    agencia(d)
    d._add("anna", servicio.INVITACION)
    t = all_text(await d.say("sí, yo puedo después de las 7 pm hoy"))
    assert t and "9am a 4pm" in t[0]
