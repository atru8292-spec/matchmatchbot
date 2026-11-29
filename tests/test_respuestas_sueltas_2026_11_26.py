"""Этап 1 плана качества (2026-11-26): ответы на только что заданный вопрос анкеты — кодом
(agente_tools.respuestas_sueltas), а не только если модель вызовет guardar_dato. Живой тест: «si» на
«eres soltero?» не сохранился, бот переспросил. Непонятное — не пишем (решит модель); «no»/«casado» — не пишем
(ошибка молча заблокировала бы лида); возраст — не здесь (edad_suelta, диапазон 28–76)."""
from __future__ import annotations

import pytest

import agente_tools as at
import ai_conversation as rag

FULL = "Platicame de ti - como te llamas, eres soltero? tu edad? a que te dedicas?"
SIN_NOMBRE = "Platicame de ti - eres soltero? tu edad? a que te dedicas?"


def _mem(pregunta):
    return {"prior": [{"direction": "inbound", "sender": "lead", "text": "x"},
                      {"direction": "outbound", "sender": "anna", "text": pregunta}],
            "ultimo_mensaje_anna": pregunta, "ya_hecho": {}}


def _parse(pregunta, texto):
    m = _mem(pregunta)
    base = rag.datos_de_texto(texto, m)
    return {**base, **at.respuestas_sueltas(texto, m, base)}


@pytest.mark.parametrize("pregunta,texto,want", [
    (FULL, "Juan, si, 35, abogado", {"name": "Juan", "is_single": True, "age": 35, "profession": "abogado"}),
    (FULL, "si 35 abogado", {"is_single": True, "profession": "abogado"}),
    (FULL, "Luis. Soltero. 42. Ingeniero en sistemas", {"name": "Luis", "is_single": True, "age": 42}),
    (FULL, "Pedro Gómez, soltero, 45 años, médico", {"name": "Pedro Gómez", "profession": "médico"}),
    (FULL, "hola soy Miguel, si soy soltero, 38, contador", {"name": "Miguel", "profession": "contador"}),
    (SIN_NOMBRE, "si, 35, abogado", {"is_single": True, "age": 35, "profession": "abogado"}),
    ("y a que te dedicas?", "manejo camiones propios", {"profession": "manejo camiones propios"}),
    ("como te llamas?", "Carlos", {"name": "Carlos"}),
])
def test_understands(pregunta, texto, want):
    got = _parse(pregunta, texto)
    for k, v in want.items():
        assert got.get(k) == v, (k, got)


@pytest.mark.parametrize("pregunta,texto,ausentes", [
    ("como te llamas?", "si", ("name", "is_single")),           # «si» на имя — не имя
    ("y a que te dedicas?", "nop", ("profession",)),
    ("eres soltero?", "tengo novia", ("is_single",)),
    ("eres soltero?", "no, casado", ("is_single",)),             # «нет» — модели, не кодом
    (SIN_NOMBRE, "porque quieres saber?", ("is_single", "profession")),
    ("y a que te dedicas?", "jaja", ("profession",)),
    (FULL, "ok", ("name", "profession", "is_single")),
    ("quieres ir?", "si, Juan, abogado", ("name", "is_single")),  # ничего из анкеты не спрашивали
    (FULL, "abogado", ("name",)),                                # одно слово при вопросе об имени и профессии — не имя
    ("y a que te dedicas?", "soy abogado y tengo 2 hijos", ()),
])
def test_stays_quiet(pregunta, texto, ausentes):
    got = at.respuestas_sueltas(texto, _mem(pregunta), rag.datos_de_texto(texto, _mem(pregunta)))
    for k in ausentes:
        assert k not in got, (k, got)


def test_does_not_override_known():
    m = _mem(FULL)
    assert at.respuestas_sueltas("Juan, si, 35, abogado", m,
                                 {"name": "Pedro", "is_single": True, "profession": "doctor"}) == {}


def test_age_never_parsed_here():
    m = _mem("cuantos años tienes?")
    assert "age" not in at.respuestas_sueltas("25", m, {})


# ───── ревью 2026-11-26: ложные срабатывания, которые могли молча заблокировать лида ─────

@pytest.mark.parametrize("pregunta,texto", [
    (FULL, "Carlos"),                                    # одно слово на всю анкету — не профессия
    (FULL, "Buenas tardes, soy abogado"),                # приветствие — не имя
    (FULL, "Muy bien, gracias"),
    (FULL, "Estoy en una junta, te escribo luego"),
    (FULL, "35, abogado, Juan"),
    (FULL, "abogado, 40"),                               # профессия первой — не имя
    ("y a que te dedicas?", "ahorita no puedo, estoy con mi chofer"),
    ("y a que te dedicas?", "tengo un chofer y un mesero"),
])
def test_no_false_name_or_profession(pregunta, texto):
    m = _mem(pregunta)
    got = at.respuestas_sueltas(texto, m, rag.datos_de_texto(texto, m))
    assert "name" not in got and "profession" not in got, got


@pytest.mark.parametrize("texto,ultimo,want", [
    ("si, tengo una relacion", "eres soltero?", False),
    ("si, estoy comprometido", "eres soltero?", False),
    ("si", "eres soltero? ok. te late una llamada?", False),     # «si» на последний вопрос — про звонок
    ("si", "Platicame de ti - eres soltero? tu edad? a que te dedicas?", True),
])
def test_si_a_soltero_last_question(texto, ultimo, want):
    assert at.si_a_soltero(texto, ultimo) is want


def test_te_marco_is_about_call():
    assert at.sobre_evento("Te marco mañana a las 5, antes del evento") is False


def test_emoji_rule_keeps_literals_and_never_empties():
    mem = {"prior": [{"direction": "inbound", "sender": "lead", "text": "x"},
                     {"direction": "outbound", "sender": "anna", "text": "hola 🤍"}]}
    lit = "Te pregunto por tus fotos 😊"
    assert at.sin_emoji_seguido([lit, "claro 😊"], mem, {lit}) == [lit, "claro"]
    assert at.sin_emoji_seguido(["😊"], mem) == ["😊"]               # не пустой ответ



# ───── стенд 2026-11-26: одна фраза дважды в ответе ─────

DESC = ("El 9 de diciembre tenemos Slavic-Latino Connect Night en Cancún: una noche para conocer en persona a "
        "mujeres eslavas solteras que buscan una relación seria.")


def test_sin_repetir_drops_restatement():
    out = at.sin_repetir([DESC, "es una noche para conocer en persona a mujeres eslavas solteras que buscan una "
                                "relación seria.", "Platicame de ti?"])
    assert out == [DESC, "Platicame de ti?"]


def test_sin_repetir_keeps_new_info_and_short():
    msgs = ["el evento es el 9 de diciembre en cancun.", "el boleto cuesta 6000 y el evento es en cancun el 9"]
    assert at.sin_repetir(msgs) == msgs
    assert at.sin_repetir(["hola", "hola"]) == ["hola", "hola"]          # короткое не трогаем


# ───── места на ивенте (владелица 2026-11-26: «пусть говорит да, конечно») ─────

def test_seats_text_her_style():
    assert rag.SEATS_YES.startswith("si, claro") and "¡" not in rag.SEATS_YES and "¿" not in rag.SEATS_YES


# ───── частые вопросы: её текст кодом (стенд 2026-11-26: поиск по базе их не находил) ─────

S_EV = {"event_active": "1", "event_date": "2099-12-09", "event_price_nonmember": "6000", "event_price_old": "9,000"}


def test_como_funciona_busqueda():
    assert "como_funciona" in at.textos_por_pregunta("como funciona lo de la busqueda personalizada?", "sin_definir", S_EV)


def test_fotos_chicas_by_route():
    assert "catalogo_evento" in at.textos_por_pregunta("puedo ver fotos de las chicas antes?", "evento", S_EV)
    assert "catalogo" in at.textos_por_pregunta("puedo ver fotos de las chicas antes?", "agencia", S_EV)


def test_precio_both_only_when_route_unknown():
    # как Аня: только ивент и его цена, без зачёркнутой старой (2026-11-26)
    out = at.textos_por_pregunta("cuanto cuesta?", "sin_definir", S_EV)
    (ev,) = out["precio_generico"]
    assert "$6,000 MXN" in ev and "noche para conocer" in ev and "~" not in ev and "9000" not in ev
    assert at.textos_por_pregunta("cuanto cuesta?", "evento", S_EV) == {}
    assert at.textos_por_pregunta("cuanto cuesta?", "sin_definir", {**S_EV, "event_active": "0"}) == {}


def test_no_hints_on_plain_text():
    assert at.textos_por_pregunta("hola, soy Juan", "sin_definir", S_EV) == {}


# ───── стенд 2026-11-26, второй прогон: конфликты правил и ложное «Suerte!» ─────

def test_phone_ask_is_not_a_booking_promise():
    assert at._promete("y me pasas tu número? asi te tengo agendado") is False
    assert at._promete("listo, te agendo el lunes") is True


@pytest.mark.asyncio
async def test_model_cannot_mark_not_single_without_evidence():
    t = at.Turno({"phone": "tg_1"}, {"prior": []}, "es real esto? parece fake", "sin_definir", {}, [], None)
    r = await t.guardar_dato("soltero", "no")
    assert "error" in r and "is_single" not in t.datos


@pytest.mark.asyncio
async def test_model_marks_not_single_when_he_said_so():
    t = at.Turno({"phone": "tg_1"}, {"prior": []}, "no, estoy casado", "sin_definir", {}, [], None)
    assert (await t.guardar_dato("soltero", "no")) == {"ok": True} and t.datos["is_single"] is False


def test_fotos_chicas_unknown_route_uses_event_answer():
    assert "catalogo_evento" in at.textos_por_pregunta("puedo ver fotos de las chicas?", "sin_definir", S_EV)
    assert "catalogo" in at.textos_por_pregunta("puedo ver fotos de las chicas?", "sin_definir",
                                                {**S_EV, "event_active": "0"})


def test_donde_hint_her_rule():
    s = {**S_EV, "event_address": "Cancún"}
    assert at.textos_por_pregunta("donde es exactamente?", "sin_definir", s)["donde_evento"] == ["Es en Cancún."]
    assert "donde_evento" not in at.textos_por_pregunta("donde vives?", "sin_definir", s)


# ───── не дожимать анкетой (стенд 2026-11-26: «me retiro de molestarte» → «eres soltero?») ─────

def _turno(texto, previo):
    mem = {"prior": [{"direction": "inbound", "sender": "lead", "text": "hola"},
                     {"direction": "outbound", "sender": "anna", "text": previo},
                     {"direction": "inbound", "sender": "lead", "text": texto}], "datos_turno": {}}
    return at.Turno({"phone": "tg_1"}, mem, texto, "sin_definir", {}, [], None)


ANK = "Platicame de ti - eres soltero? tu edad? a que te dedicas?"


def test_no_reask_after_unanswered(monkeypatch):
    t = _turno("ok creo que me retiro de molestarte jaja", ANK)
    out = at.sin_redoblar_datos(t, ["jaja no es molestia, tranquilo", "eres soltero?"])
    assert out[0] == "jaja no es molestia, tranquilo" and "eres soltero?" not in out
    # 2026-11-29 (владелица): «что для тебя важно в паре» убран совсем — у Ани такой фразы нет
    assert out == ["jaja no es molestia, tranquilo"]


def test_reask_ok_when_he_asks_for_call():
    t = _turno("platicamos, no a las 12, como a las 3 la llamada", ANK)
    out = at.sin_redoblar_datos(t, ["antes de agendar la llamada, eres soltero? y cuantos años tienes?"])
    assert out == ["antes de agendar la llamada, eres soltero? y cuantos años tienes?"]


def test_untouched_when_not_asked_before():
    t = _turno("ok jaja", "hola, como estas?")
    assert at.sin_redoblar_datos(t, ["eres soltero?"]) == ["eres soltero?"]


# ───── не про дело — ответить по-человечески, ничего не продавать (владелица 2026-11-26) ─────

@pytest.mark.parametrize("texto,want", [
    ("jaja ok", True), ("Ok creo que me retiro de molestarte jaja", True), ("👍", True), ("oye tienes planes hoy?", True),
    ("si", False), ("ok", False), ("gracias", False), ("cuanto cuesta?", False), ("35 abogado", False),
    ("Pero soy Argentino y igual se puede", False), ("donde es?", False),
])
def test_charla(texto, want):
    assert at.charla(texto) is want


def test_sin_venta_drops_asks_keeps_human_part():
    t = _turno("jaja ok", ANK)
    out = at.sin_venta(t, ["jaja 😊 eres soltero?", "y me pasas tu número? asi te tengo agendado"])
    assert out == ["jaja 😊"]


@pytest.mark.parametrize("texto", ["lo voy a pensar", "¿Cómo hay que ir vestido?", "son religiosas?", "son altas?",
                                   "les gusta cocinar?", "no tengo tiempo"])
def test_on_topic_not_charla(texto):
    assert at.charla(texto) is False


# ───── «дорого» / «подорожало?» / «нет денег» про ивент (переписки Ани, ок владелицы 2026-11-26) ─────

S_EV2 = {**S_EV, "event_address": "Zona Hotelera, Cancún"}


def test_caro_event_value_answer():
    out = at.textos_por_pregunta("esta muy caro", "sin_definir", S_EV2)
    assert list(out) == ["caro_evento"] and out["caro_evento"][0].startswith("te entiendo.")
    assert at.textos_por_pregunta("esta muy caro", "agencia", S_EV2) == {}      # подбор — как решено 2026-11-03


def test_subio_honest_price():
    out = at.textos_por_pregunta("ya le subieron?? la vez pasada costo 6000", "sin_definir", S_EV2)
    assert out == {"precio_subio": ["el precio original es 9,000 MXN, pero ahorita esta en $6,000 MXN"]}


def test_sin_dinero_no_selling():
    assert at.textos_por_pregunta("plata no hay", "evento", S_EV2) == {"sin_dinero": ["uff que lastima. si cambia algo, aqui estoy"]}


def test_sin_venta_splits_by_comma():
    t = _turno("jaja ok", ANK)
    assert at.sin_venta(t, ["jaja ok, eres soltero?"]) == ["jaja ok"]


def test_revisar_flags_service_price_for_generic_question():
    t = _turno("cuanto cuesta?", "hola")
    t.listos["precio_generico"] = ["el evento es una noche…, el boleto cuesta $6,000 MXN"]
    notas = at.revisar(t, ["es un servicio 100% personalizado, se depende de tus necesidades"], {})
    assert any("sin decir de qué" in n for n in notas)
    ok = at.revisar(t, ["el evento es una noche…, el boleto cuesta $6,000 MXN"], {})
    assert not any("sin decir de qué" in n for n in ok)
