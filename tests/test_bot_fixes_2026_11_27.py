"""Живой прогон 2026-11-27 (режим agent): 1) на «¿y cómo pago?» про ивент ушло только «cuantos años tienes?» — теперь
ссылка на билет кодом; 2) «eres soltero?» трижды без ответа — после двух раз не спрашиваем, пока не попросит звонок."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

import agente
import agente_tools as at
import ai_conversation as rag
import knowledge
import servicio
from tests import agenda_stub
from tests.test_agente_tools_2026_10_31 import AJ, Guion, fin
from tests.test_rag_e2e import LINK, Dialog, all_text

FUTURO = (date.fromisoformat(knowledge.today_cdmx()) + timedelta(days=14)).isoformat()
PASADO = (date.fromisoformat(knowledge.today_cdmx()) - timedelta(days=3)).isoformat()
EV = {**AJ, "event_date": FUTURO}


class TestPidePagoEvento:
    @pytest.mark.parametrize("txt", ["¿y cómo pago?", "como le pago", "dónde compro el boleto", "quiero comprar",
                                     "me pasas el link para pagar", "cual es la forma de pago?", "como le hago para pagar"])
    def test_event_lead_asks(self, txt):
        assert at.pide_pago_evento(txt, {"interest": "event"}, "evento", EV)

    def test_agency_lead_about_service_is_not_event(self):
        assert not at.pide_pago_evento("¿y cómo pago?", {"interest": "agency"}, "servicio", EV)

    def test_agency_route_but_mentions_ticket(self):
        assert at.pide_pago_evento("como compro el boleto del evento?", {"interest": "agency"}, "servicio", EV)

    def test_past_event_or_no_link(self):
        assert not at.pide_pago_evento("¿y cómo pago?", {"interest": "event"}, "evento", {**EV, "event_date": PASADO})
        assert not at.pide_pago_evento("¿y cómo pago?", {"interest": "event"}, "evento", {**EV, "event_link": ""})

    def test_event_lead_asking_about_service_payment(self):
        assert not at.pide_pago_evento("¿cómo pago el servicio personalizado?", {"interest": "event"}, "evento", EV)

    def test_not_a_payment_question(self):
        assert not at.pide_pago_evento("¿cuándo es?", {"interest": "event"}, "evento", EV)


class TestConLinkBoleto:
    def test_link_goes_before_models_question(self):
        out = at.con_link_boleto(["cuantos años tienes?"], "¿y cómo pago?", {"interest": "event"}, "evento", EV)
        assert out[-1] == "cuantos años tienes?" and any(LINK in m for m in out[:-1])
        assert not any("[event_link]" in m for m in out)

    def test_appended_at_end_without_question(self):
        out = at.con_link_boleto(["claro"], "¿y cómo pago?", {"interest": "event"}, "evento", EV)
        assert out[0] == "claro" and LINK in " ".join(out[1:])

    def test_no_duplicate_when_link_present(self):
        msgs = [f"aqui esta: {LINK}"]
        assert at.con_link_boleto(msgs, "¿y cómo pago?", {"interest": "event"}, "evento", EV) == msgs

    def test_untouched_for_other_questions(self):
        assert at.con_link_boleto(["ok"], "¿cuándo es?", {"interest": "event"}, "evento", EV) == ["ok"]


def _dialogo(monkeypatch, lead, guion, settings=EV):
    d = Dialog(monkeypatch, lead={"whatsapp_name": "", **lead}, settings=settings)
    agenda_stub.Calendario(monkeypatch, d.lead, now=agenda_stub.NOW)
    return d, Guion(monkeypatch, guion)


async def test_event_payment_question_gets_link(monkeypatch):
    d, g = _dialogo(monkeypatch, {"interest": "event", "name": "Iván", "is_single": True},
                    {"pago": [fin(["cuantos años tienes?"])]})
    d._add("lead", "novia rusa")
    d._add("anna", "¡Hola! 🤍")
    d._add("lead", "Me llamo Iván, soy soltero")
    d._add("anna", "gracias ivan! cuantos años tienes?")
    res = await d.say("¿y cómo pago?")
    txt = all_text(res)
    assert any(LINK in m for m in txt), txt
    assert "boleto: link por código (preguntó cómo pagar)" in (res.get("rag_meta") or {}).get("notas", [])


def _vivo(d):
    d._add("lead", "Hola, quiero conocer mujeres rusas, busco pareja")
    d._add("anna", servicio.ANKETA)
    d._add("lead", "De qué países son las chicas?")
    d._add("anna", "son de rusia, ucrania y bielorrusia, depende de cada chica lo que busca")
    d._add("anna", "y tu que prefieres?")
    d._add("lead", "Y dónde viven, aquí en México?")
    d._add("anna", "muchas ya viven en el extranjero, los detalles te los platico en la llamada. y eres soltero?")
    d._add("lead", "Qué edades tienen?")
    d._add("anna", "buscamos segun la edad que tu prefieres.")
    d._add("anna", at.PREGUNTA_LIGERA)
    return d


async def test_third_short_data_question_removed_by_code(monkeypatch):
    """Спросили дважды, он не ответил — третий «y eres soltero?» код вырезает сам (без переписывания моделью)."""
    d, g = _dialogo(monkeypatch, {"interest": "agency"}, {"Argentina": [
        fin(["si claro, tenemos clientes de varios paises. y eres soltero?"])]})
    _vivo(d)
    res = await d.say("Soy de Argentina, igual se puede?")
    txt = all_text(res)
    assert "soltero" not in " ".join(txt).lower(), txt
    assert any("clientes de varios paises" in b for b in txt), txt


async def test_short_data_question_allowed_when_he_asks_for_call(monkeypatch):
    d, g = _dialogo(monkeypatch, {"interest": "agency"}, {"llamada": [
        fin(["claro! antes, eres soltero? cuantos años tienes y a que te dedicas?"])]})
    _vivo(d)
    res = await d.say("Si, hagamos la llamada")
    assert not any("dos veces" in c for c in g.correcciones), g.correcciones
    assert "soltero" in " ".join(all_text(res)).lower()


async def test_short_data_question_allowed_when_he_agreed_to_call_earlier(monkeypatch):
    """Согласился на звонок раньше, теперь «ok, mañana a las 5» (без слова llamada): без данных запись не пройдет —
    спросить недостающее можно (ревью 2026-11-27: иначе петля переписываний)."""
    d, g = _dialogo(monkeypatch, {"interest": "agency"}, {"mañana": [
        fin(["va! antes, eres soltero? cuantos años tienes y a que te dedicas?"])]})
    _vivo(d)
    d._add("lead", "Si, hagamos la llamada")
    d._add("anna", "claro! que dia te queda?")
    res = await d.say("ok, mañana a las 5")
    assert "soltero" in " ".join(all_text(res)).lower(), all_text(res)
