"""Проверка knowledge/seed.json (база знаний режима rag): структура и правила владелицы.

Тексты, которые может увидеть лид или модель (contenido_es, bueno, frases_ejemplo,
como_responder), не содержат 5,500, сленга, запрещённых зачинов и фраз (conversation_rules),
длинного тире и больше одного эмодзи. Поля malo (только для тестов) и ru (только для ревью)
не проверяются на это. Факты ивента сверены с сайтом 21.10.2026.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

import conversation_rules

SEED = json.loads((Path(__file__).resolve().parent.parent / "knowledge" / "seed.json")
                  .read_text(encoding="utf-8"))
RECORDS = SEED["records"]

FIELDS = ["id", "tipo", "titulo", "contenido_es", "cuando_usar", "como_responder", "notas_tono",
          "frases_ejemplo", "malo", "bueno", "por_que", "situacion", "literal", "accion",
          "escalar_despues", "escenario_literal", "confirmado", "evento_id", "valid_from",
          "valid_to", "activo", "fuente", "ru"]
TIPOS = {"event", "service", "tariff", "faq", "objection", "policy", "style", "style_pair",
         "base_script"}
TOKENS = {"[event_date]", "[event_start]", "[event_address]", "[event_price_nonmember]",
          "[event_price_next]", "[event_link]", "[course_link]", "[horario_llamada]",
          # 2026-10-22: зачёркнутая старая цена, срок предпродажи, день недели ивента
          "[event_promo]", "[event_presale_until]", "[event_weekday]",
          # 2026-10-23: фраза темы ивента из настроек (пусто — без фразы)
          "[event_theme_phrase]"}
# Любая ссылка: токен билета, http(s), www., домен .com/.mx (code-review: www.… проходил мимо).
LINK_RE = re.compile(r"\[event_link\]|https?://|\bwww\.|\b[\w-]+\.(?:com|mx)\b", re.IGNORECASE)
EMOJI_RE = re.compile("[\U0001F300-\U0001FAFF☀-➿]")
def _lead_facing(r: dict) -> list[str]:
    """Тексты, которые могут уйти лиду как есть. Записи tipo=style — инструкции модели со
    списками запрещённого (сами запрещённые слова там по назначению), их не считаем."""
    if r["tipo"] == "style":
        return []
    out = [r["contenido_es"] or "", r["bueno"] or ""] + list(r["frases_ejemplo"] or [])
    return [t for t in out if t]


def _model_facing(r: dict) -> list[str]:
    return _lead_facing(r) + [r["como_responder"] or "", r["notas_tono"] or "",
                              r["cuando_usar"] or ""]


def _instructions(r: dict) -> list[str]:
    """Инструкции модели (не слова лида): здесь не должно быть списков запрещённого."""
    out = [r["titulo"] or "", r["como_responder"] or "", r["notas_tono"] or "",
           r["por_que"] or ""]
    if r["tipo"] == "style":
        out.append(r["contenido_es"] or "")
    return [t for t in out if t]


def test_structure():
    ids = [r["id"] for r in RECORDS]
    assert len(ids) == len(set(ids))
    for r in RECORDS:
        assert list(r) == FIELDS, r["id"]
        assert r["tipo"] in TIPOS, r["id"]
        assert r["accion"] in ("respond", "silent_escalate"), r["id"]
        assert r["ru"], f"{r['id']}: нет перевода для ревью"
        assert r["cuando_usar"], f"{r['id']}: нет cuando_usar (по нему эмбеддинг)"


@pytest.mark.parametrize("r", RECORDS, ids=lambda r: r["id"])
def test_never_5500(r):
    for t in _model_facing(r):
        assert not re.search(r"5[,.]?500", t), f"{r['id']}: {t}"


@pytest.mark.parametrize("r", RECORDS, ids=lambda r: r["id"])
def test_emoji_limits(r):
    """До 2 эмодзи на ответ и не больше 1 в пузыре (решение владелицы 2026-10-21).
    Исключение — greeting_hola: сценарий №1 дословно с 🤍 😉 ❤️ (решение владелицы 2026-10-22)."""
    if r["id"] == "greeting_hola":
        return
    import cuestionario
    for t in _lead_facing(r):
        # 2026-10-23: 🤍 анкеты одним сообщением — утверждённое исключение из лимита
        t = "\n\n".join(b for b in t.split("\n\n") if not cuestionario.es_compuesta(b))
        assert len(EMOJI_RE.findall(t)) <= 2, f"{r['id']}: {t}"
        for bubble in t.split("\n\n"):
            assert len(EMOJI_RE.findall(bubble)) <= 1, f"{r['id']}: {bubble}"


@pytest.mark.parametrize("r", RECORDS, ids=lambda r: r["id"])
def test_lead_texts_clean(r):
    """Зачины, фразы, сленг (conversation_rules) и длинное тире — нигде в текстах для лида."""
    for t in _lead_facing(r):
        assert conversation_rules.violations(t) == [], f"{r['id']}: {t}"
        assert "—" not in t, f"{r['id']}: длинное тире"


@pytest.mark.parametrize("r", RECORDS, ids=lambda r: r["id"])
def test_no_banned_lists_for_model(r):
    """Решение владелицы: списки запрещённого не идут модели (она копирует из них слова)."""
    for t in _instructions(r):
        for rx in (conversation_rules.BANNED_PHRASE_RE, conversation_rules.SLANG_RE):
            m = rx.search(t)
            assert not m, f"{r['id']}: {m.group(0)!r} в инструкции: {t}"
        for q in re.findall(r"«([^»]+)»", t):
            assert not conversation_rules.violations(q), f"{r['id']}: цитата запрещённого «{q}»"


def test_no_style_banned_openers_record():
    assert not any(r["id"] == "style_banned_openers" for r in RECORDS)


@pytest.mark.parametrize("r", RECORDS, ids=lambda r: r["id"])
def test_only_known_tokens(r):
    for t in _model_facing(r):
        for tok in re.findall(r"\[[a-z_]+\]", t):
            assert tok in TOKENS, f"{r['id']}: неизвестный токен {tok}"
        # зачёркнутая старая цена — только во фразе о цене (решение владелицы 2026-10-22)
        assert "[event_promo]" not in t or r["id"] == "event_price", r["id"]


def test_link_only_in_purchase_records():
    """Ссылка на билет — только в записи «как купить» (и в паре-образце про покупку)."""
    with_link = {r["id"] for r in RECORDS if any(LINK_RE.search(t) for t in _lead_facing(r))}
    # 2026-10-24: ссылку на регистрацию из первого ответа про агентство убрали (анкета в чате)
    # agency_site — её «aqui puedes verlo en mas detalle» с сайтом агентства (2026-10-24)
    assert with_link == {"event_how_to_buy", "pair_opener_perfecto", "pair_slang", "agency_site"}


def test_base_scripts():
    for r in (r for r in RECORDS if r["tipo"] == "base_script" and r.get("activo", True)):
        assert r["literal"] and r["situacion"], r["id"]
        # greeting_service — её одно сообщение с абзацами (код шлёт его одним пузырём) и анкета
        if r["id"] != "greeting_service":
            assert len(r["contenido_es"].split("\n\n")) <= 4, r["id"]


def test_hola_script_is_scenario_1_verbatim():
    """Приветствие на голое «hola» — сценарий №1 посимвольно (бэкап до правок, 2026-10-22).
    Четырёхпузырьный вариант и вариант без 😉 лежат неактивными записями."""
    import pathlib
    root = pathlib.Path(__file__).resolve().parent.parent
    backup = root / "docs/backups/scenarios_all_before_rag_20261022T040921Z.json"
    by_id = {r["id"]: r for r in RECORDS}
    t = by_id["greeting_hola"]["contenido_es"]
    if backup.exists():
        s1 = {r["id"]: r for r in json.loads(backup.read_text("utf-8"))}[1]["template_es"]
        assert t == s1
    assert t.split("\n\n")[0] == "¡Hola! 🤍" and "😉" in t and t.endswith("❤️")
    assert "Halloween" not in t and "[" not in t          # фразу добавляет код, токенов нет
    assert by_id["greeting_hola"]["situacion"]["presentacion_hecha"] is False
    assert by_id["greeting_hola_evento_4p"]["activo"] is False
    assert by_id["greeting_hola_evento_4p"]["contenido_es"].startswith(
        "¡Hola! Soy Anna, fundadora de Match Match Agency 🤍\n\nEl [event_weekday] [event_date]")
    assert by_id["greeting_hola_sin_evento"]["activo"] is False


def test_style_pairs():
    pairs = [r for r in RECORDS if r["tipo"] == "style_pair"]
    assert len(pairs) >= 8
    for r in pairs:
        assert r["malo"] and r["bueno"] and r["por_que"], r["id"]


def test_silent_policies():
    silent = {r["id"] for r in RECORDS if r["accion"] == "silent_escalate"}
    assert {"policy_companion", "policy_discount", "policy_cash_transfer", "policy_refund",
            "policy_exact_address_repeat", "policy_unknown_fact"} <= silent
    for r in RECORDS:
        if r["accion"] == "silent_escalate":
            assert not r["contenido_es"], f"{r['id']}: лиду ничего не отправляется"


def test_event_records_expire_with_event():
    for r in RECORDS:
        if r["evento_id"]:
            assert r["evento_id"] == SEED["evento_actual"]
            assert r["valid_to"] == "2026-11-18", r["id"]


def test_unconfirmed_numbers_not_served():
    unconfirmed = {r["id"] for r in RECORDS if not r["confirmado"]}
    # 30 и 30 подтверждены автоответом владелицы 2026-10-22
    assert unconfirmed == {"event_end_time", "event_unique",
                           "service_women_ages", "service_women_location", "service_duration",
                           "agency_clients_countries", "agency_social_followers",
                           "pair_end_time"}
    for r in RECORDS:
        # 2026-10-23: «30 mujeres» и «180 parejas» — в тексте владелицы на «está muy caro»
        # 2026-10-24: «a partir de 6 meses» — в её же первом ответе лидам (переписка 20–23.10)
        if r["confirmado"] and r["id"] not in ("event_attendees", "pair_attendees", "obj_event_price",
                                               "event_owner_facts_2026_10_23", "greeting_service"):
            for t in _lead_facing(r) + [r["como_responder"] or ""]:
                assert not re.search(r"30\s+(?:mujeres|hombres)|30\s+y\s+30|[uú]nico\s+en\s+Am[eé]rica|"
                                     r"medianoche|24\s+y\s+40|seguidores|6\s+meses|28\s+eventos",
                                     t), f"{r['id']}: {t}"


def test_site_facts_2026_10_21():
    """Сверено с сайтом rusaencdmx.com/18-11-26-slavic-latino-night-halloween."""
    by_id = {r["id"]: r for r in RECORDS}
    assert by_id["event_name"]["contenido_es"] == "El evento se llama Slavic-Latino Connect Night."
    assert "Slavic-Latino Connect Night" in by_id["greeting_event"]["contenido_es"]
    assert "30" not in by_id["greeting_event"]["contenido_es"]
    assert by_id["event_single_confirmation"]["contenido_es"] == \
        "Al comprar el boleto confirmas que estás soltero."
    assert by_id["event_number_30"]["contenido_es"] == "Este es nuestro evento número 30."
    assert by_id["event_couples_found"]["contenido_es"] == \
        "Docenas de personas ya han encontrado a su pareja en nuestros eventos."
    assert by_id["service_women_3000"]["confirmado"] is True
    assert by_id["event_price_steps"]["activo"] is False      # лестницы цен нет (2026-10-22)
    for r in RECORDS:
        for t in _model_facing(r):
            assert "Slavic Latino Night" not in t and "entrantes" not in t, r["id"]
    # obj_event_price с 2026-10-23 — текст владелицы (без botanas)
    for rid in ("event_includes",):
        assert "botanas" in by_id[rid]["contenido_es"], rid
    # предпродажа с зачёркнутой старой ценой (автоответ владелицы 2026-10-22)
    assert by_id["event_price"]["contenido_es"] == \
        "El precio de preventa es de [event_price_nonmember] MXN[event_promo]."


def test_owner_autoreply_facts_2026_10_22():
    by_id = {r["id"]: r for r in RECORDS}
    expect = {"event_attendees": "Van 30 mujeres eslavas solteras y 30 hombres solteros.",
              "event_women_profile": "Las mujeres son eslavas, educadas, viven en CDMX y buscan una relación seria.",
              "event_women_languages": "Las mujeres hablan español e inglés.",
              "event_men_profile": "Los hombres que asisten son solteros y respetan a las mujeres.",
              "event_same_intention": "Todos van con la misma intención: conocer a alguien especial y "
                                      "construir una relación seria."}
    for rid, text in expect.items():
        assert by_id[rid]["contenido_es"] == text and by_id[rid]["confirmado"] is True, rid
    assert by_id["event_presale_until"]["contenido_es"] == \
        "El precio de preventa es por tiempo limitado, hasta el [event_presale_until]."
    assert by_id["event_end_time"]["confirmado"] is False and by_id["event_unique"]["confirmado"] is False
    assert not any("Polanco" in json.dumps(r, ensure_ascii=False) for r in RECORDS)


def test_objections_without_praise():
    by_id = {r["id"]: r for r in RECORDS}
    assert by_id["obj_service_price"]["contenido_es"] == \
        "Cada mujer la elijo a mano pensando en ti, y te acompaño en todo el proceso."
    assert "vale la pena" not in by_id["obj_price_increase"]["contenido_es"]
    # 2026-10-23: утверждённый текст владелицы вместо «Te entiendo, no es poco.»
    assert by_id["obj_event_price"]["contenido_es"].startswith("Te entiendo 🤍 Mira, no es solo una entrada")
    assert by_id["obj_event_price"]["literal"] is True


def test_greeting_service_asks_directly():
    t = next(r for r in RECORDS if r["id"] == "greeting_service")["contenido_es"]
    import cuestionario
    # 2026-10-24: её анкета дословно («Platicame de ti - eres soltero? tu edad? a que te dedicas?»)
    assert t.split("\n\n")[-1] == cuestionario.COMPOUND_SERVICE


def test_end_time_only_approximate():
    r = next(r for r in RECORDS if r["id"] == "event_end_time")
    assert r["contenido_es"] == ("Empieza a las [event_start] y termina alrededor de la "
                                 "medianoche.")
    for x in RECORDS:
        for t in _lead_facing(x):
            assert not re.search(r"12:00|1:00\s*a|\[event_end\]", t), x["id"]


def test_review_doc_is_current():
    """docs/proposals/knowledge_review_ru.md собран из текущего seed.json (не устарел)."""
    from scripts import knowledge_review
    doc = (Path(__file__).resolve().parent.parent / "docs" / "proposals" / "knowledge_review_ru.md")
    assert doc.read_text(encoding="utf-8") == knowledge_review.render(SEED), \
        "перегенерируй: venv/bin/python -m scripts.knowledge_review"


def test_owner_emojis_in_base_scripts():
    by_id = {r["id"]: r for r in RECORDS}
    # 2026-10-24: greeting_service — текст Ани без эмодзи; agency_trust выключен (не её текст)
    assert by_id["agency_trust"]["contenido_es"].endswith("😊") and by_id["agency_trust"]["activo"] is False


def test_lively_tone_and_laugh_pair():
    by_id = {r["id"]: r for r in RECORDS}
    tone = by_id["style_tone"]["contenido_es"]
    assert "jaja" in tone and "¡Qué bien!" in tone and "Hasta 2 emojis" in by_id["style_tone"]["como_responder"]
    assert by_id["pair_laugh"]["bueno"].startswith("Jaja")
    assert conversation_rules.violations(by_id["pair_laugh"]["bueno"]) == []
    assert conversation_rules.violations(by_id["pair_reaction"]["malo"])   # похвала лида — плохо
