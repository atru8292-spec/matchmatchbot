import type { ReactNode } from "react";

interface Props {
  icon?: ReactNode; // устарело: иконку в кружке не рисуем (шаблонный вид), параметр оставлен для совместимости
  title: string;
  description?: string;
  action?: ReactNode;
}

// Пустое состояние: одна короткая фраза и, если есть, действие. Без иконки в кружке и без
// пояснений очевидного (решение владелицы 2026-11-26: «без нейросетевых приписок»).
export function EmptyState({ title, description, action }: Props) {
  return (
    <div className="flex flex-col items-center gap-3 px-6 py-12 text-center">
      <p className="text-[15px] text-muted">{title}</p>
      {description && <p className="max-w-xs text-sm text-muted">{description}</p>}
      {action}
    </div>
  );
}
