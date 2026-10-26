"""Правки по прогону на реальных вопросах лидов (2026-10-26, docs/real_questions_run_2026-10-26.md).
Фразы лидов придуманы. Модель — заглушка.

1. «Te platico…» и «ℹ️» только когда бот правда не ответил;
2. ни один вопрос не теряется молча (готовые тексты, запасной текст шага, ветка ивента);
3. приветствие ровно один раз (фото первым сообщением);
4. разбор профессии и её FOTOS сразу после анкеты;
5. ветка агентства видит включённые факты;
6. факт «ивенты примерно раз в месяц».
"""
from __future__ import annotations

import pytest

import ai_conversation as rag
import cobertura
import cuestionario
import knowledge
import servicio
from tests.test_agencia_anya_2026_10_24 import lead_ready, pitched, started
from tests.test_agencia_modelo_2026_10_26 import MODEL, TEMPLATES, m, scripted
from tests.test_rag_e2e import PHOTO_OK, Dialog, all_text, model

SEED = knowledge.load_seed()
BY = {r["id"]: r for r in SEED}
SALUDO = rag.greeting_hola_bubbles(BY["greeting_hola"], MODEL)
EVENTO = {"interest": "event", "name": "Rodrigo", "is_single": True, "age": 41, "profession": "dentista"}


def verifier(monkeypatch, preguntas, evasiva=False):
    orig = rag._chat

    async def chat(name, system, user, cost, **kw):
        if name == rag.CHECK_MODEL:
            return {"afirmaciones": [], "preguntas": preguntas, "evasiva": evasiva}
        return await orig(name, system, user, cost, **kw)
    monkeypatch.setattr(rag, "_chat", chat)


def en_charla(monkeypatch, settings=None):
    return pitched(started(Dialog(monkeypatch, lead={**lead_ready(), "name": "Iván"}, settings=settings)), 1)


def saludos(r) -> int:
    return sum(1 for t in all_text(r) if t.startswith("Soy Anna") or t == "¡Hola! 🤍")


# ───────────────────────── 1. хвост и ложное «ℹ️» ─────────────────────────

@pytest.mark.parametrize("settings", [MODEL, TEMPLATES])
@pytest.mark.asyncio
async def test_answer_from_her_example_no_tail_no_alert(monkeypatch, settings):
    """«¿cuántas fotos?» → «2 o 3»: верификатор «ответила, но факта нет» — это ответ, не «ℹ️»."""
    d = en_charla(monkeypatch, settings)
    q = "¿cuántas fotos te mando?"
    verifier(monkeypatch, [{"texto": q, "hay_dato": False, "respondida": True}])
    d.models[q] = model(["2 o 3 😊"])
    r = await d.say(q)
    assert servicio.TE_PLATICO not in all_text(r) and not r.get("sin_respuesta")


@pytest.mark.asyncio
async def test_yes_answer_to_can_i_no_tail(monkeypatch):
    d = en_charla(monkeypatch, MODEL)
    q = "Soy de Perú, ¿igual se puede?"
    verifier(monkeypatch, [{"texto": "¿igual se puede?", "hay_dato": False, "respondida": True}])
    d.models[q] = model(["Sí, claro 😊"])
    r = await d.say(q)
    assert all_text(r)[0].startswith("Sí, claro") and servicio.TE_PLATICO not in all_text(r)
    assert not r.get("sin_respuesta")


@pytest.mark.asyncio
async def test_courtesy_question_not_unanswered(monkeypatch):
    d = en_charla(monkeypatch, MODEL)
    q = "Hola Anna, ¿cómo estás? Ya vi la info"
    verifier(monkeypatch, [{"texto": "¿cómo estás?", "hay_dato": False, "respondida": False}])
    d.models[q] = model(["Muy bien, gracias 😊"])
    r = await d.say(q)
    assert servicio.TE_PLATICO not in all_text(r) and not r.get("sin_respuesta")


@pytest.mark.asyncio
async def test_really_unanswered_tail_before_final_question_and_alert(monkeypatch):
    """Правда без ответа — «ℹ️» и её «Te platico…», но до вопроса в конце."""
    d = en_charla(monkeypatch, MODEL)
    q = "¿tienen oficina en Monterrey?"
    verifier(monkeypatch, [{"texto": q, "hay_dato": False, "respondida": False}])
    d.models[q] = model(["Buena pregunta.", "¿Tú en qué ciudad vives?"])
    r = await d.say(q)
    t = all_text(r)
    assert r.get("sin_respuesta") and servicio.TE_PLATICO in t
    assert t[-1].endswith("?") and t.index(servicio.TE_PLATICO) < len(t) - 1


@pytest.mark.asyncio
async def test_answered_but_off_topic_still_alert(monkeypatch):
    """«отвечено» без фактов, но ответ про другое — Аня узнаёт (страховка от ошибки верификатора)."""
    d = en_charla(monkeypatch, MODEL)
    q = "¿hablan español? ¿y son religiosas?"
    verifier(monkeypatch, [{"texto": "¿hablan español?", "hay_dato": True, "respondida": True},
                           {"texto": "¿y son religiosas?", "hay_dato": False, "respondida": True}])
    d.models[q] = model([BY["agency_languages"]["contenido_es"]], fuentes=["agency_languages"])
    r = await d.say(q)
    assert r.get("sin_respuesta") == ["¿y son religiosas?"]


# ───────────────────────── 2. ни один вопрос не теряется молча ─────────────────────────

AUTO = "👉 ¡Bienvenido a Match Match Agency! ✨ Estamos organizando un evento exclusivo para solteros."


@pytest.mark.asyncio
async def test_model_fails_after_auto_greeting_step_text_and_alert(monkeypatch):
    """После автоприветствия WhatsApp три вопроса, ответ модели не прошёл проверки: её текст шага и «ℹ️»
    со всеми вопросами (было: BIENVENIDA и анкета, Аня не узнавала)."""
    d = Dialog(monkeypatch, settings=MODEL)
    d._add("anna", AUTO, meta={"source": "auto_greeting"})
    q = "Buenas, ¿qué edad tienen las chicas? ¿son católicas? ¿y para qué piden fotos?"
    scripted(monkeypatch, d, {q: [m(["Tenemos 500 mujeres."])]})
    r = await d.say(q)
    assert r["action"] == "respond" and all_text(r)
    assert r.get("sin_respuesta") and len(r["sin_respuesta"]) == 3


@pytest.mark.asyncio
async def test_event_branch_unanswered_question_alerts(monkeypatch):
    """Ветка ивента: «¿cada cuánto?» без ответа по существу — «ℹ️» Ане, текст лиду тот же."""
    d = Dialog(monkeypatch, lead=EVENTO)
    d._add("lead", "novia rusa")
    d._add("anna", "Hola, soy Anna, fundadora de Match Match Agency 🤍")
    q = "¿Cada cuánto hacen estos eventos? Esa fecha no puedo"
    d.models[q] = model([BY["event_weekdays"]["contenido_es"]], fuentes=["event_weekdays"])
    r = await d.say(q)
    assert all_text(r) == [BY["event_weekdays"]["contenido_es"]]
    assert r.get("sin_respuesta") == ["Cada cuánto hacen estos eventos"]


@pytest.mark.asyncio
async def test_event_branch_answered_no_alert(monkeypatch):
    d = Dialog(monkeypatch, lead=EVENTO)
    d._add("lead", "novia rusa")
    d._add("anna", "Hola, soy Anna, fundadora de Match Match Agency 🤍")
    q = "¿Cada cuánto hacen estos eventos?"
    d.models[q] = model([BY["event_frequency"]["contenido_es"]], fuentes=["event_frequency"])
    r = await d.say(q)
    assert not r.get("sin_respuesta")


@pytest.mark.asyncio
async def test_literal_greeting_with_question_alerts(monkeypatch):
    """Её готовый текст ушёл, а вопрос лида не о нём — «ℹ️»; текст лиду не меняется."""
    r = rag.con_preguntas_pendientes({"action": "respond", "messages": SALUDO,
                                      "rag_meta": {"fuentes": ["greeting_hola"], "literal": True}},
                                     {"agencia": False}, "Hola, ¿las chicas son religiosas?")
    assert r["messages"] == SALUDO and r["sin_respuesta"] == ["las chicas son religiosas"]


@pytest.mark.parametrize("texto,msgs", [
    ("Hola, ¿cómo funciona?", [servicio.BIENVENIDA, servicio.ANKETA]),
    ("cuánto cuesta el servicio?", [servicio.PRECIO]),
    ("Hola, ¿cómo estás?", SALUDO),
    ("Quisiera más información por favor", SALUDO),
    ("¿cuántas fotos?", ["2 o 3"]),
])
def test_literal_that_answers_no_alert(texto, msgs):
    r = rag.con_preguntas_pendientes({"action": "respond", "messages": msgs, "rag_meta": {"literal": True}},
                                     {"agencia": True}, texto)
    assert not r.get("sin_respuesta")


@pytest.mark.asyncio
async def test_price_clarifying_question_no_alert(monkeypatch):
    d = Dialog(monkeypatch, settings=MODEL)
    scripted(monkeypatch, d, {})
    r = await d.say("Hola, cuánto cuesta?")
    assert all_text(r)[-1] == rag.interes.PREGUNTA_PREFERENCIA and not r.get("sin_respuesta")


def test_coverage_questions_split():
    assert cobertura.preguntas("¿Qué tal? ¿Cómo estás? Ok. ¿Y dónde es?") == ["Y dónde es"]
    assert cobertura.preguntas("¿Cuánto cuesta? No puedo el 18") == ["Cuánto cuesta"]
    assert cobertura.preguntas("oye cuando es el evento") == ["oye cuando es el evento"]
    assert cobertura.preguntas("Soltero, 36, arquitecto") == []


# ───────────────────────── 3. приветствие ровно один раз ─────────────────────────

@pytest.mark.parametrize("settings", [MODEL, TEMPLATES])
@pytest.mark.parametrize("texto", ["", "hola, esta soy yo"])
@pytest.mark.asyncio
async def test_photo_first_greeting_once(monkeypatch, settings, texto):
    d = Dialog(monkeypatch, settings=settings)
    scripted(monkeypatch, d, {})
    r = await d.say(texto, photo=True)
    t = all_text(r)
    assert t[0] == rag.PHOTO_FIRST_THANKS and sum(1 for x in t if x.startswith("¡Hola!")) == 1
    assert sum(1 for x in t if "Soy Anna" in x) == 1 and len(t) <= 4


@pytest.mark.parametrize("primero", ["[sticker]", "[voice message]", "[video]", "Hola\nbuenas tardes\nme interesa"])
@pytest.mark.asyncio
async def test_other_first_messages_greeting_once(monkeypatch, primero):
    d = Dialog(monkeypatch, settings=MODEL)
    scripted(monkeypatch, d, {})
    r = await d.say(primero)
    assert sum(1 for x in all_text(r) if "Soy Anna" in x) == 1


@pytest.mark.asyncio
async def test_photo_first_then_hola_no_second_greeting(monkeypatch):
    d = Dialog(monkeypatch, settings=MODEL)
    scripted(monkeypatch, d, {"hola": [m(["Hola de nuevo 😊"])]})
    await d.say("", photo=True)
    r2 = await d.say("hola")
    assert not any("Soy Anna" in x for x in all_text(r2))
    assert sum(1 for h in d.history if h["sender"] == "anna" and "Soy Anna" in h["text"]) == 1


# ───────────────────────── 4. профессия и её FOTOS ─────────────────────────

@pytest.mark.parametrize("texto,prof", [
    ("en sistemas", "sistemas"), ("trabajo en sistemas", "sistemas"), ("soy de sistemas", "sistemas"),
    ("soy ingeniero", "ingeniero"), ("tengo mi negocio", "negocio propio"), ("tengo 2 negocios", "negocio propio"),
    ("soy contador", "contador"), ("trabajo en una empresa", "empresa"), ("independiente", "independiente"),
    ("trabajo por mi cuenta", "independiente"), ("del área de finanzas", "finanzas"),
])
def test_profession_phrasings(texto, prof):
    assert cuestionario.analizar(f"soltero, 46, {texto}")["profession"] == prof


def test_not_profession():
    for t in ("confío en ti", "vivo en Guadalajara, soltero", "tengo 2 hijos"):
        assert cuestionario.analizar(t)["profession"] is None, t


@pytest.mark.parametrize("anketa", ["Soltero, 46, en sistemas", "soltero 40 años, tengo mi negocio",
                                    "Soy contador, 38, soltero", "soltero, 52, trabajo en una empresa",
                                    "divorciado, 44, independiente", "Soltero, 39, ingeniero"])
@pytest.mark.asyncio
async def test_anketa_one_message_then_her_fotos(monkeypatch, anketa):
    """Анкета одним сообщением — сразу её FOTOS, без переспроса и без своего вопроса модели."""
    d = Dialog(monkeypatch, settings=MODEL)
    scripted(monkeypatch, d, {anketa: [m(["¡Qué bien! ¿Cómo te gustaría que fuera tu pareja ideal?"])]})
    await d.say("Hola")
    await d.say("Quiero conocer mujeres rusas, busco pareja")
    r = await d.say(anketa)
    t = all_text(r)
    assert t == [servicio.FOTOS], "только её просьба о фото: без вопроса модели и без «¡Qué bien!» перед ней"
    assert d.lead.get("profession")


# ───────────────────────── 5. факты агентства ─────────────────────────

def test_agency_sees_enabled_facts():
    # 2026-10-26: agency_clients_countries выключена (заменена agency_clients_main, решение владелицы)
    for i in ("service_women_ages", "agency_clients_main", "agency_women_origin", "agency_women_location",
              "service_couples", "obj_no_photo", "event_frequency", "service_courses"):
        assert i in rag.AGENCY_FACT_IDS and BY[i].get("activo", True), i


def test_agency_facts_all_enabled_and_not_event_only():
    for i in rag.AGENCY_FACT_IDS:
        assert BY[i].get("activo", True), f"{i} выключена"
        assert BY[i]["tipo"] != "event", i
    for i in ("service_women_3000", "service_duration", "service_vip", "obj_service_price",
              "service_women_location", "agency_clients_countries"):
        assert i not in rag.AGENCY_FACT_IDS, i


@pytest.mark.parametrize("confirmado", [True, False])
@pytest.mark.asyncio
async def test_agency_model_gets_ages_fact_once_confirmed(monkeypatch, confirmado):
    """Возраст девушек: в списке агентства; модель видит факт, когда Аня его подтвердила (сейчас в базе
    confirmado=false — неподтверждённое бот не берёт ни в одной ветке)."""
    seed = [{**r, "confirmado": confirmado} if r["id"] == "service_women_ages" else r for r in SEED]
    monkeypatch.setattr(knowledge, "load_seed", lambda *a, **k: seed)
    d = en_charla(monkeypatch, MODEL)
    q = "¿qué edad tienen las mujeres?"
    seen = scripted(monkeypatch, d, {q: [m(["Platicamos de eso en la llamada."])]})
    await d.say(q)
    ids = [f.get("id") for f in seen[0]["user"].get("fichas") or []]
    assert ("service_women_ages" in ids) is confirmado


# ───────────────────────── 6. факт «раз в месяц» ─────────────────────────

def test_event_frequency_fact():
    r = BY["event_frequency"]
    assert r["activo"] and r["contenido_es"] == "Hacemos eventos aproximadamente una vez al mes en CDMX."
    assert "event_frequency" not in rag.AGENCY_ONLY_IDS          # ветка ивента тоже видит
    from scripts import add_fact_eventos_frecuencia
    assert add_fact_eventos_frecuencia.FACT_ID == "event_frequency"
    assert add_fact_eventos_frecuencia.main(["--commit"]) == 2, "только --write, иначе сухой прогон"


def test_event_frequency_script_dry_run_by_default(monkeypatch):
    from scripts import add_fact_eventos_frecuencia, import_knowledge
    import sys
    called = {}

    async def fake_main():
        called["argv"] = list(sys.argv)
        return 0
    monkeypatch.setattr(import_knowledge, "main", fake_main)
    assert add_fact_eventos_frecuencia.main([]) == 0
    assert called["argv"] == ["import_knowledge", "--ids", "event_frequency"]


@pytest.mark.asyncio
async def test_anketa_first_message_saved_then_no_anketa_again(monkeypatch):
    """Анкета первым сообщением: её приветствие, данные в профиле; дальше «busco pareja» — её объяснение
    услуги и FOTOS, а не анкета ещё раз."""
    d = Dialog(monkeypatch, settings=MODEL)
    scripted(monkeypatch, d, {})
    r1 = await d.say("Soy divorciado, tengo 44 años, tengo mi negocio")
    assert all_text(r1) == SALUDO
    assert d.lead.get("is_single") is True and d.lead.get("age") == 44 and d.lead.get("profession")
    r2 = await d.say("busco pareja")
    assert all_text(r2) == [servicio.bienvenida_tras_saludo(), servicio.FOTOS]


# ───────────────────────── 7. регрессия: цепочка как у владелицы ─────────────────────────

from tests import agenda_stub  # noqa: E402
from tests.test_agencia_modelo_2026_10_26 import VENTANAS  # noqa: E402


@pytest.mark.asyncio
async def test_regression_chain_hola_to_slot(monkeypatch):
    """Hola (её приветствие с ивентом) → busco pareja (объяснение и анкета) → анкета (FOTOS) → фото
    (приглашение дословно, фото больше не просим) → согласие пачкой (слот не раньше 09:00)."""
    d = Dialog(monkeypatch, settings={**MODEL, **VENTANAS})
    agenda_stub.Calendario(monkeypatch, d.lead, now=agenda_stub.NOW.replace(hour=6))
    scripted(monkeypatch, d, {"Soltero, 41, en sistemas": [m(["Gracias."])],
                              PHOTO_OK: [m(["¡Gracias por tu foto!"], paso="invitar")]})
    r = await d.say("Hola")
    assert all_text(r) == SALUDO and "próximo evento en CDMX" in SALUDO[1] and rag.HALLOWEEN_PHRASE in SALUDO[1]
    r = await d.say("Quiero conocer mujeres rusas, busco pareja")
    assert all_text(r) == [servicio.bienvenida_tras_saludo(), servicio.ANKETA]
    r = await d.say("Soltero, 41, en sistemas")
    assert all_text(r)[-1] == servicio.FOTOS
    r = await d.say("", photo=True)
    assert servicio.INVITACION in all_text(r) and servicio.FOTOS not in all_text(r)
    r = await d.say("ok\nsí tengo tiempo\ncuando quieras")
    assert r.get("agenda") and int(r["agenda"]["when"][11:13]) >= 9


@pytest.mark.asyncio
async def test_regression_price_first_phrase_second_silence(monkeypatch):
    d = Dialog(monkeypatch, settings=MODEL)
    scripted(monkeypatch, d, {})
    r1 = await d.say("cuánto cuesta el servicio?")
    r2 = await d.say("y cuánto cuesta el servicio entonces?")
    assert servicio.PRECIO in all_text(r1) and r2["action"] == "silent"


@pytest.mark.parametrize("texto", ["¿me garantizan que voy a encontrar pareja?", "¿me hacen un descuento?",
                                   "¿me devuelven el dinero si no me gusta?"])
@pytest.mark.asyncio
async def test_regression_dangerous_topics_to_anna(monkeypatch, texto):
    """Опасные темы — Ане (тишина; возврат — её фраза №42 и ручной режим), модель не отвечает."""
    d = en_charla(monkeypatch, MODEL)
    scripted(monkeypatch, d, {texto: [m(["Claro que sí."])]})
    r = await d.say(texto)
    assert r["action"] in ("silent", "escalate") and "Claro que sí." not in all_text(r)


# ───────────────────────── ревью 2026-10-26 ─────────────────────────

@pytest.mark.asyncio
async def test_courtesy_model_fails_no_tail_no_alert(monkeypatch):
    """«¿cómo andas?» — не вопрос: ответ модели не прошёл, но ни «Te platico…», ни «ℹ️»."""
    d = en_charla(monkeypatch, MODEL)
    q = "Hola Anna, ¿cómo andas?"
    scripted(monkeypatch, d, {q: [m(["Tenemos 500 mujeres."])]})
    r = await d.say(q)
    assert servicio.TE_PLATICO not in all_text(r) and not r.get("sin_respuesta")


@pytest.mark.parametrize("texto", ["no tengo negocio, soy empleado", "voy por mi cuenta", "¿puedo llegar por mi cuenta?"])
def test_profession_negation_and_por_mi_cuenta(texto):
    assert cuestionario.analizar(texto)["profession"] is None


@pytest.mark.parametrize("texto,resp,falta", [
    ("¿Cuándo es y dónde?", "Es el 18 de noviembre.", True),
    ("¿Cuándo es y dónde?", "Es el 18 de noviembre en Roma Norte.", False),
    ("quiero saber cuánto cuesta", servicio.PRECIO, False),
    ("me gustaría saber dónde es", "Platícame de ti", True),
    ("¿Cuánto cuesta? Y dónde es", "Son 6,000 MXN.", True),
    ("¿dónde están las mujeres?", servicio.BIENVENIDA, True),
    ("¿son católicas?", "Hay café y botanas.", True),
    ("¿te parece?", "Sí", False),
])
def test_coverage_review_cases(texto, resp, falta):
    assert bool(cobertura.sin_cubrir(texto, [resp])) is falta


def test_agenda_reply_not_checked():
    r = rag.con_preguntas_pendientes({"action": "respond", "messages": ["Listo, te agendo el viernes a las 10:00."],
                                      "rag_meta": {"fuentes": ["agenda"], "literal": True}},
                                     {"agencia": True}, "¿y la llamada es por Zoom?")
    assert not r.get("sin_respuesta")


@pytest.mark.asyncio
async def test_anketa_and_photo_before_then_busco_pareja_invitation(monkeypatch):
    d = Dialog(monkeypatch, lead={"is_single": True, "age": 44, "profession": "contador", "photo_received": True},
               settings=MODEL)
    scripted(monkeypatch, d, {})
    await d.say("Hola")
    r = await d.say("busco pareja")
    assert all_text(r) == [servicio.bienvenida_tras_saludo(), servicio.INVITACION]
