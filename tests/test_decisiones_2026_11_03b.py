"""Решения владелицы 2026-11-03 (после прогона): её «está muy caro» только в ветке ивента; «es caro» и сомнения в
агентстве — факт про подбор и около 180 пар, без звонка «te platico del costo»; ход без шага, когда данные спрашивали
два ответа подряд; о девушках без факта — не обобщать, вопрос о нём или «podemos encontrarte…» не чаще звонка."""
from __future__ import annotations

import pytest

import agente
import agente_tools as at
import knowledge
import servicio
from tests.test_agente_tools_2026_10_31 import AJ, agencia, dialogo, fin
from tests.test_paso_2026_11_03 import SIN_FOTO, _prep, _t

ACTIVOS = [r for r in knowledge.load_seed() if r.get("activo", True)]


def test_event_caro_only_in_event_branch():
    agencia_pool = {r["id"] for r in agente._pool(ACTIVOS, "servicio", "es que está caro")}
    evento_pool = {r["id"] for r in agente._pool(ACTIVOS, "evento", "está caro el boleto")}
    assert "obj_event_price" not in agencia_pool and "obj_event_price" in evento_pool


def test_caro_call_text_not_offered_to_agent():
    assert "caro" not in at._textos() and servicio.CARO not in {x for ts in at._textos().values() for x in ts}


@pytest.mark.parametrize("texto", ["es que está caro", "no se si esto funciona"])
@pytest.mark.asyncio
async def test_doubt_in_agency_gets_couples_fact_and_no_cost_call(monkeypatch, texto):
    d, g = dialogo(monkeypatch, SIN_FOTO, {texto[:8]: [fin([servicio.CARO]),
                                                      fin(["te entiendo 😊 es una búsqueda hecha a mano y ya formamos más de 180 "
                                                           "parejas. me mandas unas fotos tuyas?"])]})
    _prep(d, "sin_foto")
    res = await d.say(texto)
    ids = {f["id"] for f in g.contextos[0].get("fichas_para_su_mensaje") or []}
    assert "service_couples" in ids
    assert servicio.CARO not in res["messages"] and any("180" in b for b in res["messages"])
    assert any("llamada" in c for c in g.correcciones)               # «te platico del costo» на сомнение — переписать


@pytest.mark.asyncio
async def test_no_step_after_two_data_asks_in_a_row(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"}, {"viven": [fin(["algunas ya viven fuera y otras en sus países 😊"])]})
    agencia(d)
    d._add("lead", "De qué países son las chicas?")
    d._add("anna", "son de rusia, ucrania y bielorrusia. eres soltero?")
    res = await d.say("Y dónde viven, aquí en México?")
    # 2026-11-28: её факт целиком вместо пересказа; шага-вопроса о данных по-прежнему нет
    assert len(res["messages"]) == 1 and res["messages"][0].startswith("Muchas viven en México") and not g.correcciones


def test_generalization_and_find_phrase_frequency():
    t = _t("son religiosas?")
    assert any("religión" in n for n in at.revisar(t, ["la mayoría son católicas"], {}))
    assert not any("religión" in n for n in at.revisar(t, ["algunas si son religiosas y otras no, y tu que prefieres?"], {}))
    prior = [{"sender": "lead", "text": "tienen hijos?", "meta": {}},
             {"sender": "anna", "text": "podemos encontrarte una chica que cumpla con todo lo que buscas 😊", "meta": {}}]
    t2 = _t("son altas?", prior=prior)
    assert any("Ya lo mandaste" in n for n in at.tono(t2, ["podemos encontrarte una chica que cumpla con lo que buscas 😊"]))


# ── по живому прогону 2026-11-03 (r2) ──

@pytest.mark.parametrize("b", ["puede haber chicas que ya tengan hijos, o que no tengan 😊 y tu que prefieres?",
                               "la estatura depende mucho de cada chica 😊 y tu que prefieres?"])
def test_hedges_allowed_owner_final(b):
    assert not any("cómo son las chicas" in n for n in at.revisar(_t("tienen hijos?"), [b], {}))


def test_call_twice_in_three_is_hard_check():
    prior = [{"sender": "lead", "text": "son religiosas?", "meta": {}},
             {"sender": "anna", "text": "eso lo vemos en la llamada 😊", "meta": {}},
             {"sender": "lead", "text": "son altas?", "meta": {}},
             {"sender": "anna", "text": "y tu que prefieres?", "meta": {}}]
    assert any("Ya lo mandaste a la llamada" in n for n in at.revisar(_t("cocinan?", prior=prior),
                                                                       ["eso lo vemos en la llamada 😊"], {}))


@pytest.mark.asyncio
async def test_objection_without_step_no_light_question(monkeypatch):
    d, g = dialogo(monkeypatch, SIN_FOTO, {"pensar": [fin(["claro, piénsalo con calma 😊"])]})
    _prep(d, "sin_foto")
    d._add("lead", "ok")
    d._add("anna", servicio.FOTOS)
    res = await d.say("lo voy a pensar")
    # 2026-11-29 (владелица): «что для тебя важно в паре» убран совсем — у Ани такой фразы нет: на возражение — ответ модели, без шага кодом
    assert res["messages"] == ["claro, piénsalo con calma 😊"]
