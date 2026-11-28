// Моковые лиды для локальной разработки без бэкенда.
// ВАЖНО (бизнес-логика, см. CLAUDE.md): лиды бота Anna = ТОЛЬКО МУЖЧИНЫ-мексиканцы,
// ищущие женщину через агентство. Испанский, мужские имена/профессии, обращение «guapo»,
// «eres soltero». Славянки — это НЕ лиды (женщины из базы агентства, отдельная история).
// USE_MOCKS=false — данные идут с реального /api/mini/*; моки только для оффлайн-разработки.
import { STAGES, stageMeta } from "./stages";
import type { LeadLink, LeadLinks,
  EventSettings, FunnelStage, Lead, LeadDetail, LeadPhoto, LeadsPage, LeadsQuery, Stats, TimelineItem, WhitelistClient,
  EventGuests, PastCall,
  Deal, DealsBoard, DealProduct,
} from "./types";

// VITE_USE_MOCKS=1 — оффлайн-разработка и скриншоты (npm run dev); в сборке для прода — false
export const USE_MOCKS = (import.meta as any).env?.VITE_USE_MOCKS === "1";
// «Демо CRM» по адресу /demo (владелица 2026-11-27: «сделать всё для примера, чтобы понятно было, когда люди будут»):
// те же выдуманные данные, плашка сверху, запросы к /api перекрыты (main.tsx) — настоящую базу демо не видит и не трогает.
export const IS_DEMO = USE_MOCKS && (import.meta as any).env?.VITE_DEMO === "1";

const now = Date.now();
const ago = (min: number) => new Date(now - min * 60_000).toISOString();

const LEADS_RAW = [
  {
    phone: "wa_5215512345678", name: "Carlos Mendoza", whatsappName: "Carlos",
    funnelStage: "pitched", funnelStageLabel: "Узнал цену", mode: "auto",
    interest: "agency", age: 42, profession: "Abogado", city: "CDMX",
    isClient: false, lastMessageAt: ago(4), lastInboundAt: ago(4),
    lastMessagePreview: "¿Y eso incluye las presentaciones en persona?",
    lastMessageSender: "lead", lastMessageDirection: "inbound",
  },
  {
    phone: "wa_5218187654321", name: "Miguel Ángel Torres", whatsappName: "Miguel",
    funnelStage: "videocall_set", funnelStageLabel: "Созвон назначен", mode: "manual",
    interest: "agency", age: 47, profession: "Empresario", city: "Monterrey",
    isClient: false, lastMessageAt: ago(52), lastInboundAt: ago(90),
    lastMessagePreview: "Perfecto, nos vemos el jueves a las 6",
    lastMessageSender: "manager", lastMessageDirection: "outbound",
  },
  {
    phone: "wa_5215599887766", name: "Fernando Lozano", whatsappName: "Fer",
    funnelStage: "photo_pending", funnelStageLabel: "Ждём фото", mode: "manual",
    interest: "both", age: 44, profession: "Ingeniero", city: "CDMX",
    isClient: false, lastMessageAt: ago(180), lastInboundAt: ago(180),
    lastMessagePreview: "Ahorita te mando una foto guapa 📸",
    lastMessageSender: "lead", lastMessageDirection: "inbound",
  },
  {
    phone: "wa_5213322110099", name: "Ricardo Salinas", whatsappName: "Ricardo",
    funnelStage: "qualifying", funnelStageLabel: "Общаемся", mode: "auto",
    interest: "event", age: 39, profession: "Director financiero", city: "Guadalajara",
    isClient: false, lastMessageAt: ago(320), lastInboundAt: ago(320),
    lastMessagePreview: "Hola, vi su página, quiero información",
    lastMessageSender: "lead", lastMessageDirection: "inbound",
  },
  {
    phone: "wa_5215544332211", name: "Alejandro Ríos", whatsappName: "Alex",
    funnelStage: "client_agency", funnelStageLabel: "Клиент агентства", mode: "manual",
    interest: "agency", age: 50, profession: "Empresario", city: "CDMX",
    isClient: true, lastMessageAt: ago(1450), lastInboundAt: ago(1600),
    lastMessagePreview: "Gracias Anna, quedo atento 🙏",
    lastMessageSender: "lead", lastMessageDirection: "inbound",
  },
  {
    phone: "wa_5216677889900", name: null, whatsappName: "Roberto",
    funnelStage: "new", funnelStageLabel: "Новый", mode: "auto",
    interest: null, age: null, profession: null, city: null,
    isClient: false, lastMessageAt: ago(12), lastInboundAt: ago(12),
    lastMessagePreview: "Buenas, información por favor",
    lastMessageSender: "lead", lastMessageDirection: "inbound",
  },
  {
    phone: "wa_5215500112233", name: "Diego Herrera", whatsappName: "Diego",
    funnelStage: "qualified", funnelStageLabel: "Подходит", mode: "auto",
    interest: "agency", age: 38, profession: "Médico cirujano", city: "Puebla",
    isClient: false, lastMessageAt: ago(2600), lastInboundAt: ago(2600),
    lastMessagePreview: "Me interesa mucho, ¿cómo seguimos?",
    lastMessageSender: "lead", lastMessageDirection: "inbound",
  },
  {
    phone: "wa_5218811223344", name: "Javier Núñez", whatsappName: "Javier",
    funnelStage: "lost", funnelStageLabel: "Не купил", mode: "auto",
    interest: "agency", age: 52, profession: "Arquitecto", city: "Mérida",
    isClient: false, lastMessageAt: ago(5000), lastInboundAt: ago(5200),
    lastMessagePreview: "Lo voy a pensar, gracias",
    lastMessageSender: "lead", lastMessageDirection: "inbound",
  },
];

// Поля статуса — как считает бэкенд (mini_api._lead_status): ждёт ответа, созвон, причина передачи
const LEADS: Lead[] = (LEADS_RAW as Omit<Lead, "waitingSince" | "escalateReason" | "videocallAt" | "videocallAssignee" | "maritalStatus">[]).map((l) => ({
  ...l,
  waitingSince: l.lastMessageDirection === "inbound" && l.lastInboundAt && now - Date.parse(l.lastInboundAt) < 7 * 86_400_000
    ? l.lastInboundAt : null,
  escalateReason: l.phone === "wa_5215599887766" ? "call_request" : null,
  redPendiente: l.phone === "wa_5213322110099" ? "@ricardo.salinas" : null,
  videocallAt: l.funnelStage === "videocall_set" ? (() => { const x = new Date(); x.setHours(Math.min(x.getHours() + 2, 23), 30, 0, 0); return x.toISOString(); })() : null,
  videocallAssignee: l.funnelStage === "videocall_set" ? "Рита" : null,
  maritalStatus: l.age ? "soltero" : null,
}));

// Моковые таймлайны (единый: сообщения + смены стадий + действия + заметки).
// Диалог — реальная квалификация мужчины-лида по сценариям (eres soltero → возраст/
// профессия → фото → цена $10,000 на eslavas). Ключ — телефон лида.
const TIMELINES: Record<string, TimelineItem[]> = {
  wa_5215512345678: [
    { kind: "message", id: "m1", direction: "inbound", sender: "lead", text: "Hola, vi su página de MatchMatch", createdAt: ago(320) },
    { kind: "stage", id: "s1", fromStage: "new", toStage: "qualifying", createdAt: ago(319) },
    { kind: "message", id: "m2", direction: "outbound", sender: "anna", text: "Hola! Soy Anna, fundadora de MatchMatch 🤍 Antes de contarte, eres soltero?", createdAt: ago(316) },
    { kind: "message", id: "m3", direction: "inbound", sender: "lead", text: "Sí, soltero", createdAt: ago(306) },
    { kind: "message", id: "m4", direction: "outbound", sender: "anna", text: "Súper. Y cuántos años tienes y a qué te dedicas? 😊", createdAt: ago(305) },
    { kind: "message", id: "m5", direction: "inbound", sender: "lead", text: "Tengo 42 años, soy abogado, tengo mi despacho en CDMX", createdAt: ago(300) },
    { kind: "note", id: "n1", text: "Профиль ок, профессия престижная, холост. Двигаем к цене.", createdAt: ago(200) },
    { kind: "message", id: "m6", direction: "outbound", sender: "anna", text: "Muchas gracias guapo 🤍 Soy tu matchmaker personal: te presento 15 mujeres eslavas elegidas a mano. La inversión es desde $10,000 USD.", createdAt: ago(122) },
    { kind: "stage", id: "s2", fromStage: "qualifying", toStage: "pitched", createdAt: ago(121) },
    { kind: "message", id: "m7", direction: "inbound", sender: "lead", text: "¿Y eso incluye las presentaciones en persona?", createdAt: ago(4) },
  ],
  wa_5218187654321: [
    { kind: "message", id: "m1", direction: "inbound", sender: "lead", text: "Buenas, me interesa conocer mujeres rusas", createdAt: ago(200) },
    { kind: "message", id: "m2", direction: "outbound", sender: "anna", text: "Hola! Qué bueno que te interesa 🤍 soy Anna de MatchMatch. Antes, eres soltero?", createdAt: ago(196) },
    { kind: "action", id: "a1", action: "takeover", createdAt: ago(170) },
    { kind: "message", id: "m3", direction: "outbound", sender: "manager", text: "Hola Miguel, claro que sí. ¿Te late si lo vemos en una videollamada rápida?", createdAt: ago(165) },
    { kind: "message", id: "m4", direction: "inbound", sender: "lead", text: "Sí, perfecto", createdAt: ago(90) },
    { kind: "stage", id: "s1", fromStage: "qualified", toStage: "videocall_set", createdAt: ago(80) },
    { kind: "message", id: "m5", direction: "outbound", sender: "manager", text: "Perfecto, nos vemos el jueves a las 6 🤍", createdAt: ago(52) },
  ],
};

// Созвон с разбором и задача — для оффлайн-разработки карточки
const MOCK_CALL_ITEMS: TimelineItem[] = [
  {
    kind: "call", id: "call1", createdAt: ago(30), status: "done", durationSec: 2710, outcome: null, outcomeReason: null,
    createdBy: "Аня",
    summary: {
      brief: "Карлос, 42, юрист из CDMX. Хочет серьёзные отношения и семью в ближайшие два года. Сомневается из-за цены, просит подумать до пятницы.",
      goal: "Найти жену, готов к переезду партнёрши в Мексику",
      important: ["возраст 30–38", "хочет детей", "важно, чтобы говорила по-испански или учила"],
      aboutHim: ["42 года, юрист, свой офис в Поланко", "разведен 3 года, есть дочь 10 лет", "говорит по-английски"],
      lookingFor: ["28–38 лет", "серьезные отношения и семья в ближайшие два года", "готов к переезду девушки в Мехико"],
      questions: ["Как проходят знакомства? → Аня: видеозвонок, потом встреча, первые 3 месяца", "Можно платить частями? → 50% сейчас и 50% через 3 месяца"],
      priceTalk: "Аня назвала от $10,000 USD за 15 знакомств; сказал, что дорого, но готов подумать до пятницы",
      promises: ["Аня пришлет 3 примера анкет до четверга"],
      warnings: [],
      objections: ["цена $10,000 кажется высокой", "не уверен, что девушки готовы переехать"],
      agreements: ["Аня пришлёт 3 примера анкет", "созвон в пятницу в 18:00"],
      nextStep: "Отправить примеры анкет до четверга",
      suggestedOutcome: "thinking",
      followUp: { text: "Написать Карлосу про решение", inDays: 2 },
    },
  },
  { kind: "task", id: "task1", createdAt: ago(25), title: "Написать Карлосу про решение", dueAt: new Date(now + 2 * 86_400_000).toISOString(), doneAt: null, assignee: "Аня" },
];

// Фото в демо: нейтральный силуэт вместо настоящих людей (лиды выдуманные).
const PHOTO = "data:image/svg+xml;utf8," + encodeURIComponent(
  "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 120 120'><rect width='120' height='120' fill='#dfe5e2'/>"
  + "<circle cx='60' cy='48' r='22' fill='#b4c1bc'/><path d='M16 120c4-26 22-40 44-40s40 14 44 40z' fill='#b4c1bc'/></svg>");
const MOCK_PHOTOS: Record<string, LeadPhoto[]> = {
  wa_5215512345678: [{ url: PHOTO, verdict: "ok", receivedAt: ago(290) }, { url: PHOTO, verdict: "ok", receivedAt: ago(289) }],
  wa_5218187654321: [{ url: PHOTO, verdict: "ok", receivedAt: ago(150) }],
  wa_5215544332211: [{ url: PHOTO, verdict: "ok", receivedAt: ago(3000) }],
};

function detailFor(lead: Lead): LeadDetail {
  return {
    ...lead,
    firstMessageAt: ago(400),
    contactPhone: null,
    email: null,
    telegramUsername: null,
    telegramUrl: null,
    doNotContact: STOPPED.has(lead.phone),
    clientReason: lead.isClient ? "Клиент агентства" : null,
    clientAddedBy: lead.isClient ? "@arinashrr" : null,
    owner: lead.phone in OWNER ? OWNER[lead.phone] : lead.owner ?? lead.videocallAssignee ?? (lead.mode === "manual" ? "Аня" : null),
    pendingOutcome: lead.phone === "wa_5215512345678",
    openTasks: lead.phone === "wa_5215512345678" ? 1 : 0,
    timeline: [...(TIMELINES[lead.phone] ?? []), ...(lead.phone === "wa_5215512345678" ? MOCK_CALL_ITEMS : [])].length
      ? [...(TIMELINES[lead.phone] ?? []), ...(lead.phone === "wa_5215512345678" ? MOCK_CALL_ITEMS : [])] : [
      { kind: "message", id: "m1", direction: "inbound", sender: "lead", text: lead.lastMessagePreview ?? "—", createdAt: lead.lastMessageAt ?? ago(10) },
    ],
    photos: MOCK_PHOTOS[lead.phone] ?? [],
    photoReceived: !!MOCK_PHOTOS[lead.phone] || PHOTO_OK.has(lead.phone),
  };
}

export function mockLeadDetail(phone: string): LeadDetail | null {
  const lead = LEADS.find((l) => l.phone === phone);
  if (lead) return detailFor(lead);
  if (DEAL_LEADS[phone]) return detailFor(DEAL_LEADS[phone]);
  const d = DEALS.find((x) => x.phone === phone);
  if (!d) return null;
  const stage: FunnelStage = d.status === "won" ? "client_agency" : d.status === "lost" ? "lost" : "videocall_set";
  DEAL_LEADS[phone] = {
    phone, name: d.lead.name, whatsappName: d.lead.name, funnelStage: stage, funnelStageLabel: stageMeta(stage).label,
    mode: "manual", interest: d.product, age: d.lead.age, profession: d.lead.profession, city: d.lead.city,
    isClient: d.status === "won", lastMessageAt: d.stageChangedAt, lastInboundAt: d.stageChangedAt,
    lastMessagePreview: "Gracias, quedo atento", lastMessageSender: "lead", lastMessageDirection: "inbound",
    waitingSince: null, escalateReason: null, redPendiente: null, videocallAt: null, videocallAssignee: null,
    maritalStatus: "soltero", owner: d.owner,
  };
  return detailFor(DEAL_LEADS[phone]);
}
// карточки «старых» лидов из сделок (в списках лидов их нет)
const DEAL_LEADS: Record<string, Lead> = {};

const INTEREST_CSV: Record<string, string> = {
  event: "Ивент", agency: "Агентство", both: "Ивент+агентство",
};

// CSV из моков (оффлайн-дев) — те же колонки, что бэкенд. ';' + минимальное экранирование.
export function mockLeadsCsv(q: LeadsQuery): string {
  const cell = (v: unknown) => {
    const s = v == null ? "" : String(v);
    return /[;"\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  const headers = ["Имя", "Телефон", "Стадия", "Интерес", "Возраст", "Профессия",
    "Город", "Клиент", "Последнее сообщение", "Дата последнего сообщения"];
  const rows = mockLeads({ ...q, limit: 10000 }).leads.map((l) => [
    l.name || l.whatsappName || "",
    "+" + l.phone.replace(/\D/g, ""),
    l.funnelStageLabel,
    l.interest ? INTEREST_CSV[l.interest] ?? l.interest : "",
    l.age ?? "",
    l.profession ?? "",
    l.city ?? "",
    l.isClient ? "Да" : "",
    l.lastMessagePreview ?? "",
    l.lastMessageAt ? l.lastMessageAt.slice(0, 16).replace("T", " ") : "",
  ].map(cell).join(";"));
  return [headers.join(";"), ...rows].join("\r\n");
}

// Моковые настройки ивента (изменяемый стор — saveEvent обновляет).
let mockEventStore: EventSettings = {
  eventActive: true, eventDate: "2026-08-15",
  eventStart: "20:30", eventEnd: "00:00", eventTime: "20:30",
  eventAddress: "Av. Reforma 123, CDMX",
  eventPriceMember: "4,000", eventPriceNonmember: "6,000", eventPriceOld: "9,000",
  eventLink: "https://matchmatchagency.com/evento",
  courseLink: "https://matchmatchagency.com/cursos",
  invitationUrl: "", invitationReady: false,
  eventGuestTab: "22 de Julio",
};
export function mockGetEvent(): EventSettings { return { ...mockEventStore }; }
export function mockSetEvent(s: EventSettings): EventSettings {
  mockEventStore = { ...s };
  return { ...mockEventStore };
}

// Моковая статистика — агрегируем LEADS по стадиям + фейковая эскалация.
export function mockStats(): Stats {
  const total = LEADS.length;
  const counts: Partial<Record<FunnelStage, number>> = {};
  LEADS.forEach((l) => { counts[l.funnelStage] = (counts[l.funnelStage] ?? 0) + 1; });
  const funnel = (Object.keys(STAGES) as FunnelStage[])
    .filter((code) => counts[code])
    .map((code) => ({
      stage: code, label: stageMeta(code).label, total: counts[code]!,
      last24h: counts[code]!, last7d: counts[code]!,
      percent: total ? Math.round((counts[code]! * 100) / total) : 0,
    }));
  return {
    totalLeads: total, newToday: 2, newWeek: total, funnel,
    pendingEscalations: {
      count: 1,
      items: [{
        phone: "wa_5213322110099", name: "Ricardo",
        reason: "VIP: menciona presupuesto alto", minutesLeft: 34, lastInboundAt: ago(45),
      }],
    },
  };
}

// Моковые клиенты (whitelist) — мужчины, бот для них молчит, ведёт Аня лично.
export function mockClients(): WhitelistClient[] {
  return [
    { phone: "wa_5215544332211", name: "Alejandro Ríos", reason: "Клиент агентства", addedBy: "@arinashrr", addedAt: ago(1450), leadPhone: "wa_5215544332211" },
    { phone: "wa_5215500998877", name: "Eduardo Vega", reason: "VIP, ведёт Аня", addedBy: "@arinashrr", addedAt: ago(4300) },
    { phone: "wa_5218100112244", name: null, reason: null, addedBy: "@dev", addedAt: ago(9000) },
    { phone: "wa_5215529468001", name: null, reason: "personal_contact", addedBy: "wa_screens_2026-10-20", addedAt: ago(52000) },
    { phone: "wa_5215549346617", name: "Luis Prieto", reason: "personal_contact", addedBy: "import_hubspot_2026-08-05", addedAt: ago(160000) },
  ];
}

/** Локальная фильтрация/поиск моков — имитирует поведение бэкенда для каркаса. */
export function mockLeads(q: LeadsQuery): LeadsPage {
  let rows = [...LEADS];
  const waiting = LEADS.filter((l) => l.waitingSince).length;
  if (q.view === "waiting") rows = rows.filter((l) => l.waitingSince);
  if (q.view === "red") rows = rows.filter((l) => l.redPendiente);
  if (q.stage?.length) rows = rows.filter((l) => q.stage!.includes(l.funnelStage));
  if (q.mode) rows = rows.filter((l) => l.mode === q.mode);
  const f = q.filters ?? {};
  if (f.city) rows = rows.filter((l) => (l.city || "").toLowerCase() === f.city!.toLowerCase());
  if (f.ageMin != null) rows = rows.filter((l) => (l.age ?? 0) >= f.ageMin!);
  if (f.ageMax != null) rows = rows.filter((l) => l.age != null && l.age <= f.ageMax!);
  if (f.source === "none") rows = rows.filter((l) => !l.source);
  else if (f.source) rows = rows.filter((l) => l.source === f.source);
  if (f.callSoon) rows = rows.filter((l) => l.videocallAt && new Date(l.videocallAt).getTime() - Date.now() < 86400_000 && new Date(l.videocallAt).getTime() > Date.now());
  if (q.search?.trim()) {
    const s = q.search.trim().toLowerCase();
    rows = rows.filter(
      (l) =>
        (l.name || "").toLowerCase().includes(s) ||
        (l.whatsappName || "").toLowerCase().includes(s) ||
        l.phone.includes(s.replace(/\D/g, "")),
    );
  }
  rows.sort((a, b) => (b.lastMessageAt || "").localeCompare(a.lastMessageAt || ""));
  const total = rows.length;
  const offset = q.offset ?? 0;
  const limit = q.limit ?? 20;
  const page = rows.slice(offset, offset + limit);
  return { leads: page, total, waiting, limit, offset, hasMore: offset + page.length < total };
}

// ===== гости ивента и прошедшие созвоны (2026-11-27) =====
const GUESTS: [string, number, string, EventGuests["guests"][number]["status"], string | null][] = [
  ["Carlos Mendoza", 42, "Abogado", "paid", "Аня"],
  ["Miguel Ángel Torres", 38, "Arquitecto", "paid", null],
  ["Ricardo Salinas", 51, "Empresario", "going", "Рита"],
  ["Javier Ortega", 45, "Médico", "going", "Аня"],
  ["Luis Fernando Ruiz", 36, "Ingeniero", "maybe", "Арина"],
  ["Andrés Castillo", 49, "Notario", "invited", "Аня"],
  ["Pablo Herrera", 40, "Dentista", "declined", "Рита"],
];

export function mockEventGuests(): EventGuests {
  const ago = (h: number) => new Date(Date.now() - h * 3600_000).toISOString();
  const guests = GUESTS.map(([name, age, profession, status, by], i) => ({
    phone: `wa_52155000000${i}`, name, age, profession, city: i % 2 ? "Monterrey" : "CDMX",
    funnelStage: "pitched" as const, hasPhoto: i % 3 !== 2, telegram: i === 1 ? "miguel_t" : null,
    status, by: status === "paid" && !by ? "оплата (stripe)" : by, at: ago(i * 7 + 2), note: i === 3 ? "+1 друг" : null,
  }));
  const counts = { invited: 0, maybe: 0, going: 0, paid: 0, attended: 0, declined: 0 };
  guests.forEach((g) => { counts[g.status] += 1; });
  return {
    event: { active: true, date: "2026-12-09", start: "20:30", end: "00:00", address: "Zona Hotelera, Cancún",
             price: "6,000", priceOld: "9,000", link: "https://www.rusaencdmx.com/", image: "", capacity: 24 },
    counts, taken: counts.going + counts.paid + counts.attended, guests,
  };
}

export function mockPastCalls(): { calls: PastCall[]; hasMore: boolean } {
  const ago = (d: number, h: number) => { const x = new Date(); x.setDate(x.getDate() - d); x.setHours(h, 0, 0, 0); return x.toISOString(); };
  const row = (i: number, name: string, d: number, h: number, assignee: string, outcome: PastCall["outcome"],
               rec: PastCall["recordingStatus"], amount: number | null = null, reason: string | null = null): PastCall => ({
    phone: `wa_52155111111${i}`, name, age: 38 + i, profession: ["Abogado", "Empresario", "Médico", "Arquitecto"][i % 4],
    city: "CDMX", funnelStage: outcome === "bought" ? "client_agency" : outcome === "not_bought" ? "lost" : "videocall_set",
    funnelStageLabel: "", at: ago(d, h), assignee, hasPhoto: true, callId: rec ? i + 10 : null, recordingStatus: rec,
    outcome, outcomeReason: reason, amount, durationSec: rec === "done" ? 2400 + i * 60 : null,
  });
  return {
    calls: [
      row(1, "Carlos Mendoza", 0, 10, "Аня", null, "done"),
      row(2, "Héctor Vidal", 1, 12, "Рита", "thinking", "done"),
      row(3, "Ricardo Salinas", 2, 17, "Аня", "bought", "done", 10000),
      row(4, "Jorge Navarro", 3, 11, "Рита", "not_bought", null, null, "дорого"),
      row(5, "Sergio Pineda", 5, 19, "Аня", "no_show", null),
      row(6, "Tomás Aguilar", 8, 13, "Рита", "rescheduled", "done"),
    ],
    hasMore: false,
  };
}

// ===== сделки (2026-11-27) =====
// Сделка ссылается на лида из списка (те же имя, возраст, профессия) или на выдуманного «старого» лида,
// у которого карточка собирается из сделки: в демо карточка открывается из любой сделки.
const EXTRA = (i: number) => `wa_52155222222${i}`;
function mkDeal(i: number, product: DealProduct, status: Deal["status"], who: string, amount: number | null,
                paid: number | null = null, lost: Deal["lostReason"] = null): Deal {
  const ago = (d: number) => new Date(Date.now() - d * 86400_000).toISOString();
  const known = LEADS.find((l) => l.phone === who);
  return {
    id: `d${product}${i}`, phone: known ? known.phone : EXTRA(i), product, status, amount,
    currency: product === "event" ? "MXN" : "USD", paidAmount: paid, paidAt: paid ? ago(i) : null,
    payments: paid ? [{ id: i * 10 + (product === "event" ? 1 : 0), amount: paid, paidAt: ago(i), source: "crm", createdBy: "Аня", note: null }] : [],
    lostReason: lost, owner: known?.owner ?? (i % 2 ? "Рита" : "Аня"), eventDate: product === "event" ? "2026-12-09" : null,
    closedAt: status === "won" || status === "lost" ? ago(i) : null, stageChangedAt: ago(i), notes: null,
    createdAt: ago(i + 5), createdBy: "Аня",
    lead: known ? { name: known.name, age: known.age, profession: known.profession, city: known.city }
                : { name: who, age: 38 + i, profession: ["Abogado", "Empresario", "Médico"][i % 3], city: "CDMX" },
  };
}
const DEALS: Deal[] = [
  mkDeal(1, "agency", "open", "wa_5215500112233", null), mkDeal(2, "agency", "open", "Héctor Vidal", 10000),
  mkDeal(3, "agency", "proposal", "wa_5215512345678", 15000), mkDeal(4, "agency", "contract", "Jorge Navarro", 12000),
  mkDeal(5, "agency", "won", "Sergio Pineda", 10000, 5000), mkDeal(6, "agency", "lost", "wa_5218811223344", 10000, null, "price"),
  mkDeal(7, "agency", "deferred", "Luis Prieto", null),
  mkDeal(1, "event", "open", "wa_5218187654321", 6000), mkDeal(2, "event", "won", "wa_5215512345678", 6000, 6000),
  mkDeal(3, "event", "won", "Andrés Castillo", 6000, 6000), mkDeal(4, "event", "lost", "Pablo Herrera", 6000, null, "timing"),
];
export function mockDealsBoard(product: DealProduct): DealsBoard {
  const deals = DEALS.filter((d) => d.product === product);
  const stages: Deal["status"][] = product === "event" ? ["open", "won", "lost", "deferred"] : ["open", "proposal", "contract", "won", "lost", "deferred"];
  const totals = Object.fromEntries(stages.map((s) => [s, { count: 0, amounts: [] }])) as unknown as DealsBoard["totals"];
  deals.forEach((d) => { totals[d.status].count += 1; if (d.amount) totals[d.status].amounts.push({ currency: d.currency || "", amount: d.amount }); });
  return { product, stages, totals, deals };
}
export function mockLeadDeals(phone: string): Deal[] {
  return DEALS.filter((d) => d.phone === phone);
}
// частичная оплата в демо: 3,000 в прошлом месяце + 2,000 сейчас
{
  const d = DEALS.find((x) => x.id === "dagency5");
  if (d) {
    const ago = (n: number) => new Date(Date.now() - n * 86400_000).toISOString();
    d.payments = [{ id: 51, amount: 3000, paidAt: ago(34), source: "crm", createdBy: "Аня", note: null },
                  { id: 52, amount: 2000, paidAt: ago(3), source: "crm", createdBy: "Рита", note: null }];
    d.paidAt = d.payments[0].paidAt;
  }
}
function syncPaid(d: Deal) {
  const p = d.payments ?? [];
  d.paidAmount = p.length ? p.reduce((a, x) => a + x.amount, 0) : null;
  d.paidAt = p.length ? [...p].sort((a, b) => (a.paidAt ?? "").localeCompare(b.paidAt ?? ""))[0].paidAt : null;
}
export function mockAddPayment(id: string, amount: number, paidAt?: string): Deal {
  const d = DEALS.find((x) => x.id === id) ?? DEALS[0];
  const at = paidAt ? new Date(paidAt + "T12:00:00").toISOString() : new Date().toISOString();
  d.payments = [...(d.payments ?? []), { id: Date.now(), amount, paidAt: at, source: "crm", createdBy: "Аня", note: null }]
    .sort((a, b) => (a.paidAt ?? "").localeCompare(b.paidAt ?? ""));
  syncPaid(d);
  return { ...d };
}
export function mockDeletePayment(id: string, paymentId: number): Deal {
  const d = DEALS.find((x) => x.id === id) ?? DEALS[0];
  d.payments = (d.payments ?? []).filter((p) => p.id !== paymentId);
  syncPaid(d);
  return { ...d };
}
export function mockPatchDeal(id: string, patch: { status?: Deal["status"]; amount?: number | null; payment?: number }): Deal {
  const d = DEALS.find((x) => x.id === id) ?? DEALS[0];
  if (patch.status) d.status = patch.status;
  if (patch.amount !== undefined) d.amount = patch.amount;
  if (patch.payment) return mockAddPayment(id, patch.payment);
  return { ...d };
}

// ===== нажатия в демо запоминаются до перезагрузки страницы (иначе «Отвечает человек» откатывалось) =====
const OWNER: Record<string, string | null> = {};
const PHOTO_OK = new Set<string>();
export function mockSetOwner(phone: string, owner: string | null) { OWNER[phone] = owner; }
export function mockPatchFields(phone: string, patch: Record<string, unknown>) {
  const l = LEADS.find((x) => x.phone === phone) ?? DEAL_LEADS[phone];
  if (l) Object.assign(l, patch);
}
export function mockAction(path: string) {
  const m = /^\/lead\/([^/]+)\/(takeover|release|stop|resume|whitelist|red-social\/ok|red-social\/foto)$/.exec(path);
  const l = m && (LEADS.find((x) => x.phone === decodeURIComponent(m[1])) ?? DEAL_LEADS[decodeURIComponent(m[1])]);
  if (!m || !l) return;
  const a = m[2];
  if (a === "takeover") l.mode = "manual";
  if (a === "release") { l.mode = "auto"; l.escalateReason = null; }
  if (a === "stop") STOPPED.add(l.phone);
  if (a === "resume") { STOPPED.delete(l.phone); l.mode = "auto"; }
  if (a === "whitelist") l.isClient = !l.isClient;
  if (a === "red-social/ok") { l.redPendiente = null; PHOTO_OK.add(l.phone); }
  if (a === "red-social/foto") l.redPendiente = null;
}
const STOPPED = new Set<string>();

// ===== ссылки с меткой источника (демо) =====
const BOT = "thematchmatchagencybot";
const LINKS: LeadLink[] = [
  { code: "instagram", label: "Instagram Ани", where: "Ссылка в шапке профиля Instagram Ани и в сторис", who: "Ставит Аня в свой Instagram", leads: 14, leads30: 6, calls: 4, won: 1 },
  { code: "site", label: "Сайт", where: "Кнопка «Написать» на сайте matchmatchagency.com", who: "Тому, кто ведет сайт", leads: 5, leads30: 2, calls: 1, won: 0 },
  { code: "ads", label: "Реклама", where: "Кнопка в рекламе. Для каждой кампании лучше завести свою ссылку", who: "Тому, кто запускает рекламу", leads: 9, leads30: 9, calls: 2, won: 0 },
  { code: "ref", label: "Рекомендация", where: "Пересылают друзьям и знакомым", who: "Клиентам и знакомым, которые советуют агентство", leads: 3, leads30: 1, calls: 2, won: 1 },
].map((l) => ({ ...l, url: `https://t.me/${BOT}?start=${l.code}` }));
export function mockLinks(): LeadLinks { return { links: LINKS.map((l) => ({ ...l })), other: [] }; }
export function mockLinkAdd(b: { label: string; where?: string; who?: string }): LeadLinks {
  const code = b.label.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "") || `link_${LINKS.length + 1}`;
  LINKS.push({ code, label: b.label, where: b.where ?? "", who: b.who ?? "", url: `https://t.me/${BOT}?start=${code}`, leads: 0, leads30: 0, calls: 0, won: 0 });
  return { ...mockLinks(), created: code };
}
export function mockLinkPatch(code: string, b: { label?: string; where?: string; who?: string }): LeadLinks {
  const l = LINKS.find((x) => x.code === code);
  if (l) Object.assign(l, Object.fromEntries(Object.entries(b).filter(([, v]) => v !== undefined)));
  return mockLinks();
}
export function mockLinkDelete(code: string): LeadLinks {
  const i = LINKS.findIndex((x) => x.code === code);
  if (i >= 0) LINKS.splice(i, 1);
  return mockLinks();
}
