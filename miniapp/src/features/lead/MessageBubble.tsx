import { Bot, Clock, AlertCircle } from "lucide-react";
import { cn } from "@/lib/cn";
import { formatClock } from "@/lib/format";
import { useT } from "@/lib/i18n";
import { messageAuthor } from "@/lib/timeline";
import type { MessageSender, MessageStatus } from "@/lib/types";

interface Props {
  sender: MessageSender;
  direction: "inbound" | "outbound";
  text: string;
  createdAt: string;
  status?: MessageStatus;
  author?: string | null;
}

// Пузырь сообщения. Лид слева (белый), бот справа светло-бирюзовым, человек из команды справа сплошным teal:
// кто написал, видно по цвету, а не только по мелкой подписи (дизайн-ревью 2026-11-27).
// Подпись исходящего: «Бот» (авто) или кто из команды писал — см. messageAuthor.
// status (ручная отправка): sending — часы, failed — «не отправлено».
export function MessageBubble({ sender, direction, text, createdAt, status, author: who }: Props) {
  const t = useT();
  const outbound = direction === "outbound";
  const author = messageAuthor(sender, who);
  const isBot = sender === "anna";
  const failed = status === "failed";
  return (
    <div className={cn("flex", outbound ? "justify-end" : "justify-start")}>
      <div
        className={cn(
          "max-w-[80%] rounded-2xl px-3 py-2 text-[15px] leading-snug shadow-soft",
          outbound
            ? failed
              ? "rounded-br-md border border-danger/40 bg-danger-bg text-ink"
              : isBot
                ? "rounded-br-md border border-primary/20 bg-primary/10 text-ink"
                : "rounded-br-md bg-primary text-on-primary"
            : "rounded-bl-md border border-line bg-surface text-ink",
        )}
      >
        {outbound && author && (
          <span className={cn(
            "mb-0.5 flex items-center gap-1 text-[12px] font-semibold",
            failed ? "text-danger" : isBot ? "text-primary" : "opacity-80",
          )}>
            {isBot && <Bot size={12} />}
            {author}
          </span>
        )}
        <span className="whitespace-pre-wrap break-words">{text}</span>
        <span
          className={cn(
            "mt-0.5 flex items-center justify-end gap-1 text-[11px] tabnums",
            failed ? "text-danger" : outbound && !isBot ? "text-on-primary/70" : "text-muted",
          )}
        >
          {status === "sending" && <Clock size={10} />}
          {failed && <><AlertCircle size={10} /> {t("msg.notSent")}</>}
          {formatClock(createdAt)}
        </span>
      </div>
    </div>
  );
}
