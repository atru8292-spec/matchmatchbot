"""Режим agency_mode='model': первый ответ бота лиду — как в режиме templates, приветствие Ани дословно
(решение владелицы 2026-10-26, баг на тестовом номере: модель пересказала greeting_hola и потеряла ивент
и «conozcas a las correctas»). Живая модель — со второго ответа. Модель — заглушка."""
from __future__ import annotations

import json

import pytest

import ai_conversation as rag
import interes
import servicio
from tests.test_agencia_modelo_2026_10_26 import MODEL, TEMPLATES, m, scripted
from tests.test_rag_e2e import Dialog, all_text

MODELO_DIRIA = m(["¡Hola! 🤍 Soy Anna, fundadora de Match Match Agency. Cuéntame qué estás buscando 😉."])
# «Hola, cuánto cuesta?» — отдельно: там уточнение (решение 2026-10-26), «¿es real?» — приветствие и модель
PRIMEROS = ["Hola", "Buenas tardes", "información", "Hola, información", "Quiero conocer mujeres rusas",
            "Quiero conocer mujeres rusas, busco pareja", "busco pareja eslava", "novia rusa",
            "Hola, soy soltero, 36, arquitecto", "hay algún evento?"]


async def _primero(monkeypatch, settings, texto):
    d = Dialog(monkeypatch, settings=settings)
    scripted(monkeypatch, d, {texto: [MODELO_DIRIA]})
    r = await d.say(texto)
    return d, r


@pytest.mark.parametrize("texto", PRIMEROS)
@pytest.mark.asyncio
async def test_first_reply_same_as_templates(monkeypatch, texto):
    """Где templates шлёт заготовку — режим model шлёт ту же заготовку теми же пузырями, без модели;
    где templates отвечает моделью — режим model тоже отвечает моделью."""
    dt, rt = await _primero(monkeypatch, TEMPLATES, texto)
    dm, rm = await _primero(monkeypatch, MODEL, texto)
    if not dt.model_calls:
        assert all_text(rm) == all_text(rt) and dm.model_calls == [], texto
    else:
        assert dm.model_calls, f"{texto}: templates отвечает по существу — режим model тоже"


@pytest.mark.parametrize("texto", ["Hola", "información"])
@pytest.mark.asyncio
async def test_hola_greeting_hola_verbatim_three_bubbles(monkeypatch, texto):
    d, r = await _primero(monkeypatch, MODEL, texto)
    seed = json.load(open("knowledge/seed.json", encoding="utf-8"))
    rec = next(x for x in (seed if isinstance(seed, list) else seed["records"]) if x["id"] == "greeting_hola")
    assert d.model_calls == [] and len(all_text(r)) == 3
    assert all_text(r) == rag.greeting_hola_bubbles(rec, MODEL), "её текст дословно, тремя пузырями"
    texto_bot = " ".join(all_text(r))
    assert "próximo evento en CDMX" in texto_bot and "conozcas a las correctas" in texto_bot


@pytest.mark.asyncio
async def test_quiero_conocer_first_is_greeting_service(monkeypatch):
    d, r = await _primero(monkeypatch, MODEL, "Quiero conocer mujeres rusas")
    assert d.model_calls == [] and all_text(r) == [servicio.BIENVENIDA, servicio.ANKETA]


@pytest.mark.asyncio
async def test_novia_rusa_first_is_greeting_event(monkeypatch):
    dt, rt = await _primero(monkeypatch, TEMPLATES, "novia rusa")
    dm, rm = await _primero(monkeypatch, MODEL, "novia rusa")
    assert dm.model_calls == [] and all_text(rm) == all_text(rt)
    assert (rm.get("rag_meta") or {}).get("fuentes") == ["greeting_event"]


@pytest.mark.asyncio
async def test_hola_cuanto_cuesta_like_templates(monkeypatch):
    """Решение 2026-10-26 (позже): общий вопрос о цене — её приветствие и уточнение «ивент или подбор», без цены."""
    dm, rm = await _primero(monkeypatch, MODEL, "Hola, cuánto cuesta?")
    assert all_text(rm)[-1] == interes.PREGUNTA_PREFERENCIA and dm.model_calls == []


@pytest.mark.asyncio
async def test_hola_then_quiero_conocer_no_second_greeting(monkeypatch):
    d = Dialog(monkeypatch, settings=MODEL)
    seen = scripted(monkeypatch, d, {"Quiero conocer mujeres rusas, busco pareja": [
        m(["¡Qué bien! Platícame de ti: ¿eres soltero, cuántos años tienes y a qué te dedicas?"])]})
    r1 = await d.say("Hola")
    assert d.model_calls == [] and len(all_text(r1)) == 3
    r2 = await d.say("Quiero conocer mujeres rusas, busco pareja")
    # её объяснение услуги и анкета кодом (решение 2026-10-26, позже), без повторного приветствия
    assert d.model_calls == [] and all_text(r2) == [servicio.bienvenida_tras_saludo(), servicio.ANKETA]
    assert not any(t.lower().lstrip("¡").startswith(("hola", "muchas gracias por tu mensaje")) or "Soy Anna" in t
                   for t in all_text(r2))
    assert all_text(r2)[-1].endswith("a que te dedicas?")


@pytest.mark.parametrize("activo,halloween", [("1", True), ("0", False)])
@pytest.mark.asyncio
async def test_halloween_phrase_follows_event(monkeypatch, activo, halloween):
    ajustes = {**MODEL, "event_active": activo, "event_theme_phrase": "Esta vez es una noche de máscaras 🎭"}
    plantilla = {**TEMPLATES, "event_active": activo, "event_theme_phrase": "Esta vez es una noche de máscaras 🎭"}
    dm, rm = await _primero(monkeypatch, ajustes, "Hola")
    dt, rt = await _primero(monkeypatch, plantilla, "Hola")
    assert all_text(rm) == all_text(rt) and dm.model_calls == []
    assert (rag.HALLOWEEN_PHRASE in " ".join(all_text(rm))) is halloween


# ───────────────────────── аудит прогонов: содержание её текстов не теряется ─────────────────────────

from tests.test_agencia_anya_2026_10_24 import lead_ready, pitched, started  # noqa: E402


def _en_charla(monkeypatch):
    return pitched(started(Dialog(monkeypatch, lead={**lead_ready(), "name": "Carlos"}, settings=MODEL)), 1)


@pytest.mark.asyncio
async def test_como_funciona_keeps_her_site_link(monkeypatch):
    """Прогоны 2 и 3, Б: модель пересказала её «как работает» без ссылки на сайт."""
    d = _en_charla(monkeypatch)
    scripted(monkeypatch, d, {"cómo funciona?": [m(["Buscamos pareja según tus valores y tú eliges con quién salir."],
                                                   fuentes=["service_what"])]})
    r = await d.say("cómo funciona?")
    assert servicio.COMO_FUNCIONA[1] in all_text(r)


@pytest.mark.asyncio
async def test_como_funciona_link_not_twice(monkeypatch):
    d = _en_charla(monkeypatch)
    d._add("anna", servicio.COMO_FUNCIONA[1])
    scripted(monkeypatch, d, {"y cómo funciona exactamente?": [m(["Te presento mujeres según lo que buscas."])]})
    r = await d.say("y cómo funciona exactamente?")
    assert not any("matchmatchagency.com" in t for t in all_text(r))


@pytest.mark.asyncio
async def test_catalogo_keeps_her_no_catalog(monkeypatch):
    """Прогон 1, Ж: «puedo ver fotos de las chicas?» → «La selección es personalizada» без её «no hay
    catálogo, te enseño perfiles»."""
    d = _en_charla(monkeypatch)
    scripted(monkeypatch, d, {"puedo ver fotos de las chicas?": [m(["La selección es personalizada según lo que buscas."])]})
    r = await d.say("puedo ver fotos de las chicas?")
    assert servicio.CATALOGO in all_text(r)


@pytest.mark.asyncio
async def test_catalogo_model_said_it_no_duplicate(monkeypatch):
    d = _en_charla(monkeypatch)
    scripted(monkeypatch, d, {"puedo ver fotos de las chicas?": [m(
        ["No manejamos un catálogo; en la llamada te enseño perfiles que te pueden funcionar."])]})
    r = await d.say("puedo ver fotos de las chicas?")
    assert servicio.CATALOGO not in all_text(r)


@pytest.mark.asyncio
async def test_es_real_keeps_agency_account(monkeypatch):
    """Прогоны 2 и 3, Б: «es real esto?» → пары и годы без аккаунта агентства."""
    d = _en_charla(monkeypatch)
    scripted(monkeypatch, d, {"es real esto?": [m(["Ya se han formado alrededor de 180 parejas."],
                                                  fuentes=["agency_about"])]})
    r = await d.say("es real esto?")
    assert any("@matchmatchagency" in t for t in all_text(r))


# ───────────────────────── ревью 2026-10-26 ─────────────────────────

@pytest.mark.asyncio
async def test_first_message_service_price_her_phrase_by_code(monkeypatch):
    """Первое сообщение «cuánto cuesta el servicio?»: её «100% personalizado» кодом, как в режиме model раньше."""
    d = Dialog(monkeypatch, settings=MODEL)
    scripted(monkeypatch, d, {"cuánto cuesta el servicio?": [MODELO_DIRIA]})
    r = await d.say("cuánto cuesta el servicio?")
    assert all_text(r)[0] == "¡Hola! 🤍" and servicio.PRECIO in all_text(r) and d.model_calls == [], \
        "первый ответ: её приветствие, потом её фраза о цене"


@pytest.mark.asyncio
async def test_her_content_goes_before_final_question(monkeypatch):
    d = _en_charla(monkeypatch)
    scripted(monkeypatch, d, {"cómo funciona?": [m(["Buscamos pareja según tus valores.", "¿Qué tipo de mujer buscas?"],
                                                   fuentes=["service_what"])]})
    r = await d.say("cómo funciona?")
    t = all_text(r)
    assert t.index(servicio.COMO_FUNCIONA[1]) < t.index("¿Qué tipo de mujer buscas?") and t[-1].endswith("?")


@pytest.mark.asyncio
async def test_event_includes_question_no_agency_site(monkeypatch):
    d = _en_charla(monkeypatch)
    scripted(monkeypatch, d, {"qué incluye el evento?": [m(["Incluye bebida de bienvenida y botanas."])]})
    r = await d.say("qué incluye el evento?")
    assert not any("matchmatchagency.com" in t for t in all_text(r))
