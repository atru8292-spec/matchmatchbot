"""Факты базы знаний под ивент 9 декабря в Канкуне (решения владелицы 2026-11-26).

Ивент в Канкуне анонсируем всем, не только тем, кто там живёт. Если лид не в Канкуне или не
может поехать — следующий ивент в январе в CDMX. Про девушек город не называем.

Меняются contenido_es и valid_to четырёх фактов (поиск идёт по cuando_usar — эмбеддинги не
пересчитываются). valid_to = день ивента: если откат 10 декабря забудут, бот просто перестанет
подавать эти факты, а не будет говорить «el próximo es en Cancún» после ивента.
Запись — только если текущее состояние ровно то, что ожидаем; проверка и запись в одной
транзакции (SELECT … FOR UPDATE). Перед записью — бэкап строк в docs/backups/. Кэш знаний
живёт 60 с — рестарт не нужен.

10 декабря (после ивента) — откат к текстам про CDMX, прежним valid_to и updated_by: --revert.

venv/bin/python -m scripts.patch_event_cancun_2026_12               # сухой прогон
venv/bin/python -m scripts.patch_event_cancun_2026_12 --force       # запись
venv/bin/python -m scripts.patch_event_cancun_2026_12 --revert      # сухой прогон отката
venv/bin/python -m scripts.patch_event_cancun_2026_12 --revert --force
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path

sys.path.insert(0, ".")

import db

ROOT = Path(__file__).resolve().parent.parent
UPDATED_BY = "patch_event_cancun_2026_12"
EVENT_DAY = date(2026, 12, 9)

# Состояние записи: (contenido_es, valid_to, updated_by).
# CDMX — как в проде 2026-11-26 (сверено), CANCUN — после патча.
FACTS = {
    "event_city": (
        ("Por ahora los eventos son en Ciudad de México.", None, None),
        # 2026-11-26 (владелица): звать всех, где бы ни жил — «они же могут прилететь»
        ("El próximo evento es en Cancún y pueden venir de cualquier ciudad. Si el cliente no puede ir, "
         "el siguiente evento es en enero en CDMX.", EVENT_DAY, UPDATED_BY),
    ),
    "event_frequency": (
        ("Hacemos eventos aproximadamente una vez al mes en CDMX.", None, None),
        ("Hacemos eventos aproximadamente una vez al mes. El próximo es en Cancún y en enero "
         "volvemos a CDMX.", EVENT_DAY, UPDATED_BY),
    ),
    "event_women_location": (
        ("Las mujeres que vienen al evento viven en la Ciudad de México o cerca.", None, None),
        # город/страну девушек не называем (не подтверждено владелицей)
        ("Las mujeres que vienen al evento son eslavas, solteras y buscan una relación seria.",
         EVENT_DAY, UPDATED_BY),
    ),
    "event_women_profile": (
        # в проде запись была привязана к ивенту 18.11 и истекла (valid_to)
        ("Las mujeres son eslavas, educadas, viven en CDMX y buscan una relación seria.",
         date(2026, 11, 18), None),
        ("Las mujeres son eslavas, educadas y buscan una relación seria.", EVENT_DAY, UPDATED_BY),
    ),
}


# Её факты ивента, привязанные к ивенту 18.11 (valid_to 2026-11-18): они почти всегда одни и те же
# («оно всегда одно и то же почти», владелица 2026-11-26) — делаем постоянными (valid_to = NULL),
# текст не трогаем; дата/место/час/ссылка — из настроек. --revert их НЕ возвращает (и январю нужны).
# Не продлеваем: маски/дресс-код (event_halloween, event_costume_optional), «30-й ивент»
# (event_number_30), срок предпродажи (event_presale_until).
NOV_18 = date(2026, 11, 18)
RENEW = (
    "greeting_event", "event_what", "event_name", "event_same_intention", "event_men_profile",
    "event_buy_online", "event_pay_onsite", "event_price", "event_location", "event_arrive_late",
    "event_how_to_buy", "event_date_time", "event_single_confirmation", "policy_exact_address_repeat",
    "event_includes", "event_attendees", "event_end_time",
)


def _same(cur: tuple, want: tuple) -> bool:
    """Совпадение текста и valid_to (updated_by не сравниваем: его могли не трогать)."""
    return (cur[0] or "").strip() == want[0] and cur[1] == want[1]


def plan(current: dict[str, tuple], revert: bool) -> tuple[dict[str, tuple], list[str]]:
    """Чистая функция: {id: новое состояние} и ошибки. Уже применённое — пропуск, не ошибка."""
    changes, errors = {}, []
    for fid, (cdmx, cancun) in FACTS.items():
        old, new = (cancun, cdmx) if revert else (cdmx, cancun)
        cur = current.get(fid)
        if cur is None:
            errors.append(f"{fid}: записи нет")
        elif _same(cur, new):
            continue
        elif not _same(cur, old):
            errors.append(f"{fid}: состояние не то, что ожидали: {(cur[0] or '')[:80]!r}, "
                          f"valid_to={cur[1]}")
        else:
            changes[fid] = new
    if revert:
        return changes, errors          # постоянные факты остаются постоянными
    for rid in RENEW:
        # только срок (навсегда): текст и updated_by — как есть
        cur = current.get(rid)
        if cur is None:
            errors.append(f"{rid}: записи нет")
        elif cur[1] is None:
            continue
        elif cur[1] != NOV_18:
            errors.append(f"{rid}: valid_to={cur[1]}, ожидали {NOV_18}")
        else:
            changes[rid] = (cur[0], None, cur[2])
    return changes, errors


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true", help="записать (без флага — сухой прогон)")
    ap.add_argument("--revert", action="store_true", help="вернуть тексты про CDMX")
    args = ap.parse_args()
    write_cmd = "--revert --force" if args.revert else "--force"

    await db.init_pool()
    pool = db._get_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            rows = await conn.fetch(
                "SELECT id, contenido_es, valid_to, updated_by, updated_at FROM knowledge "
                "WHERE id = ANY($1::text[]) FOR UPDATE", list(FACTS) + list(RENEW))
            current = {r["id"]: (r["contenido_es"], r["valid_to"], r["updated_by"]) for r in rows}
            changes, errors = plan(current, args.revert)
            for e in errors:
                print("ОШИБКА:", e)
            if errors:
                print("Ничего не записано.")
                return 1
            if not changes:
                print("Уже применено — менять нечего.")
                return 0
            for fid, new in changes.items():
                if fid in RENEW:
                    print(f"{fid}: valid_to {current[fid][1]} → {new[1]} (текст как есть)")
                    continue
                print(f"{fid}:\n  было:   {current[fid][0]} (valid_to={current[fid][1]})\n"
                      f"  станет: {new[0]} (valid_to={new[1]})")
            if not args.force:
                print(f"Сухой прогон: ничего не записано. Для записи: {write_cmd}")
                return 0
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            kind = "revert" if args.revert else "apply"
            backup = ROOT / "docs" / "backups" / f"knowledge_event_cancun_{kind}_before_{stamp}.json"
            backup.parent.mkdir(parents=True, exist_ok=True)
            backup.write_text(json.dumps(
                [{k: str(v) if v is not None else None for k, v in dict(r).items()} for r in rows],
                ensure_ascii=False, indent=1))
            print("Бэкап:", backup)
            for fid, (text, valid_to, updated_by) in changes.items():
                status = await conn.execute(
                    "UPDATE knowledge SET contenido_es = $2, valid_to = $3, updated_by = $4, "
                    "updated_at = now() WHERE id = $1", fid, text, valid_to, updated_by)
                if status != "UPDATE 1":
                    raise RuntimeError(f"{fid}: {status} — откатываю транзакцию")
    print(f"Записано: {len(changes)}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
