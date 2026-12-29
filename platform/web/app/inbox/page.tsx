"use client";

import {
  Suspense,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type TouchEvent
} from "react";
import { createPortal } from "react-dom";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import Shell from "@/components/Shell";
import { Button } from "@/components/ui/Button";
import { EmptyState } from "@/components/ui/Card";
import { PageLoading } from "@/components/ui/Spinner";
import { ReminderBell } from "@/components/ui/ReminderBell";
import { IconBack } from "@/components/ui/Icons";
import {
  initials,
  leadHref,
  leadDisplayName,
  leadPhone,
  leadContactChannels,
  tagLabel,
  CHANNEL_LABELS,
  SENTIMENT_LABELS_FA,
  type CrmTask,
  type Lead,
  type Member
} from "@/components/crm/shared";
import { ChannelBadge, ChannelBrand } from "@/components/channels/brand";
import { LeadModal } from "@/components/crm/LeadModal";
import { TaskCreateModal } from "@/components/crm/TaskCreateModal";
import { TaskDetailModal } from "@/components/crm/TaskDetailModal";
import { api, resolveApiBaseUrl } from "@/lib/api";
import { linkifyMessageText } from "@/lib/linkify";
import { useMutation } from "@/lib/useApi";
import { useToast } from "@/components/ui/Toast";

type ThreadAccount = {
  account_id: string;
  chat_name: string;
  external_chat_id?: string | null;
  channel?: string;
  account_label?: string;
  linked?: boolean;
  message_count?: number;
  last_at?: string;
  inbound_last_at?: string;
};

type Thread = {
  lead: {
    id: string;
    name: string;
    phone: string;
    stage: string;
    source_channel?: string;
    contact_channels?: string[];
    external_chat_id?: string | null;
    tags?: string[];
    lead_score?: number;
    bot_paused?: boolean;
    notes?: string;
    assignee_id?: string | null;
    ai_meta?: {
      sentiment?: string;
      suggested_stage?: string;
      confidence?: number;
      escalation?: boolean;
      wa_agent?: { id?: string; name?: string };
      wa_username?: string;
    };
  };
  accounts: ThreadAccount[];
  reply_account_id?: string;
  reply_channel?: string;
  reply_account_label?: string;
  reply_reason?: string;
  last_message: {
    body: string;
    direction: string;
    created_at: string;
    account_id?: string;
  } | null;
};

/** Fixed overlays open against the reading direction, so an RTL menu grows leftwards. */
function placeFixed(x: number, y: number, w: number, h: number, gap = 6) {
  const rtl = document.documentElement.dir === "rtl";
  const left = Math.max(8, Math.min(rtl ? x - w : x, window.innerWidth - w - 8));
  const flip = y + h > window.innerHeight - 8;
  return { left, top: Math.max(8, flip ? y - h - gap : y) };
}

type ContactMenuState = { thread: Thread; x: number; y: number };

function threadLead(t: Thread): Lead {
  return {
    id: t.lead.id,
    name: t.lead.name,
    phone: t.lead.phone,
    group_id: "",
    external_chat_id: t.lead.external_chat_id,
    source_channel: t.lead.source_channel,
    contact_channels: t.lead.contact_channels,
    channel_links: t.accounts.map((a) => ({
      account_id: a.account_id,
      channel: a.channel,
      external_chat_id: a.external_chat_id,
      account_label: a.account_label
    })),
    stage: t.lead.stage,
    tags: t.lead.tags || [],
    notes: t.lead.notes || "",
    assignee_id: t.lead.assignee_id || null
  };
}

type WaAgentRow = {
  id: string;
  name: string;
  device_id: number;
  is_me: boolean;
  deleted: boolean;
  member_id: string;
  member_name: string;
};

type Message = {
  id: string;
  account_id?: string;
  body: string;
  direction: string;
  sender_type: string;
  sender_name?: string;
  created_at: string;
  media_type?: string;
  media_url?: string;
  media_token?: string;
  media_name?: string;
  transcription?: string;
  delivery_status?: string;
  wa_message_id?: string;
};

type Attachment = {
  media_type: string;
  media_name: string;
  media_url: string;
};

type OutboundButtonDraft = {
  type: "url" | "copy" | "reply";
  label: string;
  value: string;
};

type LocationDraft = {
  lat: number;
  lng: number;
  name: string;
  request: boolean;
};

type PollDraft = {
  name: string;
  options: string[];
};

type CatalogProduct = {
  id: string;
  name: string;
  description: string;
  price: number;
  currency: string;
  image_url: string;
  url: string;
  availability: string;
};

type ChannelFilter = "all" | "whatsapp" | "divar" | "bale";

const REACTION_EMOJIS = ["👍", "❤️", "😂", "😮", "😢", "🙏"];

type SuggestDraft = {
  reply: string;
  confidence: number;
  sources: string[];
};

/** The line the conversation is currently on: the account the buyer last used. */
function replyLine(t: Thread): ThreadAccount | null {
  const id = t.reply_account_id || "";
  return (t.accounts || []).find((a) => a.account_id === id) || null;
}

/**
 * Channels in the order the traffic says they matter. Lead metadata is the fallback, not
 * the authority — it remembers where a person arrived, not where they are talking now.
 */
function threadChannels(t: Thread): string[] {
  const fromLines = (t.accounts || [])
    .map((a) => (a.channel || "").trim().toLowerCase())
    .filter(Boolean);
  if (fromLines.length) return [...new Set(fromLines)];
  return leadContactChannels(threadLead(t));
}

function channelOf(t: Thread) {
  return (
    (replyLine(t)?.channel || "").toLowerCase() ||
    (t.reply_channel || "").toLowerCase() ||
    threadChannels(t)[0] ||
    ""
  );
}

/** Every line this thread could leave from, active one first. */
function threadLines(t: Thread): ThreadAccount[] {
  return (t.accounts || []).filter((a) => (a.channel || "").trim());
}

function lineOf(accounts: ThreadAccount[], accountId?: string | null): ThreadAccount | null {
  if (!accountId) return null;
  return accounts.find((a) => a.account_id === accountId) || null;
}

/** Extract coords from a Google Maps link or a "lat,lng" pair. */
function parseCoords(input: string): { lat: number; lng: number } | null {
  const s = input.trim();
  if (!s) return null;
  const patterns = [
    /@(-?\d{1,3}(?:\.\d+)?),\s*(-?\d{1,3}(?:\.\d+)?)/,
    /[?&]q=(-?\d{1,3}(?:\.\d+)?),\s*(-?\d{1,3}(?:\.\d+)?)/,
    /!3d(-?\d{1,3}(?:\.\d+)?)!4d(-?\d{1,3}(?:\.\d+)?)/,
    /^(-?\d{1,3}(?:\.\d+)?)\s*,\s*(-?\d{1,3}(?:\.\d+)?)$/,
  ];
  for (const p of patterns) {
    const m = p.exec(s);
    if (m) {
      const lat = Number(m[1]);
      const lng = Number(m[2]);
      if (
        Number.isFinite(lat) &&
        Number.isFinite(lng) &&
        Math.abs(lat) <= 90 &&
        Math.abs(lng) <= 180 &&
        (lat !== 0 || lng !== 0)
      ) {
        return { lat, lng };
      }
    }
  }
  return null;
}

function formatProductPrice(p: Pick<CatalogProduct, "price" | "currency">) {
  const amount = (p.price || 0) / 1000;
  const s = amount.toLocaleString("fa-IR", { maximumFractionDigits: 2 });
  return p.currency ? `${s} ${p.currency}` : s;
}

/**
 * Reply on the line the customer used. There is deliberately no "first account" fallback:
 * that is what sent WhatsApp conversations out over Bale.
 */
function pickAccountId(t: Thread, msgs?: Message[]): string | null {
  const lines = t.accounts || [];
  const onLine = (id?: string | null) =>
    id && lines.some((a) => a.account_id === id) ? id : null;
  // /messages/inbox is newest-first — reversing it would pick the *oldest* inbound.
  const newestFirst = msgs || [];
  const inbound = newestFirst.find(
    (m) => m.direction === "inbound" && m.account_id
  )?.account_id;
  const spoke = newestFirst.find((m) => m.account_id)?.account_id;
  return (
    onLine(inbound) ||
    onLine(t.reply_account_id) ||
    onLine(spoke) ||
    inbound ||
    t.reply_account_id ||
    null
  );
}

function formatTime(iso?: string) {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const now = new Date();
  const sameDay =
    d.getFullYear() === now.getFullYear() &&
    d.getMonth() === now.getMonth() &&
    d.getDate() === now.getDate();
  if (sameDay) {
    return d.toLocaleTimeString("fa-IR", { hour: "2-digit", minute: "2-digit" });
  }
  return d.toLocaleDateString("fa-IR", { month: "short", day: "numeric" });
}

function dayKey(iso: string) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
}

function dayLabel(iso: string) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const now = new Date();
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const that = new Date(d.getFullYear(), d.getMonth(), d.getDate());
  const diff = (today.getTime() - that.getTime()) / 86400000;
  if (diff === 0) return "امروز";
  if (diff === 1) return "دیروز";
  return d.toLocaleDateString("fa-IR", { weekday: "long", month: "long", day: "numeric" });
}

function displayMessageBody(body: string, mediaType?: string) {
  const raw = (body || "").trim();
  const mt = (mediaType || "").toLowerCase();
  const isMedia = mt && mt !== "text";

  if (isMedia) {
    const label = raw.replace(/^\[|\]$/g, "").trim();
    if (mt === "image") return label ? `تصویر ارسال شد — ${label}` : "تصویر ارسال شد";
    if (mt === "document") return label ? `فایل ارسال شد — ${label}` : "فایل ارسال شد";
    if (mt === "video") return label ? `ویدیو ارسال شد — ${label}` : "ویدیو ارسال شد";
    if (mt === "audio") return label ? `پیام صوتی ارسال شد — ${label}` : "پیام صوتی ارسال شد";
    if (mt === "sticker") return "استیکر ارسال شد";
    return label || "پیوست ارسال شد";
  }

  if (!raw || raw === "[]") {
    return "پیام بدون متن";
  }
  // Connector placeholders like [sticker] / [تصویر]
  const m = raw.match(/^\[([^\]]+)\]$/);
  if (m) return m[1];
  return raw;
}

function isMediaLog(mediaType?: string) {
  const mt = (mediaType || "").toLowerCase();
  return !!mt && mt !== "text";
}

// The poll list strips data: URLs and hands a signed token instead: one fetch per media,
// then the browser cache holds it. An inline data:/http URL still works for a cold open
// or a message the operator just sent.
function mediaSrc(m: Message): string {
  const raw = m.media_url || "";
  if (raw.startsWith("data:") || raw.startsWith("http")) return raw;
  if (m.media_token) return `${resolveApiBaseUrl()}${m.media_token}`;
  return raw;
}

function isPlaceholderBody(body: string, mediaType?: string) {
  if (isMediaLog(mediaType)) return true;
  const raw = (body || "").trim();
  return !raw || raw === "[]" || /^\[([^\]]+)\]$/.test(raw);
}

function MediaLogIcon({ type }: { type?: string }) {
  const mt = (type || "").toLowerCase();
  const label =
    mt === "image"
      ? "تصویر"
      : mt === "document"
        ? "فایل"
        : mt === "video"
          ? "ویدیو"
          : mt === "audio"
            ? "صوت"
            : "پیوست";
  return (
    <span className="bubble-media-chip" aria-hidden>
      {mt === "image" ? "🖼" : mt === "document" ? "📄" : mt === "video" ? "🎬" : "📎"}
      <span>{label}</span>
    </span>
  );
}

function SenderBadge({ type, name }: { type: string; name?: string }) {
  if (type === "ai") {
    return <span className="msg-sender-badge ai">هوش مصنوعی</span>;
  }
  return <span className="msg-sender-badge agent">{name || "شما"}</span>;
}

function DeliveryTicks({ status }: { status?: string }) {
  const s = (status || "").toLowerCase();
  if (!s || s === "pending") {
    return (
      <span className="msg-ticks pending" title="در صف ارسال" aria-label="در صف ارسال">
        ✓
      </span>
    );
  }
  if (s === "failed") {
    return (
      <span className="msg-ticks failed" title="ارسال نشد" aria-label="ارسال نشد">
        ✕
      </span>
    );
  }
  if (s === "sent") {
    return (
      <span className="msg-ticks sent" title="ارسال شد" aria-label="ارسال شد">
        ✓
      </span>
    );
  }
  if (s === "revoked") {
    return (
      <span className="msg-ticks revoked" title="حذف شد" aria-label="حذف شد">
        حذف شد
      </span>
    );
  }
  if (s === "scheduled") {
    return (
      <span className="msg-ticks scheduled" title="زمان‌بندی‌شده" aria-label="زمان‌بندی‌شده">
        ⏰
      </span>
    );
  }
  if (s === "delivered") {
    return (
      <span className="msg-ticks delivered" title="تحویل شد" aria-label="تحویل شد">
        ✓✓
      </span>
    );
  }
  if (s === "read" || s === "played") {
    return (
      <span className="msg-ticks read" title="دیده شد" aria-label="دیده شد">
        ✓✓
      </span>
    );
  }
  return null;
}

function isRiskLead(lead: Thread["lead"]) {
  const tags = lead.tags || [];
  const sentiment = lead.ai_meta?.sentiment;
  const hardRisk = tags.some((t) =>
    ["churn_risk", "detractor", "complaint"].includes(t)
  );
  const needsHuman = tags.includes("needs_human");
  // needs_human alone with neutral/positive tone is not shown as risk
  return (
    !!lead.ai_meta?.escalation ||
    sentiment === "negative" ||
    hardRisk ||
    (needsHuman && sentiment === "negative")
  );
}

function InboxPageInner() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const [threads, setThreads] = useState<Thread[]>([]);
  const [active, setActive] = useState<Thread | null>(null);
  const [activeAccountId, setActiveAccountId] = useState<string | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [text, setText] = useState("");
  const [loading, setLoading] = useState(true);
  const [opening, setOpening] = useState(false);
  const [q, setQ] = useState("");
  const [channelFilter, setChannelFilter] = useState<ChannelFilter>("all");
  const [allowSuggest, setAllowSuggest] = useState(true);
  const [suggestBusy, setSuggestBusy] = useState(false);
  const [draft, setDraft] = useState<SuggestDraft | null>(null);
  const [typing, setTyping] = useState(false);
  const [typingKind, setTypingKind] = useState<"composing" | "recording" | "">("");
  const [members, setMembers] = useState<Member[]>([]);
  const [contactMenu, setContactMenu] = useState<ContactMenuState | null>(null);
  const [contactMenuPos, setContactMenuPos] = useState({ left: 0, top: 0 });
  const [contactMenuPlaced, setContactMenuPlaced] = useState(false);
  const [headPopOpen, setHeadPopOpen] = useState(false);
  const [headPopPos, setHeadPopPos] = useState({ left: 0, top: 0 });
  const [headPopPlaced, setHeadPopPlaced] = useState(false);
  const [taskLeadId, setTaskLeadId] = useState("");
  const [contactModalLead, setContactModalLead] = useState<Lead | null>(null);
  const [editContactOnOpen, setEditContactOnOpen] = useState(false);
  const [detailTask, setDetailTask] = useState<CrmTask | null>(null);
  const [attachment, setAttachment] = useState<Attachment | null>(null);
  const [buttons, setButtons] = useState<OutboundButtonDraft[]>([]);
  const [btnEditorOpen, setBtnEditorOpen] = useState(false);
  // Message id whose emoji/action strip is open (WhatsApp-style bubble actions)
  const [actionBarFor, setActionBarFor] = useState<string | null>(null);
  const [catalogOpen, setCatalogOpen] = useState(false);
  const [catalogProducts, setCatalogProducts] = useState<CatalogProduct[]>([]);
  const [catalogLoading, setCatalogLoading] = useState(false);
  const [catalogError, setCatalogError] = useState("");
  const [selectedProduct, setSelectedProduct] = useState<CatalogProduct | null>(null);
  // WhatsApp Business chat assignment
  const [waAssignOpen, setWaAssignOpen] = useState(false);
  const [waAgents, setWaAgents] = useState<WaAgentRow[]>([]);
  const [waAgentsLoading, setWaAgentsLoading] = useState(false);
  const [waAgentsError, setWaAgentsError] = useState("");
  // Find-and-chat by WhatsApp @username
  const [waResolveOpen, setWaResolveOpen] = useState(false);
  const [waResolveUsername, setWaResolveUsername] = useState("");
  const [waResolveKey, setWaResolveKey] = useState("");
  const [waResolveNeedsKey, setWaResolveNeedsKey] = useState(false);
  const [waResolveError, setWaResolveError] = useState("");
  // Location editor (map pin / request customer's location)
  const [locEditorOpen, setLocEditorOpen] = useState(false);
  const [locMode, setLocMode] = useState<"pin" | "request">("pin");
  const [locInput, setLocInput] = useState("");
  const [locName, setLocName] = useState("");
  const [locationDraft, setLocationDraft] = useState<LocationDraft | null>(null);
  // Poll editor
  const [pollEditorOpen, setPollEditorOpen] = useState(false);
  const [pollName, setPollName] = useState("");
  const [pollOptions, setPollOptions] = useState<string[]>(["", ""]);
  const [pollDraft, setPollDraft] = useState<PollDraft | null>(null);
  // Schedule editor (WhatsApp native scheduled text)
  const [schedEditorOpen, setSchedEditorOpen] = useState(false);
  const [schedAt, setSchedAt] = useState("");
  const [scheduledFor, setScheduledFor] = useState<string>("");
  const [btnType, setBtnType] = useState<OutboundButtonDraft["type"]>("url");
  const [btnLabel, setBtnLabel] = useState("");
  const [btnValue, setBtnValue] = useState("");
  const { busy, run } = useMutation();
  const toast = useToast();
  const scroller = useRef<HTMLDivElement>(null);
  const contactMenuRef = useRef<HTMLDivElement>(null);
  const headPopRef = useRef<HTMLDivElement>(null);
  const headPopBtnRef = useRef<HTMLButtonElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const typingTimer = useRef<number | null>(null);
  const longPressTimer = useRef<number | null>(null);
  const suppressClickTimer = useRef<number | null>(null);
  const touchOrigin = useRef<{ x: number; y: number } | null>(null);
  const suppressNextRowClick = useRef(false);
  const lastTypingSent = useRef(0);
  const openedFromQuery = useRef(false);
  const linePinned = useRef(false);
  // Delta-poll cursor for the open thread: the id (and time) of the newest row we hold.
  const inboxCursor = useRef<{ id: string; at: string }>({ id: "", at: "" });

  async function load(opts?: { quiet?: boolean }) {
    if (!opts?.quiet) setLoading(true);
    try {
      const rows = await api<Thread[]>("/messages/threads");
      setThreads(rows);
      setActive((cur) => {
        if (!cur) return cur;
        return rows.find((r) => r.lead.id === cur.lead.id) || cur;
      });
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    load();
    (async () => {
      try {
        const p = await api<{ plan_allows_suggest?: boolean }>("/ai/policy");
        setAllowSuggest(p.plan_allows_suggest !== false);
      } catch {
        setAllowSuggest(true);
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    let alive = true;
    api<Member[]>("/orgs/members")
      .then((rows) => {
        if (alive) setMembers(rows);
      })
      .catch((e) => {
        if (alive) toast.push(e instanceof Error ? e.message : "خطا", "err");
      });
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!contactMenu) return;
    function onPointerDown(event: PointerEvent) {
      if (event.target instanceof Node && !contactMenuRef.current?.contains(event.target)) {
        setContactMenu(null);
      }
    }
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") setContactMenu(null);
    }
    function closeMenu() {
      setContactMenu(null);
    }
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    window.addEventListener("resize", closeMenu);
    window.addEventListener("scroll", closeMenu, true);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("resize", closeMenu);
      window.removeEventListener("scroll", closeMenu, true);
    };
  }, [contactMenu]);

  useLayoutEffect(() => {
    if (!contactMenu) {
      setContactMenuPlaced(false);
      return;
    }
    const box = contactMenuRef.current?.getBoundingClientRect();
    if (!box) return;
    setContactMenuPos(placeFixed(contactMenu.x, contactMenu.y, box.width, box.height));
    setContactMenuPlaced(true);
  }, [contactMenu]);

  const placeHeadPop = useCallback(() => {
    const btn = headPopBtnRef.current;
    const pop = headPopRef.current;
    if (!btn || !pop) return;
    const rect = btn.getBoundingClientRect();
    const box = pop.getBoundingClientRect();
    setHeadPopPos(placeFixed(rect.right, rect.bottom + 6, box.width, box.height, 12));
    setHeadPopPlaced(true);
  }, []);

  useLayoutEffect(() => {
    if (!headPopOpen) {
      setHeadPopPlaced(false);
      return;
    }
    placeHeadPop();
  }, [headPopOpen, active, placeHeadPop]);

  useEffect(() => {
    if (!headPopOpen) return;
    function onPointerDown(event: PointerEvent) {
      const target = event.target as Node;
      if (headPopRef.current?.contains(target) || headPopBtnRef.current?.contains(target)) return;
      setHeadPopOpen(false);
    }
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape") setHeadPopOpen(false);
    }
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKey);
    window.addEventListener("resize", placeHeadPop);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKey);
      window.removeEventListener("resize", placeHeadPop);
    };
  }, [headPopOpen, placeHeadPop]);

  useEffect(
    () => () => {
      if (longPressTimer.current != null) window.clearTimeout(longPressTimer.current);
      if (suppressClickTimer.current != null) window.clearTimeout(suppressClickTimer.current);
    },
    []
  );

  useEffect(() => {
    if (loading || openedFromQuery.current) return;
    const leadId = searchParams.get("lead");
    if (!leadId) return;
    const match = threads.find((t) => t.lead.id === leadId);
    if (!match) return;
    openedFromQuery.current = true;
    void openThread(match).finally(() => {
      router.replace("/inbox");
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loading, threads, searchParams]);

  const filtered = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return threads.filter((t) => {
      if (channelFilter !== "all" && !threadChannels(t).includes(channelFilter)) return false;
      if (!needle) return true;
      return (
        leadDisplayName(threadLead(t)).toLowerCase().includes(needle) ||
        t.lead.name.toLowerCase().includes(needle) ||
        (t.lead.phone || "").includes(needle) ||
        (t.lead.external_chat_id || "").toLowerCase().includes(needle) ||
        (t.last_message?.body || "").toLowerCase().includes(needle) ||
        (t.lead.tags || []).some((tag) => tag.toLowerCase().includes(needle))
      );
    });
  }, [threads, q, channelFilter]);

  const chronological = useMemo(() => [...messages].reverse(), [messages]);
  const sendLine = useMemo(
    () => (active ? lineOf(active.accounts || [], activeAccountId) : null),
    [active, activeAccountId]
  );
  // Media + interactive buttons ship over the WhatsApp connector only, and which connector
  // carries the message is the chosen reply line — not whatever the lead row says.
  const sendChannel = (
    (sendLine?.channel || (active ? channelOf(active) : "") || "")
  ).toLowerCase();
  const isWaThread = !!active && sendChannel === "whatsapp";
  const multiChannel = !!active && threadChannels(active).length > 1;
  const offRoute =
    !!active && !!activeAccountId && !!active.reply_account_id &&
    activeAccountId !== active.reply_account_id;
  const channelOfMessage = useCallback(
    (accountId?: string) => (active ? (lineOf(active.accounts || [], accountId)?.channel || "") : ""),
    [active]
  );

  useEffect(() => {
    const el = scroller.current;
    if (!el) return;
    el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  }, [chronological.length, opening, active?.lead.id]);

  async function openThread(t: Thread, opts?: { quiet?: boolean }) {
    setActive(t);
    linePinned.current = false;
    setDraft(null);
    setHeadPopOpen(false);
    setActionBarFor(null);
    setSelectedProduct(null);
    setCatalogOpen(false);
    setWaAssignOpen(false);
    setLocEditorOpen(false);
    setLocationDraft(null);
    setPollEditorOpen(false);
    setPollDraft(null);
    setSchedEditorOpen(false);
    setScheduledFor("");
    if (!opts?.quiet) {
      setOpening(true);
      setTyping(false);
      setTypingKind("");
    }
    try {
      const msgs = await api<Message[]>(`/messages/inbox?lead_id=${t.lead.id}`);
      setMessages(msgs);
      const lastOpen = msgs[msgs.length - 1];
      inboxCursor.current = lastOpen ? { id: lastOpen.id, at: lastOpen.created_at } : { id: "", at: "" };
      const accountId = pickAccountId(t, msgs);
      setActiveAccountId(accountId);
      // Subscribe so we receive their composing / online updates
      if (!opts?.quiet && accountId) {
        void api("/messages/presence/subscribe", {
          method: "POST",
          body: JSON.stringify({
            lead_id: t.lead.id,
            account_id: accountId
          })
        }).catch(() => undefined);
      }
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    } finally {
      setOpening(false);
    }
  }

  function clearTypingTimer() {
    if (typingTimer.current != null) {
      window.clearTimeout(typingTimer.current);
      typingTimer.current = null;
    }
  }

  function openContactMenu(thread: Thread, x: number, y: number) {
    setContactMenu({ thread, x, y });
  }

  async function openContactModal(thread: Thread, edit: boolean) {
    setContactMenu(null);
    try {
      const lead = await api<Lead>(`/leads/${encodeURIComponent(thread.lead.id)}`);
      setEditContactOnOpen(edit);
      setContactModalLead(lead);
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    }
  }

  function clearLongPressTimer() {
    if (longPressTimer.current != null) {
      window.clearTimeout(longPressTimer.current);
      longPressTimer.current = null;
    }
  }

  function onContactTouchStart(event: TouchEvent<HTMLButtonElement>, thread: Thread) {
    if (event.touches.length !== 1) return;
    clearLongPressTimer();
    const { clientX, clientY } = event.touches[0];
    touchOrigin.current = { x: clientX, y: clientY };
    longPressTimer.current = window.setTimeout(() => {
      suppressNextRowClick.current = true;
      suppressClickTimer.current = window.setTimeout(() => {
        suppressNextRowClick.current = false;
      }, 1000);
      openContactMenu(thread, clientX, clientY);
    }, 500);
  }

  function onContactTouchMove(event: TouchEvent<HTMLButtonElement>) {
    const origin = touchOrigin.current;
    const touch = event.touches[0];
    if (origin && touch && (Math.abs(touch.clientX - origin.x) > 10 || Math.abs(touch.clientY - origin.y) > 10)) {
      clearLongPressTimer();
    }
  }

  function onContactTouchEnd() {
    clearLongPressTimer();
    touchOrigin.current = null;
  }

  function broadcastOwnTyping(state: "composing" | "paused") {
    if (!active?.lead.id || !activeAccountId) return;
    const accountId = activeAccountId;
    const leadId = active.lead.id;
    void api("/messages/typing", {
      method: "POST",
      body: JSON.stringify({ lead_id: leadId, account_id: accountId, state })
    }).catch(() => undefined);
  }

  function onComposerChange(value: string) {
    setText(value);
    if (!active?.lead.id) return;
    const now = Date.now();
    // Presence expires ~10s — refresh composing at most every ~3s while typing
    if (value.trim() && now - lastTypingSent.current > 3000) {
      lastTypingSent.current = now;
      broadcastOwnTyping("composing");
    }
    clearTypingTimer();
    typingTimer.current = window.setTimeout(() => {
      lastTypingSent.current = 0;
      broadcastOwnTyping("paused");
    }, 2500);
  }

  useEffect(() => {
    if (!active?.lead.id) return;
    let cancelled = false;
    const leadId = active.lead.id;
    const thread = active;
    const tick = async () => {
      const cur = inboxCursor.current;
      try {
        const [msgs, presence] = await Promise.all([
          cur.id
            ? api<Message[]>(
                `/messages/inbox?lead_id=${leadId}&after=${encodeURIComponent(cur.id)}&changed_since=${encodeURIComponent(cur.at)}`
              )
            : api<Message[]>(`/messages/inbox?lead_id=${leadId}`),
          api<{ typing?: boolean; state?: string }>(
            `/messages/presence?lead_id=${encodeURIComponent(leadId)}`
          ).catch(() => ({ typing: false, state: "paused" }))
        ]);
        if (cancelled) return;
        setMessages((prev) => {
          if (cur.id) {
            // Delta merge: replace known rows (ack moves), append new ones oldest→newest.
            if (!msgs.length) return prev;
            const byId = new Map(prev.map((m) => [m.id, m]));
            for (const m of msgs) byId.set(m.id, m);
            const merged = [...byId.values()].sort((a, b) =>
              a.created_at < b.created_at ? -1 : a.created_at > b.created_at ? 1 : 0
            );
            // Avoid scroll jump if only delivery_status changed
            if (
              merged.length === prev.length &&
              merged.every(
                (m, i) =>
                  m.id === prev[i]?.id &&
                  m.body === prev[i]?.body &&
                  m.delivery_status === prev[i]?.delivery_status
              )
            ) {
              return prev;
            }
            return merged;
          }
          return msgs;
        });
        const lastMsg = msgs[msgs.length - 1];
        if (lastMsg) inboxCursor.current = { id: lastMsg.id, at: lastMsg.created_at };
        if (cur.id && msgs.length >= 100) {
          // A full delta page means rows were cut off; reopen the thread cold once.
          inboxCursor.current = { id: "", at: "" };
          void openThread(thread, { quiet: true });
        }
        // The buyer may have moved to another line while this thread stayed open.
        if (!linePinned.current) {
          const next = pickAccountId(thread, msgs);
          if (next) setActiveAccountId((cur) => (cur === next ? cur : next));
        }
        const isTyping = !!presence.typing;
        setTyping(isTyping);
        setTypingKind(
          isTyping && presence.state === "recording"
            ? "recording"
            : isTyping
              ? "composing"
              : ""
        );
      } catch {
        // The anchor row may have vanished (a merge, a cleanup). Next poll opens cold.
        inboxCursor.current = { id: "", at: "" };
      }
    };
    void tick();
    const id = window.setInterval(() => void tick(), 2500);
    return () => {
      cancelled = true;
      window.clearInterval(id);
      clearTypingTimer();
    };
  }, [active?.lead.id]);

  function switchLine(accountId: string) {
    if (!active || !accountId) return;
    linePinned.current = true;
    setActiveAccountId(accountId);
    const leadId = active.lead.id;
    void api("/messages/presence/subscribe", {
      method: "POST",
      body: JSON.stringify({ lead_id: leadId, account_id: accountId })
    }).catch(() => undefined);
  }

  async function send() {
    if (!active) return;
    if (!text.trim() && !attachment && !selectedProduct && !pollDraft && !locationDraft) return;
    if (!activeAccountId) {
      toast.push("این گفتگو روی هیچ خطی آدرس ندارد", "err");
      return;
    }
    const kinds = [
      !!attachment,
      !!selectedProduct,
      buttons.length > 0,
      !!pollDraft,
      !!locationDraft,
    ].filter(Boolean).length;
    if (kinds > 1) {
      toast.push("هر بار فقط یک نوع پیام قابل ارسال است", "err");
      return;
    }
    if (scheduledFor && kinds > 0) {
      toast.push("زمان‌بندی فقط برای پیام متنی ساده امکان‌پذیر است", "err");
      return;
    }
    if (scheduledFor && !text.trim()) {
      toast.push("متن پیام زمان‌بندی‌شده را بنویسید", "err");
      return;
    }
    clearTypingTimer();
    broadcastOwnTyping("paused");
    lastTypingSent.current = 0;
    const body = text.trim();
    const ok = await run(
      () =>
        api("/messages/send", {
          method: "POST",
          body: JSON.stringify({
            account_id: activeAccountId,
            lead_id: active.lead.id,
            target_name: leadDisplayName(threadLead(active)),
            body,
            sender_type: "agent",
            ...(attachment
              ? {
                  media_type: attachment.media_type,
                  media_url: attachment.media_url,
                  media_name: attachment.media_name
                }
              : {}),
            ...(buttons.length ? { buttons } : {}),
            ...(selectedProduct
              ? {
                  product: {
                    product_id: selectedProduct.id,
                    name: selectedProduct.name,
                    description: selectedProduct.description || "",
                    currency: selectedProduct.currency || "",
                    price: selectedProduct.price || 0,
                    image_url: selectedProduct.image_url || "",
                    url: selectedProduct.url || ""
                  }
                }
              : {}),
            ...(pollDraft ? { poll: { name: pollDraft.name, options: pollDraft.options, selectable_count: 1 } } : {}),
            ...(locationDraft
              ? {
                  location: locationDraft.request
                    ? { request: true }
                    : { lat: locationDraft.lat, lng: locationDraft.lng, name: locationDraft.name, address: "" }
                }
              : {}),
            ...(scheduledFor ? { scheduled_at: scheduledFor } : {})
          })
        }),
      { success: scheduledFor ? "پیام زمان‌بندی شد" : "در صف ارسال قرار گرفت" }
    );
    if (ok) {
      setText("");
      setDraft(null);
      setAttachment(null);
      setButtons([]);
      setSelectedProduct(null);
      setLocationDraft(null);
      setPollDraft(null);
      setScheduledFor("");
      setBtnEditorOpen(false);
      setLocEditorOpen(false);
      setPollEditorOpen(false);
      setSchedEditorOpen(false);
      setBtnType("url");
      setBtnLabel("");
      setBtnValue("");
      if (inputRef.current) inputRef.current.style.height = "auto";
      await openThread(active, { quiet: true });
      await load({ quiet: true });
    }
  }

  const MEDIA_MAX_BYTES = 16 * 1024 * 1024;

  function onPickFile(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    if (file.size > MEDIA_MAX_BYTES) {
      toast.push("حجم فایل حداکثر ۱۶ مگابایت است", "err");
      return;
    }
    const mime = file.type || "";
    const mediaType = mime.startsWith("image/")
      ? "image"
      : mime.startsWith("video/")
        ? "video"
        : mime.startsWith("audio/")
          ? "audio"
          : "document";
    const reader = new FileReader();
    reader.onerror = () => toast.push("خواندن فایل ناموفق بود", "err");
    reader.onload = () => {
      const dataUrl = String(reader.result || "");
      if (!dataUrl.startsWith("data:")) {
        toast.push("خواندن فایل ناموفق بود", "err");
        return;
      }
      setSelectedProduct(null);
      setLocationDraft(null);
      setPollDraft(null);
      setScheduledFor("");
      setAttachment({ media_type: mediaType, media_name: file.name, media_url: dataUrl });
    };
    reader.readAsDataURL(file);
  }

  function addButtonDraft() {
    const label = btnLabel.trim().slice(0, 60);
    const value = btnValue.trim();
    if (!label) {
      toast.push("برچسب دکمه را وارد کنید", "err");
      return;
    }
    setSelectedProduct(null);
    if (btnType === "url" && !/^https?:\/\//i.test(value)) {
      toast.push("لینک باید با http یا https شروع شود", "err");
      return;
    }
    if (btnType === "copy" && !value) {
      toast.push("کد دکمه را وارد کنید", "err");
      return;
    }
    if (buttons.length >= 3) {
      toast.push("حداکثر ۳ دکمه مجاز است", "err");
      return;
    }
    setButtons((prev) => [...prev, { type: btnType, label, value }]);
    setLocationDraft(null);
    setPollDraft(null);
    setScheduledFor("");
    setBtnLabel("");
    setBtnValue("");
  }

  function applyLocation() {
    if (locMode === "request") {
      setLocationDraft({ lat: 0, lng: 0, name: "", request: true });
    } else {
      const coords = parseCoords(locInput);
      if (!coords) {
        toast.push("لینک نقشه یا مختصات نامعتبر است", "err");
        return;
      }
      setLocationDraft({ lat: coords.lat, lng: coords.lng, name: locName.trim(), request: false });
    }
    setAttachment(null);
    setButtons([]);
    setSelectedProduct(null);
    setPollDraft(null);
    setScheduledFor("");
    setLocEditorOpen(false);
    setLocInput("");
    setLocName("");
  }

  function applyPoll() {
    const name = pollName.trim();
    const options = pollOptions.map((o) => o.trim()).filter(Boolean);
    if (!name) {
      toast.push("متن نظرسنجی را وارد کنید", "err");
      return;
    }
    if (options.length < 2) {
      toast.push("حداقل دو گزینه لازم است", "err");
      return;
    }
    setPollDraft({ name: name.slice(0, 255), options: options.slice(0, 12) });
    setAttachment(null);
    setButtons([]);
    setSelectedProduct(null);
    setLocationDraft(null);
    setScheduledFor("");
    setPollEditorOpen(false);
    setPollName("");
    setPollOptions(["", ""]);
  }

  function applySchedule() {
    if (!schedAt) {
      toast.push("زمان را انتخاب کنید", "err");
      return;
    }
    const when = new Date(schedAt).getTime();
    if (!Number.isFinite(when) || when < Date.now() + 60_000) {
      toast.push("زمان باید در آینده باشد", "err");
      return;
    }
    if (when > Date.now() + 30 * 24 * 3600 * 1000) {
      toast.push("حداکثر ۳۰ روز در آینده", "err");
      return;
    }
    if (attachment || selectedProduct || buttons.length || pollDraft || locationDraft) {
      toast.push("زمان‌بندی فقط برای پیام متنی ساده امکان‌پذیر است", "err");
      return;
    }
    // datetime-local is interpreted in the viewer's local timezone
    setScheduledFor(new Date(schedAt).toISOString());
    setAttachment(null);
    setButtons([]);
    setSelectedProduct(null);
    setPollDraft(null);
    setLocationDraft(null);
    setSchedEditorOpen(false);
  }

  async function reactToMessage(m: Message, emoji: string) {
    if (!active) return;
    setActionBarFor(null);
    try {
      await api(`/messages/${encodeURIComponent(m.id)}/react`, {
        method: "POST",
        body: JSON.stringify({ emoji })
      });
      await openThread(active, { quiet: true });
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا در ثبت واکنش", "err");
    }
  }

  async function editMessage(m: Message) {
    if (!active) return;
    const current = (m.body || "").trim();
    const next = window.prompt("ویرایش پیام", current);
    if (next == null) return;
    const body = next.trim();
    if (!body || body === current) return;
    try {
      await api(`/messages/${encodeURIComponent(m.id)}/edit`, {
        method: "POST",
        body: JSON.stringify({ body })
      });
      toast.push("پیام ویرایش شد");
      await openThread(active, { quiet: true });
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا در ویرایش پیام", "err");
    }
  }

  async function revokeMessage(m: Message) {
    if (!active) return;
    if (!window.confirm("این پیام برای همه حذف شود؟")) return;
    try {
      await api(`/messages/${encodeURIComponent(m.id)}/revoke`, { method: "POST" });
      toast.push("پیام حذف شد");
      await openThread(active, { quiet: true });
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا در حذف پیام", "err");
    }
  }

  async function openCatalog() {
    setCatalogOpen(true);
    setCatalogError("");
    if (catalogProducts.length) return;
    setCatalogLoading(true);
    try {
      const res = await api<{ ok: boolean; products: CatalogProduct[]; error: string }>(
        "/messages/catalog"
      );
      if (!res.ok) {
        setCatalogError(res.error || "کاتالوگ خوانده نشد");
        setCatalogProducts([]);
      } else {
        setCatalogProducts(res.products || []);
      }
    } catch (e) {
      setCatalogError(e instanceof Error ? e.message : "خطا در خواندن کاتالوگ");
    } finally {
      setCatalogLoading(false);
    }
  }

  function pickCatalogProduct(p: CatalogProduct) {
    setSelectedProduct(p);
    setAttachment(null);
    setButtons([]);
    setLocationDraft(null);
    setPollDraft(null);
    setScheduledFor("");
    setBtnEditorOpen(false);
    setCatalogOpen(false);
  }

  async function openWaAssign() {
    if (!active) return;
    setWaAssignOpen(true);
    setWaAgentsError("");
    setWaAgentsLoading(true);
    try {
      const res = await api<{ ok: boolean; agents: WaAgentRow[]; error: string }>(
        `/messages/wa-agents?lead_id=${encodeURIComponent(active.lead.id)}`
      );
      if (!res.ok) {
        setWaAgentsError(res.error || "خواندن عامل‌های واتساپ ناموفق بود");
        setWaAgents([]);
      } else {
        setWaAgents((res.agents || []).filter((a) => !a.deleted));
      }
    } catch (e) {
      setWaAgentsError(e instanceof Error ? e.message : "خطا در خواندن عامل‌های واتساپ");
    } finally {
      setWaAgentsLoading(false);
    }
  }

  async function assignWaAgent(agentId: string) {
    if (!active) return;
    try {
      await api("/messages/wa-assign", {
        method: "POST",
        body: JSON.stringify({ lead_id: active.lead.id, agent_id: agentId })
      });
      toast.push(agentId ? "چت اختصاص یافت" : "اختصاص حذف شد");
      setWaAssignOpen(false);
      await openThread(active, { quiet: true });
      await load({ quiet: true });
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا در اختصاص چت", "err");
    }
  }

  function threadFromLeadId(leadId: string, fallbackName: string): Thread | null {
    const existing = threads.find((t) => t.lead.id === leadId);
    if (existing) return existing;
    return {
      lead: {
        id: leadId,
        name: fallbackName,
        phone: "",
        stage: ""
      },
      accounts: [],
      last_message: null
    };
  }

  async function resolveByUsername() {
    const username = waResolveUsername.trim().replace(/^@/, "");
    if (!username) {
      toast.push("نام‌کاربری را وارد کنید", "err");
      return;
    }
    setWaResolveError("");
    try {
      const res = await api<{
        ok: boolean;
        found: boolean;
        key_required?: boolean;
        lead_id?: string;
        created?: boolean;
        username?: string;
        error?: string;
      }>("/messages/wa-resolve", {
        method: "POST",
        body: JSON.stringify({ username, key: waResolveKey.trim() })
      });
      if (res.key_required) {
        setWaResolveNeedsKey(true);
        setWaResolveError("این حساب با کلید نام‌کاربری محافظت شده — کلید را وارد کنید");
        return;
      }
      if (!res.found) {
        setWaResolveError("حسابی با این نام‌کاربری پیدا نشد");
        return;
      }
      if (!res.lead_id) {
        setWaResolveError(res.error || "یافتن گفتگو ناموفق بود");
        return;
      }
      const t = threadFromLeadId(res.lead_id, `@${res.username || username}`);
      setWaResolveOpen(false);
      setWaResolveUsername("");
      setWaResolveKey("");
      setWaResolveNeedsKey(false);
      setWaResolveError("");
      if (t) {
        await openThread(t);
        await load({ quiet: true });
      }
    } catch (e) {
      setWaResolveError(e instanceof Error ? e.message : "خطا در یافتن نام‌کاربری");
    }
  }

  const activeAssigneeName = (() => {
    if (!active) return "";
    const waAgent = active.lead.ai_meta?.wa_agent?.name?.trim();
    const member = members.find((m) => m.user_id === active.lead.assignee_id);
    if (member) return member.display_name || member.phone;
    if (waAgent) return waAgent;
    return active.lead.assignee_id ? "مسئول" : "";
  })();

  async function requestSuggest() {
    if (!active) return;
    const lastInbound = chronological.filter((m) => m.direction === "inbound").slice(-1)[0];
    const message = text.trim() || lastInbound?.body || "سلام";
    setSuggestBusy(true);
    try {
      const res = await api<SuggestDraft>("/ai/suggest", {
        method: "POST",
        body: JSON.stringify({ lead_id: active.lead.id, message })
      });
      setDraft(res);
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا در پیشنهاد AI", "err");
    } finally {
      setSuggestBusy(false);
    }
  }

  async function acceptSuggest() {
    if (!active || !draft) return;
    setText(draft.reply);
    try {
      await api("/ai/suggest/accept", {
        method: "POST",
        body: JSON.stringify({ lead_id: active.lead.id, message: draft.reply })
      });
    } catch {
      /* non-blocking */
    }
    setDraft(null);
    window.setTimeout(() => {
      if (inputRef.current) {
        inputRef.current.style.height = "auto";
        inputRef.current.style.height = `${Math.min(inputRef.current.scrollHeight, 120)}px`;
        inputRef.current.focus();
      }
    }, 40);
  }

  async function applySuggestedStage() {
    if (!active) return;
    const stage = (active.lead.ai_meta?.suggested_stage || "").trim();
    if (!stage || stage === active.lead.stage) return;
    const ok = await run(
      () =>
        api(`/leads/${active.lead.id}`, {
          method: "PATCH",
          body: JSON.stringify({ stage })
        }),
      { success: "مرحله اعمال شد" }
    );
    if (ok) await load({ quiet: true });
  }

  async function resumeBot() {
    if (!active) return;
    const ok = await run(
      () =>
        api(`/leads/${active.lead.id}`, {
          method: "PATCH",
          body: JSON.stringify({ bot_paused: false })
        }),
      { success: "ربات دوباره فعال شد" }
    );
    if (ok) await load({ quiet: true });
  }

  const activeTags = active?.lead.tags || [];
  const activeScore = Math.round(active?.lead.lead_score || 0);
  const activeSentiment = active?.lead.ai_meta?.sentiment || "";
  const suggestedStage = (active?.lead.ai_meta?.suggested_stage || "").trim();

  return (
    <Shell
      title="صندوق ورودی"
      sub="گفتگوهای واتساپ، دیوار و بله در یک جا"
      hideTabBar={!!active}
      fullBleed
      hideTopBar
    >
      {loading ? (
        <PageLoading variant="list" />
      ) : (
        <div className={`chat-app${active ? " chat-thread-open" : ""}`}>
          <aside className="chat-list" aria-label="لیست گفتگوها">
            <div className="chat-list-head chat-list-head-row">
              <h1 className="chat-list-title">گفتگوها</h1>
              <ReminderBell tone="wa" />
              <button
                type="button"
                className="chat-resolve-btn"
                title="شروع گفتگو با نام‌کاربری واتساپ"
                aria-label="شروع گفتگو با نام‌کاربری"
                onClick={() => {
                  setWaResolveOpen(true);
                  setWaResolveError("");
                }}
              >
                @
              </button>
              <input
                className="chat-list-search"
                type="search"
                enterKeyHint="search"
                placeholder="جستجو…"
                value={q}
                onChange={(e) => setQ(e.target.value)}
                aria-label="جستجوی گفتگو"
              />
            </div>
            <div className="chat-list-filters" role="tablist" aria-label="فیلتر کانال">
              {(
                [
                  ["all", "همه"],
                  ["whatsapp", "واتساپ"],
                  ["divar", "دیوار"],
                  ["bale", "بله"]
                ] as const
              ).map(([id, label]) => (
                <button
                  key={id}
                  type="button"
                  role="tab"
                  aria-selected={channelFilter === id}
                  className={`chat-filter${channelFilter === id ? " on" : ""}`}
                  onClick={() => setChannelFilter(id)}
                >
                  {label}
                </button>
              ))}
            </div>
            <div className="chat-list-scroll">
              {filtered.length === 0 ? (
                <EmptyState title="گفتگویی نیست" text="بعد از همگام‌سازی پیام‌ها اینجا می‌آیند." />
              ) : (
                filtered.map((t) => {
                  const ch = channelOf(t);
                  const on = active?.lead.id === t.lead.id;
                  return (
                    <button
                      key={t.lead.id}
                      type="button"
                      className={`chat-row${on ? " active" : ""}${isRiskLead(t.lead) ? " risk" : ""}`}
                      aria-current={on ? "true" : undefined}
                      aria-haspopup="menu"
                      onClick={() => {
                        if (suppressNextRowClick.current) {
                          suppressNextRowClick.current = false;
                          if (suppressClickTimer.current != null) {
                            window.clearTimeout(suppressClickTimer.current);
                            suppressClickTimer.current = null;
                          }
                          return;
                        }
                        void openThread(t);
                      }}
                      onContextMenu={(event) => {
                        event.preventDefault();
                        openContactMenu(t, event.clientX, event.clientY);
                      }}
                      onTouchStart={(event) => onContactTouchStart(event, t)}
                      onTouchMove={onContactTouchMove}
                      onTouchEnd={onContactTouchEnd}
                      onTouchCancel={onContactTouchEnd}
                    >
                      <span className={`chat-avatar ${ch || "unknown"}`} aria-hidden>
                        {initials(leadDisplayName(threadLead(t)))}
                      </span>
                      <span className="chat-row-body">
                        <span className="chat-row-top">
                          <strong dir="auto">{leadDisplayName(threadLead(t))}</strong>
                          <time>{formatTime(t.last_message?.created_at)}</time>
                        </span>
                        <span className="chat-row-mid">
                          <span className="chat-preview" dir="auto">
                            {t.last_message?.direction === "outbound" ? "شما: " : ""}
                            {t.last_message?.body || "بدون پیام"}
                          </span>
                          <span className="chat-row-channels">
                            {ch ? <ChannelBadge channel={ch} /> : null}
                            {threadChannels(t)
                              .filter((c) => c !== ch)
                              .map((c) => (
                                <span
                                  key={c}
                                  className="chat-row-channel-ghost"
                                  title={`خط پشتیبان: ${CHANNEL_LABELS[c] || c}`}
                                >
                                  <ChannelBrand channel={c} size="xs" />
                                </span>
                              ))}
                          </span>
                        </span>
                      </span>
                    </button>
                  );
                })
              )}
            </div>
          </aside>

          <section className="chat-stage" aria-label="پنجره گفتگو">
            {!active ? (
              <div className="chat-empty">
                <EmptyState title="یک گفتگو را انتخاب کنید" text="از فهرست گفتگوها یکی را باز کنید." />
              </div>
            ) : (
              <>
                <header className="chat-head">
                  <button
                    type="button"
                    className="chat-back-btn"
                    aria-label="بازگشت به فهرست"
                    onClick={() => {
                      setActive(null);
                      setMessages([]);
                      inboxCursor.current = { id: "", at: "" };
                      setDraft(null);
                      setHeadPopOpen(false);
                    }}
                  >
                    <IconBack size={20} />
                  </button>
                  <span className={`chat-avatar ${channelOf(active) || "unknown"}`} aria-hidden>
                    {initials(leadDisplayName(threadLead(active)))}
                  </span>
                  <div className="chat-head-meta">
                    <Link href={leadHref(active.lead.id)} className="chat-head-name" dir="auto">
                      {leadDisplayName(threadLead(active))}
                    </Link>
                    <span className="chat-head-channels">
                      {(() => {
                        const home = channelOf(active);
                        return (
                          <>
                            {home ? (
                              <span
                                className={`ch-line ${home}`}
                                title={
                                  active.reply_reason === "last_inbound"
                                    ? "آخرین پیام مشتری روی این خط آمده"
                                    : "خط پیش‌فرض این گفتگو"
                                }
                              >
                                <ChannelBrand channel={home} size="xs" />
                                <span>{CHANNEL_LABELS[home] || home}</span>
                                {active.reply_account_label ? (
                                  <em dir="auto">{active.reply_account_label}</em>
                                ) : null}
                              </span>
                            ) : null}
                            {threadChannels(active)
                              .filter((c) => c !== home)
                              .map((c) => (
                                <span
                                  key={c}
                                  className="chat-row-channel-ghost"
                                  title={`خط دیگر این مخاطب: ${CHANNEL_LABELS[c] || c}`}
                                >
                                  <ChannelBrand channel={c} size="xs" />
                                </span>
                              ))}
                          </>
                        );
                      })()}
                    </span>
                    {leadPhone(threadLead(active)) ? (
                      <span className="chat-head-phone" dir="ltr">
                        {leadPhone(threadLead(active))}
                      </span>
                    ) : null}
                    {typing ? (
                      <div className="chat-typing" aria-live="polite">
                        <span className="chat-typing-dots" aria-hidden>
                          <i />
                          <i />
                          <i />
                        </span>
                        {typingKind === "recording" ? "در حال ضبط صدا…" : "در حال نوشتن…"}
                      </div>
                    ) : null}
                    {active.lead.bot_paused ? (
                      <span className="chat-head-alert">
                        <span className="chat-risk">ربات متوقف</span>
                        <Button
                          type="button"
                          size="sm"
                          variant="secondary"
                          loading={busy}
                          onClick={() => void resumeBot()}
                        >
                          شروع ربات
                        </Button>
                      </span>
                    ) : null}
                    {isRiskLead(active.lead) ? (
                      <div className="chat-risk-banner">این گفتگو ریسک دارد یا نیاز به کارشناس دارد.</div>
                    ) : null}
                    <button
                      type="button"
                      ref={headPopBtnRef}
                      className="chat-detail-btn"
                      aria-haspopup="dialog"
                      aria-expanded={headPopOpen}
                      aria-controls="chat-head-detail"
                      onClick={() => setHeadPopOpen((v) => !v)}
                    >
                      جزئیات
                    </button>
                  </div>
                </header>
                {headPopOpen
                  ? createPortal(
                      <div
                        ref={headPopRef}
                        id="chat-head-detail"
                        className="chat-head-pop"
                        role="dialog"
                        aria-label="جزئیات گفتگو"
                        style={{
                          left: headPopPos.left,
                          top: headPopPos.top,
                          visibility: headPopPlaced ? "visible" : "hidden"
                        }}
                      >
                        <div className="chat-head-sub">
                          {active.lead.stage ? <span>{active.lead.stage}</span> : null}
                          {activeScore > 0 ? <span>امتیاز {activeScore}</span> : null}
                          {isWaThread ? (
                            <button
                              type="button"
                              className={`chat-assign-chip${activeAssigneeName ? " assigned" : ""}`}
                              title="اختصاص چت به عامل واتساپ"
                              aria-label="اختصاص چت"
                              onClick={() => void openWaAssign()}
                            >
                              👤 {activeAssigneeName || "اختصاص مسئول"}
                            </button>
                          ) : activeAssigneeName ? (
                            <span className="chat-assign-chip assigned">👤 {activeAssigneeName}</span>
                          ) : null}
                          {active.lead.ai_meta?.wa_username ? (
                            <span className="chat-username-chip" dir="ltr">
                              @{active.lead.ai_meta.wa_username}
                            </span>
                          ) : null}
                        </div>
                        {activeTags.length > 0 || activeSentiment ? (
                          <div className="chat-head-tags">
                            {activeSentiment ? (
                              <span className={`chat-tag${activeSentiment === "negative" ? " danger" : ""}`}>
                                {SENTIMENT_LABELS_FA[activeSentiment] || activeSentiment}
                              </span>
                            ) : null}
                            {activeTags.slice(0, 6).map((t) => (
                              <span key={t} className="chat-tag">
                                {tagLabel(t)}
                              </span>
                            ))}
                          </div>
                        ) : null}
                        {suggestedStage && suggestedStage !== active.lead.stage ? (
                          <div className="chat-stage-suggest">
                            <span>پیشنهاد مرحله: {suggestedStage}</span>
                            <Button
                              type="button"
                              size="sm"
                              variant="secondary"
                              onClick={() => void applySuggestedStage()}
                            >
                              اعمال
                            </Button>
                          </div>
                        ) : null}
                      </div>,
                      document.body
                    )
                  : null}

                <div className="chat-scroll" ref={scroller}>
                  {opening ? (
                    <PageLoading label="بارگذاری پیام‌ها…" variant="compact" />
                  ) : chronological.length === 0 ? (
                    <EmptyState title="هنوز پیامی نیست" text="اولین پیام را از پایین بفرستید." />
                  ) : (
                    chronological.map((m, i) => {
                      const outbound = m.direction === "outbound";
                      const prev = chronological[i - 1];
                      const showDay = !prev || dayKey(prev.created_at) !== dayKey(m.created_at);
                      const mediaUrl = mediaSrc(m);
                      const mMime = (m.media_type || "").toLowerCase();
                      const inlineImage = !!mediaUrl && (mediaUrl.startsWith("data:image/") || mMime === "image");
                      const inlineVideo = !!mediaUrl && (mediaUrl.startsWith("data:video/") || mMime === "video");
                      const inlineAudio = !!mediaUrl && (mediaUrl.startsWith("data:audio/") || mMime === "audio");
                      const inlineMedia = inlineImage || inlineVideo || inlineAudio;
                      const caption =
                        m.body && !isPlaceholderBody(m.body, m.media_type)
                          ? displayMessageBody(m.body, m.media_type)
                          : "";
                      const isReaction = (m.media_type || "").toLowerCase() === "reaction";
                      // Spoken words of a voice note, kept apart from the caption the customer typed.
                      const transcript = (m.transcription || "").trim();
                      const isProduct = (m.media_type || "").toLowerCase() === "product";
                      const isRevoked = (m.delivery_status || "").toLowerCase() === "revoked";
                      // WhatsApp actions only for connector-backed messages
                      const actionable =
                        !!m.wa_message_id && isWaThread && !isReaction && !isRevoked;
                      return (
                        <div key={m.id} className="chat-block">
                          {showDay ? <div className="chat-day">{dayLabel(m.created_at)}</div> : null}
                          <div className={`bubble-row ${outbound ? "out" : "in"}`}>
                            <div
                              className={`bubble ${outbound ? "out" : "in"}${isMediaLog(m.media_type) && !inlineMedia && !isReaction && !isProduct ? " media-log" : ""}${actionable ? " bubble-actionable" : ""}`}
                              onClick={(e) => {
                                if ((e.target as HTMLElement).closest("a,button,video,audio,img")) return;
                                if (!actionable) {
                                  setActionBarFor(null);
                                  return;
                                }
                                setActionBarFor((cur) => (cur === m.id ? null : m.id));
                              }}
                            >
                              {isReaction ? (
                                <span className="bubble-reaction-emoji" dir="ltr">
                                  {displayMessageBody(m.body, m.media_type)}
                                </span>
                              ) : isProduct && mediaUrl ? (
                                <div className="bubble-product" dir="auto">
                                  <img src={mediaUrl} alt="" loading="lazy" />
                                  <p>{displayMessageBody(m.body, m.media_type)}</p>
                                </div>
                              ) : inlineImage ? (
                                <img className="bubble-media-img" src={mediaUrl} alt="" />
                              ) : inlineVideo ? (
                                <video className="bubble-media-img" src={mediaUrl} controls preload="metadata" />
                              ) : inlineAudio ? (
                                <audio className="bubble-media-audio" src={mediaUrl} controls preload="metadata" />
                              ) : isMediaLog(m.media_type) && mediaUrl ? (
                                <a
                                  className="bubble-media-download"
                                  href={mediaUrl}
                                  download={m.media_name || "file"}
                                  dir="auto"
                                >
                                  <MediaLogIcon type={m.media_type} />
                                  <span>{m.media_name || displayMessageBody(m.body, m.media_type)}</span>
                                </a>
                              ) : isMediaLog(m.media_type) ? (
                                <div className="bubble-media-log" dir="auto">
                                  <MediaLogIcon type={m.media_type} />
                                  <p className="bubble-placeholder">{displayMessageBody(m.body, m.media_type)}</p>
                                </div>
                              ) : (
                                <p
                                  dir="auto"
                                  className={
                                    isRevoked || isPlaceholderBody(m.body, m.media_type)
                                      ? "bubble-placeholder"
                                      : undefined
                                  }
                                >
                                  {isRevoked
                                    ? "این پیام حذف شد"
                                    : isPlaceholderBody(m.body, m.media_type)
                                      ? displayMessageBody(m.body, m.media_type)
                                      : linkifyMessageText(displayMessageBody(m.body, m.media_type))}
                                </p>
                              )}
                              {inlineMedia && caption ? (
                                <p dir="auto" className="bubble-media-caption">
                                  {linkifyMessageText(caption)}
                                </p>
                              ) : null}
                              {transcript && transcript !== caption ? (
                                <p dir="auto" className="bubble-transcript">
                                  <span
                                    className="bubble-transcript-tag"
                                    title="این متن از پیام صوتی مشتری ساخته شده و مبنای پاسخ خودکار است."
                                    aria-label="متن گفتار به متن"
                                  >
                                    متن صوت
                                  </span>
                                  {linkifyMessageText(transcript)}
                                </p>
                              ) : null}
                              <span className="bubble-meta">
                                {outbound ? (
                                  <SenderBadge type={m.sender_type} name={m.sender_name} />
                                ) : (
                                  "مشتری"
                                )}
                                <span className="bubble-meta-sep">·</span>
                                {formatTime(m.created_at)}
                                {multiChannel ? (
                                  <>
                                    <span className="bubble-meta-sep">·</span>
                                    <span
                                      className={`bubble-chan ${channelOfMessage(m.account_id) || "unknown"}`}
                                      title={
                                        CHANNEL_LABELS[channelOfMessage(m.account_id)] ||
                                        "خط نامشخص"
                                      }
                                    >
                                      <i
                                        className={`bubble-chan-dot ${channelOfMessage(m.account_id) || "unknown"}`}
                                        aria-hidden
                                      />
                                      {CHANNEL_LABELS[channelOfMessage(m.account_id)] || "—"}
                                    </span>
                                  </>
                                ) : null}
                                {outbound ? (
                                  <>
                                    <span className="bubble-meta-sep">·</span>
                                    <DeliveryTicks status={m.delivery_status} />
                                  </>
                                ) : null}
                              </span>
                            </div>
                            {actionBarFor === m.id ? (
                              <div className={`bubble-actions ${outbound ? "out" : "in"}`}>
                                {REACTION_EMOJIS.map((em) => (
                                  <button
                                    key={em}
                                    type="button"
                                    className="bubble-action-emoji"
                                    title="واکنش"
                                    onClick={() => void reactToMessage(m, em)}
                                  >
                                    {em}
                                  </button>
                                ))}
                                {outbound ? (
                                  <>
                                    {!m.media_type ? (
                                      <button
                                        type="button"
                                        className="bubble-action-btn"
                                        onClick={() => void editMessage(m)}
                                      >
                                        ویرایش
                                      </button>
                                    ) : null}
                                    <button
                                      type="button"
                                      className="bubble-action-btn danger"
                                      onClick={() => void revokeMessage(m)}
                                    >
                                      حذف
                                    </button>
                                  </>
                                ) : null}
                              </div>
                            ) : null}
                          </div>
                        </div>
                      );
                    })
                  )}
                </div>

                {draft ? (
                  <div className="chat-ai-draft">
                    <div className="chat-ai-draft-head">
                      <strong>پیشنهاد هوش مصنوعی</strong>
                      <span>اطمینان {(draft.confidence * 100).toFixed(0)}٪</span>
                    </div>
                    <p dir="auto">{draft.reply}</p>
                    <div className="chat-ai-draft-actions">
                      <Button type="button" size="sm" onClick={() => void acceptSuggest()}>
                        پذیرش
                      </Button>
                      <Button type="button" size="sm" variant="secondary" onClick={() => setDraft(null)}>
                        رد
                      </Button>
                    </div>
                  </div>
                ) : null}

                <form
                  className="chat-composer"
                  onSubmit={(e) => {
                    e.preventDefault();
                    void send();
                  }}
                >
                  <div className="chat-route-bar">
                    <span className="chat-route-label">پاسخ از طریق</span>
                    {threadLines(active).length > 1 ? (
                      <select
                        className={`chat-route-select ${sendChannel}`}
                        value={activeAccountId || ""}
                        onChange={(e) => switchLine(e.target.value)}
                        aria-label="انتخاب خط ارسال"
                      >
                        {threadLines(active).map((a) => {
                          const c = (a.channel || "").toLowerCase();
                          return (
                            <option key={a.account_id} value={a.account_id}>
                              {CHANNEL_LABELS[c] || c}
                              {a.account_label ? ` · ${a.account_label}` : ""}
                              {a.account_id === active.reply_account_id ? " (خط گفتگو)" : ""}
                            </option>
                          );
                        })}
                      </select>
                    ) : sendLine ? (
                      <span className={`ch-line ${sendChannel}`}>
                        <ChannelBrand channel={sendChannel} size="xs" />
                        <span>{CHANNEL_LABELS[sendChannel] || sendChannel}</span>
                        {sendLine.account_label ? <em dir="auto">{sendLine.account_label}</em> : null}
                      </span>
                    ) : (
                      <span className="chat-route-none">خطی برای پاسخ موجود نیست</span>
                    )}
                    {offRoute ? (
                      <span
                        className="chat-route-warn"
                        title="پیام روی خطی می‌رود که مشتری آخرین بار آن را استفاده نکرده"
                      >
                        خارج از خط گفتگو
                      </span>
                    ) : null}
                  </div>

                  {attachment ||
                  buttons.length ||
                  selectedProduct ||
                  pollDraft ||
                  locationDraft ||
                  scheduledFor ? (
                    <div className="chat-composer-extras">
                      {scheduledFor ? (
                        <div className="chat-attach-chip">
                          <span>
                            ⏰{" "}
                            {new Date(scheduledFor).toLocaleString("fa-IR", {
                              dateStyle: "short",
                              timeStyle: "short"
                            })}
                          </span>
                          <button
                            type="button"
                            aria-label="حذف زمان‌بندی"
                            onClick={() => setScheduledFor("")}
                          >
                            ✕
                          </button>
                        </div>
                      ) : null}
                      {pollDraft ? (
                        <div className="chat-attach-chip">
                          <span>📊 {pollDraft.name}</span>
                          <button
                            type="button"
                            aria-label="حذف نظرسنجی"
                            onClick={() => setPollDraft(null)}
                          >
                            ✕
                          </button>
                        </div>
                      ) : null}
                      {locationDraft ? (
                        <div className="chat-attach-chip">
                          <span>
                            {locationDraft.request
                              ? "📍 درخواست ارسال موقعیت"
                              : `📍 ${locationDraft.name || `${locationDraft.lat}, ${locationDraft.lng}`}`}
                          </span>
                          <button
                            type="button"
                            aria-label="حذف موقعیت"
                            onClick={() => setLocationDraft(null)}
                          >
                            ✕
                          </button>
                        </div>
                      ) : null}
                      {selectedProduct ? (
                        <div className="chat-attach-chip">
                          <span>
                            🛍 {selectedProduct.name}
                            {selectedProduct.price || selectedProduct.currency
                              ? ` — ${formatProductPrice(selectedProduct)}`
                              : ""}
                          </span>
                          <button
                            type="button"
                            aria-label="حذف محصول"
                            onClick={() => setSelectedProduct(null)}
                          >
                            ✕
                          </button>
                        </div>
                      ) : null}
                      {attachment ? (
                        <div className="chat-attach-chip">
                          <span>
                            {attachment.media_type === "image"
                              ? "🖼"
                              : attachment.media_type === "video"
                                ? "🎬"
                                : attachment.media_type === "audio"
                                  ? "🎤"
                                  : "📄"}{" "}
                            {attachment.media_name || "پیوست"}
                          </span>
                          <button
                            type="button"
                            aria-label="حذف پیوست"
                            onClick={() => setAttachment(null)}
                          >
                            ✕
                          </button>
                        </div>
                      ) : null}
                      {buttons.map((b, i) => (
                        <div key={`${b.type}-${i}`} className="chat-attach-chip">
                          <span>
                            {b.type === "url" ? "🔗" : b.type === "copy" ? "📋" : "↩"} {b.label}
                          </span>
                          <button
                            type="button"
                            aria-label="حذف دکمه"
                            onClick={() => setButtons((prev) => prev.filter((_, j) => j !== i))}
                          >
                            ✕
                          </button>
                        </div>
                      ))}
                    </div>
                  ) : null}
                  {btnEditorOpen ? (
                    <div className="chat-btn-editor">
                      <select
                        value={btnType}
                        aria-label="نوع دکمه"
                        onChange={(e) => setBtnType(e.target.value as OutboundButtonDraft["type"])}
                      >
                        <option value="url">لینک</option>
                        <option value="copy">کد تخفیف</option>
                        <option value="reply">پاسخ سریع</option>
                      </select>
                      <input
                        value={btnLabel}
                        onChange={(e) => setBtnLabel(e.target.value)}
                        placeholder="برچسب دکمه"
                        maxLength={60}
                        dir="auto"
                      />
                      {btnType !== "reply" ? (
                        <input
                          value={btnValue}
                          onChange={(e) => setBtnValue(e.target.value)}
                          placeholder={btnType === "url" ? "https://…" : "کد"}
                          maxLength={btnType === "url" ? 300 : 60}
                          dir="ltr"
                        />
                      ) : null}
                      <Button type="button" size="sm" onClick={addButtonDraft}>
                        افزودن
                      </Button>
                    </div>
                  ) : null}
                  {locEditorOpen ? (
                    <div className="chat-inline-editor">
                      <div className="chat-inline-editor-row">
                        <button
                          type="button"
                          className={`chat-inline-mode${locMode === "pin" ? " active" : ""}`}
                          onClick={() => setLocMode("pin")}
                        >
                          ارسال پین
                        </button>
                        <button
                          type="button"
                          className={`chat-inline-mode${locMode === "request" ? " active" : ""}`}
                          onClick={() => setLocMode("request")}
                        >
                          درخواست موقعیت مشتری
                        </button>
                      </div>
                      {locMode === "pin" ? (
                        <>
                          <input
                            value={locInput}
                            onChange={(e) => setLocInput(e.target.value)}
                            placeholder="لینک نقشه یا lat,lng"
                            maxLength={500}
                            dir="ltr"
                          />
                          <input
                            value={locName}
                            onChange={(e) => setLocName(e.target.value)}
                            placeholder="نام محل (اختیاری)"
                            maxLength={200}
                            dir="auto"
                          />
                        </>
                      ) : null}
                      <Button type="button" size="sm" onClick={applyLocation}>
                        افزودن
                      </Button>
                    </div>
                  ) : null}
                  {pollEditorOpen ? (
                    <div className="chat-inline-editor">
                      <input
                        value={pollName}
                        onChange={(e) => setPollName(e.target.value)}
                        placeholder="متن نظرسنجی"
                        maxLength={255}
                        dir="auto"
                      />
                      {pollOptions.map((opt, i) => (
                        <div key={`poll-opt-${i}`} className="chat-inline-editor-row">
                          <input
                            value={opt}
                            onChange={(e) =>
                              setPollOptions((prev) =>
                                prev.map((o, j) => (j === i ? e.target.value : o))
                              )
                            }
                            placeholder={`گزینه ${i + 1}`}
                            maxLength={100}
                            dir="auto"
                          />
                          {pollOptions.length > 2 ? (
                            <button
                              type="button"
                              className="chat-inline-remove"
                              aria-label="حذف گزینه"
                              onClick={() =>
                                setPollOptions((prev) => prev.filter((_, j) => j !== i))
                              }
                            >
                              ✕
                            </button>
                          ) : null}
                        </div>
                      ))}
                      {pollOptions.length < 12 ? (
                        <button
                          type="button"
                          className="chat-inline-add-option"
                          onClick={() => setPollOptions((prev) => [...prev, ""])}
                        >
                          + گزینه
                        </button>
                      ) : null}
                      <Button type="button" size="sm" onClick={applyPoll}>
                        افزودن
                      </Button>
                    </div>
                  ) : null}
                  {schedEditorOpen ? (
                    <div className="chat-inline-editor">
                      <input
                        type="datetime-local"
                        value={schedAt}
                        onChange={(e) => setSchedAt(e.target.value)}
                        aria-label="زمان ارسال"
                      />
                      <span className="chat-inline-hint">
                        پیام متنی در واتساپ رزرو می‌شود — حداکثر ۳۰ روز آینده
                      </span>
                      <Button type="button" size="sm" onClick={applySchedule}>
                        افزودن
                      </Button>
                    </div>
                  ) : null}
                  {isWaThread ? (
                    <>
                      <button
                        type="button"
                        className="chat-tool-btn"
                        title="ارسال فایل"
                        aria-label="ارسال فایل"
                        onClick={() => fileInputRef.current?.click()}
                      >
                        📎
                      </button>
                      <button
                        type="button"
                        className={`chat-tool-btn${btnEditorOpen ? " active" : ""}`}
                        title="دکمه تعاملی"
                        aria-label="دکمه تعاملی"
                        onClick={() => {
                          setBtnEditorOpen((v) => !v);
                          setLocEditorOpen(false);
                          setPollEditorOpen(false);
                          setSchedEditorOpen(false);
                        }}
                      >
                        دکمه
                      </button>
                      <button
                        type="button"
                        className="chat-tool-btn"
                        title="کاتالوگ محصولات"
                        aria-label="کاتالوگ محصولات"
                        onClick={() => void openCatalog()}
                      >
                        کاتالوگ
                      </button>
                      <button
                        type="button"
                        className={`chat-tool-btn${locEditorOpen ? " active" : ""}`}
                        title="موقعیت"
                        aria-label="موقعیت"
                        onClick={() => {
                          setLocEditorOpen((v) => !v);
                          setPollEditorOpen(false);
                          setSchedEditorOpen(false);
                          setBtnEditorOpen(false);
                        }}
                      >
                        📍
                      </button>
                      <button
                        type="button"
                        className={`chat-tool-btn${pollEditorOpen ? " active" : ""}`}
                        title="نظرسنجی"
                        aria-label="نظرسنجی"
                        onClick={() => {
                          setPollEditorOpen((v) => !v);
                          setLocEditorOpen(false);
                          setSchedEditorOpen(false);
                          setBtnEditorOpen(false);
                        }}
                      >
                        📊
                      </button>
                      <button
                        type="button"
                        className={`chat-tool-btn${schedEditorOpen ? " active" : ""}`}
                        title="زمان‌بندی ارسال"
                        aria-label="زمان‌بندی ارسال"
                        onClick={() => {
                          setSchedEditorOpen((v) => !v);
                          setLocEditorOpen(false);
                          setPollEditorOpen(false);
                          setBtnEditorOpen(false);
                        }}
                      >
                        ⏰
                      </button>
                    </>
                  ) : null}
                  {allowSuggest ? (
                    <Button
                      type="button"
                      variant="secondary"
                      size="sm"
                      loading={suggestBusy}
                      onClick={() => void requestSuggest()}
                    >
                      پیشنهاد AI
                    </Button>
                  ) : null}
                  <textarea
                    ref={inputRef}
                    rows={1}
                    value={text}
                    onChange={(e) => {
                      onComposerChange(e.target.value);
                      e.target.style.height = "auto";
                      e.target.style.height = `${Math.min(e.target.scrollHeight, 120)}px`;
                    }}
                    onBlur={() => {
                      clearTypingTimer();
                      lastTypingSent.current = 0;
                      broadcastOwnTyping("paused");
                    }}
                    placeholder="پیام…"
                    dir="auto"
                    enterKeyHint="send"
                    aria-label="متن پیام"
                    onKeyDown={(e) => {
                      if (e.key === "Enter" && !e.shiftKey) {
                        e.preventDefault();
                        void send();
                      }
                    }}
                  />
                  <input
                    ref={fileInputRef}
                    type="file"
                    hidden
                    accept="image/*,video/*,audio/*,.pdf,.doc,.docx,.xls,.xlsx,.zip"
                    onChange={onPickFile}
                  />
                  <Button
                    type="submit"
                    loading={busy}
                    disabled={
                      !text.trim() &&
                      !attachment &&
                      !selectedProduct &&
                      !pollDraft &&
                      !locationDraft
                    }
                  >
                    ارسال
                  </Button>
                </form>
                {catalogOpen ? (
                  <div className="chat-catalog-overlay" onClick={() => setCatalogOpen(false)}>
                    <div
                      className="chat-catalog-modal"
                      role="dialog"
                      aria-label="کاتالوگ محصولات"
                      onClick={(e) => e.stopPropagation()}
                    >
                      <div className="chat-catalog-head">
                        <strong>کاتالوگ محصولات</strong>
                        <button
                          type="button"
                          className="chat-catalog-close"
                          aria-label="بستن"
                          onClick={() => setCatalogOpen(false)}
                        >
                          ✕
                        </button>
                      </div>
                      {catalogLoading ? (
                        <PageLoading label="خواندن کاتالوگ…" variant="compact" />
                      ) : catalogError ? (
                        <p className="chat-catalog-error">{catalogError}</p>
                      ) : catalogProducts.length === 0 ? (
                        <p className="chat-catalog-error">
                          محصولی در کاتالوگ نیست — از اپلیکیشن WhatsApp Business محصول اضافه کنید.
                        </p>
                      ) : (
                        <div className="chat-catalog-grid">
                          {catalogProducts.map((p) => (
                            <button
                              key={p.id}
                              type="button"
                              className="chat-catalog-item"
                              onClick={() => pickCatalogProduct(p)}
                              title={p.description || p.name}
                            >
                              {p.image_url ? (
                                <img src={p.image_url} alt="" loading="lazy" />
                              ) : (
                                <span className="chat-catalog-item-noimg">🛍</span>
                              )}
                              <span className="chat-catalog-item-name" dir="auto">
                                {p.name}
                              </span>
                              <span className="chat-catalog-item-price" dir="ltr">
                                {formatProductPrice(p)}
                              </span>
                            </button>
                          ))}
                        </div>
                      )}
                    </div>
                  </div>
                ) : null}
                {waAssignOpen ? (
                  <div className="chat-catalog-overlay" onClick={() => setWaAssignOpen(false)}>
                    <div
                      className="chat-catalog-modal chat-assign-modal"
                      role="dialog"
                      aria-label="اختصاص چت"
                      onClick={(e) => e.stopPropagation()}
                    >
                      <div className="chat-catalog-head">
                        <strong>اختصاص چت به عامل</strong>
                        <button
                          type="button"
                          className="chat-catalog-close"
                          aria-label="بستن"
                          onClick={() => setWaAssignOpen(false)}
                        >
                          ✕
                        </button>
                      </div>
                      {waAgentsLoading ? (
                        <PageLoading label="خواندن عامل‌ها…" variant="compact" />
                      ) : waAgentsError ? (
                        <p className="chat-catalog-error">{waAgentsError}</p>
                      ) : waAgents.length === 0 ? (
                        <p className="chat-catalog-error">
                          عامل واتساپی یافت نشد — این قابلیت به حساب WhatsApp Business با
                          دسترسی اختصاص چت نیاز دارد.
                        </p>
                      ) : (
                        <div className="chat-assign-list">
                          {waAgents.map((a) => {
                            const current = active?.lead.ai_meta?.wa_agent?.id === a.id;
                            return (
                              <button
                                key={a.id}
                                type="button"
                                className={`chat-assign-item${current ? " current" : ""}`}
                                onClick={() => void assignWaAgent(a.id)}
                              >
                                <span className="chat-assign-name" dir="auto">
                                  {a.name || a.id}
                                  {a.is_me ? " (خودم)" : ""}
                                </span>
                                {a.member_name ? (
                                  <span className="chat-assign-member">
                                    همکار: {a.member_name}
                                  </span>
                                ) : null}
                                {current ? <span className="chat-assign-current">فعلی</span> : null}
                              </button>
                            );
                          })}
                        </div>
                      )}
                      {!waAgentsLoading ? (
                        <div className="chat-assign-footer">
                          <Button
                            type="button"
                            size="sm"
                            variant="secondary"
                            onClick={() => void assignWaAgent("")}
                          >
                            حذف اختصاص
                          </Button>
                        </div>
                      ) : null}
                    </div>
                  </div>
                ) : null}
                {waResolveOpen ? (
                  <div className="chat-catalog-overlay" onClick={() => setWaResolveOpen(false)}>
                    <div
                      className="chat-catalog-modal chat-assign-modal"
                      role="dialog"
                      aria-label="شروع گفتگو با نام‌کاربری"
                      onClick={(e) => e.stopPropagation()}
                    >
                      <div className="chat-catalog-head">
                        <strong>گفتگو با نام‌کاربری</strong>
                        <button
                          type="button"
                          className="chat-catalog-close"
                          aria-label="بستن"
                          onClick={() => setWaResolveOpen(false)}
                        >
                          ✕
                        </button>
                      </div>
                      <div className="chat-resolve-form">
                        <input
                          value={waResolveUsername}
                          onChange={(e) => setWaResolveUsername(e.target.value)}
                          placeholder="@نام‌کاربری"
                          maxLength={40}
                          dir="ltr"
                          onKeyDown={(e) => {
                            if (e.key === "Enter") {
                              e.preventDefault();
                              void resolveByUsername();
                            }
                          }}
                        />
                        {waResolveNeedsKey ? (
                          <input
                            value={waResolveKey}
                            onChange={(e) => setWaResolveKey(e.target.value)}
                            placeholder="کلید نام‌کاربری (۴ رقم یا ۶ نویسه)"
                            maxLength={6}
                            dir="ltr"
                          />
                        ) : null}
                        {waResolveError ? (
                          <p className="chat-catalog-error">{waResolveError}</p>
                        ) : null}
                        <Button type="button" size="sm" onClick={() => void resolveByUsername()}>
                          یافتن و شروع گفتگو
                        </Button>
                      </div>
                    </div>
                  </div>
                ) : null}
              </>
            )}
          </section>
        </div>
      )}
      {contactMenu
        ? createPortal(
            <div
              ref={contactMenuRef}
              className="chat-contact-menu"
              role="menu"
              aria-label={`عملیات مخاطب ${leadDisplayName(threadLead(contactMenu.thread))}`}
              style={{
                left: contactMenuPos.left,
                top: contactMenuPos.top,
                visibility: contactMenuPlaced ? "visible" : "hidden"
              }}
            >
              <div className="chat-contact-menu-title" dir="auto">
                {leadDisplayName(threadLead(contactMenu.thread))}
              </div>
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setTaskLeadId(contactMenu.thread.lead.id);
                  setContactMenu(null);
                }}
              >
                افزودن وظیفه
              </button>
              <button
                type="button"
                role="menuitem"
                onClick={() => void openContactModal(contactMenu.thread, true)}
              >
                ویرایش مخاطب
              </button>
              <button
                type="button"
                role="menuitem"
                onClick={() => void openContactModal(contactMenu.thread, false)}
              >
                اطلاعات مخاطب
              </button>
            </div>,
            document.body
          )
        : null}
      <LeadModal
        open={!!contactModalLead}
        lead={contactModalLead}
        members={members}
        startInEdit={editContactOnOpen}
        onClose={() => setContactModalLead(null)}
        onChanged={() => load({ quiet: true })}
        onTaskOpen={(task) => {
          setContactModalLead(null);
          setDetailTask(task);
        }}
      />
      <TaskDetailModal
        open={!!detailTask}
        task={detailTask}
        members={members}
        onClose={() => setDetailTask(null)}
        onChanged={() => load({ quiet: true })}
      />
      <TaskCreateModal
        open={!!taskLeadId}
        onClose={() => setTaskLeadId("")}
        onCreated={() => load({ quiet: true })}
        members={members}
        defaultLeadId={taskLeadId}
      />
    </Shell>
  );
}

/**
 * output: export prerenders this page, and useSearchParams() has no value during a static
 * render, so Next requires the consumer to sit inside a Suspense boundary.
 */
export default function InboxPage() {
  return (
    <Suspense fallback={null}>
      <InboxPageInner />
    </Suspense>
  );
}
