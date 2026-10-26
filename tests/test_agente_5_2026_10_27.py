"""Ивент 18 ноября по странице билета (решения владелицы 2026-10-27): место Polanco, тема «noche de máscaras»,
дресс-код, цена «~9000 MXN~ $6,000 MXN» без «va a subir», лид не из Мексики. Модель — заглушка."""
from __future__ import annotations

import pytest

import agente
import sender
from tests.test_agente_2026_10_26 import AGENTE, BY, EVENTO, dialogo, r, ya_saludo
from tests.test_rag_e2e import all_text

TEMA = "Esta vez es una noche de máscaras 🎭"


def visto(res, settings=AGENTE):
    """Что увидит лид: метки подставлены, как в sender."""
    return [agente.render(b, settings) or b for b in all_text(res)]


# ───────────────────────── 1–2. место и тема ─────────────────────────

def test_greeting_event_polanco_and_theme():
    t = agente.render(BY["greeting_event"]["contenido_es"], AGENTE)
    assert "Polanco, CDMX" in t and TEMA in t and "Roma Norte" not in t
    assert BY["event_halloween"]["contenido_es"] == TEMA


@pytest.mark.asyncio
async def test_where_is_event_polanco(monkeypatch):
    d, g = dialogo(monkeypatch, EVENTO, guion={"dónde": [("buscar", "dónde es el evento"), r(["Es en Polanco, CDMX."])]})
    ya_saludo(d)
    res = await d.say("¿dónde es el evento?")
    assert visto(res)[0] == "Es en Polanco, CDMX."
    assert "event_location" in [f["id"] for f in g.ultimas_fichas()]


# ───────────────────────── 3. дресс-код ─────────────────────────

def test_dress_code_fact():
    c = BY["event_costume_optional"]
    assert "esmoquin elegante o traje" in c["contenido_es"] and "Todos los invitados llevarán máscara" in c["contenido_es"]
    assert "Halloween" not in c["contenido_es"] and "disfraz" not in c["contenido_es"].lower()


@pytest.mark.parametrize("q", ["¿tengo que llevar máscara?", "¿cómo me visto?"])
@pytest.mark.asyncio
async def test_dress_code_answers(monkeypatch, q):
    d, g = dialogo(monkeypatch, EVENTO, guion={q[1:6]: [("buscar", "cómo me visto"),
                                                        r(["Ven con esmoquin o traje elegante; la máscara te la damos nosotros, todos la llevan."])]})
    ya_saludo(d)
    res = await d.say(q)
    assert "event_costume_optional" in [f["id"] for f in g.ultimas_fichas()]
    assert "máscara" in " ".join(visto(res))


# ───────────────────────── 4. цена ивента ─────────────────────────

def test_price_token_strikethrough():
    assert sender.precio_evento({"event_price_nonmember": "6000", "event_price_old": "9,000"}) == "~9000 MXN~ $6,000 MXN"
    assert sender.precio_evento({"event_price_nonmember": "6000"}) == "$6,000 MXN"
    assert agente.render(BY["event_price"]["contenido_es"], {**AGENTE, "event_price_old": "9,000"}) == \
        "El boleto cuesta ~9000 MXN~ $6,000 MXN."


@pytest.mark.asyncio
async def test_event_price_code_answer_no_rise(monkeypatch):
    ajustes = {**AGENTE, "event_price_old": "9,000", "event_price_next": "7000"}
    d, g = dialogo(monkeypatch, EVENTO, settings=ajustes,
                   guion={"cuesta": [r(["El boleto cuesta $6,000 MXN y después va a subir a 7,000 MXN."])]})
    ya_saludo(d)
    res = await d.say("¿cuánto cuesta el evento?")
    t = " ".join(visto(res, ajustes))
    assert "~9000 MXN~ $6,000 MXN" in t and "subir" not in t and "7,000" not in t and t.count("6,000") == 1


def test_9000_only_with_6000():
    assert not agente._PRECIO_SUBE_RE.search("El boleto cuesta ~9000 MXN~ $6,000 MXN.")
    assert agente._PRECIO_SUBE_RE.search("La preventa termina el viernes.")


# ───────────────────────── 5. лид не из Мексики ─────────────────────────

@pytest.mark.asyncio
async def test_argentina_simple_answer(monkeypatch):
    d, g = dialogo(monkeypatch, guion={"Argentina": [r(["Siendo de Argentina, te podemos ayudar con matchmaking personalizado."])]})
    ya_saludo(d)
    res = await d.say("Hola me llamo Martín soy de Argentina, ¿igual se puede?")
    t = all_text(res)
    assert t[0] == agente.EXTRANJEROS and not any("Siendo de" in x for x in t)
    assert len(t) >= 2, "дальше следующий шаг"


@pytest.mark.asyncio
async def test_si_vives_en_city_phrase_dropped(monkeypatch):
    d, g = dialogo(monkeypatch, guion={"guadalajara": [r(["Si vives en Guadalajara te puedo ayudar con matchmaking personalizado."])]})
    ya_saludo(d)
    d._add("lead", "busco pareja")
    d._add("anna", agente.servicio.bienvenida_tras_saludo())
    res = await d.say("Soltero\nPero vivo en guadalajara")
    assert not any("Si vives en" in x for x in all_text(res))
