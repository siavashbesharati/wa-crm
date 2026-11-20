"use client";

import Link from "next/link";
import type { ReactNode } from "react";

export type Lead = {
  id: string;
  name: string;
  phone: string;
  first_name?: string;
  last_name?: string;
  email?: string;
  lead_type?: string;
  property_type?: string;
  city?: string;
  region?: string;
  address?: string;
  budget?: number | null;
  group_id: string;
  external_chat_id?: string | null;
  wa_lid?: string;
  post_token?: string;
  source_channel?: string;
  chat_type?: string;
  stage: string;
  board_order?: number;
  tags: string[];
  notes: string;
  lead_score?: number;
  ai_meta?: {
    sentiment?: string;
    suggested_stage?: string;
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

export const LEAD_TYPE_LABELS: Record<string, string> = {
  buyer: "خریدار",
  seller: "فروشنده",
  tenant: "مستاجر",
  landlord: "مالک",
  investor: "سرمایه‌گذار"
};

export const PROPERTY_TYPE_LABELS: Record<string, string> = {
  apartment: "آپارتمان",
  villa: "ویلا",
  land: "زمین",
  office: "اداری",
  commercial: "تجاری",
  old_building: "کلنگی"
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

export function leadTypeLabel(value?: string) {
  return value ? LEAD_TYPE_LABELS[value] || value : "";
}

export function propertyTypeLabel(value?: string) {
  return value ? PROPERTY_TYPE_LABELS[value] || value : "";
}

export function formatBudget(value?: number | null) {
  if (value == null || Number.isNaN(Number(value))) return "";
  return `${Number(value).toLocaleString("fa-IR")} تومان`;
}

export function leadPhone(l: Lead) {
  const p = (l.phone || "").trim();
  if (!p) return "";
  // Never treat WhatsApp contact ids or Bale peer keys as phone in the UI
  if (p.includes("@lid") || p.includes("@c.us") || p.includes("@s.whatsapp.net")) return "";
  if (p.startsWith("bale:")) return "";
  return p;
}

export function leadContactId(l: Lead) {
  const lid = (l.wa_lid || "").trim();
  const ext = (l.external_chat_id || "").trim();
  const p = (l.phone || "").trim();
  if (ext.startsWith("bale:")) return ext;
  if (lid) return lid;
  if (ext) return ext;
  if (p.includes("@lid") || p.includes("@c.us") || p.includes("@s.whatsapp.net")) return p;
  return "";
}

export function leadDisplayName(l: Lead) {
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

export type Member = { user_id: string; display_name: string; phone: string };

export type CrmTask = {
  id: string;
  title: string;
  message: string;
  status: string;
  lead_id: string | null;
  sprint_id?: string | null;
  assignee_id: string | null;
  due_at: string | null;
  board_order?: number;
  source?: string;
  source_message_id?: string;
  item_type?: string;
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

export const WORK_ITEM_TYPES = ["epic", "feature", "story", "task", "bug"] as const;
export type WorkItemType = (typeof WORK_ITEM_TYPES)[number];

export const WORK_ITEM_TYPE_META: Record<
  string,
  { label: string; icon: string; tone: string }
> = {
  epic: { label: "اپیک", icon: "fa-crown", tone: "epic" },
  feature: { label: "فیچر", icon: "fa-trophy", tone: "feature" },
  story: { label: "استوری", icon: "fa-bookmark", tone: "story" },
  task: { label: "تسک", icon: "fa-list-check", tone: "task" },
  bug: { label: "باگ", icon: "fa-bug", tone: "bug" }
};

export function workItemTypeMeta(type: string | undefined) {
  return WORK_ITEM_TYPE_META[type || "task"] || WORK_ITEM_TYPE_META.task;
}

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

export const TASK_HISTORY_LABELS: Record<string, string> = {
  created: "ایجاد شد",
  title: "عنوان",
  description: "توضیحات",
  status: "وضعیت",
  assignee: "ارجاع",
  sprint: "اسپرینت",
  due_at: "سررسید",
  start_at: "شروع",
  type: "نوع",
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

function tasksQuery(opts?: { leadId?: string | null; tag?: string | null; sprintId?: string | null }) {
  const params = new URLSearchParams();
  if (opts?.leadId) params.set("lead", opts.leadId);
  if (opts?.tag) params.set("tag", opts.tag);
  if (opts?.sprintId !== undefined && opts.sprintId !== null) {
    params.set("sprint", opts.sprintId || "all");
  }
  const q = params.toString();
  return q ? `?${q}` : "";
}

export function tasksBoardHref(leadId?: string | null, tag?: string | null, sprintId?: string | null) {
  return `/tasks${tasksQuery({ leadId, tag, sprintId })}`;
}

/** Board URL that opts out of the mobile→list default redirect. */
export function tasksBoardHrefExplicit(
  leadId?: string | null,
  tag?: string | null,
  sprintId?: string | null
) {
  const base = tasksBoardHref(leadId, tag, sprintId);
  return base.includes("?") ? `${base}&layout=board` : `${base}?layout=board`;
}

export function tasksListHref(leadId?: string | null, tag?: string | null, sprintId?: string | null) {
  return `/tasks/list${tasksQuery({ leadId, tag, sprintId })}`;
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

export function initials(text: string) {
  return (text || "?").trim().slice(0, 1);
}

export function TaskViewToggle({
  mode,
  leadId,
  tag,
  sprintId
}: {
  mode: "list" | "board";
  leadId?: string | null;
  tag?: string | null;
  sprintId?: string | null;
}) {
  return (
    <div className="view-toggle">
      <Link href={tasksListHref(leadId, tag, sprintId)} className={mode === "list" ? "active" : ""}>
        لیست
      </Link>
      <Link
        href={tasksBoardHrefExplicit(leadId, tag, sprintId)}
        className={mode === "board" ? "active" : ""}
      >
        برد کانبان
      </Link>
    </div>
  );
}
