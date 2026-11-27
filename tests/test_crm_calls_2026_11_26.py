"""CRM: записи созвонов (расшифровка + разбор + итог), бриф, ответственный, задачи (2026-11-26).

OpenAI, ffmpeg и БД мокаем — реальных вызовов и денег нет. Авторизацию обходим dependency_overrides.
"""
from __future__ import annotations

import asyncio
import json
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi.testclient import TestClient

import ai
import calls
import crm_calls_api
import db
import escalation
import mini_api
from config import settings
from main import app
from mini_auth import require_admin

UTC = timezone.utc
# Telegram id Ани из crm_auth.USERS → _team_name = «Аня»
ANYA = {"id": 6757251513, "first_name": "Anya", "username": "anya"}
PHONE = "wa_5215512345678"

GOOD_ANALYSIS = {
    "brief": "Инженер 40 лет, ищет серьёзные отношения. Решил подумать до пятницы.",
    "goal": "найти жену",
    "important": ["семейные ценности", "  ", 5],
    "objections": ["цена"],
    "agreements": ["созвониться в пятницу"],
    "next_step": "позвонить в пятницу",
    "suggested_outcome": "thinking",
    "follow_up": {"text": "позвонить", "in_days": 2},
}


def _lead(**kw):
    base = {"phone": PHONE, "name": "Luis", "whatsapp_name": "Luis WA", "interest": "agency",
            "age": 40, "profession": "ingeniero", "city": "CDMX", "funnel_stage": "videocall_set",
            "videocall_at": None, "extra_data": {}, "do_not_contact": False, "mode": "auto",
            "created_at": datetime(2026, 11, 1, tzinfo=UTC)}
    base.update(kw)
    return base


def _call_row(**kw):
    base = {"id": 7, "lead_phone": PHONE, "call_at": datetime(2026, 11, 25, 17, 0, tzinfo=UTC),
            "status": "processing", "duration_sec": None, "summary": None, "error": None,
            "outcome": None, "outcome_reason": None, "amount": None, "currency": None,
            "created_by": "Аня", "created_at": datetime(2026, 11, 25, 18, 0, tzinfo=UTC),
            "updated_at": datetime(2026, 11, 25, 18, 0, tzinfo=UTC)}
    base.update(kw)
    return base


def _chat_response(content: str, usage=None):
    r = MagicMock()
    r.json = MagicMock(return_value={
        "choices": [{"message": {"content": content}}],
        "usage": usage or {"prompt_tokens": 10000, "completion_tokens": 500},
    })
    return r


@pytest.fixture
def client(monkeypatch):
    app.dependency_overrides[require_admin] = lambda: ANYA
    monkeypatch.setattr(db, "is_ready", lambda: True)
    yield TestClient(app)
    app.dependency_overrides.clear()


# ───────────────────────── нарезка ─────────────────────────

class TestPlanChunks:
    """Нарезка в паузах (2026-11-27): граница — середина ближайшей паузы в ±30 с от «ровных» границ; паузы нет —
    ровно, и следующий кусок начинается на 3 с раньше (нахлёст, повтор уберёт склейка). Здесь chunk_sec=300 явно —
    цифры нагляднее; по умолчанию 240 (лимит текста модели на кусок)."""

    def test_default_chunk_keeps_output_under_model_limit(self):
        sil = [(t - 0.3, t + 0.3) for t in range(17, 3 * 3600, 23)]
        for silences in (sil, []):
            plan = calls.plan_chunks(3 * 3600, silences)
            assert max(length for _, length, _ in plan) <= 5 * 60 + calls.OVERLAP_SEC + 1e-6

    def test_tail_after_late_cut_is_merged(self):
        # остаток 332 с, ближайшая пауза у края окна (+30 с) — хвост 2 с не отдельным куском (ревью 2026-11-27)
        assert calls.plan_chunks(332, [(329.5, 330.5)], chunk_sec=300) == [(0.0, 332.0, False)]
        plan = calls.plan_chunks(632, [(329.5, 330.5), (629.5, 630.5)], chunk_sec=300)
        assert plan == [(0.0, 330.0, False), (330.0, 302.0, False)] and plan[-1][1] >= calls.MIN_TAIL_SEC

    def test_empty(self):
        assert calls.plan_chunks(0, []) == []
        assert calls.plan_chunks(-5, []) == []

    def test_short_single_chunk(self):
        assert calls.plan_chunks(20, []) == [(0.0, 20.0, False)]

    def test_cut_in_nearest_pause(self):
        plan = calls.plan_chunks(600, [(250.0, 251.0), (309.0, 310.0), (450.0, 451.0)], chunk_sec=300)
        assert plan == [(0.0, 309.5, False), (309.5, 290.5, False)]

    def test_no_pause_hard_cut_with_overlap(self):
        plan = calls.plan_chunks(700, [], chunk_sec=300)
        assert plan == [(0.0, 300.0, False), (297.0, 303.0, True), (597.0, 103.0, True)]

    def test_pause_too_far_is_ignored(self):
        plan = calls.plan_chunks(650, [(200.0, 201.0)], chunk_sec=300)          # 200 с — дальше 30 с от 300
        assert plan[1][2] is True and plan[1][0] == 297.0

    def test_short_tail_not_separate(self):
        # 610 с: хвост 10 с не отдельным куском — два куска, второй до конца (с нахлёстом: пауз нет)
        assert calls.plan_chunks(610, [], chunk_sec=300) == [(0.0, 300.0, False), (297.0, 313.0, True)]
        assert len(calls.plan_chunks(330, [], chunk_sec=300)) == 1

    def test_45_minutes_cover_everything_without_gaps(self):
        sil = [(t - 0.3, t + 0.3) for t in range(17, 2700, 23)]  # пауза каждые 23 с
        for dur, silences in ((45 * 60, sil), (45 * 60, []), (2700.5, sil[:40]), (3 * 3600, [])):
            plan = calls.plan_chunks(dur, silences, chunk_sec=300)
            assert plan[0][0] == 0.0 and abs(plan[-1][0] + plan[-1][1] - dur) < 1e-6
            assert all(length <= 6 * 60 for _, length, _ in plan)       # ≤ 6 минут: текст влезает в ответ модели
            for (s1, l1, _), (s2, _, ov) in zip(plan, plan[1:]):
                assert (abs(s1 + l1 - s2 - calls.OVERLAP_SEC) < 1e-6) if ov else abs(s1 + l1 - s2) < 1e-6

    def test_parse_silences(self):
        err = ("[silencedetect @ 0x1] silence_start: 12.5\n[silencedetect @ 0x1] silence_end: 13.25 | "
               "silence_duration: 0.75\nsilence_start: 40\nsilence_end: 41 | silence_duration: 1\nsilence_start: 99")
        assert calls.parse_silences(err) == [(12.5, 13.25), (40.0, 41.0)]       # незакрытая в конце — не считаем


class TestJoinOverlap:
    def test_removes_repeated_words_at_seam(self):
        prev = "y entonces te comento que el servicio incluye quince presentac"
        nxt = "que el servicio incluye quince presentaciones en seis meses"
        assert calls.join_overlap(prev, nxt) == \
            "y entonces te comento que el servicio incluye quince presentaciones en seis meses"

    def test_garbled_edges_and_punctuation(self):
        # нахлёст 3 с ≈ 6–10 слов; края кусков обрезаны посреди слова («Ciud», «jo»)
        prev = "Me parece bien. Yo trabajo en Monterrey, pero viajo mucho a la Ciud"
        nxt = "jo en Monterrey, pero viajo mucho a la Ciudad de México."
        assert calls.join_overlap(prev, nxt) == "Me parece bien. Yo trabajo en Monterrey, pero viajo mucho a la Ciudad de México."

    def test_keeps_earlier_paragraphs(self):
        prev = "primer párrafo completo.\nsegundo párrafo y aquí empieza el nahlest uno dos"
        nxt = "empieza el nahlest uno dos tres cuatro"
        assert calls.join_overlap(prev, nxt) == \
            "primer párrafo completo.\nsegundo párrafo y aquí empieza el nahlest uno dos tres cuatro"

    def test_no_common_words_just_joins(self):
        assert calls.join_overlap("hola Anna", "how are you") == "hola Anna how are you"

    def test_old_repeat_far_from_seam_not_cut(self):
        prev = "sí claro sí claro " + " ".join(f"w{i}" for i in range(20)) + " final"
        nxt = "sí claro sí claro otra cosa"
        assert calls.join_overlap(prev, nxt).endswith("final sí claro sí claro otra cosa")


class TestFormats:
    @pytest.mark.parametrize("name,ct", [("call.m4a", ""), ("REC.MP3", None), ("zoom.mp4", "video/mp4"),
                                         ("x", "audio/mpeg"), ("meet.webm", "application/octet-stream"),
                                         ("wa.opus", ""), ("iphone.mov", "")])
    def test_supported(self, name, ct):
        assert calls.is_supported(name, ct)

    @pytest.mark.parametrize("name,ct", [("notes.txt", "text/plain"), ("photo.jpg", "image/jpeg"), ("", "")])
    def test_unsupported(self, name, ct):
        assert not calls.is_supported(name, ct)


# ───────────────────────── ffmpeg (моки) ─────────────────────────

class TestPrepareAudio:
    def test_converts_then_cuts_by_plan(self, tmp_path, monkeypatch):
        cmds = []

        def fake_run(cmd, timeout):
            cmds.append(cmd)
            Path(cmd[-1]).write_bytes(b"mp3")       # ffmpeg пишет выходной файл последним аргументом

        durations = iter([0.0, 700.0])              # исходник ffprobe не понял, mp3 — 700 с
        monkeypatch.setattr(calls, "_run", fake_run)
        monkeypatch.setattr(calls, "probe_duration", lambda p: next(durations))
        monkeypatch.setattr(calls, "detect_silences", lambda p, d=0: [(250.0, 251.0)])   # пауза у 4-й минуты
        monkeypatch.setattr(calls, "CHUNK_SEC", 240)

        dur, chunks = calls.prepare_audio(b"raw-audio", "llamada.m4a", tmp_path)

        assert dur == 700.0 and len(chunks) == 3
        assert [o for _, o in chunks] == [False, False, True]     # 1-й стык в паузе, 2-й ровно с нахлёстом
        convert = cmds[0]
        assert convert[convert.index("-ac") + 1] == "1"
        assert convert[convert.index("-ar") + 1] == "16000"
        assert convert[convert.index("-b:a") + 1] == "32k"
        assert "-vn" in convert
        cuts = cmds[1:]
        assert [c[c.index("-ss") + 1] for c in cuts] == ["0.000", "250.500", "487.500"]
        assert [c[c.index("-t") + 1] for c in cuts] == ["250.500", "240.000", "212.500"]
        # исходник и полный mp3 удалены, остались только куски
        assert sorted(p.name for p in tmp_path.iterdir()) == ["chunk000.mp3", "chunk001.mp3", "chunk002.mp3"]

    def test_rejects_longer_than_3_hours_before_converting(self, tmp_path, monkeypatch):
        run = MagicMock()
        monkeypatch.setattr(calls, "_run", run)
        monkeypatch.setattr(calls, "probe_duration", lambda p: 3 * 3600 + 120.0)
        with pytest.raises(calls.CallProcessingError, match="3 часов"):
            calls.prepare_audio(b"raw", "long.mp3", tmp_path)
        run.assert_not_called()

    def test_rejects_long_after_conversion(self, tmp_path, monkeypatch):
        monkeypatch.setattr(calls, "_run", lambda cmd, timeout: Path(cmd[-1]).write_bytes(b"x"))
        durations = iter([0.0, 3 * 3600 + 1.0])
        monkeypatch.setattr(calls, "probe_duration", lambda p: next(durations))
        with pytest.raises(calls.CallProcessingError, match="3 часов"):
            calls.prepare_audio(b"raw", "long.ogg", tmp_path)

    def test_no_audio(self, tmp_path, monkeypatch):
        monkeypatch.setattr(calls, "_run", lambda cmd, timeout: Path(cmd[-1]).write_bytes(b"x"))
        monkeypatch.setattr(calls, "probe_duration", lambda p: 0.0)
        with pytest.raises(calls.CallProcessingError, match="звука"):
            calls.prepare_audio(b"raw", "empty.wav", tmp_path)

    def test_weird_extension_not_used_in_path(self, tmp_path, monkeypatch):
        seen = []

        def fake_run(cmd, timeout):
            seen.append(cmd[cmd.index("-i") + 1])
            Path(cmd[-1]).write_bytes(b"x")
        monkeypatch.setattr(calls, "_run", fake_run)
        durations = iter([10.0, 10.0])
        monkeypatch.setattr(calls, "probe_duration", lambda p: next(durations))
        calls.prepare_audio(b"raw", "../../etc/passwd.m4a;rm -rf", tmp_path)
        assert Path(seen[0]).parent == tmp_path and Path(seen[0]).name == "input"

    def test_ffmpeg_missing_is_clear_error(self, monkeypatch):
        def boom(*a, **k):
            raise FileNotFoundError("ffmpeg")
        monkeypatch.setattr(calls.subprocess, "run", boom)
        with pytest.raises(calls.CallProcessingError, match="нет ffmpeg"):
            calls._run(["ffmpeg"], 10)


@pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
                    reason="ffmpeg не установлен локально")
def test_prepare_audio_real_ffmpeg(tmp_path):
    """Настоящий ffmpeg: 2 секунды синуса → один кусок mp3."""
    import subprocess
    wav = tmp_path / "sine.wav"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
                    str(wav)], check=True)
    work = tmp_path / "work"
    work.mkdir()
    dur, chunks = calls.prepare_audio(wav.read_bytes(), "sine.wav", work)
    assert 1.5 < dur < 2.5 and len(chunks) == 1 and chunks[0][0].stat().st_size > 0


# ───────────────────────── расшифровка ─────────────────────────

def _fake_client(responses: list, sent: list):
    class FakeClient:
        def __init__(self, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url, headers=None, files=None, data=None):
            sent.append({"url": url, "files": files, "data": data})
            status, body = responses.pop(0)
            return httpx.Response(status, json=body, request=httpx.Request("POST", url))
    return FakeClient


class TestTranscribe:
    async def test_no_forced_language_and_retry_on_500(self, tmp_path, monkeypatch):
        chunk = tmp_path / "chunk000.mp3"
        chunk.write_bytes(b"mp3")
        sent = []
        monkeypatch.setattr(calls.httpx, "AsyncClient",
                            _fake_client([(500, {"error": "x"}), (200, {"text": "  hola Anna  "})], sent))
        monkeypatch.setattr(calls, "_sleep", AsyncMock())
        text = await calls.transcribe_chunk(chunk)
        assert text == "hola Anna"
        assert len(sent) == 2
        # ни языка, ни подсказки: подсказка на живой записи давала выдуманную фразу и зацикливание (2026-11-27)
        assert sent[0]["data"] == {"model": settings.openai_whisper_model}
        assert sent[0]["files"]["file"][0] == "chunk000.mp3"

    async def test_looped_chunk_retried_with_other_model(self, tmp_path, monkeypatch):
        chunk = tmp_path / "c.mp3"
        chunk.write_bytes(b"mp3")
        loop = " ".join(["Kate Beckinsale también, se me hace muy bonita.", "Es todo una serie de Underworld.",
                         "Seguro has visto Underworld."] * 4)
        good = "Kate Beckinsale también, se me hace muy bonita. Es todo una serie de Underworld. ¿Alguien más? No."
        sent = []
        monkeypatch.setattr(calls.httpx, "AsyncClient", _fake_client([(200, {"text": loop}), (200, {"text": good})], sent))
        assert await calls.transcribe_chunk(chunk) == good
        assert [x["data"]["model"] for x in sent] == [settings.openai_whisper_model, calls.FALLBACK_TRANSCRIBE_MODEL]

    async def test_retry_failure_keeps_first_deduped(self, tmp_path, monkeypatch):
        chunk = tmp_path / "c.mp3"
        chunk.write_bytes(b"mp3")
        loop = " ".join(["Es todo una serie de Underworld.", "Seguro has visto Underworld."] * 4)
        monkeypatch.setattr(calls.httpx, "AsyncClient", _fake_client([(200, {"text": loop}), (400, {"error": "x"})], []))
        assert await calls.transcribe_chunk(chunk) == "Es todo una serie de Underworld. Seguro has visto Underworld."

    async def test_normal_chunk_single_request(self, tmp_path, monkeypatch):
        chunk = tmp_path / "c.mp3"
        chunk.write_bytes(b"mp3")
        text = ("Estudié en la Universidad Iberoamericana. Trabajé doce años en Nueva York. Me gusta el blues. "
                "Tengo dos hijos. Sí. Sí. Me clears my head, ¿sabes? Viajo mucho a Londres y a París.")
        sent = []
        monkeypatch.setattr(calls.httpx, "AsyncClient", _fake_client([(200, {"text": text})], sent))
        out = await calls.transcribe_chunk(chunk)
        assert len(sent) == 1 and "Sí. Me clears my head" in out and "me clears my head" in out.lower()

    def test_repeat_share_and_dedupe(self):
        assert calls.repeat_share("Hola. ¿Cómo estás?") == 0.0                       # мало фраз — не судим
        assert calls.dedupe_repeats("¿Diferencia de edad de los hijos? ¿Diferencia de edad de los hijos?") == \
            "¿Diferencia de edad de los hijos?"
        assert calls.dedupe_repeats("Sí, sí, sí. No. Sí, sí, sí.") == "Sí, sí, sí. No. Sí, sí, sí."   # живая речь

    async def test_quota_error_alerts_and_raises(self, tmp_path, monkeypatch):
        chunk = tmp_path / "c.mp3"
        chunk.write_bytes(b"mp3")
        sent = []
        monkeypatch.setattr(calls.httpx, "AsyncClient", _fake_client(
            [(429, {"error": {"code": "insufficient_quota"}})], sent))
        quota = AsyncMock()
        monkeypatch.setattr(escalation, "notify_openai_quota", quota)
        with pytest.raises(httpx.HTTPStatusError):
            await calls.transcribe_chunk(chunk)
        quota.assert_awaited_once()
        assert len(sent) == 1                       # «нет денег» не повторяем

    async def test_failed_chunk_cancels_the_rest(self, monkeypatch):
        finished = []

        async def fake(p):
            if p.stem == "c0":
                raise httpx.ConnectError("boom")
            await asyncio.sleep(0.2)
            finished.append(p.stem)
            return "x"
        monkeypatch.setattr(calls, "transcribe_chunk", fake)
        with pytest.raises(httpx.ConnectError):
            await calls.transcribe_chunks([Path("c0"), Path("c1"), Path("c2"), Path("c3")])
        await asyncio.sleep(0.3)
        assert finished == []                       # остальные куски отменены, а не дорасшифрованы

    async def test_chunks_in_order_and_seams(self, monkeypatch):
        async def fake(p):
            await asyncio.sleep(0.01 * (4 - int(p.stem[-1])))   # первый кусок отвечает последним
            return {"c0": "uno dos tres cuatro", "c1": "", "c2": "cinco seis siete ocho",
                    "c3": "seis siete ocho nueve diez"}[p.stem]
        monkeypatch.setattr(calls, "transcribe_chunk", fake)
        text = await calls.transcribe_chunks([(Path("c0"), False), (Path("c1"), False), (Path("c2"), False),
                                              (Path("c3"), True)])
        assert text == "uno dos tres cuatro\ncinco seis siete ocho nueve diez"   # пауза — абзац, нахлёст — без повтора


# ───────────────────────── разбор ─────────────────────────

class TestParseAnalysis:
    def test_valid_normalized(self):
        out = calls.parse_analysis(json.dumps(GOOD_ANALYSIS, ensure_ascii=False))
        assert out["important"] == ["семейные ценности"]          # мусор отброшен
        assert out["suggested_outcome"] == "thinking"
        assert out["follow_up"] == {"text": "позвонить", "in_days": 2}
        assert set(out) == {"brief", "goal", "about_him", "looking_for", "important", "questions", "price_talk",
                            "objections", "agreements", "promises", "warnings", "next_step",
                            "suggested_outcome", "follow_up"}

    def test_bad_json(self):
        with pytest.raises(ValueError, match="не JSON"):
            calls.parse_analysis("{brief: oops")

    def test_not_object(self):
        with pytest.raises(ValueError):
            calls.parse_analysis("[1, 2]")

    def test_missing_brief(self):
        with pytest.raises(ValueError, match="brief"):
            calls.parse_analysis(json.dumps({**GOOD_ANALYSIS, "brief": "  "}))

    def test_unknown_outcome(self):
        with pytest.raises(ValueError, match="suggested_outcome"):
            calls.parse_analysis(json.dumps({**GOOD_ANALYSIS, "suggested_outcome": "maybe"}))

    def test_list_field_not_list(self):
        with pytest.raises(ValueError):
            calls.parse_analysis(json.dumps({**GOOD_ANALYSIS, "objections": "цена"}))

    @pytest.mark.parametrize("fu", [None, {"text": "", "in_days": 2}, {"text": "x", "in_days": "2"},
                                    {"text": "x", "in_days": True}, {"text": "x", "in_days": -1}, "позвонить"])
    def test_bad_follow_up_becomes_null(self, fu):
        assert calls.parse_analysis(json.dumps({**GOOD_ANALYSIS, "follow_up": fu}))["follow_up"] is None

    async def test_analyze_uses_main_model_and_strict_schema(self, monkeypatch):
        post = AsyncMock(return_value=_chat_response(json.dumps(GOOD_ANALYSIS)))
        monkeypatch.setattr(ai, "_openai_post", post)
        cost = calls.Cost()
        out = await calls.analyze("hola, soy Luis", _lead(), "Аня", cost)
        payload = post.call_args.args[1]
        assert payload["model"] == settings.openai_chat_model
        assert payload["response_format"]["type"] == "json_schema"
        assert payload["response_format"]["json_schema"]["strict"] is True
        system = payload["messages"][0]["content"]
        low = system.lower()
        assert "не подписаны" in low and "ничего не придумывай" in low and "MatchMatch" in system
        assert "hola, soy Luis" in payload["messages"][1]["content"]
        assert out["brief"].startswith("Инженер") and cost.usd > 0


# ───────────────────────── process_call ─────────────────────────

@pytest.fixture
def pipeline(monkeypatch):
    """Моки конвейера: БД, ffmpeg (prepare_audio пишет файлы во временную папку), расшифровка, алерты."""
    st = {"workdirs": []}

    def fake_prepare(raw, filename, workdir):
        st["workdirs"].append(workdir)
        paths = []
        for i in range(3):
            p = workdir / f"chunk{i:03d}.mp3"
            p.write_bytes(b"audio")
            paths.append(p)
        return 2700.0, paths

    st["update"] = AsyncMock(return_value=_call_row())
    st["notify_ready"] = AsyncMock(return_value=1)
    st["notify_error"] = AsyncMock()
    st["add_amount"] = AsyncMock(return_value=1.0)
    st["post"] = AsyncMock(return_value=_chat_response(json.dumps(GOOD_ANALYSIS)))
    monkeypatch.setattr(db, "update_lead_call", st["update"])
    monkeypatch.setattr(db, "get_lead_call", AsyncMock(return_value=_call_row()))
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value=_lead()))
    monkeypatch.setattr(db, "add_daily_amount", st["add_amount"])
    monkeypatch.setattr(calls, "prepare_audio", fake_prepare)
    monkeypatch.setattr(calls, "transcribe_chunks", AsyncMock(return_value="hola\nsoy Luis\nadiós"))
    monkeypatch.setattr(ai, "_openai_post", st["post"])
    monkeypatch.setattr(escalation, "notify_call_analysis", st["notify_ready"])
    monkeypatch.setattr(escalation, "notify_error", st["notify_error"])
    return st


class TestProcessCall:
    async def test_happy_path(self, pipeline):
        await calls.process_call(7, b"raw-bytes", "call.m4a")

        first, last = pipeline["update"].await_args_list[0], pipeline["update"].await_args_list[-1]
        assert first.kwargs == {"status": "processing", "error": None}
        assert last.args == (7,)
        assert last.kwargs["status"] == "done" and last.kwargs["duration_sec"] == 2700
        assert last.kwargs["transcript"] == "hola\nsoy Luis\nadiós"
        assert last.kwargs["summary"]["suggested_outcome"] == "thinking"
        assert last.kwargs["error"] is None
        # алерт команде: имя, бриф, итог по-русски
        lead, brief, suggested = pipeline["notify_ready"].await_args.args
        assert lead["phone"] == PHONE and brief.startswith("Инженер") and suggested == "думает"
        pipeline["notify_error"].assert_not_awaited()
        # временная папка с аудио удалена
        assert pipeline["workdirs"] and not pipeline["workdirs"][0].exists()
        # расход: 45 мин × $0.006 + токены gpt-4.1 (10000 in × $2/M + 500 out × $8/M)
        name, usd = pipeline["add_amount"].await_args.args
        assert name == "crm_call_cost_usd"
        assert usd == pytest.approx(45 * 0.006 + 10000 * 2 / 1e6 + 500 * 8 / 1e6)

    async def test_bad_json_marks_failed_and_alerts(self, pipeline):
        pipeline["post"].return_value = _chat_response("{это не json")
        await calls.process_call(7, b"raw", "call.m4a")

        last = pipeline["update"].await_args_list[-1]
        assert last.kwargs["status"] == "failed"
        assert "разбор не получился" in last.kwargs["error"]
        where, text, phone = pipeline["notify_error"].await_args.args
        assert where == "calls.process" and "#7" in text and phone == PHONE
        pipeline["notify_ready"].assert_not_awaited()
        assert not pipeline["workdirs"][0].exists()
        # расшифровка уже стоила денег — расход записан
        assert pipeline["add_amount"].await_args.args[1] >= 45 * 0.006

    async def test_too_long_marks_failed_with_clear_reason(self, pipeline, monkeypatch):
        def too_long(raw, filename, workdir):
            pipeline["workdirs"].append(workdir)
            (workdir / "input.mp3").write_bytes(raw)
            raise calls.CallProcessingError("запись длиннее 3 часов (3.5 ч) — обрежь её и загрузи ещё раз")
        monkeypatch.setattr(calls, "prepare_audio", too_long)
        await calls.process_call(7, b"raw", "long.mp3")

        last = pipeline["update"].await_args_list[-1]
        assert last.kwargs["status"] == "failed" and "3 часов" in last.kwargs["error"]
        pipeline["notify_error"].assert_awaited_once()
        assert not pipeline["workdirs"][0].exists()
        pipeline["add_amount"].assert_not_awaited()           # ничего не потратили

    async def test_openai_down_marks_failed(self, pipeline, monkeypatch):
        monkeypatch.setattr(calls, "transcribe_chunks", AsyncMock(side_effect=httpx.ConnectError("boom")))
        await calls.process_call(7, b"raw", "call.m4a")
        last = pipeline["update"].await_args_list[-1]
        assert last.kwargs["status"] == "failed" and last.kwargs["error"] == "нет связи с OpenAI"
        assert not pipeline["workdirs"][0].exists()

    async def test_empty_transcript_fails(self, pipeline, monkeypatch):
        monkeypatch.setattr(calls, "transcribe_chunks", AsyncMock(return_value="   "))
        await calls.process_call(7, b"raw", "call.m4a")
        last = pipeline["update"].await_args_list[-1]
        assert last.kwargs["status"] == "failed" and "ни слова" in last.kwargs["error"]
        pipeline["post"].assert_not_awaited()

    async def test_db_failure_on_failed_status_does_not_raise(self, pipeline):
        pipeline["update"].side_effect = RuntimeError("db down")
        await calls.process_call(7, b"raw", "call.m4a")       # не бросает
        pipeline["notify_error"].assert_awaited_once()

    async def test_fail_orphaned(self, monkeypatch):
        monkeypatch.setattr(db, "is_ready", lambda: True)
        fail = AsyncMock(return_value=2)
        monkeypatch.setattr(db, "fail_orphaned_calls", fail)
        await calls.fail_orphaned()
        assert "перезапустился" in fail.await_args.args[0]

    async def test_fail_orphaned_db_error_alerts_not_raises(self, monkeypatch):
        monkeypatch.setattr(db, "is_ready", lambda: True)
        monkeypatch.setattr(db, "fail_orphaned_calls", AsyncMock(side_effect=RuntimeError("no table")))
        alert = AsyncMock()
        monkeypatch.setattr(escalation, "notify_error", alert)
        await calls.fail_orphaned()
        assert alert.await_args.args[0] == "calls.fail_orphaned"

    async def test_fail_orphaned_skipped_without_db(self, monkeypatch):
        monkeypatch.setattr(db, "is_ready", lambda: False)
        fail = AsyncMock()
        monkeypatch.setattr(db, "fail_orphaned_calls", fail)
        await calls.fail_orphaned()
        fail.assert_not_awaited()


# ───────────────────────── бриф ─────────────────────────

class TestBrief:
    async def test_no_data_no_model_call(self, monkeypatch):
        post = AsyncMock()
        monkeypatch.setattr(ai, "_openai_post", post)
        text = await calls.make_brief(_lead(), [], [], [])
        assert text.startswith("- ") and "нет" in text
        post.assert_not_awaited()

    async def test_context_and_plain_text(self, monkeypatch):
        post = AsyncMock(return_value=_chat_response("## Бриф\n- **Кто:** инженер, 40\n- Ищет: жену",
                                                     usage={"prompt_tokens": 3000, "completion_tokens": 200}))
        monkeypatch.setattr(ai, "_openai_post", post)
        add = AsyncMock(return_value=0.1)
        monkeypatch.setattr(db, "add_daily_amount", add)
        msgs = [
            {"sender": "lead", "text": "cuánto cuesta?", "created_at": datetime(2026, 11, 20, 18, tzinfo=UTC)},
            {"sender": "anna", "text": "desde 10,000 USD", "created_at": datetime(2026, 11, 20, 18, 1, tzinfo=UTC)},
            {"sender": "anna", "text": "te marco", "meta": {"manual": True, "by": "Рита"},
             "created_at": datetime(2026, 11, 20, 19, tzinfo=UTC)},
        ]
        notes = [{"text": "очень занят, звонить вечером", "created_at": datetime(2026, 11, 21, tzinfo=UTC)}]
        past = [_call_row(status="done", outcome="thinking",
                          summary={"brief": "Первый созвон", "objections": ["цена"], "agreements": []})]
        text = await calls.make_brief(_lead(marital_status="divorciado"), msgs, notes, past)

        assert text == "- Кто: инженер, 40\n- Ищет: жену"           # без заголовков и **
        payload = post.call_args.args[1]
        assert payload["model"] == calls.BRIEF_MODEL and "response_format" not in payload
        ctx = payload["messages"][1]["content"]
        assert "Возраст: 40" in ctx and "Профессия: ingeniero" in ctx and "divorciado" in ctx
        assert "Лид: cuánto cuesta?" in ctx and "Бот (Anna): desde 10,000 USD" in ctx
        assert "Рита (вручную): te marco" in ctx
        assert "очень занят" in ctx and "Первый созвон" in ctx and "Смущало: цена" in ctx
        assert add.await_args.args[0] == "crm_call_cost_usd" and add.await_args.args[1] > 0


# ───────────────────────── сериализация и стадии ─────────────────────────

class TestSerialization:
    def test_call_record_camel_case(self):
        from decimal import Decimal
        row = _call_row(status="done", duration_sec=2700, amount=Decimal("10000.50"), currency="USD",
                        outcome="bought", summary=calls.parse_analysis(json.dumps(GOOD_ANALYSIS)),
                        transcript="secret text")
        rec = calls.call_record(row)
        assert "transcript" not in rec
        assert rec["phone"] == PHONE and rec["durationSec"] == 2700 and rec["amount"] == 10000.5
        assert rec["summary"]["nextStep"] == "позвонить в пятницу"
        assert rec["summary"]["suggestedOutcome"] == "thinking"
        assert rec["summary"]["followUp"] == {"text": "позвонить", "inDays": 2}
        assert set(rec) == {"id", "phone", "callAt", "status", "durationSec", "summary", "error", "outcome",
                            "outcomeReason", "amount", "currency", "createdBy", "createdAt", "hasTranscript"}
        assert calls.call_record(row, with_transcript=True)["transcript"] == "secret text"

    def test_summary_none(self):
        assert calls.serialize_summary(None) is None
        assert calls.call_record(_call_row())["summary"] is None

    @pytest.mark.parametrize("outcome,interest,stage", [
        ("bought", "agency", "client_agency"), ("bought", "both", "client_agency"),
        ("bought", None, "client_agency"), ("bought", "event", "event_attended"),
        ("not_bought", "agency", "lost"), ("thinking", "agency", None),
        ("no_show", "event", None), ("rescheduled", None, None),
    ])
    def test_outcome_stage(self, outcome, interest, stage):
        assert calls.outcome_stage(outcome, interest) == stage


# ───────────────────────── алерт ─────────────────────────

class TestAlert:
    async def test_team_gets_alert(self, monkeypatch):
        sent = []

        async def fake(token, chat, text, markup=None):
            sent.append((chat, text, markup))
            return True
        monkeypatch.setattr(escalation, "_send_telegram", fake)
        monkeypatch.setattr(db, "bypass_phone_set", AsyncMock(return_value=frozenset()))
        monkeypatch.setattr(escalation, "alert_recipients", lambda p: ("111", "222"))
        n = await escalation.notify_call_analysis(_lead(whatsapp_name="Luis"), "Решил подумать.", "думает")
        assert n == 2 and [c for c, _, _ in sent] == ["111", "222"]
        text = sent[0][1]
        assert text == "📞 Разбор созвона готов: Luis\nРешил подумать.\nИтог по разбору: думает"
        assert sent[0][2]["inline_keyboard"][0][0]["callback_data"] == f"mb:card:{PHONE}"

    async def test_tester_only_dev_chat(self, monkeypatch):
        sent = []

        async def fake(token, chat, text, markup=None):
            sent.append(chat)
            return True
        monkeypatch.setattr(escalation, "_send_telegram", fake)
        monkeypatch.setattr(settings, "tg_alerts_chat_id", "999")
        monkeypatch.setattr(db, "bypass_phone_set", AsyncMock(return_value=frozenset({"tg_555"})))
        monkeypatch.setattr(escalation, "alert_recipients", lambda p: ("111", "222"))
        await escalation.notify_call_analysis({"phone": "tg_555", "name": "Test"}, "b", "купил")
        assert sent == ["999"]


# ───────────────────────── API: загрузка и список ─────────────────────────

class TestUpload:
    def _mocks(self, monkeypatch, lead=None, near=None):
        m = {
            "lead": AsyncMock(return_value=lead if lead is not None else _lead()),
            # строка рядом по времени — только если её статус среди запрошенных
            "near": AsyncMock(side_effect=lambda phone, at, statuses=None:
                              near if near and (statuses is None or near["status"] in statuses) else None),
            "create": AsyncMock(return_value=_call_row()),
            "update": AsyncMock(return_value=_call_row(id=3)),
            "start": MagicMock(),
        }
        monkeypatch.setattr(db, "get_lead_by_phone", m["lead"])
        monkeypatch.setattr(db, "find_call_near", m["near"])
        monkeypatch.setattr(db, "create_lead_call", m["create"])
        monkeypatch.setattr(db, "update_lead_call", m["update"])
        monkeypatch.setattr(crm_calls_api, "start_processing", m["start"])
        return m

    def test_202_and_background_started(self, client, monkeypatch):
        past = datetime.now(UTC) - timedelta(hours=2)
        m = self._mocks(monkeypatch, lead=_lead(videocall_at=past))
        r = client.post(f"/api/mini/lead/{PHONE}/calls/upload",
                        files={"file": ("llamada.m4a", b"audio-bytes", "audio/mp4")})
        assert r.status_code == 202
        call = r.json()["call"]
        assert call["id"] == 7 and call["status"] == "processing" and "transcript" not in call
        m["start"].assert_called_once_with(7, b"audio-bytes", "llamada.m4a")
        args, kwargs = m["create"].await_args
        assert args == (PHONE, past)                        # прошедший videocall_at лида
        assert kwargs == {"status": "processing", "created_by": "Аня"}
        assert m["near"].await_args.kwargs == {"statuses": ("none", "failed")}

    def test_call_at_form_field_naive_is_cdmx(self, client, monkeypatch):
        m = self._mocks(monkeypatch)
        r = client.post(f"/api/mini/lead/{PHONE}/calls/upload", data={"callAt": "2026-11-20T12:00"},
                        files={"file": ("x.mp3", b"a", "audio/mpeg")})
        assert r.status_code == 202
        at = m["create"].await_args.args[1]
        assert at == datetime(2026, 11, 20, 18, 0, tzinfo=UTC)

    def test_future_videocall_uses_now(self, client, monkeypatch):
        m = self._mocks(monkeypatch, lead=_lead(videocall_at=datetime.now(UTC) + timedelta(days=1)))
        client.post(f"/api/mini/lead/{PHONE}/calls/upload", files={"file": ("x.mp3", b"a", "audio/mpeg")})
        at = m["create"].await_args.args[1]
        assert abs((datetime.now(UTC) - at).total_seconds()) < 60

    def test_reuses_row_without_recording(self, client, monkeypatch):
        m = self._mocks(monkeypatch, near=_call_row(id=3, status="none", outcome="bought"))
        r = client.post(f"/api/mini/lead/{PHONE}/calls/upload", files={"file": ("x.ogg", b"a", "audio/ogg")})
        assert r.status_code == 202 and r.json()["call"]["id"] == 3
        m["create"].assert_not_awaited()
        assert m["update"].await_args.args == (3,)
        assert m["update"].await_args.kwargs == {"status": "processing", "error": None}
        m["start"].assert_called_once_with(3, b"a", "x.ogg")

    def test_already_processing_409(self, client, monkeypatch):
        m = self._mocks(monkeypatch, near=_call_row(id=3, status="processing"))
        r = client.post(f"/api/mini/lead/{PHONE}/calls/upload", files={"file": ("x.ogg", b"a", "audio/ogg")})
        assert r.status_code == 409
        m["start"].assert_not_called()
        m["create"].assert_not_awaited()
        m["update"].assert_not_awaited()

    def test_too_many_in_flight_429(self, client, monkeypatch):
        m = self._mocks(monkeypatch)
        monkeypatch.setattr(crm_calls_api, "_background", {object() for _ in range(crm_calls_api.MAX_IN_FLIGHT)})
        r = client.post(f"/api/mini/lead/{PHONE}/calls/upload", files={"file": ("x.ogg", b"a", "audio/ogg")})
        assert r.status_code == 429
        m["start"].assert_not_called()
        m["create"].assert_not_awaited()

    def test_too_big_413(self, client, monkeypatch):
        m = self._mocks(monkeypatch)
        monkeypatch.setattr(calls, "MAX_UPLOAD_BYTES", 10)
        r = client.post(f"/api/mini/lead/{PHONE}/calls/upload", files={"file": ("x.mp3", b"x" * 11, "audio/mpeg")})
        assert r.status_code == 413
        m["start"].assert_not_called()
        m["create"].assert_not_awaited()

    def test_empty_422(self, client, monkeypatch):
        m = self._mocks(monkeypatch)
        r = client.post(f"/api/mini/lead/{PHONE}/calls/upload", files={"file": ("x.mp3", b"", "audio/mpeg")})
        assert r.status_code == 422
        m["start"].assert_not_called()

    def test_unsupported_422(self, client, monkeypatch):
        m = self._mocks(monkeypatch)
        r = client.post(f"/api/mini/lead/{PHONE}/calls/upload",
                        files={"file": ("notes.txt", b"hello", "text/plain")})
        assert r.status_code == 422
        m["start"].assert_not_called()

    def test_bad_call_at_422(self, client, monkeypatch):
        self._mocks(monkeypatch)
        r = client.post(f"/api/mini/lead/{PHONE}/calls/upload", data={"callAt": "вчера"},
                        files={"file": ("x.mp3", b"a", "audio/mpeg")})
        assert r.status_code == 422

    def test_unknown_lead_404(self, client, monkeypatch):
        m = self._mocks(monkeypatch)
        m["lead"].return_value = None
        r = client.post("/api/mini/lead/wa_999/calls/upload", files={"file": ("x.mp3", b"a", "audio/mpeg")})
        assert r.status_code == 404


async def test_start_processing_keeps_reference_and_runs(monkeypatch):
    proc = AsyncMock()
    monkeypatch.setattr(calls, "process_call", proc)
    task = crm_calls_api.start_processing(5, b"raw", "a.mp3")
    assert task in crm_calls_api._background
    await task
    await asyncio.sleep(0)                      # done-callback
    proc.assert_awaited_once_with(5, b"raw", "a.mp3")
    assert task not in crm_calls_api._background


class TestCallsRead:
    def test_list_lead_calls(self, client, monkeypatch):
        monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value=_lead()))
        monkeypatch.setattr(db, "list_lead_calls", AsyncMock(return_value=[
            _call_row(id=2, status="done"), _call_row(id=1, status="failed", error="нет связи с OpenAI")]))
        r = client.get(f"/api/mini/lead/{PHONE}/calls")
        assert r.status_code == 200
        items = r.json()["calls"]
        assert [c["id"] for c in items] == [2, 1] and items[1]["error"] == "нет связи с OpenAI"
        assert all("transcript" not in c for c in items)

    def test_item_with_transcript(self, client, monkeypatch):
        get = AsyncMock(return_value=_call_row(status="done", transcript="hola"))
        monkeypatch.setattr(db, "get_lead_call", get)
        r = client.get("/api/mini/calls/item/7")
        assert r.status_code == 200 and r.json()["transcript"] == "hola"
        assert get.await_args.kwargs == {"with_transcript": True}

    def test_item_404(self, client, monkeypatch):
        monkeypatch.setattr(db, "get_lead_call", AsyncMock(return_value=None))
        assert client.get("/api/mini/calls/item/99").status_code == 404


# ───────────────────────── API: итог ─────────────────────────

class TestOutcome:
    def _mocks(self, monkeypatch, lead, near=None, existing=None):
        m = {
            "near": AsyncMock(return_value=near),
            "create": AsyncMock(side_effect=lambda phone, at, **kw: _call_row(id=11, call_at=at, status="none", **{
                k: v for k, v in kw.items() if k != "created_by"}, created_by=kw.get("created_by"))),
            "update": AsyncMock(side_effect=lambda cid, **kw: _call_row(id=cid, **kw)),
            "get": AsyncMock(return_value=existing),
            "stage": AsyncMock(return_value=True),
            "log": AsyncMock(),
        }
        monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value=lead))
        monkeypatch.setattr(db, "find_call_near", m["near"])
        monkeypatch.setattr(db, "create_lead_call", m["create"])
        monkeypatch.setattr(db, "update_lead_call", m["update"])
        monkeypatch.setattr(db, "get_lead_call", m["get"])
        monkeypatch.setattr(db, "set_funnel_stage", m["stage"])
        monkeypatch.setattr(db, "log_manager_action", m["log"])
        import deals
        m["deal"] = AsyncMock()
        monkeypatch.setattr(deals, "record_result_safe", m["deal"])
        return m

    @pytest.mark.parametrize("outcome,interest,stage", [
        ("bought", "agency", "client_agency"), ("bought", None, "client_agency"),
        ("bought", "event", "event_attended"), ("not_bought", "both", "lost"),
    ])
    def test_stage_mapping(self, client, monkeypatch, outcome, interest, stage):
        past = datetime.now(UTC) - timedelta(days=1)
        m = self._mocks(monkeypatch, _lead(interest=interest, videocall_at=past))
        r = client.post(f"/api/mini/lead/{PHONE}/calls/outcome",
                        json={"outcome": outcome, "reason": " дорого ", "amount": 10000, "currency": "usd"})
        assert r.status_code == 200
        call = r.json()["call"]
        assert call["outcome"] == outcome and call["outcomeReason"] == "дорого"
        assert call["amount"] == 10000.0 and call["currency"] == "USD"
        assert m["stage"].await_args.args == (PHONE, stage)
        assert m["stage"].await_args.kwargs["meta"]["source"] == "call_outcome"
        # новая строка на прошедший videocall_at, автор — кто отметил
        assert m["create"].await_args.args == (PHONE, past)
        assert m["create"].await_args.kwargs["created_by"] == "Аня"
        assert m["log"].await_args.args == (PHONE, "call_outcome", "@anya")

    @pytest.mark.parametrize("outcome", ["thinking", "no_show", "rescheduled"])
    def test_no_stage_change(self, client, monkeypatch, outcome):
        m = self._mocks(monkeypatch, _lead())
        r = client.post(f"/api/mini/lead/{PHONE}/calls/outcome", json={"outcome": outcome})
        assert r.status_code == 200
        m["stage"].assert_not_awaited()
        m["log"].assert_awaited_once()

    def test_updates_existing_near_row(self, client, monkeypatch):
        m = self._mocks(monkeypatch, _lead(), near=_call_row(id=4, status="done"))
        r = client.post(f"/api/mini/lead/{PHONE}/calls/outcome", json={"outcome": "thinking"})
        assert r.json()["call"]["id"] == 4
        m["create"].assert_not_awaited()

    def test_call_id(self, client, monkeypatch):
        m = self._mocks(monkeypatch, _lead(), existing=_call_row(id=9))
        r = client.post(f"/api/mini/lead/{PHONE}/calls/outcome", json={"outcome": "not_bought", "callId": 9})
        assert r.status_code == 200 and r.json()["call"]["id"] == 9
        assert m["update"].await_args.args == (9,)
        m["near"].assert_not_awaited()

    def test_call_id_of_other_lead_404(self, client, monkeypatch):
        m = self._mocks(monkeypatch, _lead(), existing=_call_row(id=9, lead_phone="wa_000"))
        r = client.post(f"/api/mini/lead/{PHONE}/calls/outcome", json={"outcome": "bought", "callId": 9})
        assert r.status_code == 404
        m["update"].assert_not_awaited()
        m["stage"].assert_not_awaited()

    @pytest.mark.parametrize("body", [{"outcome": "won"}, {"outcome": "bought", "amount": -5},
                                      {"outcome": "bought", "currency": "dollars"}])
    def test_validation_422(self, client, monkeypatch, body):
        self._mocks(monkeypatch, _lead())
        assert client.post(f"/api/mini/lead/{PHONE}/calls/outcome", json=body).status_code == 422

    def test_unknown_lead_404(self, client, monkeypatch):
        self._mocks(monkeypatch, None)
        assert client.post("/api/mini/lead/wa_1/calls/outcome", json={"outcome": "bought"}).status_code == 404


# ───────────────────────── API: бриф, ответственный ─────────────────────────

class TestBriefEndpoint:
    def _mocks(self, monkeypatch):
        monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value=_lead()))
        hist = AsyncMock(return_value=[{"sender": "lead", "text": "hola"}])
        monkeypatch.setattr(db, "get_conversation_history", hist)
        monkeypatch.setattr(db, "get_lead_notes", AsyncMock(return_value=[]))
        monkeypatch.setattr(db, "list_lead_calls", AsyncMock(side_effect=RuntimeError("no table")))
        return hist

    def test_ok(self, client, monkeypatch):
        hist = self._mocks(monkeypatch)
        brief = AsyncMock(return_value="- Кто: Luis")
        monkeypatch.setattr(calls, "make_brief", brief)
        r = client.post(f"/api/mini/lead/{PHONE}/brief")
        assert r.status_code == 200 and r.json() == {"text": "- Кто: Luis"}
        assert hist.await_args.kwargs == {"limit": 60}
        assert brief.await_args.args[3] == []                 # прошлые созвоны не прочитались — без них

    def test_model_failure_502_and_alert(self, client, monkeypatch):
        self._mocks(monkeypatch)
        monkeypatch.setattr(calls, "make_brief", AsyncMock(side_effect=httpx.ReadTimeout("slow")))
        alert = AsyncMock()
        monkeypatch.setattr(escalation, "notify_error", alert)
        r = client.post(f"/api/mini/lead/{PHONE}/brief")
        assert r.status_code == 502
        assert alert.await_args.args[0] == "crm_calls_api.call_brief"


class TestOwner:
    @pytest.mark.parametrize("owner", ["Аня", "Рита", None])
    def test_valid(self, client, monkeypatch, owner):
        monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value=_lead()))
        setter = AsyncMock(return_value=True)
        monkeypatch.setattr(db, "set_lead_owner", setter)
        monkeypatch.setattr(db, "log_manager_action", AsyncMock())
        r = client.put(f"/api/mini/lead/{PHONE}/owner", json={"owner": owner})
        assert r.status_code == 200 and r.json() == {"owner": owner}
        assert setter.await_args.args == (PHONE, owner)

    # Арина созвоны не ведёт — в «Кто ведёт» её нет (владелица 2026-11-27)
    @pytest.mark.parametrize("owner", ["Мила", "anya", "Вася", "Арина"])
    def test_unknown_name_422(self, client, monkeypatch, owner):
        setter = AsyncMock(return_value=True)
        monkeypatch.setattr(db, "set_lead_owner", setter)
        monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value=_lead()))
        assert client.put(f"/api/mini/lead/{PHONE}/owner", json={"owner": owner}).status_code == 422
        setter.assert_not_awaited()


# ───────────────────────── API: задачи ─────────────────────────

def _task_row(**kw):
    base = {"id": 1, "lead_phone": PHONE, "lead_name": "Luis", "title": "Перезвонить",
            "due_at": datetime(2026, 11, 27, 16, 0, tzinfo=UTC), "assignee": "Аня", "done_at": None,
            "source": "manual", "created_by": "Аня", "created_at": datetime(2026, 11, 26, 16, 0, tzinfo=UTC)}
    base.update(kw)
    return base


class TestTasks:
    def test_cdmx_day_bounds(self):
        # 27.11 03:00 UTC = 26.11 21:00 в Мехико → «сегодня» = 26.11 по Мехико
        start, end = crm_calls_api.cdmx_day_bounds(datetime(2026, 11, 27, 3, 0, tzinfo=UTC))
        assert start == datetime(2026, 11, 26, 6, 0, tzinfo=UTC)
        assert end == datetime(2026, 11, 27, 6, 0, tzinfo=UTC)
        # 27.11 07:00 UTC = 27.11 01:00 в Мехико → уже 27.11
        start, _ = crm_calls_api.cdmx_day_bounds(datetime(2026, 11, 27, 7, 0, tzinfo=UTC))
        assert start == datetime(2026, 11, 27, 6, 0, tzinfo=UTC)

    @pytest.mark.parametrize("view", ["today", "overdue", "upcoming", "done"])
    def test_views_pass_cdmx_bounds(self, client, monkeypatch, view):
        lst = AsyncMock(return_value=[_task_row()])
        monkeypatch.setattr(db, "list_tasks", lst)
        r = client.get(f"/api/mini/tasks?view={view}&assignee=Аня")
        assert r.status_code == 200
        item = r.json()["tasks"][0]
        assert item == {"id": 1, "phone": PHONE, "leadName": "Luis", "title": "Перезвонить",
                        "dueAt": "2026-11-27T16:00:00+00:00", "assignee": "Аня", "doneAt": None,
                        "createdAt": "2026-11-26T16:00:00+00:00"}
        args, kwargs = lst.await_args
        assert args[0] == view and kwargs == {"assignee": "Аня"}
        start, end = args[1], args[2]
        assert end - start == timedelta(days=1)
        assert start.astimezone(calls.CDMX).hour == 0
        assert start <= datetime.now(UTC) < end

    def test_bad_view_422(self, client, monkeypatch):
        monkeypatch.setattr(db, "list_tasks", AsyncMock())
        assert client.get("/api/mini/tasks?view=someday").status_code == 422

    def test_add_task_naive_due_is_cdmx(self, client, monkeypatch):
        monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value=_lead()))
        create = AsyncMock(return_value=_task_row(id=5))
        monkeypatch.setattr(db, "create_lead_task", create)
        r = client.post(f"/api/mini/lead/{PHONE}/tasks",
                        json={"title": "  Прислать договор ", "dueAt": "2026-11-27T10:00", "assignee": "Рита"})
        assert r.status_code == 200 and r.json()["task"]["id"] == 5
        args, kwargs = create.await_args
        assert args == (PHONE, "Прислать договор")
        assert kwargs["due_at"] == datetime(2026, 11, 27, 16, 0, tzinfo=UTC)
        assert kwargs["assignee"] == "Рита" and kwargs["created_by"] == "Аня" and kwargs["source"] == "manual"

    @pytest.mark.parametrize("body", [{"title": "  "}, {"title": "x", "assignee": "Мила"},
                                      {"title": "x", "dueAt": "завтра"}, {"title": "x" * 501}])
    def test_add_task_validation(self, client, monkeypatch, body):
        monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value=_lead()))
        create = AsyncMock()
        monkeypatch.setattr(db, "create_lead_task", create)
        assert client.post(f"/api/mini/lead/{PHONE}/tasks", json=body).status_code == 422
        create.assert_not_awaited()

    def test_add_task_unknown_lead_404(self, client, monkeypatch):
        monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value=None))
        monkeypatch.setattr(db, "create_lead_task", AsyncMock())
        assert client.post("/api/mini/lead/wa_1/tasks", json={"title": "x"}).status_code == 404

    def test_done_and_delete(self, client, monkeypatch):
        monkeypatch.setattr(db, "complete_task", AsyncMock(return_value=_task_row(
            done_at=datetime(2026, 11, 26, 20, tzinfo=UTC))))
        r = client.post("/api/mini/tasks/1/done")
        assert r.status_code == 200 and r.json()["task"]["doneAt"].startswith("2026-11-26T20")
        monkeypatch.setattr(db, "delete_task", AsyncMock(return_value=True))
        assert client.delete("/api/mini/tasks/1").json() == {"deleted": 1}

    def test_done_and_delete_404(self, client, monkeypatch):
        monkeypatch.setattr(db, "complete_task", AsyncMock(return_value=None))
        monkeypatch.setattr(db, "delete_task", AsyncMock(return_value=False))
        assert client.post("/api/mini/tasks/1/done").status_code == 404
        assert client.delete("/api/mini/tasks/1").status_code == 404


# ───────────────────────── mini_api: Созвоны, карточка, таймлайн ─────────────────────────

class TestCallsScreen:
    def _upcoming(self):
        return [{"phone": "wa_1", "name": "Ana", "funnel_stage": "videocall_set",
                 "videocall_at": datetime(2026, 11, 27, 17, tzinfo=UTC), "videocall_assignee": "Рита",
                 "photo_received": True}]

    def test_upcoming_and_awaiting(self, client, monkeypatch):
        monkeypatch.setattr(db, "list_upcoming_calls", AsyncMock(return_value=self._upcoming()))
        awaiting = AsyncMock(return_value=[
            {"phone": "wa_2", "whatsapp_name": "Beto", "funnel_stage": "videocall_set",
             "videocall_at": datetime(2026, 11, 24, 17, tzinfo=UTC), "videocall_assignee": "Аня",
             "call_id": 12, "recording_status": "done"},
            {"phone": "wa_3", "name": "Carlos", "videocall_at": datetime(2026, 11, 23, 17, tzinfo=UTC),
             "call_id": None, "recording_status": None},
        ])
        monkeypatch.setattr(db, "list_calls_awaiting_outcome", awaiting)
        d = client.get("/api/mini/calls").json()
        assert d["upcoming"][0]["phone"] == "wa_1" and d["upcoming"][0]["assignee"] == "Рита"
        assert "callId" not in d["upcoming"][0]
        assert d["calls"] == d["upcoming"]                      # старое имя поля — для текущего фронта
        a = d["awaitingOutcome"]
        assert [(i["phone"], i["callId"], i["recordingStatus"]) for i in a] == [
            ("wa_2", 12, "done"), ("wa_3", None, None)]
        assert a[0]["name"] == "Beto" and a[0]["at"].startswith("2026-11-24")
        assert awaiting.await_args.kwargs == {"days": 14}

    def test_awaiting_failure_does_not_break_upcoming(self, client, monkeypatch):
        monkeypatch.setattr(db, "list_upcoming_calls", AsyncMock(return_value=self._upcoming()))
        monkeypatch.setattr(db, "list_calls_awaiting_outcome", AsyncMock(side_effect=RuntimeError("no table")))
        alert = AsyncMock()
        monkeypatch.setattr(escalation, "notify_error", alert)
        r = client.get("/api/mini/calls")
        assert r.status_code == 200 and r.json()["awaitingOutcome"] == [] and len(r.json()["upcoming"]) == 1
        assert alert.await_args.args[0] == "mini_api.calls_awaiting_outcome"


class TestLeadCard:
    def _mocks(self, monkeypatch, lead, has_outcome=False, open_tasks=0):
        monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value=lead))
        monkeypatch.setattr(db, "get_whitelist_entry", AsyncMock(return_value=None))
        monkeypatch.setattr(db, "get_lead_photos", AsyncMock(return_value=[]))
        monkeypatch.setattr(db, "last_message_direction", AsyncMock(return_value="inbound"))
        has = AsyncMock(return_value=has_outcome)
        monkeypatch.setattr(db, "has_call_outcome_near", has)
        monkeypatch.setattr(db, "count_open_tasks", AsyncMock(return_value=open_tasks))
        return has

    def test_pending_outcome_and_owner(self, client, monkeypatch):
        past = datetime.now(UTC) - timedelta(days=2)
        has = self._mocks(monkeypatch, _lead(videocall_at=past, extra_data={"owner": "Рита"}), open_tasks=3)
        d = client.get(f"/api/mini/lead/{PHONE}").json()
        assert d["owner"] == "Рита" and d["pendingOutcome"] is True and d["openTasks"] == 3
        assert has.await_args.args == (PHONE, past)

    def test_outcome_recorded_not_pending(self, client, monkeypatch):
        self._mocks(monkeypatch, _lead(videocall_at=datetime.now(UTC) - timedelta(days=2)), has_outcome=True)
        d = client.get(f"/api/mini/lead/{PHONE}").json()
        assert d["pendingOutcome"] is False and d["owner"] is None and d["openTasks"] == 0

    @pytest.mark.parametrize("delta", [timedelta(days=1), -timedelta(days=15), None])
    def test_future_old_or_no_call_not_pending(self, client, monkeypatch, delta):
        at = datetime.now(UTC) + delta if delta is not None else None
        has = self._mocks(monkeypatch, _lead(videocall_at=at))
        assert client.get(f"/api/mini/lead/{PHONE}").json()["pendingOutcome"] is False
        has.assert_not_awaited()

    def test_extras_failure_does_not_break_card(self, client, monkeypatch):
        self._mocks(monkeypatch, _lead(videocall_at=datetime.now(UTC) - timedelta(hours=3)))
        monkeypatch.setattr(db, "has_call_outcome_near", AsyncMock(side_effect=RuntimeError("no table")))
        monkeypatch.setattr(db, "count_open_tasks", AsyncMock(side_effect=RuntimeError("no table")))
        monkeypatch.setattr(escalation, "notify_error", AsyncMock())
        r = client.get(f"/api/mini/lead/{PHONE}")
        assert r.status_code == 200
        # не прочитали (например, миграция 009 ещё не накатана) → флаг не показываем, карточка открывается
        assert r.json()["pendingOutcome"] is False and r.json()["openTasks"] == 0


class TestTimeline:
    def _dt(self, minute):
        return datetime(2026, 11, 25, 17, minute, tzinfo=UTC)

    def test_calls_and_tasks_merged_by_time(self):
        msgs = [{"id": 1, "sender": "lead", "direction": "inbound", "text": "hola", "created_at": self._dt(0)}]
        call = _call_row(id=7, call_at=self._dt(10), status="done", duration_sec=2700, outcome="thinking",
                         outcome_reason="думает", transcript="SECRET",
                         summary=calls.parse_analysis(json.dumps(GOOD_ANALYSIS)))
        task = _task_row(id=4, created_at=self._dt(20), due_at=self._dt(59))
        tl = mini_api._serialize_timeline(msgs, [], [], [], [call], [task])
        assert [i["kind"] for i in tl] == ["message", "call", "task"]
        c = tl[1]
        assert c["id"] == "call7" and c["callId"] == 7 and c["createdAt"] == self._dt(10).isoformat()
        assert c["status"] == "done" and c["durationSec"] == 2700 and c["outcome"] == "thinking"
        assert c["outcomeReason"] == "думает" and c["createdBy"] == "Аня"
        assert c["summary"]["nextStep"] == "позвонить в пятницу" and "transcript" not in c
        t = tl[2]
        assert t == {"kind": "task", "id": "task4", "taskId": 4, "createdAt": self._dt(20).isoformat(),
                     "title": "Перезвонить", "dueAt": self._dt(59).isoformat(), "doneAt": None, "assignee": "Аня"}

    def test_old_signature_still_works(self):
        assert mini_api._serialize_timeline([], [], [], []) == []

    def test_history_endpoint_includes_calls_and_tasks(self, client, monkeypatch):
        monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value=_lead()))
        monkeypatch.setattr(db, "get_conversation_history", AsyncMock(return_value=[]))
        monkeypatch.setattr(db, "get_funnel_events", AsyncMock(return_value=[]))
        monkeypatch.setattr(db, "get_manager_actions", AsyncMock(return_value=[]))
        monkeypatch.setattr(db, "get_lead_notes", AsyncMock(return_value=[]))
        lc = AsyncMock(return_value=[_call_row(call_at=self._dt(5))])
        lt = AsyncMock(return_value=[_task_row(created_at=self._dt(1))])
        monkeypatch.setattr(db, "list_lead_calls", lc)
        monkeypatch.setattr(db, "list_lead_tasks", lt)
        tl = client.get(f"/api/mini/lead/{PHONE}/history").json()["timeline"]
        assert [i["kind"] for i in tl] == ["task", "call"]
        assert lc.await_args.args == (PHONE,) and lt.await_args.args == (PHONE,)


# ───────────────────────── шаг 7: «что дальше» вместе с итогом (2026-11-27) ─────────────────────────

class TestOutcomeFollowUp:
    _mocks = TestOutcome._mocks

    def _task(self, monkeypatch):
        mk = AsyncMock(side_effect=lambda phone, title, **kw: _task_row(title=title, assignee=kw.get("assignee"),
                                                                        due_at=kw.get("due_at"), source=kw.get("source")))
        monkeypatch.setattr(db, "create_lead_task", mk)
        return mk

    def test_task_on_call_assignee(self, client, monkeypatch):
        self._mocks(monkeypatch, _lead(extra_data={"videocall_assignee": "Рита", "owner": "Аня"}))
        mk = self._task(monkeypatch)
        r = client.post(f"/api/mini/lead/{PHONE}/calls/outcome", json={
            "outcome": "thinking", "task": {"title": " Узнать, что решил ", "dueAt": "2026-11-30T18:00:00"}})
        assert r.status_code == 200, r.text
        assert mk.await_args.args == (PHONE, "Узнать, что решил")
        kw = mk.await_args.kwargs
        assert kw["assignee"] == "Рита" and kw["source"] == "call" and kw["created_by"] == "Аня"
        assert kw["due_at"].isoformat().startswith("2026-11-30T18:00:00")    # без пояса — Мехико
        assert r.json()["task"]["title"] == "Узнать, что решил"

    def test_task_falls_back_to_owner_and_skips_unknown(self, client, monkeypatch):
        self._mocks(monkeypatch, _lead(extra_data={"videocall_assignee": "Мила", "owner": "Аня"}))
        mk = self._task(monkeypatch)
        client.post(f"/api/mini/lead/{PHONE}/calls/outcome", json={"outcome": "no_show", "task": {"title": "Перенести"}})
        assert mk.await_args.kwargs["assignee"] == "Аня"      # Милы в команде больше нет → кто ведёт лида

    def test_without_task_nothing_created(self, client, monkeypatch):
        self._mocks(monkeypatch, _lead())
        mk = self._task(monkeypatch)
        r = client.post(f"/api/mini/lead/{PHONE}/calls/outcome", json={"outcome": "bought"})
        assert r.status_code == 200 and r.json()["task"] is None
        mk.assert_not_awaited()

    @pytest.mark.parametrize("task", [{"title": "  "}, {"title": "x", "dueAt": "вчера"}, {"title": "x", "assignee": "Арина"}])
    def test_bad_task_422_before_writes(self, client, monkeypatch, task):
        m = self._mocks(monkeypatch, _lead())
        mk = self._task(monkeypatch)
        r = client.post(f"/api/mini/lead/{PHONE}/calls/outcome", json={"outcome": "thinking", "task": task})
        assert r.status_code == 422
        mk.assert_not_awaited()
        m["create"].assert_not_awaited()
        m["update"].assert_not_awaited()


def test_follow_up_task_failure_keeps_outcome(client, monkeypatch):
    """Задача не создалась — итог уже сохранён: 200, taskFailed, техалерт (ревью 2026-11-27)."""
    TestOutcome._mocks(None, monkeypatch, _lead())
    monkeypatch.setattr(db, "create_lead_task", AsyncMock(side_effect=RuntimeError("db down")))
    alert = AsyncMock()
    import escalation
    monkeypatch.setattr(escalation, "notify_error", alert)
    r = client.post(f"/api/mini/lead/{PHONE}/calls/outcome", json={"outcome": "thinking", "task": {"title": "Узнать"}})
    assert r.status_code == 200
    assert r.json()["task"] is None and r.json()["taskFailed"] is True
    assert alert.await_args.args[0] == "crm_calls_api.follow_up_task"


def test_outcome_bought_product_overrides_interest(client, monkeypatch):
    """Лид с интересом «ивент» купил подбор — клиент агентства и сделка «подбор» (2026-11-27)."""
    m = TestOutcome._mocks(None, monkeypatch, _lead(interest="event"))
    r = client.post(f"/api/mini/lead/{PHONE}/calls/outcome", json={"outcome": "bought", "amount": 10000, "product": "agency"})
    assert r.status_code == 200
    assert m["stage"].await_args.args == (PHONE, "client_agency")
    assert m["deal"].await_args.kwargs["product"] == "agency" and m["deal"].await_args.kwargs["result"] == "won"
    assert client.post(f"/api/mini/lead/{PHONE}/calls/outcome", json={"outcome": "bought", "product": "vip"}).status_code == 422


# ───────────────────────── разбор: обрезка ответа, расшифровка сохраняется до разбора (ревью 2026-11-27) ─────────

class TestAnalysisRobustness:
    async def test_truncated_answer_is_clear_error(self, monkeypatch):
        resp = httpx.Response(200, json={"choices": [{"finish_reason": "length", "message": {"content": '{"brief": "x'}}],
                                         "usage": {}}, request=httpx.Request("POST", "https://x"))
        monkeypatch.setattr(calls.ai, "_openai_post", AsyncMock(return_value=resp))
        with pytest.raises(calls.CallProcessingError, match="не поместился"):
            await calls.analyze("texto largo", {"name": "Juan"}, "Аня", calls.Cost())

    async def test_transcript_saved_before_analysis_fails(self, monkeypatch, tmp_path):
        upd = AsyncMock(return_value={})
        monkeypatch.setattr(db, "update_lead_call", upd)
        monkeypatch.setattr(db, "get_lead_call", AsyncMock(return_value={"lead_phone": PHONE, "created_by": "Аня"}))
        monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value={"phone": PHONE}))
        monkeypatch.setattr(calls, "prepare_audio", lambda raw, fn, wd: (600.0, [(tmp_path / "c0.mp3", False)]))
        monkeypatch.setattr(calls, "transcribe_chunks", AsyncMock(return_value="hola, soy Carlos"))
        monkeypatch.setattr(calls, "analyze", AsyncMock(side_effect=calls.CallProcessingError("разбор не поместился")))
        monkeypatch.setattr(calls, "record_cost", AsyncMock())
        err = AsyncMock(); monkeypatch.setattr(escalation, "notify_error", err)
        await calls.process_call(7, b"raw", "x.m4a")
        kw = [c.kwargs for c in upd.await_args_list]
        assert {"duration_sec": 600, "transcript": "hola, soy Carlos"} in kw          # текст сохранён
        assert kw[-1]["status"] == "failed" and "не поместился" in kw[-1]["error"]
        err.assert_awaited_once()

    def test_analysis_prompt_wants_all_details(self):
        assert "ВСЁ важное" in calls.ANALYSIS_PROMPT and calls.ANALYSIS_MAX_TOKENS >= 8000
        props = calls.ANALYSIS_SCHEMA["properties"]
        assert set(calls.ANALYSIS_SCHEMA["required"]) == set(props)                  # strict: все поля обязательны
        for k in ("about_him", "looking_for", "questions", "price_talk", "promises", "warnings"):
            assert k in props
