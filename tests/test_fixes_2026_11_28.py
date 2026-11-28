"""Правки владелицы 2026-11-28: «Бот промолчал» с настоящей причиной; «perfil» — жесткая проверка в режиме agent;
текст алерта о переносе звонка в ручном режиме."""
import asyncio

import pytest

import agente_tools as at
import ai_conversation as rag
import escalation


class TestSilentAlertReason:
    def test_unknown_reason_shows_itself_not_generic(self):
        r = rag._silent("лид второй раз спрашивает цену услуги — ответь сама", kind=rag.FUERA_DE_BASE)["silent_reason"]
        out = rag.silent_alert(r)
        assert out.startswith("Вопрос вне базы: ")
        assert "второй раз спрашивает цену услуги" in out and rag.FAILURE not in out

    def test_agent_handoff_named(self):
        r = rag._silent("агент: pregunta por garantías — ответь сама", kind=rag.FUERA_DE_BASE)["silent_reason"]
        assert "Бот передал тебе: pregunta por garantías" in rag.silent_alert(r)

    def test_known_reason_keeps_phrase(self):
        r = rag._silent("Деловое предложение", kind=rag.FUERA_DE_BASE)["silent_reason"]
        assert "сотрудничество, реклама или партнёрство" in rag.silent_alert(r)

    def test_empty_reason_falls_back(self):
        assert rag.FAILURE in rag.silent_alert("Режим rag [вне базы]: ")


class TestPerfil:
    @pytest.mark.parametrize("b", ["para completar tu perfil, cuantos años tienes?", "Tu Perfil se ve muy bien"])
    def test_flags_singular(self, b):
        assert at._PERFIL_RE.search(b)

    def test_allows_womens_profiles_text(self):
        assert not at._PERFIL_RE.search("Que te parece si te enseño los perfiles que te pueden funcionar...")


def test_call_confirm_manual_cambiar_text(monkeypatch):
    sent = []

    async def fake_send(token, chat_id, text, reply_markup=None):
        sent.append(text)
        return True

    async def recips(phone):
        return ("1",)
    monkeypatch.setattr(escalation, "_send_telegram", fake_send)
    monkeypatch.setattr(escalation, "_confirm_recipients", recips)
    asyncio.run(escalation.notify_call_confirm({"phone": "tg_1", "name": "Juan"}, "cambiar", None, manual=True))
    text = sent[0]
    assert text.splitlines()[0] == "🕐 Просит перенести звонок"
    assert "Перенеси звонок сама" in text and "бот предлагает другое время" not in text
