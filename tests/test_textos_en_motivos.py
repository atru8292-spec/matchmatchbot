"""textos_en/motivos.py: причины и пометки из других модулей, которые попадают в алерты команде, переводятся
словарём целиком (без ИИ). Строки собираем из кода (AST и константы), чтобы новая причина без перевода роняла тест."""
from __future__ import annotations

import ast
import json
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest

import textos_en

ROOT = Path(__file__).resolve().parent.parent
X = "x"          # подстановка вместо {…} в f-строке: латиница, перевода не требует


@pytest.fixture(autouse=True)
def _fresh_dictionary():
    """Словари перечитываются заново (другие части могли поменяться)."""
    textos_en._cache = None
    yield
    textos_en._cache = None


def _sin_ruso(s: str) -> None:
    en = textos_en.traducir(s)
    assert textos_en.faltan(en) == [], f"{s!r} → {en!r}"


# ===== сбор строк из кода =====

def _tree(name: str) -> ast.Module:
    return ast.parse((ROOT / name).read_text(encoding="utf-8"))


def _texto(node: ast.AST) -> str | None:
    """Строка из литерала или f-строки ({…} → x); иначе None."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(v.value if isinstance(v, ast.Constant) else X for v in node.values)
    return None


def _call_name(node: ast.Call) -> str | None:
    f = node.func
    return f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", None)


def _kind(node: ast.Call, rag) -> str | None:
    for k in node.keywords:
        if k.arg == "kind":
            name = k.value.attr if isinstance(k.value, ast.Attribute) else getattr(k.value, "id", "")
            return {"TECNICO": rag.TECNICO, "VERIFICACION": rag.VERIFICACION,
                    "FUERA_DE_BASE": rag.FUERA_DE_BASE, "FILTRO": "filtro"}.get(name)
    return None


def _silent_calls() -> list[tuple[str, str | None]]:
    """(причина, вид) всех _silent(...) с литералом/f-строкой/константой в ai_conversation, agente, agente_tools."""
    import ai_conversation as rag
    out = []
    for f in ("ai_conversation.py", "agente.py", "agente_tools.py"):
        for n in ast.walk(_tree(f)):
            if isinstance(n, ast.Call) and _call_name(n) == "_silent" and n.args:
                a = n.args[0]
                s = _texto(a)
                if s is None and isinstance(a, ast.Name) and isinstance(getattr(rag, a.id, None), str):
                    s = getattr(rag, a.id)              # MONEY_REASON
                if s is not None:
                    out.append((s, _kind(n, rag)))
    return out


def _returns_of(file: str, func: str) -> list[str]:
    """Строки, которые функция возвращает литералом или f-строкой."""
    for n in ast.walk(_tree(file)):
        if isinstance(n, ast.FunctionDef) and n.name == func:
            return [s for r in ast.walk(n) if isinstance(r, ast.Return) and r.value is not None
                    for s in [_texto(r.value)] if s]
    raise AssertionError(f"{file}: нет функции {func}")


def _check_reply_reasons() -> list[str]:
    """Причины отказа проверки: return [], «причина», [...] в check_reply."""
    import ai_conversation as rag
    for n in ast.walk(_tree("ai_conversation.py")):
        if isinstance(n, ast.FunctionDef) and n.name == "check_reply":
            out = []
            for r in ast.walk(n):
                if isinstance(r, ast.Return) and isinstance(r.value, ast.Tuple) and len(r.value.elts) == 3:
                    e = r.value.elts[1]
                    s = _texto(e) or (getattr(rag, e.id, None) if isinstance(e, ast.Name) else None)
                    if isinstance(s, str):
                        out.append(s)
            return out
    raise AssertionError("нет check_reply")


_ALERT_FUNCS = {"notify_escalation": 1, "notify_block": 1, "notify_photo_review": 1, "notify_bot_silent": 2,
                "notify_agenda_alerta": 1}


def _main_reasons() -> list[str]:
    """Причины-литералы в вызовах escalation.notify_* в main.py (включая «title or "…"»)."""
    out = []
    for n in ast.walk(_tree("main.py")):
        if isinstance(n, ast.Call) and _call_name(n) in _ALERT_FUNCS and len(n.args) > _ALERT_FUNCS[_call_name(n)]:
            arg = n.args[_ALERT_FUNCS[_call_name(n)]]
            s = _texto(arg)
            if s is not None:
                out.append(s)
            else:
                out += [c.value for c in ast.walk(arg) if isinstance(c, ast.Constant) and isinstance(c.value, str)
                        and textos_en.CIRILICA.search(c.value)]
    return out


# ===== причины молчания: сырые и как в алерте (silent_alert) =====

def test_silent_reasons_found():
    calls = _silent_calls()
    assert len(calls) >= 40, calls          # сбор работает (не пустой список — иначе тест ничего не проверяет)


@pytest.mark.parametrize("reason,kind", _silent_calls())
def test_silent_reason_raw_and_alert(reason, kind):
    import ai_conversation as rag
    raw = rag._silent(reason, kind=kind)["silent_reason"]       # «Режим rag [вне базы]: …» — в notify_escalation
    cause = rag.silent_alert(raw)                                # «Вопрос вне базы: Лид …» — в notify_bot_silent
    for s in (reason, raw, cause):
        _sin_ruso(s)


@pytest.mark.parametrize("motivo", _returns_of("agente.py", "peligro")
                         + _returns_of("agente_tools.py", "situacion_silencio")
                         + _returns_of("situaciones.py", "no_es_lead")
                         + _check_reply_reasons()
                         + ["ответ уклончивый — не отвечает на вопрос лида", "после проверок ответ пустой"])
def test_variable_reasons(motivo):
    """Причины, которые идут в _silent переменной: peligro, situacion_silencio, no_es_lead, проверки ответа."""
    import ai_conversation as rag
    full = f"не наш лид: {motivo}" if motivo in _returns_of("situaciones.py", "no_es_lead") else motivo
    for kind in (rag.FUERA_DE_BASE, rag.VERIFICACION):
        raw = rag._silent(full, kind=kind)["silent_reason"]
        for s in (full, raw, rag.silent_alert(raw)):
            _sin_ruso(s)


def test_alert_phrases_and_prefixes():
    import ai_conversation as rag
    for s in [rag.UNVERIFIED, rag.FAILURE, *rag._KIND_PREFIX.values(), *rag._KIND_TAG.values(),
              *(p for _keys, p in rag._ALERT_CAUSES)]:
        _sin_ruso(s)


@pytest.mark.parametrize("tema", ["зачем звонок", "тот же вопрос", "как работает", "sitio", "precio"]
                         + [t for t, _rx in __import__("ai_conversation")._FUERA_DE_BASE])
def test_temas(tema):
    import ai_conversation as rag
    for reason in (f"лид в третий раз спрашивает одно и то же ({tema}) — ответь сама",
                   f"нет данных в базе знаний: {tema}"):
        raw = rag._silent(reason, kind=rag.FUERA_DE_BASE)["silent_reason"]
        for s in (reason, raw, rag.silent_alert(raw)):
            _sin_ruso(s)


@pytest.mark.parametrize("falta", ["анкета", "фото", "фильтр"])
def test_calificacion_repetida(falta):
    import ai_conversation as rag
    reason = f"лид снова просит звонок, {falta} не заполнена и уже спрошена — ответь сама"
    raw = rag._silent(reason, kind=rag.FUERA_DE_BASE)["silent_reason"]
    for s in (reason, raw, rag.silent_alert(raw)):
        _sin_ruso(s)


def _http_error(code: int, body: dict | None = None) -> httpx.HTTPStatusError:
    req = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
    resp = httpx.Response(code, json=body or {}, request=req)
    return httpx.HTTPStatusError("x", request=req, response=resp)


@pytest.mark.parametrize("exc", [
    httpx.ReadTimeout("x"), httpx.ConnectError("x"), ValueError("x"), RuntimeError("x"),
    _http_error(429, {"error": {"code": "insufficient_quota"}}), _http_error(429), _http_error(503),
    _http_error(401), _http_error(400),
], ids=lambda e: type(e).__name__)
def test_motivo_tecnico(exc):
    import ai_conversation as rag
    for motivo in (rag.motivo_tecnico(exc), rag.motivo_tecnico(rag.TechFailure("OpenAI не ответил"))):
        raw = rag._silent(f"техническая ошибка: {motivo}", kind=rag.TECNICO)["silent_reason"]
        for s in (motivo, raw, rag.silent_alert(raw)):
            _sin_ruso(s)


@pytest.mark.parametrize("problem", ["пузырь не отрисовался, токены ['event_link']", "плейсхолдер: Hola [x]",
                                     "пометка сценария: #12", "поле модели: bubbles", "ошибка: HTTP 500",
                                     "пустышка: None"])
def test_token_reasons(problem):
    import ai_conversation as rag
    raw = rag._silent(f"токен не подставился ({problem}) — ответь сама")["silent_reason"]
    for s in (raw, rag.silent_alert(raw)):
        _sin_ruso(s)


def test_old_rag_failure_reason():
    """ai.py: «Режим rag: сбой (ValueError) — ответь сама» — в notify_escalation и через silent_alert."""
    import ai_conversation as rag
    raw = "Режим rag: сбой (ValueError) — ответь сама"
    _sin_ruso(raw)
    _sin_ruso(rag.silent_alert(raw))


def test_verification_detail():
    """notify_bot_silent(detail=…): «Что не прошло проверку: числа без источника: […]»."""
    _sin_ruso("числа без источника: ['3']")
    _sin_ruso("утверждения без источника: ['x']")


# ===== main.py, agenda, filters, pago_recibo, calls, vision, сценарии =====

@pytest.mark.parametrize("reason", _main_reasons())
def test_main_reasons(reason):
    _sin_ruso(reason)


def test_main_reasons_found():
    assert len(_main_reasons()) >= 10


def test_agenda_alerts():
    import agenda
    alerts = [agenda.ALERTA_SIN_RITA, agenda.ALERTA_CALENDARIO, agenda.ALERTA_SIN_VENTANAS, agenda.ALERTA_ERROR]
    for s in alerts + ["; ".join(alerts[1:3]), "; ".join([alerts[0], alerts[1]])]:
        _sin_ruso(s)


def test_block_and_reject_reasons():
    import filters
    for s in ("Ищет интим-услуги", "Агрессивное поведение", "Не холост",
              f"Возраст 25 вне {filters.MIN_AGE}-{filters.MAX_AGE}", "неприемлемое фото", "заблокирован по сценарию"):
        _sin_ruso(s)


def test_payment_detail():
    """notify_payment(detalle=…): что прислал лид вместе с оплатой (pago_recibo + main)."""
    import pago_recibo
    ctx = {"enlace": True}
    foto = {"meta": {"content_type": "photo"}}
    doc = {"meta": {"content_type": "document"}}
    casos = [
        [foto], [doc], [foto, doc],
        [{"meta": {"content_type": "photo", "caption": "ya pagué"}}],
        [{"meta": {"content_type": "document", "caption": "ya pagué"}}, foto],
    ]
    out = [pago_recibo.es_recibo(m, ctx) for m in casos]
    assert all(out), out
    for media in (["фото"], ["документ"], ["документ", "фото"]):
        out.append(f"Вместе с сообщением прислал: {', '.join(media)}")
    out.append("Пишет: «te mando el comprobante»")
    for s in out:
        _sin_ruso(s)


@pytest.mark.parametrize("code", ["bought", "not_bought", "thinking", "no_show", "rescheduled"])
def test_call_outcome(code):
    """notify_call_analysis: «Итог по разбору: {calls.OUTCOME_RU[...]}» — итог в конце строки."""
    import calls
    en = textos_en.traducir(f"Итог по разбору: {calls.OUTCOME_RU[code]}")
    assert not textos_en.CIRILICA.search(en.split(": ", 1)[1]), en


def test_vision_unknown_verdict():
    _sin_ruso("неизвестный вердикт: maybe")


def test_scenario_titles():
    """Названия сценариев (reason в notify_escalation / notify_block)."""
    data = json.loads((ROOT / "scenarios_49_final.json").read_text(encoding="utf-8"))
    titles = [s["title"] for s in data] + ["Оплата Oxxo/Walmart/перевод", "Почему подорожало",
                                           "Те же девушки, что в прошлый раз?", "Подтверждение купленного билета"]
    for t in titles:
        _sin_ruso(t)


def test_dictionary_entries_translate():
    """Каждая фраза словаря переводится сама по себе (и после чужих правил тоже)."""
    from textos_en import motivos
    for ru in motivos.FRASES_RU:
        _sin_ruso(ru)


# ===== сквозные: алерт собран escalation.py, перевод причины на месте =====

LEAD = {"phone": "wa_5215500000777", "whatsapp_name": "Juan", "funnel_stage": "pitched"}


@pytest.fixture
def sent(monkeypatch):
    import escalation
    mock = AsyncMock(return_value=1)
    monkeypatch.setattr(escalation, "_send_business_alert", mock)
    escalation._SILENT_SENT.clear()
    return mock


def _assert_reason_in_alert(text: str, reason: str) -> None:
    en_reason = textos_en.traducir(reason)
    assert not textos_en.CIRILICA.search(en_reason), en_reason
    assert en_reason in textos_en.traducir(text), (en_reason, textos_en.traducir(text))


async def test_e2e_bot_silent(sent):
    import ai_conversation as rag
    import escalation
    raw = rag._silent("лид второй раз спрашивает цену услуги — ответь сама", kind=rag.FUERA_DE_BASE)["silent_reason"]
    cause = rag.silent_alert(raw)
    await escalation.notify_bot_silent(LEAD, "¿cuánto cuesta?", cause, "числа без источника: ['3']")
    text = sent.call_args.args[0]
    _assert_reason_in_alert(text, cause)
    _assert_reason_in_alert(text, "числа без источника: ['3']")
    assert "Lead asks the personalized matchmaking price for the second time" in textos_en.traducir(text)


async def test_e2e_bot_silent_situacion(sent):
    import ai_conversation as rag
    import escalation
    cause = rag.silent_alert(rag._silent("не наш лид: пишет женщина", kind=rag.FUERA_DE_BASE)["silent_reason"])
    await escalation.notify_bot_silent(LEAD, "hola", cause)
    _assert_reason_in_alert(sent.call_args.args[0], cause)


async def test_e2e_escalation_raw_silent_reason(sent):
    """Старый путь: silent_reason как есть в notify_escalation («Стадия: … → Режим rag [вне базы]: …»)."""
    import ai_conversation as rag
    import escalation
    raw = rag._silent("жалоба, недовольство или юридический вопрос — ответь сама", kind=rag.FUERA_DE_BASE)["silent_reason"]
    await escalation.notify_escalation(LEAD, raw, "quiero hablar con un abogado")
    _assert_reason_in_alert(sent.call_args.args[0], raw)


async def test_e2e_escalation_main_reason(sent):
    import escalation
    await escalation.notify_escalation(LEAD, "Автозапись звонка не удалась — назначь время вручную", "el martes")
    _assert_reason_in_alert(sent.call_args.args[0], "Автозапись звонка не удалась — назначь время вручную")


async def test_e2e_block(sent):
    import escalation
    await escalation.notify_block(LEAD, "Ищет интим-услуги")
    _assert_reason_in_alert(sent.call_args.args[0], "Ищет интим-услуги")


async def test_e2e_agenda(sent):
    import agenda
    import escalation
    await escalation.notify_agenda_alerta(LEAD, agenda.ALERTA_CALENDARIO, "¿estás disponible el martes?")
    _assert_reason_in_alert(sent.call_args.args[0], agenda.ALERTA_CALENDARIO)


async def test_e2e_payment(sent):
    import escalation
    detalle = "Прислал фото без текста после ссылки на билет"
    await escalation.notify_payment(LEAD, posible=True, detalle=detalle)
    _assert_reason_in_alert(sent.call_args.args[0], detalle)


async def test_e2e_photo_review(sent):
    import escalation
    reason = "лид пишет, а фото все еще ждет решения: «hola?»"
    await escalation.notify_photo_review(LEAD, reason)
    _assert_reason_in_alert(sent.call_args.args[0], reason)
