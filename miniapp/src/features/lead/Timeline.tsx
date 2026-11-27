import { Milestone, UserCog, Bot, Ban, RotateCcw, Star, StarOff, ListTodo, BadgeCheck, Camera } from "lucide-react";
import { CallItemCard } from "./CallItemCard";
import { formatDay } from "@/lib/format";
import { locale, tr, useLang } from "@/lib/i18n";
import { actionText, stageChangeText } from "@/lib/timeline";
import type { LeadPhoto, TimelineAction, TimelineItem } from "@/lib/types";
import { MessageBubble } from "./MessageBubble";
import { PhotoMessageBubble } from "./PhotoMessageBubble";
import { SystemRow } from "./SystemRow";
import { NoteCard } from "./NoteCard";

const ACTION_ICON: Record<TimelineAction, typeof Bot> = {
  takeover: UserCog,
  release: Bot,
  stop: Ban,
  resume: RotateCcw,
  client_add: Star,
  client_remove: StarOff,
  red_ok: BadgeCheck,
  red_foto: Camera,
};

// Плейсхолдер, который normalize.py кладёт в messages.text за входящее фото (нужен
// AI как лёгкий текстовый маркер истории) — лиду/Ане это не должно быть видно как есть.
const PHOTO_PLACEHOLDER = "[photo received]";

function isPhotoPlaceholder(item: TimelineItem): boolean {
  return item.kind === "message" && item.direction === "inbound" && item.text === PHOTO_PLACEHOLDER;
}

// Единый таймлайн: сообщения, смены стадий, действия и заметки в одном потоке
// по времени (старое сверху, новое снизу — как в мессенджере), с разбивкой по дням.
// photos сопоставляются с "[photo received]"-заглушками ПОЗИЦИОННО, по порядку —
// у messages/lead_photos нет общего id, но обе стороны пишутся в том же порядке,
// в котором лид прислал фото (см. main._process_photos).
export function Timeline({ items, photos, phone }: { items: TimelineItem[]; photos: LeadPhoto[]; phone: string }) {
  useLang(); // подписи строк считаются в lib (tr) — перерисовка при смене языка
  const photoQueue = [...photos].sort((a, b) => (a.receivedAt || "").localeCompare(b.receivedAt || ""));
  let photoIdx = 0;
  let lastDay = "";
  const taskTitles = new Set(items.filter((i) => i.kind === "task").map((i) => (i as Extract<TimelineItem, { kind: "task" }>).title.trim()));
  return (
    <div className="space-y-2">
      {items.map((item) => {
        const day = formatDay(item.createdAt);
        const showDay = day !== lastDay;
        lastDay = day;
        const photo = isPhotoPlaceholder(item) ? photoQueue[photoIdx++] : undefined;
        return (
          <div key={`${item.kind}-${item.id}`} className="space-y-2">
            {showDay && (
              <div className="flex justify-center py-1">
                <span className="px-2 text-[12px] font-medium text-muted">
                  {day}
                </span>
              </div>
            )}
            {renderItem(item, phone, photo, taskTitles)}
          </div>
        );
      })}
    </div>
  );
}

function renderItem(item: TimelineItem, phone: string, photo?: LeadPhoto, taskTitles?: Set<string>) {
  switch (item.kind) {
    case "message":
      if (photo) return <PhotoMessageBubble photo={photo} createdAt={item.createdAt} />;
      return <MessageBubble sender={item.sender} author={item.author} direction={item.direction} text={item.text} createdAt={item.createdAt} status={item.status} />;
    case "stage":
      return <SystemRow icon={<Milestone size={12} />} text={stageChangeText(item.fromStage, item.toStage)} createdAt={item.createdAt} />;
    case "action": {
      const Icon = ACTION_ICON[item.action];
      return <SystemRow icon={<Icon size={12} />} text={actionText(item.action)} createdAt={item.createdAt} />;
    }
    case "note":
      return <NoteCard text={item.text} createdAt={item.createdAt} />;
    case "call":
      return <CallItemCard item={item} phone={phone}
                           hasTask={!!item.summary?.followUp && !!taskTitles?.has(item.summary.followUp.text.trim())} />;
    case "task":
      return (
        <SystemRow icon={<ListTodo size={12} />} createdAt={item.createdAt}
                   text={`${tr(item.doneAt ? "tl.taskDone" : "tl.task", { title: item.title })}${item.dueAt && !item.doneAt
                     ? tr("tl.taskDue", { date: new Date(item.dueAt).toLocaleDateString(locale(), { day: "numeric", month: "short" }) }) : ""}`} />
      );
  }
}
