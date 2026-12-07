// Типы данных мини-CRM. Совпадают с camelCase-ответами /api/mini/* (см. mini_api.py).

export type FunnelStage =
  | "new" | "qualifying" | "photo_pending" | "qualified" | "pitched" | "videocall_set"
  | "client_agency" | "event_attended"
  | "rejected" | "lost" | "nurture";

export type LeadMode = "auto" | "manual";
export type MessageDirection = "inbound" | "outbound";
export type MessageSender = "lead" | "anna" | "manager";

export interface Lead {
  phone: string;
  name: string | null;
  whatsappName: string | null;
  funnelStage: FunnelStage;
  funnelStageLabel: string;
  mode: LeadMode;
  interest: string | null;
  age: number | null;
  profession: string | null;
  city: string | null;
  isClient: boolean;
  lastMessageAt: string | null;
  lastInboundAt: string | null;
  lastMessagePreview: string | null;
  lastMessageSender: MessageSender | null;
  lastMessageDirection: MessageDirection | null;
  waitingSince: string | null;      // ждёт ответа человека с этого момента (null — не ждёт)
  escalateReason: string | null;    // почему бот передал человеку (пока срок ручного режима не вышел)
  redPendiente?: string | null;     // вместо фото прислал Instagram: бот ждёт одобрения (ник или ссылка)
  videocallAt: string | null;       // записанный созвон
  videocallAssignee: string | null; // кто ведёт созвон
  maritalStatus: string | null;
  owner?: string | null;            // кто ведёт лида
  source?: string | null;           // метка ссылки, откуда пришел (раздел «Ссылки»)
}

// ===== Воронка (доска этапов) =====
export interface PipelineColumn {
  key: string;            // new | photo | qualified | pitched | call | rejected (до звонка; дальше «Сделки»)
  label: string;
  stage: FunnelStage;     // этап, который ставится при переносе карточки сюда
  count: number;
  leads: Lead[];
  older?: number;         // «Новые»: сколько старых (без движения 30 дней) спрятано
}

export interface LeadPhoto {
  url: string;
  verdict: "ok" | "reject" | "manual" | "payment_ok" | null;
  receivedAt: string;
}

// Действия менеджера, попадающие в таймлайн как системные строки.
export type TimelineAction =
  | "takeover" | "release" | "stop" | "resume" | "client_add" | "client_remove" | "red_ok" | "red_foto";

// Единый таймлайн (в духе HubSpot): сообщения + смены стадий + действия + заметки,
// слитые по времени. Тег kind различает рендер.
export type MessageStatus = "sent" | "failed" | "sending" | null;

export type TimelineItem =
  | { kind: "message"; id: string; sender: MessageSender; author?: string | null; direction: MessageDirection; text: string; createdAt: string; status?: MessageStatus }
  | { kind: "stage"; id: string; fromStage: FunnelStage | null; toStage: FunnelStage; createdAt: string }
  | { kind: "action"; id: string; action: TimelineAction; createdAt: string }
  | { kind: "note"; id: string; text: string; createdAt: string }
  | { kind: "call"; id: string; createdAt: string; status: CallStatus; durationSec: number | null;
      summary: CallSummary | null; outcome: CallOutcome | null; outcomeReason: string | null; createdBy: string | null;
      hasTranscript?: boolean }
  | { kind: "task"; id: string; createdAt: string; title: string; dueAt: string | null; doneAt: string | null; assignee: string | null };

// Полная карточка лида: поля списка + детали + единый таймлайн + фото.
export interface LeadDetail extends Lead {
  firstMessageAt: string | null;
  contactPhone: string | null; // номер, который дал лид из Telegram (extra_data.contact_phone)
  email: string | null;
  telegramUsername: string | null; // @username лида из Telegram (без @), если есть
  telegramUrl: string | null; // профиль: t.me/<username> или tg://user?id=<id>
  doNotContact: boolean; // «бот больше не пишет» (stop)
  clientReason: string | null; // причина, если в списке клиентов
  clientAddedBy: string | null;
  owner: string | null;          // кто ведёт лида (Арина / Аня / Рита)
  pendingOutcome: boolean;       // созвон прошёл, итог не отмечен
  openTasks: number;
  photoReceived?: boolean;       // фото одобрено (или одобрен Instagram вместо фото)
  isTest?: boolean;              // тестовый чат (наши номера): в карточке «Сбросить тест»
  fotoPendiente?: boolean;       // фото ждет решения человека: «Подходит / Попросить другое / Не подходит»
  timeline: TimelineItem[];
  photos: LeadPhoto[];
}

// Клиент из списка (bot_whitelist) для экрана «Клиенты».
export interface WhitelistClient {
  phone: string;
  name: string | null;
  reason: string | null;
  addedBy: string | null;
  addedAt: string | null;
  leadPhone?: string | null;   // ключ лида, если у номера есть карточка
}

export interface LeadsPage {
  leads: Lead[];
  total: number;
  waiting: number;   // сколько «ждут ответа» (счётчик вкладки)
  limit: number;
  offset: number;
  hasMore: boolean;
}

// ===== Статистика (дашборд) =====
export interface FunnelStat {
  stage: FunnelStage;
  label: string;
  total: number;
  last24h: number;
  last7d: number;
  percent: number;
}

export interface EscalationItem {
  phone: string;
  name: string | null;
  reason: string | null;
  minutesLeft: number | null;
  lastInboundAt: string | null;
}

export interface Stats {
  totalLeads: number;
  newToday: number;
  newWeek: number;
  funnel: FunnelStat[];
  pendingEscalations: { count: number; items: EscalationItem[] };
}

// ===== Настройки ивента =====
export interface EventSettings {
  eventActive: boolean;
  eventDate: string;
  eventStart: string;
  eventEnd: string;
  eventTime: string;
  eventAddress: string;
  eventPriceMember: string;
  eventPriceNonmember: string;
  eventPriceOld: string;
  eventLink: string;
  courseLink: string;
  invitationUrl: string;
  invitationReady: boolean;
  eventGuestTab: string;
}

// ===== Расписание звонков (Аня/Мила/Рита) =====
export interface AssigneeSchedule {
  slug: string;   // "anya" | "mila" | "rita" — фиксирован, не редактируется
  name: string;   // "Аня" | "Мила" | "Рита"
  color: string;  // hex, тот же цвет что и в Google Calendar
  tz: string;     // IANA, напр. "America/Mexico_City"
  start: string;  // "HH:MM", по своему местному времени
  end: string;    // "HH:MM"
}

export interface AssigneesResponse {
  assignees: AssigneeSchedule[];
}

// ===== Медиа с ивентов (галерея фото/видео) =====
export interface EventMediaItem {
  id: number;
  url: string;
  mediaType: "image" | "video";
  sizeBytes: number | null;
  isActive: boolean;
  createdAt: string | null;
}

// ===== Напоминание дня ивента (предпросмотр + ручная отправка) =====
export interface DayOfPreview {
  templateA: string[];
  templateB: string[];
}

export interface DayOfRecipient {
  phone: string;
  name: string;
  funnelStage: string;
  funnelStageLabel: string;
  template: "A" | "B";
  alreadySent: boolean;
  sentAt: string | null;
}

export interface DayOfRecipientsResponse {
  recipients: DayOfRecipient[];
  eventDate: string;
}

export interface DayOfSendResult {
  sent: { phone: string; name: string; template: string }[];
  duplicates: { phone: string; name: string; template: string; sentAt: string | null }[];
  failed: { phone: string; name: string; reason: string }[];
}

export interface LeadsQuery {
  stage?: FunnelStage[];
  mode?: LeadMode;
  search?: string;
  sort?: "recent" | "stage";
  limit?: number;
  offset?: number;
  view?: "all" | "waiting" | "red";
  owner?: string;            // «Мои»: кто ведёт
  clients?: boolean;         // и клиентов агентства (глобальный поиск, «+ Гость»)
  filters?: LeadFilterValue; // фильтры списка (2026-11-28)
  archive?: boolean;         // раздел «Старые клиенты»: старые лиды WhatsApp (2026-11-29)
}
export interface LeadFilterValue {
  source?: string;           // метка ссылки; "none" — без источника
  city?: string;
  ageMin?: number;
  ageMax?: number;
  callSoon?: boolean;        // звонок в ближайшие 24 часа
  taskOverdue?: boolean;     // есть просроченная задача
}

// ===== Тест переписки (/api/mini/test-chat) — песочница, не пишет в БД =====
// ===== Тестовые bypass-номера (отвечает бот даже при глобальной паузе) =====
export interface TestNumber {
  phone: string;
  label: string;
}

export interface TestChatProfile {
  isSingle: boolean | null;
  age: number | null;
  profession: string | null;
  city: string | null;
  interest: string | null;
  photoReceived: boolean;
  funnelStage: string | null;
  whatsappName: string;
}

export interface TestRagCandidate {
  id: number;
  score: number;
  title: string | null;
}

export interface TestChatRequest {
  leadProfile: TestChatProfile;
  history: { sender: "lead" | "anna"; text: string }[];
  message: string;
}

export interface TestChatResponse {
  messages: string[];
  extracted: Record<string, unknown>;
  funnelStage: string | null;
  usedScenarioId: number | null;
  usedScenarioTitle: string | null;
  action: string;
  needsEscalation: boolean;
  ragCandidates: TestRagCandidate[];
}

// ===== Созвоны =====
export type CallStatus = "none" | "processing" | "done" | "failed";
export type CallOutcome = "bought" | "not_bought" | "thinking" | "no_show" | "rescheduled";

// Разбор созвона (AI по расшифровке записи)
export interface CallSummary {
  brief: string;
  goal: string;
  aboutHim?: string[];       // разделы с 2026-11-27 («всё важное»); в старых разборах их нет
  lookingFor?: string[];
  important: string[];
  questions?: string[];
  priceTalk?: string;
  objections: string[];
  agreements: string[];
  promises?: string[];
  warnings?: string[];
  nextStep: string;
  suggestedOutcome: "bought" | "not_bought" | "thinking";
  followUp: { text: string; inDays: number } | null;
}

export interface CallRecord {
  id: number;
  phone: string;
  callAt: string;
  status: CallStatus;
  durationSec: number | null;
  summary: CallSummary | null;
  error: string | null;
  outcome: CallOutcome | null;
  outcomeReason: string | null;
  amount: number | null;
  currency: string | null;
  createdBy: string | null;
  createdAt: string;
  hasTranscript?: boolean;
  transcript?: string | null;
}

export interface TaskItem {
  id: number;
  phone: string;
  leadName: string | null;
  title: string;
  dueAt: string | null;
  assignee: string | null;
  doneAt: string | null;
  createdAt: string;
}

export interface CallItem {
  phone: string;
  name: string | null;
  age: number | null;
  profession: string | null;
  city: string | null;
  funnelStage: FunnelStage;
  funnelStageLabel: string;
  at: string;
  assignee: string | null;
  hasPhoto: boolean;
  callId?: number | null;                 // запись/итог по этому созвону уже есть
  recordingStatus?: CallStatus | null;
  confirm?: "pendiente" | "confirmado" | "cambio" | "cancelado" | null;   // ответ на утреннее напоминание
}

export interface CallsResponse {
  upcoming: CallItem[];
  awaitingOutcome: CallItem[];
}

// ===== Отчёт за месяц =====
export interface MonthReport {
  month: string;   // YYYY-MM
  leads: { total: number; whatsapp: number; telegram: number };
  funnel: { key: string; label: string; value: number }[];
  calls: Record<"bought" | "not_bought" | "thinking" | "no_show" | "rescheduled", number>;
  notBought: number;
  amount: number;
  avgDaysToBuy: number | null;
  reasons: { reason: string; count: number }[];
  byManager: { name: string; calls: number; bought: number }[];
  trend: { month: string; leads: number; bought: number }[];
  deals?: ReportDeals;
  // утренние подтверждения звонков и «лиды месяца» (2026-11-28)
  confirmations?: { sent: number; confirmed: number; rescheduled: number; cancelled: number; text: number; noAnswer: number } | null;
  cohort?: { leads: number; call: number; won_agency: number; won_event: number } | null;
}

// ===== Сделки (план Риты, 2026-11-27) =====
export type DealProduct = "agency" | "event";
export type DealStatus = "open" | "proposal" | "contract" | "won" | "lost" | "deferred";
export type LostReason = "price" | "timing" | "competitor" | "not_interested" | "no_response" | "not_qualified" | "other";
export interface DealPayment {
  id: number;
  amount: number;
  paidAt: string | null;
  source: string | null;
  createdBy: string | null;
  note: string | null;
}
export interface Deal {
  id: string;
  phone: string;
  product: DealProduct;
  status: DealStatus;
  amount: number | null;
  currency: string | null;
  paidAmount: number | null;   // сумма оплат
  paidAt: string | null;       // первая оплата
  payments?: DealPayment[] | null;   // каждая оплата со своей датой (2026-11-28)
  lostReason: LostReason | null;
  owner: string | null;
  eventDate: string | null;
  closedAt: string | null;
  stageChangedAt: string | null;
  notes: string | null;
  createdAt: string | null;
  createdBy: string | null;
  lead: { name: string | null; age: number | null; profession: string | null; city: string | null };
}
export interface DealsBoard {
  product: DealProduct;
  stages: DealStatus[];
  totals: Record<DealStatus, { count: number; amounts: Money[] }>;
  deals: Deal[];
}
export interface Money { currency: string; amount: number }
export interface ReportDealsLine {
  won: number; lost: number; open: number; winRate: number | null; wonNewLeads: number;
  value: Money[]; received: Money[]; daysToClose: number | null; callsToClose: number | null;
}
export interface ReportDeals { agency: ReportDealsLine; event: ReportDealsLine; lostReasons: { reason: LostReason; count: number }[] }

// ===== Новый лид руками (2026-11-27) =====
export type CameFrom = "instagram" | "referral" | "event" | "telegram" | "whatsapp" | "other";
export interface NewLeadInput {
  phone: string;
  name?: string;
  telegram?: string;
  cameFrom?: CameFrom;
  interest?: "agency" | "event" | "both";
  note?: string;
}
export interface NewLeadResult { existed: boolean; phone: string; name: string | null }

// ===== Гости ивента (2026-11-27) =====
export type GuestStatus = "invited" | "maybe" | "going" | "paid" | "attended" | "declined";
export interface EventGuest {
  phone: string;
  name: string | null;
  age: number | null;
  profession: string | null;
  city: string | null;
  funnelStage: FunnelStage;
  hasPhoto: boolean;
  telegram: string | null;
  status: GuestStatus;
  by: string | null;
  at: string | null;
  note: string | null;
}
export interface EventGuests {
  event: {
    active: boolean; date: string; start: string; end: string; address: string;
    price: string; priceOld: string; link: string; image: string; capacity: number | null;
  };
  counts: Record<GuestStatus, number>;
  taken: number;
  guests: EventGuest[];
}

// ===== Прошедшие созвоны (2026-11-27) =====
export interface PastCall {
  phone: string;
  name: string | null;
  age: number | null;
  profession: string | null;
  city: string | null;
  funnelStage: FunnelStage;
  funnelStageLabel: string;
  at: string | null;
  assignee: string | null;
  hasPhoto: boolean;
  callId: number | null;
  recordingStatus: "none" | "processing" | "done" | "failed" | null;
  outcome: CallOutcome | null;
  outcomeReason: string | null;
  amount: number | null;
  durationSec: number | null;
}

// ===== Ссылки на бота с меткой источника (2026-11-28) =====
export interface LeadLink {
  code: string; label: string; where: string; who: string; url: string;
  leads: number; leads30: number; calls: number; won: number;
}
export interface LeadLinks { links: LeadLink[]; other: Omit<LeadLink, "label" | "where" | "who">[]; created?: string }

// ===== Возможные дубли лида (2026-11-28) =====
export interface LeadDuplicate {
  phone: string; name: string | null; age: number | null; stage: string; stageLabel: string;
  channel: "telegram" | "whatsapp"; lastInboundAt: string | null; reasons: string[]; reasonText: string;
}

// Свой фоллоу ап (вкладка «Фоллоу апы», 2026-12-02): кому, когда, текст, до 3 фото/видео.
export interface FollowupInput {
  name?: string;
  text: string;
  interest: "any" | "event" | "agency";
  trigger: "silence" | "stage";
  days: number;
  stages: FunnelStage[];
  media: string[];
  enabled?: boolean;
}
export interface FollowupRule extends FollowupInput {
  id: string;
  name: string;
  enabled: boolean;
  total: number;        // всего ушло
  week: number;         // за 7 дней
  createdBy?: string | null;
}

// Системный фоллоу ап или напоминание: текст, который бот шлет сам; можно поправить (textos_auto, 2026-12-02).
export interface FollowupSystemText {
  key: string;
  text: string;        // текущий (исправленный или по умолчанию)
  default: string;
  edited: boolean;
  need: string[];      // подстановки, которые нельзя убрать
}
