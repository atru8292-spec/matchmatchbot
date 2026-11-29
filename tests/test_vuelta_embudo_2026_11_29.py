"""Вернуть к анкете без «что для тебя важно в паре» (владелица 2026-11-29, «А и Б, только чтобы без багов»):
Б — три его вопроса с первой анкеты и ничего о себе: один раз позвать на звонок и спросить недостающее;
А — вопрос по связке с его вопросом (возраст девушек → его возраст, «как это работает» → его работа)."""
from __future__ import annotations

from types import SimpleNamespace

import agente_tools as at
import servicio


def _m(sender, text):
    return {"sender": sender, "direction": "inbound" if sender == "lead" else "outbound", "text": text, "meta": {}}


def _t(texto, historia, lead=None, ruta="servicio", **kw):
    prior = [_m(s, x) for s, x in historia]
    lead = {"interest": "agency", **(lead or {})}
    t = SimpleNamespace(texto=texto, mem={"prior": prior}, ruta=ruta, datos={}, respuesta_lista=[], link=None,
                        reserva=None, saludo=[], _lead_q=lambda: lead, tipo=lambda pedido=None: "agencia", **kw)
    return t


ANK = [("lead", "Hola, busco pareja"), ("anna", servicio.ANKETA)]


def test_b_third_question_invites_call_once():
    h = ANK + [("lead", "¿de qué países son?"), ("anna", "son de rusia, ucrania y bielorrusia."),
               ("lead", "¿hablan español?"), ("anna", "algunas sí, otras están aprendiendo.")]
    out = at.vuelta_al_embudo(_t("¿y es seguro?", h), ["si, es muy seguro."], False)
    assert out == ["si, es muy seguro.", at.LLAMADA_EMBUDO + "eres soltero? tu edad? a que te dedicas?"]
    # только недостающее
    out = at.vuelta_al_embudo(_t("¿y es seguro?", h, {"is_single": True}), ["si."], False)
    assert out[-1] == at.LLAMADA_EMBUDO + "tu edad? a que te dedicas?"
    # второй раз за разговор — нет
    h2 = h + [("lead", "¿y es seguro?"), ("anna", at.LLAMADA_EMBUDO + "eres soltero? tu edad? a que te dedicas?"),
              ("lead", "¿y cuánto dura?"), ("anna", "unos 45 minutos.")]
    assert at.vuelta_al_embudo(_t("¿tienen oficina?", h2), ["no, todo es en línea."], False) == ["no, todo es en línea."]


def test_b_not_before_three_questions():
    h = ANK + [("lead", "¿de qué países son?"), ("anna", "son de rusia, ucrania y bielorrusia.")]
    assert at.vuelta_al_embudo(_t("¿hablan español?", h), ["algunas sí."], False) == ["algunas sí."]


def test_a_linked_question_age_and_once():
    h = ANK + [("lead", "ok"), ("anna", "claro"), ("lead", "mmm"), ("anna", "aquí estoy")]
    out = at.vuelta_al_embudo(_t("¿qué edades tienen?", h), ["buscamos según la edad que prefieres."], False)
    assert out[-1] == at._LIGADA["age"]
    h2 = h + [("lead", "¿qué edades tienen?"), ("anna", at._LIGADA["age"]), ("lead", "ok"), ("anna", "va"),
              ("lead", "bien"), ("anna", "sale")]
    assert at.vuelta_al_embudo(_t("¿y qué edad tienen las más jóvenes?", h2), ["desde 25."], False) == ["desde 25."]


def test_a_linked_profession_on_how_it_works():
    h = ANK + [("lead", "ok"), ("anna", "claro"), ("lead", "mmm"), ("anna", "aquí estoy")]
    out = at.vuelta_al_embudo(_t("¿cómo funciona?", h, {"is_single": True, "age": 40}), ["te presento mujeres."], False)
    assert out[-1] == at._LIGADA["profession"]


def test_a_not_right_after_data_question():
    h = ANK + [("lead", "ok"), ("anna", "claro")]          # анкета в позапрошлом ответе — рано
    assert at.vuelta_al_embudo(_t("¿qué edades tienen?", h), ["de 25 a 45."], False) == ["de 25 a 45."]


def test_nothing_added_when_not_needed():
    h = ANK + [("lead", "¿de qué países son?"), ("anna", "rusia."), ("lead", "¿hablan español?"), ("anna", "sí.")]
    base = ["si, es muy seguro."]
    assert at.vuelta_al_embudo(_t("¿y es seguro?", h), base, True) == base              # болтовня / приветствие
    assert at.vuelta_al_embudo(_t("ok gracias", h), base, False) == base                # не вопрос
    assert at.vuelta_al_embudo(_t("¿y es seguro?", h, ruta="evento"), base, False) == base       # ивент
    assert at.vuelta_al_embudo(_t("¿y es seguro?", h), ["si. ¿y tú qué prefieres?"], False) == \
        ["si. ¿y tú qué prefieres?"]                                                      # вопрос уже есть
    todo = {"is_single": True, "age": 40, "profession": "ingeniero"}
    assert at.vuelta_al_embudo(_t("¿y es seguro?", h, todo), base, False) == base       # данные все есть
    assert at.vuelta_al_embudo(_t("¿y es seguro?", h, {"videocall_event_id": "x"}), base, False) == base
    t = _t("¿y es seguro?", h)
    t.datos = {"age": 40}                                                                  # дал данные сейчас
    assert at.vuelta_al_embudo(t, base, False) == base


def test_b_respects_two_asks_rule():
    """Её правило «анкету не больше двух раз»: спросили уже дважды (анкета + короткий вопрос) — звонок с анкетой нет."""
    h = ANK + [("lead", "¿de qué países son?"), ("anna", "rusia. eres soltero?"),
               ("lead", "¿hablan español?"), ("anna", "algunas sí.")]
    assert at.vuelta_al_embudo(_t("¿y es seguro?", h), ["si."], False) == ["si."]


def test_a_max_one_beyond_two_asks():
    h = ANK + [("lead", "x"), ("anna", "rusia. eres soltero?"), ("lead", "¿es caro?"),
               ("anna", at._LIGADA["profession"]), ("lead", "ok"), ("anna", "va"), ("lead", "bien"), ("anna", "sale")]
    assert at.vuelta_al_embudo(_t("¿qué edades tienen?", h), ["de 25 a 45."], False) == ["de 25 a 45."]


def test_fotos_de_ellas_is_catalog_question():
    for q in ("¿tienen fotos de ellas?", "¿puedo verlas?", "¿tienen fotos de las chicas?", "¿hay catálogo?"):
        assert at._FOTOS_CHICAS_RE.search(q), q
    for q in ("te mando mis fotos", "¿cuántas fotos te mando?", "ya te mandé fotos"):
        assert not at._FOTOS_CHICAS_RE.search(q), q


def test_review_fixes():
    h = ANK + [("lead", "¿de qué países son?"), ("anna", "rusia."), ("lead", "¿hablan español?"), ("anna", "sí.")]
    # просьба данных без «?» в ответе модели — второй раз не добавляем
    assert at.vuelta_al_embudo(_t("¿y es seguro?", h), ["si. cuéntame tu edad y a qué te dedicas."], False) == \
        ["si. cuéntame tu edad y a qué te dedicas."]
    # текущее сообщение уже в истории (с пометкой) — не считается дважды: тут это лишь 2-й вопрос
    h2 = ANK + [("lead", "¿de qué países son?"), ("anna", "rusia."), ("lead", "¿hablan español? [voz]")]
    assert at._preguntas_desde_anketa(_t("¿hablan español?", h2)) == 2
    # «ok, es bueno» / «como tú digas» — не вопросы
    h3 = ANK + [("lead", "como tú digas"), ("anna", "va."), ("lead", "ok, es bueno"), ("anna", "sale.")]
    assert at.vuelta_al_embudo(_t("¿y es seguro?", h3), ["si."], False) == ["si."]
    # регулярки: не про оплату и не личный вопрос Ане
    h4 = ANK + [("lead", "ok"), ("anna", "claro"), ("lead", "mmm"), ("anna", "aquí estoy")]
    assert at.vuelta_al_embudo(_t("¿cómo funciona el pago?", h4), ["en la página."], False) == ["en la página."]
    assert at.vuelta_al_embudo(_t("¿qué edad tienes tú?", h4), ["jaja secreto."], False) == ["jaja secreto."]
    assert at.vuelta_al_embudo(_t("¿y qué edad tienen las chicas?", h4), ["de 25 a 45."], False)[-1] == at._LIGADA["age"]
    assert "perfil" not in " ".join(at._LIGADA.values())
