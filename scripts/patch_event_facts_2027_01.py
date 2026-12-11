"""Факты ивента 13 января 2027 (Арина 2026-12-11, «да»): оплата переводом или в OXXO/Walmart по QR, потом чек;
покупка после звонка с Ритой; билет по почте не приходит; дресс-код со страницы ивента (камиса из льна и брюки);
маскарад 18 ноября выключен (event_halloween дописывался к рассказу об ивенте сам, ai_conversation 2683).

Источник: https://www.rusaencdmx.com/13-de-enero-2027. Банковских реквизитов в тексты НЕ кладем (CLAUDE.md).
cuando_usar не меняем — эмбеддинги остаются верными. Запись только если поля в базе совпадают с «было»; одна
транзакция, FOR UPDATE; бэкап в docs/backups/. --revert возвращает прежнее.

    venv/bin/python -m scripts.patch_event_facts_2027_01                  # сухой прогон
    venv/bin/python -m scripts.patch_event_facts_2027_01 --force          # запись
    venv/bin/python -m scripts.patch_event_facts_2027_01 --revert --force # откат
"""
import argparse
import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, ".")

import db  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
FIELDS = ("contenido_es", "como_responder", "activo")

# id → поле → [было, станет]
CAMBIOS = {
    "event_buy_online": {
        "contenido_es": [
            "El boleto se compra en línea, en la página del evento.",
            "El pago es por transferencia bancaria o en OXXO o Walmart con código QR, y después nos mandas tu comprobante. Primero platicamos en una llamada corta y luego te paso los datos."
        ],
        "como_responder": [
            "Úsalo cuando el lead pregunta cómo comprar y todavía no toca el enlace (falta nombre, estado civil o foto); junto con la pregunta pendiente.",
            "Úsalo cuando el lead pregunta cómo comprar o cómo se paga y todavía no toca el enlace (falta nombre, estado civil o foto); junto con la pregunta pendiente. No des datos bancarios."
        ]
    },
    "event_pay_onsite": {
        "contenido_es": [
            "El pago no se puede hacer en el evento: el registro y el pago se hacen antes en la página del boleto, y el boleto te llega a tu correo.",
            "El pago no se puede hacer en el evento: se hace antes, por transferencia bancaria o en OXXO o Walmart con código QR, y después nos mandas tu comprobante."
        ],
        "como_responder": [
            "Directo, en 1 o 2 frases cortas, y el link del boleto. Otros métodos (transferencia, depósito, Oxxo, a meses) los ve Anna.",
            "Directo, en 1 o 2 frases cortas. Si ya tuvo la llamada o pide los datos, dale el link del evento: ahí están los datos para pagar. Otros métodos (efectivo, a meses) los ve Anna."
        ]
    },
    "event_bought": {
        "contenido_es": [
            "Gracias por reservar tu lugar. ¿Ya te llegó el boleto por correo? Si no lo ves, revisa tu carpeta de spam y promociones.",
            "¡Gracias por reservar tu lugar! Si ya hiciste el pago, mándanos tu comprobante por aquí, por favor."
        ]
    },
    "event_email_missing": {
        "contenido_es": [
            "Revisa tu carpeta de spam y promociones. Si llenaste todos los campos obligatorios, debió llegarte; si no, vuelve a entrar a la página y revisa que no quede ningún campo vacío.",
            "Con la transferencia no llega boleto por correo: con tu comprobante confirmamos tu lugar. Mándamelo por aquí, por favor."
        ],
        "como_responder": [
            "Si después de revisar sigue sin llegar: falta_dato (Anna lo revisa).",
            "Si ya mandó el comprobante y pregunta por la confirmación: falta_dato (Anna lo revisa)."
        ]
    },
    "event_how_to_buy": {
        "contenido_es": [
            "Puedes comprar tu boleto aquí: [event_link]\n\nEl pago se hace en la página y ahí mismo ves fotos de eventos pasados y todos los detalles.",
            "Aquí están todos los detalles del evento y los datos para el pago: [event_link]\n\nPuedes pagar por transferencia o en OXXO o Walmart con código QR, y después nos mandas tu comprobante por aquí."
        ]
    },
    "event_costume_optional": {
        "contenido_es": [
            "Ven con un esmoquin elegante o traje, nosotros te damos una máscara elegante. Todos los invitados llevarán máscara.",
            "Ven con una camisa de lino y pantalones elegantes."
        ],
        "como_responder": [
            "Solo si pregunta por la ropa, la máscara o el disfraz. Con tus palabras, corto: esmoquin elegante o traje; la máscara elegante se la damos nosotros; todos llevan máscara. Nada de disfraces de Halloween.",
            "Solo si pregunta por la ropa, la máscara o el disfraz. Con tus palabras, corto: camisa de lino y pantalones elegantes. No hace falta máscara ni disfraz."
        ]
    },
    "event_halloween": {
        "activo": [
            True,
            False
        ]
    }
}


def plan(current: dict, revert: bool) -> tuple[dict, list[str]]:
    """Чистая функция: ({id: {поле: значение}}, ошибки). Уже применённое — пропуск."""
    changes, errors = {}, []
    for rid, campos in CAMBIOS.items():
        cur = current.get(rid)
        if cur is None:
            errors.append(f"{rid}: записи нет")
            continue
        for f, (old, new) in campos.items():
            src, dst = (new, old) if revert else (old, new)
            if cur.get(f) == dst:
                continue
            if cur.get(f) != src:
                errors.append(f"{rid}.{f}: в базе не то, что ожидали: {cur.get(f)!r}")
                continue
            changes.setdefault(rid, {})[f] = dst
    return changes, errors


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--revert", action="store_true")
    args = ap.parse_args()
    await db.init_pool()
    try:
        async with db._get_pool().acquire() as conn:
            async with conn.transaction():
                rows = await conn.fetch("SELECT id, contenido_es, como_responder, activo FROM knowledge "
                                        "WHERE id = ANY($1::text[]) FOR UPDATE", list(CAMBIOS))
                current = {r["id"]: dict(r) for r in rows}
                changes, errors = plan(current, args.revert)
                for e in errors:
                    print("ОШИБКА:", e)
                if errors:
                    print("Ничего не записано.")
                    return 1
                if not changes:
                    print("Уже применено — менять нечего.")
                    return 0
                for rid, campos in changes.items():
                    for f, v in campos.items():
                        print(f"{rid}.{f}: {current[rid][f]!r}\n    → {v!r}")
                if not args.force:
                    print("Сухой прогон: ничего не записано. Для записи: --force")
                    return 0
                stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                backup = ROOT / "docs" / "backups" / f"event_facts_before_{stamp}.json"
                backup.parent.mkdir(parents=True, exist_ok=True)
                backup.write_text(json.dumps(current, ensure_ascii=False, indent=1, default=str))
                print("Бэкап:", backup)
                for rid, campos in changes.items():
                    for f, v in campos.items():
                        assert f in FIELDS
                        await conn.execute(f"UPDATE knowledge SET {f} = $2, updated_at = now() WHERE id = $1", rid, v)
                print("Записано.")
                return 0
    finally:
        await db.close_pool()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
