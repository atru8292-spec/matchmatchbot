"""Режим agent, правки владелицы 2026-11-01: ивент до анкеты, «separado», час вместо обещания, без тишины, «спасибо за
фото» только по вложению, анкета не повторяется; экономия (заранее факты, часы и тексты шага, порядок инструментов,
самопроверка только на ходах с фактами, вопросом или шагом)."""
from __future__ import annotations

import pytest

import agente_tools as at
import escalation
import servicio
from tests.test_agente_tools_2026_10_31 import CALIF, SALUDO, agencia, dialogo, fin, revision
from tests.test_rag_e2e import all_text


def test_selfcheck_model_default_is_gpt41():
    assert at.MODELO_REVISION == "gpt-4.1" or at.os.environ.get("AGENT_REVISION_MODEL")


# ── 1. ивент: дата и место до анкеты ──

def test_selfcheck_and_prompt_allow_event_facts_before_data():
    assert "también antes de" in at.REVISION_PROMPT and "no es un paso temprano" in at.REVISION_PROMPT
    prompt = at.PROMPT_PATH.read_text(encoding="utf-8")
    assert "antes de sus datos" in prompt and "cómo ir se contesta siempre" in prompt


@pytest.mark.asyncio
async def test_event_question_answered_then_anketa(monkeypatch):
    anketa = at._textos()["anketa_evento"][0]
    respuesta = "Es el 18 de noviembre a las 8:30 PM en Polanco, CDMX 🎭 Para ir platicamos un poco, me mandas unas " \
                "fotos, una llamada breve y tu boleto."
    vistos = revision(monkeypatch, [])
    d, g = dialogo(monkeypatch, {"interest": "event"}, {"cuándo es": [fin([respuesta, anketa])]})
    d._add("lead", "Hola")
    for b in SALUDO:
        d._add("anna", b)
    res = await d.say("me late la idea de las máscaras ¿cuándo es el evento y cómo me inscribo?")
    assert sorted(all_text(res)) == sorted([respuesta, anketa]) and not g.correcciones and vistos


# ── 2. separado ──

def test_separado_detected():
    assert at.separado("Soy de Puebla, 45 años, separado y con dos negocios") == "separado"
    assert at.separado("estamos divorciados hace años") == "divorciados"
    assert at.separado("busco una mujer divorciada") is None
    assert at.separado("no estoy separado, soy casado") is None


@pytest.mark.asyncio
async def test_separado_counts_as_single_hours_given_and_alert(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency", "photo_received": True}, {"separado": [
        ("tool", "horarios_libres", {}), fin(["¡Gracias! 😊", "Estás disponible lunes 26 de octubre a las 11:00 AM, "
                                                             "hora de Ciudad de México?"])]})
    agencia(d)
    res = await d.say("Soy separado, 45 años, tengo dos negocios. ¿Qué día tienes para la llamada?")
    assert res["extracted"]["is_single"] is True and res["aviso_separado"] == "separado"
    assert "Estás disponible" in all_text(res)[-1] and not g.correcciones


def test_notify_separado_exists():
    assert callable(escalation.notify_separado)


@pytest.mark.asyncio
async def test_guardar_soltero_separado_alerts(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"}, {"mi situación": [
        ("tool", "guardar_dato", {"campo": "soltero", "valor": "separado"}), fin(["¿Cuántos años tienes?"])]})
    agencia(d)
    d._add("lead", "ok")
    d._add("anna", "Claro 😊")
    res = await d.say("mi situación: casado pero ya vivo aparte")
    assert res["extracted"]["is_single"] is True and res["aviso_separado"] == "separado"


# ── 3. обещание часа на потом ──

@pytest.mark.parametrize("x", ["Te confirmo en cuanto esté lista la hora.", "Te aviso la hora en un rato.",
                               "Te ofrezco la primera hora libre que tenga.",
                               "Te aviso en cuanto tenga la hora exacta para la llamada."])
def test_hour_later_regex(x):
    assert at._HORA_LUEGO_RE.search(x)


@pytest.mark.asyncio
async def test_hour_later_rewritten_to_concrete_slot(monkeypatch):
    oferta = "Estás disponible lunes 26 de octubre a las 11:00 AM, hora de Ciudad de México?"
    d, g = dialogo(monkeypatch, CALIF, {"después de las 4": [
        fin(["Mañana después de las 4 pm está bien, te ofrezco la primera hora libre y te confirmo en cuanto esté lista."]),
        ("tool", "horarios_libres", {}), fin([oferta])]})
    agencia(d)
    d._add("anna", servicio.INVITACION)
    res = await d.say("mañana después de las 4 pm")
    assert all_text(res) == [oferta] and "horarios_libres" in g.correcciones[0]


@pytest.mark.asyncio
async def test_horarios_refusal_says_ask_exactly_missing(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency", "is_single": True, "age": 40, "photo_received": True})
    t = at.Turno(d.lead, {"prior": []}, "¿qué hora tienes?", "servicio", {}, [], None)
    r = await t.horarios_libres()
    assert "a qué se dedica" in r["error"] and "Pregúntale solo eso" in r["error"]


# ── 4. без тишины ──

@pytest.mark.asyncio
async def test_no_silence_after_failed_rewrites_offers_hour(monkeypatch):
    malo = "Te aviso en cuanto tenga la hora exacta para la llamada, no te preocupes."
    d, g = dialogo(monkeypatch, CALIF, {"Avísame": [fin([malo])]})
    agencia(d)
    d._add("anna", servicio.INVITACION)
    res = await d.say("Perfecto, quedo pendiente. Avísame cuando tengas la hora exacta. Gracias!")
    t = all_text(res)
    assert res["action"] != "silent" and t and t[0].startswith("Estás disponible") and len(g.correcciones) == 2


@pytest.mark.asyncio
async def test_no_silence_fallback_asks_missing_data(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"}, {"cuántas": [fin(["Ya formamos 500 parejas."])]})
    d._add("lead", "Hola")
    for b in SALUDO:
        d._add("anna", b)
    d._add("lead", "busco pareja")
    d._add("anna", servicio.bienvenida_tras_saludo())
    res = await d.say("¿cuántas parejas han formado?")
    assert all_text(res) == [at.NO_SE, servicio.ANKETA] and res["action"] != "silent"


# ── 5. «спасибо за фото» — только по вложению ──

@pytest.mark.asyncio
async def test_thanks_for_photos_without_photo_rewritten(monkeypatch):
    d, g = dialogo(monkeypatch, {**CALIF, "photo_received": False}, {"link": [
        fin(["¡Gracias por las fotos! 😊", "En cuanto llegue tu foto te paso el link."]), fin(["Claro 😊"])]})
    agencia(d)
    d._add("anna", servicio.FOTOS)
    res = await d.say("te mando las fotos, espero tu link")
    assert all_text(res) == ["Claro 😊"] and "No te mandó fotos" in g.correcciones[0]


@pytest.mark.asyncio
async def test_thanks_for_photos_with_real_photo_ok(monkeypatch):
    d, g = dialogo(monkeypatch, {**CALIF, "photo_received": False},
                   {"foto recibida": [fin(["¡Gracias por las fotos! 😊", servicio.INVITACION])]})
    agencia(d)
    d._add("anna", servicio.FOTOS)
    res = await d.say("", photo=True)
    assert all_text(res) == ["Gracias por las fotos! 😊", servicio.INVITACION] and not g.correcciones


# ── 6. анкета не повторяется ──

@pytest.mark.asyncio
async def test_anketa_not_repeated_right_after_greeting(monkeypatch):
    """Её переписка, ход 2: анкета ушла в приветствии — на «¿y dónde viven?» не спрашивать снова."""
    d, g = dialogo(monkeypatch, {"interest": "agency"}, {"dónde viven": [
        fin(["Algunas viven en sus países 😊", "Platícame un poco de ti, ¿eres soltero? ¿cuántos años tienes?"]),
        fin(["Algunas viven en sus países y otras ya en el extranjero 😊"])]})
    agencia(d)
    res = await d.say("¿Y dónde viven?")
    # решение владелицы 2026-11-03: один короткий вопрос о недостающем — следующий шаг, не повтор анкеты
    # 2026-11-26 (владелица: «не дожимать»): анкета была в приветствии, он спросил своё — вместо повторной анкеты
    # её лёгкий вопрос о нём
    # 2026-11-28 (владелица): на «где живут» — её факт целиком (10,000 и подбор), а не пересказ модели
    assert all_text(res)[0].startswith("Muchas viven en México") and "10,000" in all_text(res)[0]
    # 2026-11-29 (владелица): «что для тебя важно в паре» убран совсем — у Ани такой фразы нет
    assert at.PREGUNTA_LIGERA not in all_text(res) and not any("cuántos años" in b for b in all_text(res))
    assert not g.correcciones


@pytest.mark.asyncio
async def test_anketa_second_time_allowed_after_three_turns_third_not(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"}, {"x": [fin(["Claro, ¿Eres soltero?"]), fin(["Claro, ¿Eres soltero?"]),
                                                                   fin(["Claro, ¿Eres soltero?"]), fin(["Claro 😊"])]})
    agencia(d)
    for q, a in (("¿y de dónde son?", "De Rusia, Ucrania y Bielorrusia 😊"), ("¿y viven aquí?", "Muchas sí 😊"),
                 ("¿y hablan español?", "Algunas sí 😊")):
        d._add("lead", q)
        d._add("anna", a)
    res = await d.say("x ¿y cómo eligen?")
    assert all_text(res) == ["Claro, Eres soltero?"]                 # второй раз — через три ответа, можно
    res = await d.say("x ok, interesante")
    # 2026-11-26 (владелица): «ok, interesante» — болтовня, по-человечески и без анкеты
    assert all_text(res) == ["Claro"]
    res = await d.say("x ya veo")
    # третий раз подряд анкету не спрашивает; «ya veo» — болтовня (2026-11-26), вопрос снят сразу, без переписывания
    assert all_text(res)[-1] == "Claro" and not any("soltero" in b for b in all_text(res))


@pytest.mark.asyncio
async def test_anketa_bridge_on_call_request_allowed(monkeypatch):
    puente = "¡Claro! Para eso platícame un poco de ti, ¿eres soltero? ¿cuántos años tienes y a qué te dedicas?"
    d, g = dialogo(monkeypatch, {"interest": "agency"}, {"hagamos": [fin([puente])]})
    agencia(d)
    d._add("lead", "¿y de dónde son?")
    d._add("anna", "De Rusia, Ucrania y Bielorrusia 😊")
    res = await d.say("Si, hagamos la llamada")
    assert all_text(res) == [puente.replace('¡', '').replace('¿', '')] and not g.correcciones


@pytest.mark.asyncio
async def test_office_phrase_in_anketa_rewritten(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"}, {"hagamos": [
        fin(["¡Claro! Para poder agendar la llamada, solo necesito saber si eres soltero, tu edad y a qué te dedicas."]),
        fin(["¡Claro! Para eso platícame un poco de ti, ¿eres soltero? ¿cuántos años tienes y a qué te dedicas?"])]})
    agencia(d)
    d._add("lead", "¿y de dónde son?")
    d._add("anna", "De Rusia, Ucrania y Bielorrusia 😊")
    await d.say("Si, hagamos la llamada")
    assert "necesito saber" in g.correcciones[0]


# ── экономия ──

@pytest.mark.asyncio
async def test_prefetch_facts_hours_and_step_texts(monkeypatch):
    d, g = dialogo(monkeypatch, CALIF, {"llamada": [fin(["Estás disponible lunes 26 de octubre a las 11:00 AM, hora "
                                                         "de Ciudad de México?"])]})
    agencia(d)
    d._add("anna", servicio.INVITACION)
    await d.say("sí, ¿cuándo puedes para la llamada?")
    ctx = g.contextos[0]
    assert ctx["horas_libres"]["slots"] and "invitacion" not in ctx["textos_de_anna_para_este_paso"]
    assert "fichas_para_su_mensaje" in ctx or ctx.get("mensaje_del_cliente")


@pytest.mark.asyncio
async def test_step_text_ready_in_context_without_tool(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"}, {"contador": [fin([servicio.FOTOS])]})
    agencia(d)
    res = await d.say("si soltero, 40, contador")
    assert all_text(res) == [servicio.FOTOS] and "fotos" in g.contextos[0]["textos_de_anna_para_este_paso"]


@pytest.mark.asyncio
async def test_parallel_tools_guardar_first(monkeypatch):
    """Модель зовёт часы и данные одним вызовом — сначала данные, потом часы (иначе отказ «faltan datos»)."""
    import json

    import agente
    pasos = []

    async def llamar(model, messages, tools, cost):
        if not pasos:
            pasos.append(1)
            return {"role": "assistant", "content": None, "tool_calls": [
                {"id": "a", "type": "function", "function": {"name": "horarios_libres", "arguments": "{}"}},
                {"id": "b", "type": "function", "function": {"name": "guardar_dato",
                                                             "arguments": json.dumps({"campo": "profesion",
                                                                                      "valor": "abogado"})}}]}
        res = [json.loads(m["content"]) for m in messages if m["role"] == "tool"]
        pasos.append(res)
        return {"role": "assistant", "content": json.dumps({"bubbles": ["Claro 😊"]})}
    d, g = dialogo(monkeypatch, {**CALIF, "profession": None})
    monkeypatch.setattr(agente, "_llamar", llamar)
    agencia(d)
    d._add("anna", servicio.INVITACION)
    await d.say("soy abogado, ¿cuándo podemos?")
    horas = next(r for r in pasos[1] if "slots" in r or "error" in r)
    assert horas.get("slots")


def test_selfcheck_skipped_without_question_facts_or_step():
    t = at.Turno({}, {"prior": []}, "si soltero, 40, contador", "servicio", {}, [], None)
    assert at._sin_revision(t, ["¿Y a qué te dedicas?"])                        # только данные, без вопроса лида
    assert not at._sin_revision(t, ["Somos 20 en el equipo"])                   # факт (цифра)
    t2 = at.Turno({}, {"prior": []}, "¿de dónde son?", "servicio", {}, [], None)
    assert not at._sin_revision(t2, ["De Rusia, Ucrania y Bielorrusia 😊"])     # вопрос лида
    assert at._sin_revision(t2, [servicio.FOTOS])                               # только её текст


def test_prompt_shorter_keeps_examples():
    prompt = at.PROMPT_PATH.read_text(encoding="utf-8")
    assert len(prompt) < 15000   # + «её готовый текст главнее общих правил» (2026-11-26)        # + стиль Ани, ситуации, шаг и «на звонке» (решения владелицы 2026-11-03)
    for x in ("«2 o 3»", "«Jaja gracias»", "«perdon, me explique mal …»", "«puedes viernes a las 9am ?»",
              "llamar_a_anya", "horarios_libres", "reservar", "enviar_link", "perfil", "separado"):
        assert x in prompt



@pytest.mark.asyncio
async def test_context_tells_not_to_ask_data_and_photo_flag(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"}, {"dónde": [fin(["En sus países 😊"])]})
    agencia(d)
    await d.say("¿Y dónde viven?")
    assert g.contextos[0]["no_pidas_sus_datos_ahora"] and g.contextos[0]["llego_foto"] is False


@pytest.mark.asyncio
async def test_reservar_gives_nombre_email_text(monkeypatch):
    d, g = dialogo(monkeypatch, CALIF)
    agencia(d)
    d._add("anna", "Estás disponible lunes 26 de octubre a las 11:00 AM, hora de Ciudad de México?")
    t = at.Turno({**d.lead}, {"prior": d.prior if hasattr(d, "prior") else [],
                              "ultimo_mensaje_anna": "Estás disponible lunes 26 de octubre a las 11:00 AM, hora de "
                                                     "Ciudad de México?"}, "si", "servicio", {}, [], None)
    r = await t.reservar("2026-10-26T11:00:00-06:00")
    assert r["ok"] and r["siguiente_texto_de_anna"] == servicio.NOMBRE_EMAIL


def test_bare_age_after_age_question():
    mem = {"prior": [{"sender": "anna", "text": "¡Claro! Para eso platícame un poco de ti: ¿eres soltero, cuántos años "
                                               "tienes y a qué te dedicas?"}]}
    assert at.edad_suelta("si, soy soltero 36", mem) == 36
    assert at.edad_suelta("si, a las 11:30", mem) is None and at.edad_suelta("gano 50 mil", mem) is None
    assert at.edad_suelta("si 36", {"prior": [{"sender": "anna", "text": "¿A qué te dedicas?"}]}) is None


@pytest.mark.asyncio
async def test_bare_age_saved_then_hours(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"}, {"36": [fin(["¿A qué te dedicas?"])]})
    agencia(d)
    d._add("lead", "Si, hagamos la llamada")
    d._add("anna", "¡Claro! Para eso platícame un poco de ti: ¿eres soltero, cuántos años tienes y a qué te dedicas?")
    res = await d.say("si, soy soltero 36")
    assert res["extracted"]["age"] == 36 and res["extracted"]["is_single"] is True


@pytest.mark.asyncio
async def test_email_after_booking_link_sent_even_if_model_forgets(monkeypatch):
    from datetime import datetime
    when = datetime.fromisoformat("2026-10-27T12:00:00-06:00")
    lead = {**CALIF, "videocall_event_id": "ev1", "videocall_at": when}
    d, g = dialogo(monkeypatch, lead, {"carlos": [fin(["Muy bien, gracias 😊 En la llamada te explico todo."]),
                                                  fin(["Listo, en un ratito te mando el link 🤍"])]})
    agencia(d)
    d._add("anna", servicio.NOMBRE_EMAIL)
    res = await d.say("Carlos Pérez, carlos.prueba@ejemplo.com")
    # имя и почта без вопроса — её данные звонка кодом, без модели (2026-11-01, вторые правки)
    assert res.get("llamada_lista") and not g.contextos and len(all_text(res)) == 1


@pytest.mark.asyncio
async def test_privacy_promise_rewritten_and_para_que_foto_ready(monkeypatch):
    d, g = dialogo(monkeypatch, {**CALIF, "photo_received": False}, {"necesario": [
        fin(["Es solo para mí, no la comparto con nadie."]), fin([servicio.PARA_QUE_FOTO])]})
    agencia(d)
    d._add("anna", servicio.FOTOS)
    res = await d.say("¿Por qué es necesario?")
    assert all_text(res) == [servicio.PARA_QUE_FOTO] and "qué haces con sus fotos" in g.correcciones[0]
    assert g.contextos[0]["textos_de_anna_para_este_paso"]["para_que_foto"] == [servicio.PARA_QUE_FOTO]
