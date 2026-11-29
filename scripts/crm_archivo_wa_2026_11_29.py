"""Старые лиды WhatsApp → раздел CRM «Старые клиенты» (владелица 2026-11-29: «из лидов их убери и просто в
отдельную вкладку старые клиенты»). Пометка extra_data.crm_oculto = 'archivo_wa' (схема не меняется).

Кого: лиды WhatsApp (wa_…), созданные до запуска бота в Telegram (2026-11-27 18:53 UTC), не тестовые. Не трогаем
тех, у кого живое дело: открытая сделка, звонок впереди или незакрытая задача — они остаются в рабочих списках.
В отчетах архив остается (история октября-ноября), поиск и подсказка дублей его находят.

    venv/bin/python -m scripts.crm_archivo_wa_2026_11_29                  # сухой прогон: сколько и примеры
    venv/bin/python -m scripts.crm_archivo_wa_2026_11_29 --force          # записать (бэкап номеров в docs/backups)
    venv/bin/python -m scripts.crm_archivo_wa_2026_11_29 --revert --force # вернуть всех из архива в рабочие
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, ".")

import db  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
CORTE = "2026-11-27T18:53:00+00:00"          # запуск бота в Telegram (bot_live_since)

CANDIDATOS = (
    "SELECT l.phone, COALESCE(l.name, l.whatsapp_name) AS name, l.funnel_stage, l.created_at FROM leads l "
    "WHERE l.phone LIKE 'wa\\_%' AND l.created_at < $1::timestamptz "
    "AND COALESCE(l.extra_data->>'crm_oculto', '') = '' "
    "AND NOT EXISTS (SELECT 1 FROM deals d WHERE d.lead_phone = l.phone "
    "  AND d.status = ANY('{open,proposal,contract,deferred}'::text[])) "
    "AND NOT (l.videocall_at IS NOT NULL AND l.videocall_at > now()) "
    "AND NOT EXISTS (SELECT 1 FROM lead_tasks t WHERE t.lead_phone = l.phone AND t.done_at IS NULL) "
    "ORDER BY l.created_at")


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true", help="записать (без флага — сухой прогон)")
    ap.add_argument("--revert", action="store_true", help="вернуть всех из «Старых клиентов» в рабочие списки")
    args = ap.parse_args()
    await db.init_pool()
    try:
        await db.sync_test_flags()                  # сначала тестовые: им своя пометка, в архив они не идут
        pool = db._get_pool()
        if args.revert:
            n = await pool.fetchval("SELECT count(*) FROM leads WHERE extra_data->>'crm_oculto' = $1",
                                    db.CRM_OCULTO_ARCHIVO)
            print(f"В «Старых клиентах» сейчас: {n}")
            if not args.force:
                print("Сухой прогон: ничего не записано. Для записи: --revert --force")
                return 0
            r = await pool.execute("UPDATE leads SET extra_data = extra_data - 'crm_oculto', updated_at = now() "
                                   "WHERE extra_data->>'crm_oculto' = $1", db.CRM_OCULTO_ARCHIVO)
            print("Вернула в рабочие:", r)
            return 0
        rows = await pool.fetch(CANDIDATOS, datetime.fromisoformat(CORTE))
        quedan = await pool.fetchval(
            "SELECT count(*) FROM leads l WHERE l.phone LIKE 'wa\\_%' AND l.created_at < $1::timestamptz "
            "AND COALESCE(l.extra_data->>'crm_oculto', '') = ''", datetime.fromisoformat(CORTE)) - len(rows)
        print(f"В «Старые клиенты»: {len(rows)}; старых WhatsApp с живым делом (остаются в работе): {quedan}")
        for r in rows[:5]:
            print("  пример:", r["phone"], r["name"], r["funnel_stage"], r["created_at"].date())
        if not args.force:
            print("Сухой прогон: ничего не записано. Для записи: --force")
            return 0
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        backup = ROOT / "docs" / "backups" / f"crm_archivo_wa_{stamp}.json"
        backup.parent.mkdir(parents=True, exist_ok=True)
        backup.write_text(json.dumps([r["phone"] for r in rows], ensure_ascii=False))
        print("Бэкап номеров:", backup)
        r = await pool.execute(
            "UPDATE leads SET extra_data = jsonb_set(COALESCE(extra_data, '{}'::jsonb), '{crm_oculto}', to_jsonb($2::text)), "
            "updated_at = now() WHERE phone = ANY($1::text[]) AND COALESCE(extra_data->>'crm_oculto', '') = ''",
            [x["phone"] for x in rows], db.CRM_OCULTO_ARCHIVO)
        print("Записано:", r)
        return 0
    finally:
        await db.close_pool()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
