"""Язык девушек, решения владелицы 2026-11-03: ивент — event_women_language, агентство — agency_women_language.
Каждый факт только в своей ветке; ответ про язык ивента с опорой на факт проверка выдумок пропускает, без факта и с
новыми подробностями — нет; в агентстве языки не называются."""
from __future__ import annotations

import pytest

import agente
import agente_tools as at
import ai_conversation as rag
import knowledge
from tests.test_agente_tools_2026_10_31 import CALIF
from tests.test_agente_tools_2026_11_01b import _turno

SEED = knowledge.load_seed()
BY = {r["id"]: r for r in SEED}
ACTIVOS = [r for r in SEED if r.get("activo", True)]
EV = "La mayoría de las chicas que van al evento habla otros idiomas además del ruso, como inglés o español."
AG = "Podemos encontrarte a una chica que te quede bien en todo, también en el idioma."


def _ficha(rid):
    return {"id": rid, "titulo": BY[rid]["titulo"], "texto": BY[rid]["contenido_es"]}


def test_owner_language_facts_in_seed():
    assert BY["event_women_language"]["contenido_es"] == EV and BY["event_women_language"]["tipo"] == "event"
    assert BY["agency_women_language"]["contenido_es"] == AG and BY["agency_women_language"]["tipo"] == "service"
    for rid in ("event_women_language", "agency_women_language"):
        assert BY[rid]["activo"] and BY[rid]["confirmado"] and rid not in agente.EXCLUIDOS
    for rid in ("event_women_languages", "agency_languages"):
        assert not BY[rid]["activo"]
    from tests.test_rag_e2e import SETTINGS
    for rid in ("event_women_language", "agency_women_language"):   # решение 2026-11-03 по Москве — в Мехико ещё 2-е
        assert knowledge.is_usable(BY[rid], SETTINGS, "2026-11-02"), rid
    assert "agency_women_language" in rag.AGENCY_FACT_IDS and "event_women_language" not in rag.AGENCY_FACT_IDS


@pytest.mark.parametrize("ruta,texto,esta,no", [
    ("evento", "¿las chicas hablan español?", "event_women_language", "agency_women_language"),
    ("servicio", "¿las mujeres hablan español?", "agency_women_language", "event_women_language"),
    ("", "¿las mujeres hablan español?", "agency_women_language", "event_women_language"),
])
def test_language_fact_only_in_its_branch(ruta, texto, esta, no):
    pool = {r["id"] for r in agente._pool(ACTIVOS, ruta, texto)}
    assert esta in pool and no not in pool
    assert "event_women_languages" not in pool and "agency_languages" not in pool


@pytest.mark.parametrize("frase", [
    "La mayoría habla inglés o español, además de ruso 😊",
    "La mayoría de las chicas del evento hablan otros idiomas además del ruso, como inglés o español.",
    "Muchas hablan español o inglés, no solo ruso.",
    "Casi todas hablan inglés o español además del ruso.",
])
def test_event_language_paraphrase_passes_with_fact(frase):
    t = _turno({"interest": "event", "name": "Rodrigo", "is_single": True}, "¿las chicas hablan español?")
    t.fichas = [_ficha("event_women_language")]
    assert not any("religión o idioma" in n for n in at.revisar(t, [frase], {}))


@pytest.mark.parametrize("frase", [
    "Todas hablan español perfectamente.",
    "Hablan inglés con fluidez y español nativo.",
    "Las chicas hablan español.",                              # без «la mayoría» — уже не пересказ факта
    "La mayoría habla inglés, español e italiano.",           # язык, которого нет в факте
])
def test_event_language_new_details_blocked(frase):
    t = _turno({"interest": "event"}, "¿las chicas hablan español?")
    t.fichas = [_ficha("event_women_language")]
    assert any("religión o idioma" in n for n in at.revisar(t, [frase], {}))


def test_event_language_without_fact_blocked():
    t = _turno({"interest": "event"}, "¿las chicas hablan español?")
    assert any("religión o idioma" in n for n in at.revisar(t, ["La mayoría habla inglés o español."], {}))


def test_agency_fact_does_not_name_languages():
    t = _turno(CALIF, "¿las mujeres hablan español?")
    t.fichas = [_ficha("agency_women_language")]
    assert not any("religión o idioma" in n for n in at.revisar(t, ["Te buscamos a alguien que te quede bien en todo, "
                                                                    "también en el idioma 😊"], {}))
    assert any("religión o idioma" in n for n in at.revisar(t, ["La mayoría habla español."], {}))


def test_religion_still_blocked_with_language_fact():
    t = _turno({"interest": "event"}, "¿son católicas y hablan español?")
    t.fichas = [_ficha("event_women_language")]
    notas = at.revisar(t, ["Muchas son católicas y la mayoría habla inglés o español."], {})
    assert any("religión o idioma" in n for n in notas)


def test_facts_script_ids(monkeypatch):
    from scripts import add_facts_2026_11_03 as s
    calls = []

    async def fake_main():
        import sys
        calls.append(list(sys.argv))
        return 0
    monkeypatch.setattr(s.import_knowledge, "main", fake_main)
    assert s.main([]) == 0
    assert calls == [["import_knowledge", "--ids", "event_women_language,agency_women_language"],
                     ["import_knowledge", "--ids", "event_women_languages,agency_languages"]]
    calls.clear()
    assert s.main(["--write"]) == 0
    assert calls[0][-1] == "--write" and calls[1][-2:] == ["--write", "--no-embeddings"]
    assert s.main(["--force"]) == 2
