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
    assert (await d.say("y cuánto cuesta el servicio?"))["action"] == "silent"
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
async def test_instagram_goes_to_human_review(monkeypatch):
    """Решение 2026-11-27 («инст надо подтвердить сначала человеку»): фото не засчитано, бот молчит, модель не зовём."""
    d, g = dialogo(monkeypatch, {**CALIF, "photo_received": False})      # модель не должна понадобиться
    agencia(d)
    d._add("anna", servicio.FOTOS)
    res = await d.say("@juan.abogado36")
    assert all_text(res) == [] and res["revision_red_social"] == "@juan.abogado36"
    assert not res["extracted"].get("photo_received") and not res.get("aviso_red_social")


@pytest.mark.asyncio
async def test_reservar_before_qualification_refused_model_explains(monkeypatch):
    puente = "¡Claro! Para eso platícame un poco de ti, ¿a qué te dedicas?"
    d, g = dialogo(monkeypatch, {"interest": "agency", "is_single": True, "age": 36}, {"hagamos": [
        ("tool", "reservar", {"slot": agenda_stub.NOW.replace(hour=11).isoformat()}), fin([puente])]})
    agencia(d)
    res = await d.say("Si, hagamos la llamada")
    assert all_text(res) == [puente.replace('¡', '').replace('¿', '')] and not _cal().created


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
    assert t == ["Claro 😊 Qué día te queda mejor?"] and "para después" in g.correcciones[0]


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
async def test_invented_number_rewritten(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"}, {"parejas": [fin(["Ya formamos 500 parejas."]),
                                                                    fin(["Eso te lo platico en la llamada 😊"])]})
    agencia(d)
    assert all_text(await d.say("cuántas parejas han formado?"))[0] == "Eso te lo platico en la llamada 😊"




@pytest.mark.asyncio
async def test_lead_nick_not_cut(monkeypatch):
    # анкета ещё не собрана и фото не просили — ник не на проверку (2026-11-27), бот отвечает как обычно
    # (ник без профессии: «@juan.abogado36» код читает как профессию «abogado» — анкета полная, ушло бы на проверку)
    d, g = dialogo(monkeypatch, {"interest": "agency", "is_single": True, "age": 36}, {"@juan": [
        ("tool", "guardar_dato", {"campo": "instagram", "valor": "@juan.perez36"}), fin(["¡Gracias! Ya vi @juan.perez36 😊"])]})
    agencia(d)
    res = await d.say("@juan.perez36")
    assert all_text(res)[0] == "Gracias! Ya vi @juan.perez36 😊"
    assert not res.get("revision_red_social") and not res["extracted"].get("photo_received")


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
    assert all_text(await d.say("Si, hagamos la llamada")) == [puente.replace('¡', '').replace('¿', '')]


@pytest.mark.asyncio
async def test_her_text_copied_without_tool_also_checked(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency", "is_single": True, "age": 36},
                   {"36": [fin(["¿A qué te dedicas?", servicio.FOTOS]), fin(["¿A qué te dedicas?"])]})
    agencia(d)
    assert all_text(await d.say("si, soy soltero 36")) == ["A qué te dedicas?"] and "faltan sus datos" in g.correcciones[0]


@pytest.mark.asyncio
async def test_her_text_not_repeated_within_three_turns(monkeypatch):
    nuevo = "Te pregunto por tus fotos. Si prefieres, me pasas tu Instagram."  # без смайлика: прошлый ответ со смайликом (2026-11-26)
    d, g = dialogo(monkeypatch, {**CALIF, "photo_received": False}, {"Qué": [
        ("tool", "texto_anya", {"nombre": "para_que_foto"}), fin([nuevo])]})
    agencia(d)
    d._add("anna", servicio.FOTOS)
    d._add("lead", "¿Por qué es necesario?")
    d._add("anna", servicio.PARA_QUE_FOTO)
    d._add("lead", "¿Puedo enviarte mi Instagram?")
    d._add("anna", "Claro, pásamelo 😊")
    assert all_text(await d.say("Qué?"))[0] == nuevo                     # шаг (фото) — кодом следом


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
    assert all_text(res) == ["Claro! Antes mándame unas fotos tuyas por aquí 😊"] and not _cal().created




@pytest.mark.asyncio
async def test_te_aviso_promise_rewritten(monkeypatch):
    d, g = dialogo(monkeypatch, {**CALIF, "photo_received": False}, {"listo": [
        fin(["En cuanto tenga una opción para la llamada te aviso."]), fin(["¿Me mandas unas fotos tuyas por aquí?"])]})
    agencia(d)
    assert all_text(await d.say("listo")) == ["Me mandas unas fotos tuyas por aquí?"]


@pytest.mark.asyncio
async def test_her_hours_from_tool_are_a_source(monkeypatch):
    d, g = dialogo(monkeypatch, CALIF, {"7 pm": [
        ("tool", "horarios_libres", {"desde_hora": 19, "hasta_hora": 21}),
        fin(["A esa hora no puedo, atiendo videollamadas de 9am a 4pm 😊 ¿Te queda el lunes 26 a las 11:00 AM?"])]})
    agencia(d)
    d._add("anna", servicio.INVITACION)
    t = all_text(await d.say("sí, yo puedo después de las 7 pm hoy"))
    assert t and "9am a 4pm" in t[0]



# ── самопроверка моделью (gpt-4.1-mini) вместо проверок по словам (2026-10-31) ──

def revision(monkeypatch, *respuestas):
    """Самопроверка по сценарию: по очереди списки замечаний ([] — ок); последняя повторяется."""
    cola = list(respuestas)
    vistos: list[list[str]] = []

    async def fake(t, ctx, burbujas):
        t.revisiones += 1
        vistos.append(burbujas)
        return cola.pop(0) if len(cola) > 1 else cola[0]
    monkeypatch.setattr(at, "autoexamen", fake)
    return vistos


@pytest.mark.asyncio
async def test_selfcheck_finds_claim_and_model_rewrites(monkeypatch):
    mentira = "Sí, en la base hay varias doctoras, como tú buscas."
    vistos = revision(monkeypatch, ["afirma algo sin ficha → di que se lo platicas en la llamada"], [])
    d, g = dialogo(monkeypatch, {"interest": "agency"}, {"doctoras": [fin([mentira]), fin(["Eso te lo platico en la llamada 😊", "eres soltero?"])]})
    agencia(d)
    res = await d.say("¿Tienen mujeres doctoras?")
    assert all_text(res)[0] == "Eso te lo platico en la llamada 😊" and len(vistos) == 2 and "sin ficha" in g.correcciones[0]
    assert res["rag_meta"]["reescrituras"] == 1 and res["rag_meta"]["revisiones"] == 2


@pytest.mark.asyncio
async def test_selfcheck_never_silence_best_variant_sent(monkeypatch):
    revision(monkeypatch, ["suena a oficina"], ["suena a oficina", "repite"], ["suena a oficina", "repite", "x"])
    d, g = dialogo(monkeypatch, {"interest": "agency"}, {"abogado": [fin(["Respuesta uno con varias palabras, eres soltero?"]), fin(["Respuesta dos con varias palabras, eres soltero?"]),
                                                                        fin(["Respuesta tres con varias palabras, eres soltero?"])]})
    agencia(d)
    res = await d.say("soy abogado")
    assert res["action"] == "respond" and all_text(res) == ["Respuesta uno con varias palabras, eres soltero?"]   # меньше всего замечаний


@pytest.mark.asyncio
async def test_selfcheck_skipped_for_her_texts_only(monkeypatch):
    vistos = revision(monkeypatch, ["no debería llamarse"])
    d, g = dialogo(monkeypatch, {"interest": "agency"}, {"contador": [
        ("tool", "guardar_dato", {"campo": "soltero", "valor": "si"}), ("tool", "guardar_dato", {"campo": "edad", "valor": "40"}),
        ("tool", "guardar_dato", {"campo": "profesion", "valor": "contador"}), ("tool", "texto_anya", {"nombre": "fotos"}),
        fin([servicio.FOTOS])]})
    agencia(d)
    assert all_text(await d.say("si soltero, 40, contador")) == [servicio.FOTOS] and not vistos


@pytest.mark.asyncio
async def test_selfcheck_repeat_by_meaning(monkeypatch):
    nuevo = "Perdón, me expliqué mal 😊 Si prefieres, mándame tu Instagram en vez de fotos."
    revision(monkeypatch, ["repite lo que ya dijo sobre el uso interno; él no entendió → explícalo de otra forma"], [])
    d, g = dialogo(monkeypatch, {**CALIF, "photo_received": False},
                   {"Qué": [fin(["Solo es para uso interno, así sé con quién platico."]), fin([nuevo])]})
    agencia(d)
    d._add("anna", servicio.FOTOS)
    d._add("lead", "¿Puedo enviarte mi Instagram?")
    d._add("anna", "Solo es para uso interno, no se comparte con nadie.")
    assert all_text(await d.say("Qué?"))[0] == nuevo                     # шаг (фото) — кодом следом


@pytest.mark.asyncio
async def test_hard_check_not_trusted_to_model(monkeypatch):
    """Выдуманная цифра: защита кодом, самопроверка не спасает — после двух попыток пузырь не идёт; анкету только что
    спрашивали — её не повторяем, на вопрос — её честное «Eso te lo platico en la llamada» (2026-11-01)."""
    revision(monkeypatch, [])
    d, g = dialogo(monkeypatch, {"interest": "agency"}, {"parejas": [fin(["Ya formamos 500 parejas.", "¿Y tú a qué te dedicas?"])]})
    agencia(d)
    res = await d.say("¿cuántas parejas han formado?")
    # 2026-11-26 (владелица: «не дожимать»): данные спросили в прошлом ответе и он не ответил — не та же анкета,
    # а её лёгкий вопрос о нём
    # 2026-11-29 (владелица): «что для тебя важно в паре» убран совсем — у Ани такой фразы нет
    assert all_text(res) == [at.NO_SE] and len(g.correcciones) == 2 and res.get("sin_respuesta")


@pytest.mark.asyncio
async def test_history_summary_every_ten(monkeypatch):
    calls = []

    async def chat(model, system, user, cost, **kw):
        calls.append(model)
        return {"resumen": "Preguntó por el origen de las mujeres; dijo que es soltero."}
    d, g = dialogo(monkeypatch, {"interest": "agency"}, {"último": [fin(["Claro 😊"])]})
    revision(monkeypatch, [])
    agencia(d)
    for i in range(16):
        d._add("lead", f"mensaje {i}")
        d._add("anna", f"respuesta {i}")
    monkeypatch.setattr(rag, "_chat", chat)
    res = await d.say("el último")
    ctx = g.contextos[-1]
    assert ctx["resumen_anterior"].startswith("Preguntó") and len(ctx["historial"]) < 30 and calls
    assert res["rag_estado"]["resumen"]["n"] % 10 == 0


@pytest.mark.asyncio
async def test_yes_to_own_words_offer_books(monkeypatch):
    """Её переписка: модель предложила время своими словами («¿Te va bien el lunes 26… 11:00 AM?»), «si» — запись."""
    revision(monkeypatch, [])
    d, g = dialogo(monkeypatch, CALIF, {"si": [("tool", "reservar", {"slot": "2026-10-26T11:00:00-06:00"}),
                                               ("tool", "texto_anya", {"nombre": "nombre_email"}),
                                               fin(["¡Listo! Te confirmo la videollamada: lunes 26 de octubre a las 11:00 AM (hora de CDMX).",
                                                    servicio.NOMBRE_EMAIL])]})
    agencia(d)
    d._add("anna", "¿Te va bien el lunes 26 de octubre a las 11:00 AM, hora de CDMX?")
    res = await d.say("si")
    assert _cal().created and all_text(res)[-1] == servicio.NOMBRE_EMAIL
