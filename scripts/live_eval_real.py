"""Живой прогон агента на диалогах настоящих лидов (задача владелицы 2026-10-29). Только по разрешению владелицы.

Лида играет gpt-4.1-mini по его реальным сообщениям и манере (private/real_questions_2026-10-26/raw_dialogs_anon.json),
до EVAL_TURNS сообщений лида; первое сообщение — настоящее. Бот — настоящий код агента (agency_mode='model', gpt-4.1)
в харнессе тестов: БД, календарь, WhatsApp и Telegram — заглушки, наружу ничего не уходит.

Бюджет: EVAL_MAX_USD (по токенам, с учётом кэша промпта), стоп при EVAL_STOP_USD; на первом 429 (и любой ошибке API) —
стоп без повторов. Ключ OpenAI — только из окружения процесса:
    OPENAI_API_KEY="$(ssh root@SERVER 'grep -E "^OPENAI_API_KEY=" /opt/matchmatch-bot/.env | cut -d= -f2-')" \\
        EVAL_OUT=private/live_eval/r1.jsonl EVAL_SPENT=0 venv/bin/python -m scripts.live_eval_real
EVAL_SPENT — уже потрачено в прошлых кругах (общий лимит).
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, ".")

from _pytest.monkeypatch import MonkeyPatch  # noqa: E402

import ai  # noqa: E402
import ai_conversation as rag  # noqa: E402
import knowledge  # noqa: E402
from config import settings  # noqa: E402
from tests import agenda_stub  # noqa: E402
from tests.test_agencia_modelo_2026_10_26 import VENTANAS  # noqa: E402
from tests.test_rag_e2e import SETTINGS, Dialog, all_text  # noqa: E402

RAW = Path("private/real_questions_2026-10-26/raw_dialogs_anon.json")
LEADS = [x.strip() for x in os.environ.get("EVAL_LEADS", "L001,L003,L015,L016,L019,L021,L028,L034,L035,L039").split(",")]
TURNS = int(os.environ.get("EVAL_TURNS", 6))
MAX_USD = float(os.environ.get("EVAL_MAX_USD", 3.0))
STOP_USD = float(os.environ.get("EVAL_STOP_USD", 2.5))
SPENT_BEFORE = float(os.environ.get("EVAL_SPENT", 0))
OUT = Path(os.environ.get("EVAL_OUT", "private/live_eval/run.jsonl"))
SIM_MODEL = "gpt-4.1-mini"
AJUSTES = {**SETTINGS, **VENTANAS, "agency_mode": os.environ.get("EVAL_MODE", "model"),
           "event_theme_phrase": "Esta vez es una noche de máscaras 🎭"}
# EVAL_FIJO — диалог дословно, без симулятора: {"prefijo": [[кто, текст], …], "mensajes": [текст или "[FOTO]", …]}
FIJO = os.environ.get("EVAL_FIJO")
# EVAL_FIJOS — несколько таких диалогов по очереди (сценарии, один ход с готовой историей): {"casos": [{"id": …, …}]}
FIJOS = os.environ.get("EVAL_FIJOS")
STATE = {"usd": 0.0, "stopped": None, "calls": 0, "por_modelo": {}, "timeouts": 0}
REAL_POST = ai._openai_post
REAL_EMBED = rag._embed_batch
REAL_CHAT = rag._chat

SIM_SYSTEM = """Eres un cliente real que escribe por WhatsApp a Anna, de una agencia de matchmaking en CDMX (busca pareja
con mujeres de Rusia, Ucrania y Bielorrusia; también hace eventos de solteros). Imitas a UN cliente concreto: su manera
de escribir (ortografía, faltas, longitud, emojis, mayúsculas), sus temas y su actitud.
Te doy sus mensajes reales en orden y sus datos. Escribe SOLO el siguiente mensaje del cliente, contestando a lo que Anna
acaba de escribir y siguiendo sus mensajes reales en lo posible: puedes cambiar el orden o adaptarlos si Anna contestó
distinto, pero no inventes temas que él no tocó. Si Anna le pide datos (soltero, edad, a qué se dedica) y él los tiene,
dalos a su manera. Si Anna le pide fotos y en la realidad las mandó (o tiene foto), contesta exactamente "[FOTO]".
Si Anna le propone una hora para una llamada, acepta o pide otra a su manera. Si le pide nombre completo y correo, da un
nombre inventado y "cliente@ejemplo.com". Sustituye [NOMBRE] por un nombre común y [CIUDAD] por una ciudad de México.
Nunca escribas en inglés. Tú eres SOLO el cliente: nunca escribas lo que diría Anna. Si Anna no contestó, escribe lo que
el cliente escribiría al no recibir respuesta. Mensajes cortos como los suyos reales.
JSON: {"mensaje": "...", "fin": false}. "fin": true si este cliente ya no escribiría más."""


class Stop(Exception):
    pass


def _precio(model: str, usage: dict) -> float:
    p = rag.PRICES.get(model, rag.PRICES["gpt-4.1"])
    tin = int(usage.get("prompt_tokens") or 0)
    cached = int((usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0)
    return ((tin - cached) * p["in"] + cached * p["cached"] + int(usage.get("completion_tokens") or 0) * p["out"]) / 1e6


async def post(url, body, *a, **kw):
    """Все вызовы OpenAI (агент, интерес, эмбеддинги, лид) — через счётчик; лимит и первая ошибка — стоп."""
    if STATE["stopped"]:
        raise Stop(STATE["stopped"])
    if SPENT_BEFORE + STATE["usd"] + 0.02 > STOP_USD:
        STATE["stopped"] = f"бюджет: дошли до ${STOP_USD}"
        raise Stop(STATE["stopped"])
    kw["max_retries"] = 0
    for intento in (1, 2):
        try:
            r = await REAL_POST(url, body, *a, **kw)
            break
        except Exception as e:
            # стоп — на 429 (и отказе ключа); таймаут — один повтор вызова (2026-11-02), дальше — как в проде
            if re.search(r"429|rate|401|403|quota", repr(e), re.IGNORECASE):
                STATE["stopped"] = f"ошибка API: {rag.motivo_tecnico(e)}"
                raise Stop(STATE["stopped"]) from None
            if intento == 1 and re.search(r"timeout|timed out", repr(e), re.IGNORECASE):
                STATE["timeouts"] += 1
                continue
            raise
    if getattr(r, "status_code", 200) >= 400:
        STATE["stopped"] = f"ошибка API: HTTP {r.status_code}"
        raise Stop(STATE["stopped"])
    usage = (r.json() or {}).get("usage") or {}
    modelo = body.get("model") or "gpt-4.1"
    STATE["usd"] += _precio(modelo, usage)
    STATE["por_modelo"][modelo] = STATE["por_modelo"].get(modelo, 0.0) + _precio(modelo, usage)
    STATE["calls"] += 1
    return r


async def sim_lead(lead: dict, conv: list[dict]) -> dict:
    reales = [m["t"] for m in lead["conv"] if m["w"] == "lead"]
    datos = {k: lead.get(k) for k in ("age", "is_single", "profession", "photo_received", "interest")}
    user = {"mensajes_reales_del_cliente": reales, "datos_del_cliente": datos,
            "conversacion_hasta_ahora": [{"quien": "cliente" if w == "lead" else "anna", "texto": t} for w, t in conv]}
    body = rag.chat_payload(SIM_MODEL, SIM_SYSTEM, json.dumps(user, ensure_ascii=False), 200, 0.7)
    r = await ai._openai_post("https://api.openai.com/v1/chat/completions", body, timeout=60)
    return json.loads(r.json()["choices"][0]["message"]["content"])


async def correr(lead: dict, fh, fijo: dict | None = None) -> None:
    mp = MonkeyPatch()
    # fijo["lead"] — данные лида на начало (продолжение переписки с середины)
    d = Dialog(mp, lead={"whatsapp_name": "", **({"interest": "agency"} if fijo else {}), **((fijo or {}).get("lead") or {})},
               settings=AJUSTES)
    for w, x in (fijo or {}).get("prefijo") or []:
        d._add(w, x)
    agenda_stub.Calendario(mp, d.lead, now=agenda_stub.NOW)
    mp.setattr(rag, "_embed_batch", REAL_EMBED)      # харнесс подменяет — здесь настоящие (через счётчик)
    mp.setattr(rag, "_chat", REAL_CHAT)

    async def _sin_pausa(*a, **k):
        return None
    mp.setattr(rag, "_sleep", _sin_pausa)             # после стопа — без пауз повторов
    conv: list[tuple[str, str]] = []
    cola = list((fijo or {}).get("mensajes") or [])
    texto = cola.pop(0) if fijo else next(m["t"] for m in lead["conv"] if m["w"] == "lead")
    try:
        for n in range(TURNS if not fijo else 40):
            # «[FOTO] Aquí te mando…» — фото и текст в одном сообщении (как фото с подписью)
            foto = "[FOTO]" in texto or texto.strip() == "[photo received]"
            resto = texto.replace("[FOTO]", " ").replace("[photo received]", " ").strip()
            usd0 = STATE["usd"]
            pm0 = dict(STATE["por_modelo"])
            r = await (d.say(resto, photo=True) if foto else d.say(texto))
            import agente
            bot = [agente.render(b, AJUSTES) or b for b in all_text(r)]     # токены [event_*] — как подставит sender
            conv.append(("lead", ("[foto] " + resto).strip() if foto else texto))
            conv += [("anna", b) for b in bot]
            meta = r.get("rag_meta") or {}
            fila = {"lead": lead["lead"], "n": n + 1, "cliente": ("[foto] " + resto).strip() if foto else texto, "bot": bot,
                    "action": r.get("action"), "silent_reason": r.get("silent_reason"),
                    "sin_respuesta": r.get("sin_respuesta"), "fuentes": meta.get("fuentes"),
                    "notas": meta.get("notas"), "agenda": (r.get("agenda") or {}).get("paso"),
                    "usd_turno": round(STATE["usd"] - usd0, 4),
                    "usd_por_modelo": {k: round(v - pm0.get(k, 0.0), 5) for k, v in STATE["por_modelo"].items()
                                       if v - pm0.get(k, 0.0) > 0},
                    "revisiones": meta.get("revisiones"), "reescrituras": meta.get("reescrituras"),
                    "problemas": meta.get("problemas")}
            fh.write(json.dumps(fila, ensure_ascii=False) + "\n")
            fh.flush()
            print(f"{lead['lead']} #{n + 1} {fila['cliente'][:60]!r} → {bot}", file=sys.stderr)
            if fijo:
                if not cola:
                    break
                texto = cola.pop(0)
                continue
            if n + 1 >= TURNS:
                break
            sig = await sim_lead(lead, conv)
            if sig.get("fin") or not str(sig.get("mensaje") or "").strip():
                break
            texto = str(sig["mensaje"]).strip()
    except Stop:
        fh.write(json.dumps({"lead": lead["lead"], "stop": STATE["stopped"]}, ensure_ascii=False) + "\n")
    finally:
        mp.undo()


async def main() -> int:
    if not settings.openai_api_key:
        print("нет OPENAI_API_KEY в окружении", file=sys.stderr)
        return 2
    leads = {x["lead"]: x for x in json.loads(RAW.read_text(encoding="utf-8"))["leads"]}
    extra = os.environ.get("EVAL_EXTRA")         # доп. диалоги в том же формате (переписка владелицы, не в git)
    if extra:
        leads.update({x["lead"]: x for x in json.loads(Path(extra).read_text(encoding="utf-8"))["leads"]})
    OUT.parent.mkdir(parents=True, exist_ok=True)
    ai._openai_post = post
    knowledge._seed_embeddings.clear()
    with OUT.open("w", encoding="utf-8") as fh:
        if FIJO:
            await correr({"lead": "FIJO", "conv": []}, fh, json.loads(Path(FIJO).read_text(encoding="utf-8")))
        for caso in (json.loads(Path(FIJOS).read_text(encoding="utf-8"))["casos"] if FIJOS else []):
            if STATE["stopped"]:
                break
            await correr({"lead": caso["id"], "conv": []}, fh, caso)
        for lid in ([] if FIJO or FIJOS else LEADS):
            if STATE["stopped"]:
                break
            await correr(leads[lid], fh)
        fh.write(json.dumps({"total_usd": round(STATE["usd"], 4), "calls": STATE["calls"],
                             "timeouts": STATE["timeouts"], "stopped": STATE["stopped"]}) + "\n")
    print(json.dumps({"usd": round(STATE["usd"], 4), "calls": STATE["calls"], "stopped": STATE["stopped"]}),
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
