"use client";

import Link from "next/link";
import type { ReactNode } from "react";
import { mediaUrl } from "@/lib/api";

export type Lead = {
  id: string;
  name: string;
  phone: string;
  first_name?: string;
  last_name?: string;
  email?: string;
  birthdate?: string | null;
  avatar_url?: string;
  city?: string;
  address?: string;
  group_id: string;
  external_chat_id?: string | null;
  wa_lid?: string;
  post_token?: string;
  source_channel?: string;
  contact_channels?: string[];
  channel_links?: LeadChannelLink[];
  chat_type?: string;
  stage: string;
  board_order?: number;
  tags: string[];
  notes: string;
  lead_score?: number;
  ai_meta?: {
    sentiment?: string;
    suggested_stage?: string;
    // app/routers/messages.py writes the merged channel set back onto ai_meta, so this
    // is returned by the API and read by leadContactChannels() below.
    contact_channels?: string[];
    last_enriched_at?: string;
    confidence?: number;
    escalation?: boolean;
    buying_intent?: number;
    memory?: { summary?: string; updated_at?: string };
    follow_up_plan?: {
      status?: string;
      step?: number;
      run_at_ts?: number;
      reason?: string;
    };
  };
  assignee_id: string | null;
  bot_paused?: boolean;
};

export type LeadChannelLink = {
  account_id: string;
  channel?: string;
  external_chat_id?: string | null;
  account_label?: string;
};

/** Minimal lead shape used by lazy contact pickers. */
export type LeadChoice = {
  id: string;
  name: string;
  phone?: string;
  avatar_url?: string;
  source_channel?: string;
};

export const TAG_LABELS_FA: Record<string, string> = {
  new_lead: "لید جدید",
  high_intent: "قصد خرید بالا",
  low_intent: "قصد خرید پایین",
  price_sensitive: "حساس به قیمت",
  info_seeking: "در حال تحقیق",
  ready_to_buy: "آماده خرید",
  promoter: "راضی / معرف",
  detractor: "ناراضی",
  churn_risk: "ریسک از دست رفتن",
  needs_human: "نیاز به کارشناس",
  complaint: "شکایت",
  follow_up: "نیاز به پیگیری",
  qualified: "واجد شرایط",
  unqualified: "غیرواجد",
  handoff: "ارجاع دستی"
};

export const SENTIMENT_LABELS_FA: Record<string, string> = {
  positive: "مثبت",
  neutral: "خنثی",
  negative: "منفی"
};

export function tagLabel(key: string) {
  return TAG_LABELS_FA[key] || key;
}

export const CHANNEL_LABELS: Record<string, string> = {
  whatsapp: "واتساپ",
  divar: "دیوار",
  bale: "بله"
};

export const LEAD_SOURCE_LABELS: Record<string, string> = {
  manual: "ثبت دستی",
  whatsapp: "واتساپ",
  divar: "دیوار",
  bale: "بله",
  instagram: "اینستاگرام",
  phone: "تماس تلفنی",
  referral: "معرفی"
};

/** Small circular lead picture with an initial fallback. */
export function LeadAvatar({
  lead,
  className = "lead-avatar-sm"
}: {
  lead: Lead;
  className?: string;
}) {
  const src = mediaUrl(lead.avatar_url);
  return (
    <span className={`lead-avatar ${className}`} aria-hidden>
      {src ? (
        // eslint-disable-next-line @next/next/no-img-element
        <img src={src} alt="" />
      ) : (
        initials(leadDisplayName(lead))
      )}
    </span>
  );
}

export function leadPhone(l: { phone?: string }) {
  const p = (l.phone || "").trim();
  if (!p) return "";
  // Never treat WhatsApp contact ids or Bale peer keys as phone in the UI
  if (p.includes("@lid") || p.includes("@c.us") || p.includes("@s.whatsapp.net")) return "";
  if (p.startsWith("bale:")) return "";
  return p;
}

export function leadContactChannels(l: {
  source_channel?: string;
  contact_channels?: string[];
  ai_meta?: { contact_channels?: string[] };
  channel_links?: LeadChannelLink[];
}): string[] {
  const fromRow = (l.contact_channels || []).map((c) => c.trim().toLowerCase()).filter(Boolean);
  if (fromRow.length) return fromRow;
  const fromMeta = (l.ai_meta?.contact_channels || [])
    .map((c) => String(c).trim().toLowerCase())
    .filter(Boolean);
  if (fromMeta.length) return fromMeta;
  const fromLinks = (l.channel_links || [])
    .map((x) => (x.channel || "").trim().toLowerCase())
    .filter(Boolean);
  if (fromLinks.length) return [...new Set(fromLinks)];
  const sc = (l.source_channel || "").trim().toLowerCase();
  return sc ? [sc] : [];
}

export function leadSourceLabelsFa(l: Parameters<typeof leadContactChannels>[0]): string {
  const channels = leadContactChannels(l);
  if (!channels.length) return "";
  return channels.map((c) => LEAD_SOURCE_LABELS[c] || c).join("، ");
}

export function leadContactId(l: Lead) {
  const links = l.channel_links || [];
  if (links.length === 1 && (links[0].external_chat_id || "").trim()) {
    return (links[0].external_chat_id || "").trim();
  }
  const lid = (l.wa_lid || "").trim();
  const ext = (l.external_chat_id || "").trim();
  const p = (l.phone || "").trim();
  if (ext.startsWith("bale:")) return ext;
  if (lid) return lid;
  if (ext) return ext;
  if (p.includes("@lid") || p.includes("@c.us") || p.includes("@s.whatsapp.net")) return p;
  return "";
}

export function leadDisplayName(l: {
  name?: string;
  phone?: string;
  source_channel?: string;
}) {
  const n = (l.name || "").trim();
  const opaque =
    !n ||
    n.startsWith("bale:") ||
    n.includes("@s.whatsapp.net") ||
    n.includes("@c.us") ||
    n.endsWith("@lid");
  if (!opaque) return n;
  const phone = leadPhone(l);
  if (phone) return phone;
  if ((l.source_channel || "").toLowerCase() === "bale") return "مخاطب بله";
  return n || "بدون نام";
}

/** @deprecated Prefer leadPhone / leadContactId — kept for list fallbacks */
export function leadIdentity(l: Lead) {
  return leadPhone(l) || leadContactId(l) || l.group_id || "-";
}

export function LtrText({
  children,
  className = ""
}: {
  children: ReactNode;
  className?: string;
}) {
  return (
    <span dir="ltr" className={`ltr-text ${className}`.trim()}>
      {children}
    </span>
  );
}

export type Member = {
  user_id: string;
  display_name: string;
  phone: string;
  avatar_url?: string;
};

export type CrmTask = {
  id: string;
  title: string;
  message: string;
  status: string;
  lead_id: string | null;
  lead_name?: string;
  lead_tags?: string[];
  sprint_id?: string | null;
  assignee_id: string | null;
  due_at: string | null;
  board_order?: number;
  source?: string;
  source_message_id?: string;
  stage?: string | null;
  priority?: number;
  story_points?: number | null;
  remaining_work?: number | null;
  tags?: string[];
  acceptance?: string;
  start_at?: string | null;
  parent_id?: string | null;
  comment_count?: number;
  attachment_count?: number;
  child_count?: number;
  created_at?: string;
  updated_at?: string | null;
};

export type TaskComment = {
  id: string;
  task_id: string;
  author_id: string | null;
  body: string;
  created_at: string;
};

export type TaskAttachment = {
  id: string;
  task_id: string;
  name: string;
  mime: string;
  size: number;
  uploaded_by_id: string | null;
  created_at: string;
  url: string;
};

export type TaskHistoryItem = {
  id: string;
  task_id: string;
  actor_id: string | null;
  field: string;
  from_value: string;
  to_value: string;
  created_at: string;
};

export type CrmTaskDetail = CrmTask & {
  comments: TaskComment[];
  attachments: TaskAttachment[];
  history: TaskHistoryItem[];
  children: CrmTask[];
  parent_title?: string;
};

export const PRIORITY_LABELS: Record<number, string> = {
  1: "بحرانی",
  2: "بالا",
  3: "متوسط",
  4: "پایین"
};

export function priorityLabel(value: number | undefined) {
  return PRIORITY_LABELS[value || 2] || PRIORITY_LABELS[2];
}

export function taskKey(id: string) {
  return `#${(id || "").slice(0, 6).toUpperCase()}`;
}

/** Keep modal open when the task list refresh fails or lags behind the open selection. */
export function syncOpenTaskWithList(prev: CrmTask | null, tasks: CrmTask[]): CrmTask | null {
  if (!prev) return prev;
  return tasks.find((t) => t.id === prev.id) || prev;
}

export const TASK_HISTORY_LABELS: Record<string, string> = {
  created: "ایجاد شد",
  title: "عنوان",
  description: "توضیحات",
  status: "وضعیت",
  assignee: "ارجاع",
  sprint: "اسپرینت",
  due_at: "سررسید",
  start_at: "شروع",
  priority: "اولویت",
  tags: "برچسب‌ها",
  parent: "والد",
  comment: "نظر",
  attachment: "پیوست",
  attachment_removed: "حذف پیوست"
};

export type CrmSprint = {
  id: string;
  title: string;
  goal: string;
  starts_on: string | null;
  ends_on: string | null;
  created_at: string;
};

export function activeSprintId(sprints: CrmSprint[], now = new Date()) {
  const today = [
    now.getFullYear(),
    String(now.getMonth() + 1).padStart(2, "0"),
    String(now.getDate()).padStart(2, "0")
  ].join("-");
  return sprints
    .filter(
      (sprint) =>
        sprint.starts_on &&
        sprint.ends_on &&
        sprint.starts_on.slice(0, 10) <= today &&
        sprint.ends_on.slice(0, 10) >= today
    )
    .sort((a, b) => (b.starts_on || "").localeCompare(a.starts_on || ""))[0]?.id || "";
}

export const SETUP_TASK_HREF: Record<string, string> = {
  "setup:whatsapp": "/channels?connect=whatsapp",
  "setup:divar": "/channels?connect=divar",
  "setup:bale": "/channels?connect=bale"
};

export function isSetupChannelTask(t: { source_message_id?: string | null }) {
  const key = (t.source_message_id || "").trim();
  return key === "setup:whatsapp" || key === "setup:divar" || key === "setup:bale";
}

export function setupTaskHref(t: {
  source_message_id?: string | null;
  status?: string;
}) {
  if (t.status === "done" || t.status === "cancelled") return null;
  const key = (t.source_message_id || "").trim();
  return SETUP_TASK_HREF[key] || null;
}

export const TASK_STATUSES = ["open", "in_progress", "done", "cancelled"] as const;

export const TASK_STATUS_LABELS: Record<string, string> = {
  open: "باز",
  in_progress: "در حال انجام",
  done: "انجام‌شده",
  cancelled: "لغو شده"
};

export const TASK_STATUS_DOT: Record<string, string> = {
  open: "new",
  in_progress: "follow",
  done: "buy",
  cancelled: "closed"
};

export function leadHref(leadId: string) {
  return `/leads?lead=${encodeURIComponent(leadId)}`;
}

type TaskViewFilters = {
  priority?: string | null;
  assignee?: string | null;
  due?: string | null;
};

function tasksQuery(
  opts?: {
    leadId?: string | null;
    tag?: string | null;
    sprintId?: string | null;
  } & TaskViewFilters
) {
  const params = new URLSearchParams();
  if (opts?.leadId) params.set("lead", opts.leadId);
  if (opts?.tag) params.set("tag", opts.tag);
  if (opts?.sprintId !== undefined && opts.sprintId !== null) {
    params.set("sprint", opts.sprintId || "all");
  }
  if (opts?.priority) params.set("priority", opts.priority);
  if (opts?.assignee) params.set("assignee", opts.assignee);
  if (opts?.due) params.set("due", opts.due);
  const q = params.toString();
  return q ? `?${q}` : "";
}

export function tasksBoardHref(
  leadId?: string | null,
  tag?: string | null,
  sprintId?: string | null,
  filters?: TaskViewFilters
) {
  return `/tasks${tasksQuery({ leadId, tag, sprintId, ...filters })}`;
}

/** Board URL that opts out of the mobile→list default redirect. */
export function tasksBoardHrefExplicit(
  leadId?: string | null,
  tag?: string | null,
  sprintId?: string | null,
  filters?: TaskViewFilters
) {
  const base = tasksBoardHref(leadId, tag, sprintId, filters);
  return base.includes("?") ? `${base}&layout=board` : `${base}?layout=board`;
}

export function tasksListHref(
  leadId?: string | null,
  tag?: string | null,
  sprintId?: string | null,
  filters?: TaskViewFilters
) {
  return `/tasks/list${tasksQuery({ leadId, tag, sprintId, ...filters })}`;
}

export function tasksByTagHref(tag: string) {
  return tasksBoardHref(null, tag);
}

export const STAGES = ["جدید", "پیگیری", "پیشنهاد", "خرید", "بسته"] as const;

export const STAGE_DOT: Record<string, string> = {
  جدید: "new",
  پیگیری: "follow",
  پیشنهاد: "offer",
  خرید: "buy",
  بسته: "closed"
};

export function memberLabel(m: Member | undefined) {
  if (!m) return "";
  return m.display_name || m.phone || "";
}

/** Circular team-member picture with an initial fallback. */
export function MemberAvatar({
  member,
  className = "avatar-sm"
}: {
  member: Member | undefined;
  className?: string;
}) {
  const src = mediaUrl(member?.avatar_url);
  return (
    <span className={`avatar-sm member-avatar ${className}`.trim()} aria-hidden>
      {src ? (
        // eslint-disable-next-line @next/next/no-img-element
        <img src={src} alt="" />
      ) : (
        initials(memberLabel(member))
      )}
    </span>
  );
}

export function initials(text: string) {
  return (text || "?").trim().slice(0, 1);
}

export function TaskViewToggle({
  mode,
  leadId,
  tag,
  sprintId,
  priority,
  assignee,
  due
}: {
  mode: "list" | "board" | "calendar";
  leadId?: string | null;
  tag?: string | null;
  sprintId?: string | null;
  priority?: string | null;
  assignee?: string | null;
  due?: string | null;
}) {
  const filters = { priority, assignee, due };
  return (
    <div className="view-toggle">
      <Link
        href={tasksListHref(leadId, tag, sprintId, filters)}
        className={mode === "list" ? "active" : ""}
      >
        لیست
      </Link>
      <Link
        href={tasksBoardHrefExplicit(leadId, tag, sprintId, filters)}
        className={mode === "board" ? "active" : ""}
      >
        برد کانبان
      </Link>
      <Link href="/tasks/calendar" className={mode === "calendar" ? "active" : ""}>
        تقویم
      </Link>
    </div>
  );
}
