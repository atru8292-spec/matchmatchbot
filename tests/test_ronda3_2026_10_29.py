"""Правки по отчёту живого прогона (решения владелицы 2026-10-29), примеры — ходы прогона: выдумки без цифр и обрывки
(перегенерация), стена на первом шаге агентства, двойное спасибо, вопрос без ответа рядом с её шагом, пожелание по
времени, своё приглашение до фото, цена дважды, повтор своей фразы. Модель и календарь — заглушки."""
from __future__ import annotations

import pytest

import agente
import servicio
from tests import agenda_stub
from tests.test_agente_2026_10_26 import EVENTO, dialogo, en_agencia, r, ya_saludo
from tests.test_rag_e2e import all_text

LLAMADA = agente.EN_LLAMADA


def _cal():
    return agenda_stub.Calendario.ultimo


# ── 1. выдумки без цифр: перегенерация; не помогло — пузырь не уходит, «te lo platico» и алерт ──

@pytest.mark.asyncio
@pytest.mark.parametrize("pregunta,mentira", [
    ("¿Ya has organizado varios eventos?", "Sí, ya he organizado varios eventos así en CDMX y han salido muchas parejas de ahí 😊."),
    ("¿Tienen mujeres católicas como yo?",
     "Busco personalmente mujeres que buscan una relación seria y que comparten valores similares, como la fe católica."),
    ("¿Tengo que registrarme o pagar antes para el evento?",
     "En el evento no tienes que registrarte en la página, todo lo hacemos aquí por chat."),
])
async def test_claim_without_source_regenerated(monkeypatch, pregunta, mentira):
    clave = pregunta[:12]
    d, g = dialogo(monkeypatch, {"interest": "agency"}, guion={clave: [r([mentira]), r([LLAMADA], sin_dato=[pregunta])]})
    en_agencia(d)
    res = await d.say(pregunta)
    t = all_text(res)
    assert mentira not in t and LLAMADA in t and d.model_calls.count(pregunta) == 2
    assert res.get("sin_respuesta")


@pytest.mark.asyncio
async def test_claim_without_source_twice_dropped_whole_with_alert(monkeypatch):
    mentira = "Sí, ya he organizado varios eventos así en CDMX y han salido muchas parejas de ahí 😊."
    d, g = dialogo(monkeypatch, {"interest": "agency"}, guion={"organizado": [r([mentira])]})
    en_agencia(d)
    res = await d.say("¿Ya has organizado varios eventos?")
    t = all_text(res)
    assert mentira not in t and t == [LLAMADA] or not any("parejas" in x for x in t)
    assert res.get("sin_respuesta")


@pytest.mark.asyncio
async def test_fragment_not_sent(monkeypatch):
    """L015: после вырезания оставался обрывок «Es para poder apartar tu lugar.» — теперь ответ переписан."""
    d, g = dialogo(monkeypatch, EVENTO, guion={"evento": [
        r(["El 25 de noviembre hay preventa especial. Es para poder apartar tu lugar."]),
        r(["El evento es el miércoles 18 de noviembre a las 8:30 PM en Polanco, CDMX."])]})
    ya_saludo(d)
    t = all_text(await d.say("¿Cuándo es el evento?"))
    assert not any("apartar tu lugar" in x for x in t) and any("18 de noviembre" in x for x in t)


def test_true_claims_pass():
    import knowledge
    recs = [x for x in knowledge.load_seed() if x.get("activo", True)]
    base = [x["contenido_es"] for x in agente._pool(recs, "evento", "")]
    f = list(servicio.TEXTOS) + base
    for x in ("Las mujeres que asisten viven en la Ciudad de México o cerca.",
              "En el evento no se puede pagar, el pago es en la página del boleto.",
              "No hay catálogo, los perfiles te los muestro en la llamada."):
        assert not agente.sin_apoyo([x], f + [servicio.CATALOGO]), x


# ── 2. стена на первом шаге агентства ──

@pytest.mark.asyncio
async def test_bienvenida_alone_when_it_answers(monkeypatch):
    """L001, ход 2: ответ модели + BIENVENIDA + анкета — повторы. BIENVENIDA отвечает — модель ничего не добавляет."""
    d, g = dialogo(monkeypatch, guion={"serio": [r(["Las mujeres que te presento son de Rusia, Ucrania y Bielorrusia.",
                                                    "El proceso es personalizado, yo selecciono a mano."])]})
    ya_saludo(d)
    t = all_text(await d.say("Busco algo serio con una mujer de Rusia o Ucrania. ¿Cómo es el proceso?"))
    assert t == [servicio.bienvenida_tras_saludo(), servicio.ANKETA]
    assert "aviso_servicio" in g.contextos[-1]


@pytest.mark.asyncio
async def test_bienvenida_plus_one_line_when_asked_other(monkeypatch):
    d, g = dialogo(monkeypatch, guion={"religiosas": [r(["Eso te lo platico en la llamada 😊"], sin_dato=["religión"])]})
    ya_saludo(d)
    t = all_text(await d.say("Busco pareja seria con una mujer rusa. ¿Y son religiosas?"))
    assert t == ["Eso te lo platico en la llamada 😊", servicio.bienvenida_tras_saludo(), servicio.ANKETA]


# ── 3. двойное спасибо ──

@pytest.mark.asyncio
@pytest.mark.parametrize("lead,gracias", [({"interest": "agency"}, "¡Gracias! 😊"), (EVENTO, "¡Gracias, Carlos!")])
async def test_no_own_thanks_before_hers(monkeypatch, lead, gracias):
    d, g = dialogo(monkeypatch, lead, guion={"47": [r([gracias], paso="fotos")]})
    en_agencia(d) if lead.get("interest") == "agency" else ya_saludo(d)
    t = all_text(await d.say("Soy Carlos, soltero, tengo 47 años y soy ingeniero"))
    assert t[-1] == servicio.FOTOS and gracias not in t


# ── 4. вопрос без ответа рядом с её шагом ──

@pytest.mark.asyncio
async def test_question_answered_before_her_step(monkeypatch):
    """L001, ход 3: «¿cómo se hace la selección y cuándo empiezo?» → было только FOTOS."""
    d, g = dialogo(monkeypatch, {"interest": "agency"}, guion={"selección": [r([])]})
    en_agencia(d)
    res = await d.say("Sí, soy soltero, tengo 47 años y soy ingeniero. ¿Me puedes decir cómo se hace la selección y cuándo empiezo?")
    t = all_text(res)
    assert t == [LLAMADA, servicio.FOTOS] and res.get("sin_respuesta")
    assert d.model_calls.count(d.model_calls[-1]) == 2          # сначала переписать, потом страховка


# ── 5. пожелание по времени из прошлых сообщений ──

@pytest.mark.asyncio
async def test_time_wish_remembered(monkeypatch):
    """L039: «¿Podemos mañana en la tarde?» до анкеты; после фото — завтра после обеда, а не утро понедельника."""
    d, g = dialogo(monkeypatch, {"interest": "agency", "is_single": True, "age": 38, "profession": "ventas"},
                   guion={"foto": [r([])]})
    en_agencia(d)
    d._add("lead", "Sí, me late la llamada. ¿Podemos mañana en la tarde?")
    d._add("anna", "¡Claro! 😊")
    d._add("anna", servicio.FOTOS)
    t = all_text(await d.say("aquí va mi foto", photo=True))
    assert t[-1].startswith("Estás disponible martes 27 de octubre a las 12:00 PM")


# ── 6. своё приглашение до фото, вопрос — отдельным предложением ──

@pytest.mark.asyncio
async def test_own_invitation_before_photo_dropped(monkeypatch):
    inv = "El siguiente paso es tener una llamada breve para platicarte cómo funciona todo. ¿Te gustaría?"
    d, g = dialogo(monkeypatch, {"interest": "agency", "is_single": True, "age": 47, "profession": "entrepreneur"},
                   guion={"sigue": [r(["Cuando puedas me mandas tus fotos.", inv])]})
    en_agencia(d)
    d._add("lead", "soltero, 47, entrepreneur")
    d._add("anna", servicio.FOTOS)
    t = all_text(await d.say("Ya te mandé las fotos que me pediste. ¿Qué sigue ahora?"))
    assert inv not in t and not any("llamada" in x for x in t)


def test_invitation_split_question_detected():
    assert agente.invita_propia("El siguiente paso es tener una llamada breve para platicarte cómo funciona todo. ¿Te gustaría?")
    assert not agente.invita_propia("Eso te lo platico en la llamada 😊")


# ── 7. цена дважды ──

@pytest.mark.asyncio
async def test_price_not_paraphrased_next_to_hers(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"}, guion={"cuesta": [r([
        "El servicio es personalizado, depende de lo que buscas y lo vemos juntos en la llamada.",
        "El pago te lo explico en la llamada también."])]})
    en_agencia(d)
    t = all_text(await d.say("¿Cuánto cuesta todo el servicio y cómo pago?"))
    assert servicio.PRECIO in t and not any("depende de lo que buscas" in x or "El pago" in x for x in t)


# ── 8. повтор своей фразы ──

@pytest.mark.asyncio
async def test_own_phrase_repeat_regenerated(monkeypatch):
    """L028, ход 3: снова «Hacemos eventos más o menos cada mes…» из прошлого ответа."""
    rep = "Hacemos eventos más o menos cada mes, así que seguro habrá otra oportunidad para ti."
    d, g = dialogo(monkeypatch, EVENTO, guion={"sistemas": [r([rep]), r(["Te aviso en cuanto tenga la fecha 😊"])]})
    ya_saludo(d)
    d._add("lead", "¿Cada cuándo hacen eventos? El 18 no voy a estar")
    d._add("anna", rep)
    t = all_text(await d.say("Soy soltero, me llamo Iván, tengo 46 años y trabajo en sistemas."))
    assert rep not in t and "Te aviso en cuanto tenga la fecha 😊" in t
