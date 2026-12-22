"use client";

import { useEffect, useRef, useState, useCallback, useMemo } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import Shell from "@/components/Shell";
import { Button } from "@/components/ui/Button";
import { EmptyState } from "@/components/ui/Card";
import { Modal } from "@/components/ui/Modal";
import { PageLoading } from "@/components/ui/Spinner";
import { ReminderBell } from "@/components/ui/ReminderBell";
import { IconBack } from "@/components/ui/Icons";
import { MarkdownContent } from "@/components/ui/MarkdownContent";
import ChatWidget, { type ChatWidgetData } from "@/components/coach/ChatWidget";
import { PASHMAK_AVATAR, PASHMAK_NAME } from "@/components/AghaPashmakFloat";
import { api } from "@/lib/api";
import { useMutation } from "@/lib/useApi";
import { useToast } from "@/components/ui/Toast";

type PirProfile = {
  niche: string;
  audience: string;
  tone: string;
  goals: string[];
  offers: string;
  banned_phrases: string;
  wizard_completed: boolean;
  updated_at?: string | null;
};

type CoachMsg = {
  id: string;
  role: string;
  body: string;
  created_at: string;
  thread_id?: string;
  meta?: { widget?: ChatWidgetData; onboarding?: OnbSnapshot };
};

type CoachThread = {
  id: string;
  title: string;
  preview: string;
  updated_at?: string | null;
  message_count: number;
};

type OnbStep = { id: string; label: string; state: string };
type OnbSnapshot = {
  flow: string;
  step: string;
  gate: string;
  index: number;
  total: number;
  status: string;
  progress: OnbStep[];
};
type OnbInfo = {
  active: boolean;
  flow: string;
  step: string;
  index: number;
  total: number;
  thread_id: string;
  gate: string;
  role: string;
  progress: OnbStep[];
};
type TurnOut = {
  reply: string;
  message: CoachMsg;
  thread_id?: string;
  onboarding?: OnbSnapshot | null;
  widget?: ChatWidgetData | null;
};

const GOAL_LABELS: Record<string, string> = {
  lead: "جذب لید",
  booking: "رزرو / فروش",
  support: "پشتیبانی",
  recovery: "بازگردانی مشتری",
};

const STARTERS = [
  "خلاصه امروز را بده",
  "کدام اپراتور کارآمدتر است؟",
  "امروز چه لیدهایی پتانسیل خرید بیشتری دارند؟",
  "کدام نیاز به مداخله انسانی یا ریسک از دست رفتن داره؟",
  "برای داغ‌ترین لید وظیفه بساز",
  "پیش‌نویس پیام برای داغ‌ترین لید"
];

const blankProfile = (): PirProfile => ({
  niche: "",
  audience: "",
  tone: "",
  goals: [],
  offers: "",
  banned_phrases: "",
  wizard_completed: false
});

function newThreadId() {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) {
    return crypto.randomUUID();
  }
  return `t-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function formatTime(iso?: string | null) {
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

function CoachAvatar({ size = 36 }: { size?: number }) {
  return (
    // eslint-disable-next-line @next/next/no-img-element
    <img
      src={PASHMAK_AVATAR}
      alt={PASHMAK_NAME}
      className="pashmak-avatar"
      width={size}
      height={size}
    />
  );
}

export default function PirPageClient() {
  const searchParams = useSearchParams();
  const wantChat = searchParams.get("chat") === "1";
  const replay = searchParams.get("replay") === "1";
  const [loading, setLoading] = useState(true);
  const [profile, setProfile] = useState<PirProfile>(blankProfile());
  const [onb, setOnb] = useState<OnbInfo | null>(null);
  const [threads, setThreads] = useState<CoachThread[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [activeTitle, setActiveTitle] = useState("گفتگوی جدید");
  const [messages, setMessages] = useState<CoachMsg[]>([]);
  const [isDraftChat, setIsDraftChat] = useState(false);
  const [threadLoading, setThreadLoading] = useState(false);
  const [text, setText] = useState("");
  const [q, setQ] = useState("");
  const [chatBusy, setChatBusy] = useState(false);
  const [infoOpen, setInfoOpen] = useState(false);
  const openReq = useRef(0);
  const { busy, run } = useMutation();
  const toast = useToast();
  const scroller = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  const scrollThreadToEnd = useCallback(() => {
    const el = scroller.current;
    if (!el) return;
    el.scrollTo({ top: Math.max(0, el.scrollHeight - el.clientHeight), behavior: "smooth" });
  }, []);

  const loadThreads = useCallback(async () => {
    const res = await api<{ threads: CoachThread[] }>("/ai/pir/threads").catch(() => ({
      threads: [] as CoachThread[]
    }));
    setThreads(res.threads || []);
    return res.threads || [];
  }, []);

  const applyTurn = useCallback((res: TurnOut, fallbackThreadId: string) => {
    const assistant =
      res.message ||
      ({
        id: `a-${Date.now()}`,
        role: "assistant",
        body: res.reply,
        created_at: new Date().toISOString(),
        thread_id: fallbackThreadId
      } satisfies CoachMsg);
    setMessages((m) => [...m, assistant]);
    if (res.onboarding) {
      const ob = res.onboarding;
      setOnb((cur) => ({
        ...(cur || ({} as OnbInfo)),
        active: ob.status !== "done",
        flow: ob.flow,
        step: ob.step,
        index: ob.index,
        total: ob.total,
        gate: ob.gate,
        thread_id: res.thread_id || fallbackThreadId,
        progress: ob.progress || []
      }));
    }
    if (res.thread_id) setActiveId(res.thread_id);
  }, []);

  async function load() {
    setLoading(true);
    try {
      const [p, threadList, ob] = await Promise.all([
        api<PirProfile>("/ai/pir/profile").catch(() => blankProfile()),
        loadThreads(),
        api<OnbInfo>("/ai/pir/onboarding").catch(() => null)
      ]);
      setProfile({ ...blankProfile(), ...p });
      setOnb(ob);
      void threadList;

      if (ob?.active) {
        // The onboarding thread is the entry point — open it instead of a blank chat.
        const tid = ob.thread_id || "";
        setActiveTitle("راه‌اندازی ایجنت");
        setIsDraftChat(false);
        if (tid) {
          setActiveId(tid);
          setThreadLoading(true);
          const res = await api<{ messages: CoachMsg[] }>(
            `/ai/pir/messages?thread_id=${encodeURIComponent(tid)}`
          ).catch(() => ({ messages: [] as CoachMsg[] }));
          const rows = Array.isArray(res.messages) ? res.messages : [];
          setMessages(rows);
          setThreadLoading(false);
          if (rows.length === 0 || replay) {
            const started = await api<TurnOut>("/ai/pir/onboarding/start", {
              method: "POST",
              body: JSON.stringify({ force: replay })
            });
            if (replay) setMessages([]);
            setMessages((m) => [...m, started.message]);
            if (started.onboarding && started.thread_id) {
              setActiveId(started.thread_id);
            }
          }
        } else {
          const fresh = newThreadId();
          setActiveId(fresh);
          const started = await api<TurnOut>("/ai/pir/onboarding/start", {
            method: "POST",
            body: JSON.stringify({ force: false })
          });
          setMessages([started.message]);
          if (started.thread_id) setActiveId(started.thread_id);
        }
        void loadThreads();
      } else if (wantChat) {
        startNewChat();
      }
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wantChat, replay]);

  useEffect(() => {
    scrollThreadToEnd();
  }, [messages.length, chatBusy, activeId, scrollThreadToEnd]);

  async function openThread(t: CoachThread) {
    const req = ++openReq.current;
    setActiveId(t.id);
    setActiveTitle(t.title || "گفتگو");
    setIsDraftChat(false);
    setMessages([]);
    setText("");
    setThreadLoading(true);
    try {
      const res = await api<{ messages: CoachMsg[]; thread_id?: string }>(
        `/ai/pir/messages?thread_id=${encodeURIComponent(t.id)}`
      );
      if (openReq.current !== req) return;
      const rows = Array.isArray(res.messages) ? res.messages : [];
      setMessages(rows);
      if (rows.length === 0) {
        toast.push("پیامی برای این گفتگو پیدا نشد", "err");
      }
    } catch (e) {
      if (openReq.current !== req) return;
      toast.push(e instanceof Error ? e.message : "خطا در بارگذاری گفتگو", "err");
      setMessages([]);
    } finally {
      if (openReq.current === req) setThreadLoading(false);
    }
  }

  function startNewChat() {
    openReq.current += 1;
    const id = newThreadId();
    setActiveId(id);
    setActiveTitle("گفتگوی جدید");
    setIsDraftChat(true);
    setThreadLoading(false);
    setMessages([]);
    setText("");
  }

  function closeThread() {
    openReq.current += 1;
    setActiveId(null);
    setIsDraftChat(false);
    setThreadLoading(false);
    setMessages([]);
    setText("");
    void loadThreads();
  }

  const sendChat = useCallback(
    async (msg: string) => {
      const body = msg.trim();
      if (!body || chatBusy || !activeId) return;
      setText("");
      setChatBusy(true);
      if (inputRef.current) inputRef.current.style.height = "auto";
      const optimistic: CoachMsg = {
        id: `local-${Date.now()}`,
        role: "user",
        body,
        created_at: new Date().toISOString(),
        thread_id: activeId
      };
      setMessages((m) => [...m, optimistic]);
      if (activeTitle === "گفتگوی جدید") {
        setActiveTitle(body.length > 48 ? `${body.slice(0, 47)}…` : body);
      }
      try {
        const res = await api<TurnOut>("/ai/pir/chat", {
          method: "POST",
          body: JSON.stringify({ message: body, thread_id: activeId })
        });
        setMessages((m) => {
          const without = m.filter((x) => x.id !== optimistic.id);
          return [...without, { ...optimistic, id: `u-${Date.now()}` }];
        });
        applyTurn(res, activeId);
        setIsDraftChat(false);
        void loadThreads();
      } catch (e) {
        setMessages((m) => m.filter((x) => x.id !== optimistic.id));
        toast.push(e instanceof Error ? e.message : "خطا در گفتگو", "err");
      } finally {
        setChatBusy(false);
      }
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [activeId, activeTitle, chatBusy, applyTurn, loadThreads]
  );

  async function runAction(action: string, value = "") {
    if (!activeId) return;
    setChatBusy(true);
    try {
      const res = await api<TurnOut>("/ai/pir/onboarding/widget", {
        method: "POST",
        body: JSON.stringify({ thread_id: activeId, action, value })
      });
      applyTurn(res, activeId);
      void loadThreads();
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    } finally {
      setChatBusy(false);
    }
  }

  async function uploadFile(file: File) {
    if (!activeId) return;
    setChatBusy(true);
    try {
      const fd = new FormData();
      fd.append("thread_id", activeId);
      fd.append("file", file);
      const res = await api<TurnOut>("/ai/pir/onboarding/upload", { method: "POST", body: fd });
      applyTurn(res, activeId);
      void loadThreads();
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "ارسال فایل ناموفق بود", "err");
    } finally {
      setChatBusy(false);
    }
  }

  async function clearActiveChat() {
    if (!activeId) return;
    const ok = await run(
      () =>
        api(`/ai/pir/messages?thread_id=${encodeURIComponent(activeId)}`, {
          method: "DELETE"
        }),
      { success: "گفتگو پاک شد" }
    );
    if (ok) {
      setMessages([]);
      setInfoOpen(false);
      closeThread();
    }
  }

  const filteredThreads = useMemo(() => {
    const needle = q.trim().toLowerCase();
    if (!needle) return threads;
    return threads.filter(
      (t) =>
        (t.title || "").toLowerCase().includes(needle) ||
        (t.preview || "").toLowerCase().includes(needle)
    );
  }, [threads, q]);

  const chronological = messages;
  const lastAssistant = useMemo(
    () => chronological.map((m) => m.role).lastIndexOf("assistant"),
    [chronological]
  );

  const goalLabels = (profile.goals || [])
    .map((g) => GOAL_LABELS[g] || g)
    .filter(Boolean)
    .join("، ");

  const strip = onb?.active
    ? { index: onb.index, total: onb.total, items: onb.progress || [] }
    : null;

  if (loading) {
    return (
      <Shell title={PASHMAK_NAME} sub="ایجنت هوشمند کسب‌وکار" hideTopBar fullBleed>
        <PageLoading variant="list" />
      </Shell>
    );
  }

  return (
    <Shell
      title={PASHMAK_NAME}
      sub={strip ? `راه‌اندازی — مرحله ${strip.index} از ${strip.total}` : "گفتگوهای ایجنت"}
      hideTabBar={!!activeId}
      fullBleed
      hideTopBar
    >
      <div className={`chat-app coach-chat-app${activeId ? " chat-thread-open" : ""}`}>
        <aside className="chat-list" aria-label="تاریخچه گفتگوها">
          <div className="chat-list-head coach-list-head">
            <div className="coach-list-head-row">
              <h1 className="chat-list-title">{PASHMAK_NAME}</h1>
              <div className="coach-list-actions">
                <ReminderBell tone="wa" />
                <button
                  type="button"
                  className="coach-icon-btn"
                  aria-label="گفتگوی جدید"
                  title="گفتگوی جدید"
                  onClick={startNewChat}
                >
                  <i className="fa-solid fa-plus" style={{ fontSize: 22 }} aria-hidden />
                </button>
                <button
                  type="button"
                  className="coach-icon-btn"
                  aria-label="جزئیات و تنظیمات"
                  onClick={() => setInfoOpen(true)}
                >
                  <i className="fa-solid fa-circle-info" style={{ fontSize: 20 }} aria-hidden />
                </button>
              </div>
            </div>
            <input
              className="chat-list-search"
              type="search"
              enterKeyHint="search"
              placeholder="جستجوی گفتگو…"
              value={q}
              onChange={(e) => setQ(e.target.value)}
              aria-label="جستجوی گفتگو"
            />
          </div>
          <div className="chat-list-scroll">
            {filteredThreads.length === 0 ? (
              <EmptyState
                title="گفتگویی نیست"
                text="با دکمه + یک گفتگوی جدید شروع کنید."
                action={
                  <Button type="button" onClick={startNewChat}>
                    گفتگوی جدید
                  </Button>
                }
              />
            ) : (
              filteredThreads.map((t) => {
                const on = activeId === t.id;
                return (
                  <button
                    key={t.id}
                    type="button"
                    className={`chat-row${on ? " active" : ""}`}
                    aria-current={on ? "true" : undefined}
                    onClick={() => void openThread(t)}
                  >
                    <span className="chat-avatar coach-avatar-wrap" aria-hidden>
                      <CoachAvatar size={49} />
                    </span>
                    <span className="chat-row-body">
                      <span className="chat-row-top">
                        <strong dir="auto">{t.title || "گفتگو"}</strong>
                        <time>{formatTime(t.updated_at)}</time>
                      </span>
                      <span className="chat-row-mid">
                        <span className="chat-preview" dir="auto">
                          {t.preview || "بدون پیام"}
                        </span>
                      </span>
                    </span>
                  </button>
                );
              })
            )}
          </div>
          <div className="coach-list-footer">
            <Button type="button" className="coach-new-chat-btn" onClick={startNewChat}>
              گفتگوی جدید
            </Button>
          </div>
        </aside>

        <section className="chat-stage" aria-label="پنجره گفتگو">
          {!activeId ? (
            <div className="chat-empty">
              <EmptyState
                title="یک گفتگو را انتخاب کنید"
                text="از فهرست سمت راست یک تاریخچه را باز کنید یا گفتگوی جدید بسازید."
                action={
                  <Button type="button" onClick={startNewChat}>
                    گفتگوی جدید
                  </Button>
                }
              />
            </div>
          ) : (
            <>
              <header className="chat-head">
                <button
                  type="button"
                  className="chat-back-btn coach-back-always"
                  aria-label="بازگشت به فهرست"
                  onClick={closeThread}
                >
                  <IconBack size={20} />
                </button>
                <span className="chat-avatar coach-avatar-wrap" aria-hidden>
                  <CoachAvatar size={40} />
                </span>
                <button
                  type="button"
                  className="chat-head-meta coach-head-meta-btn"
                  onClick={() => setInfoOpen(true)}
                >
                  <span className="chat-head-name" dir="auto">
                    {activeTitle}
                  </span>
                  <div className="chat-head-sub">
                    <span>{PASHMAK_NAME}</span>
                  </div>
                </button>
              </header>

              {strip ? (
                <div className="pir-onb-strip" role="status">
                  <div className="pir-onb-strip-bar">
                    <span
                      style={{ width: `${Math.round((strip.index / Math.max(1, strip.total)) * 100)}%` }}
                    />
                  </div>
                  <span className="pir-onb-strip-label">
                    {strip.items.find((i) => i.state === "now")?.label || "راه‌اندازی"} ·{" "}
                    {strip.index.toLocaleString("fa-IR")}/{strip.total.toLocaleString("fa-IR")}
                  </span>
                </div>
              ) : null}

              <div className="chat-scroll" ref={scroller}>
                {threadLoading ? (
                  <div className="coach-chat-empty">
                    <PageLoading variant="compact" />
                    <p>در حال بارگذاری گفتگو…</p>
                  </div>
                ) : chronological.length === 0 && isDraftChat ? (
                  <div className="coach-chat-empty">
                    <CoachAvatar size={64} />
                    <p>از {PASHMAK_NAME} بپرسید…</p>
                    <div className="pir-starters">
                      {STARTERS.map((s) => (
                        <button
                          key={s}
                          type="button"
                          className="pir-starter"
                          onClick={() => void sendChat(s)}
                        >
                          {s}
                        </button>
                      ))}
                    </div>
                  </div>
                ) : chronological.length === 0 ? (
                  <div className="coach-chat-empty">
                    <p>پیامی در این گفتگو نیست.</p>
                  </div>
                ) : (
                  chronological.map((m, i) => {
                    const prev = chronological[i - 1];
                    const showDay = !prev || dayKey(prev.created_at) !== dayKey(m.created_at);
                    const outbound = m.role === "user";
                    const widget = m.meta?.widget;
                    return (
                      <div key={m.id} className="chat-block">
                        {showDay ? <div className="chat-day">{dayLabel(m.created_at)}</div> : null}
                        <div className={`bubble-row ${outbound ? "out" : "in"}`}>
                          <div className={`bubble ${outbound ? "out" : "in"}`} dir="auto">
                            {outbound ? (
                              <p className="bubble-text">{m.body}</p>
                            ) : (
                              <MarkdownContent text={m.body} className="bubble-md" />
                            )}
                            {widget ? (
                              <ChatWidget
                                widget={widget}
                                busy={chatBusy}
                                live={!outbound && i === lastAssistant}
                                onSend={(t) => void sendChat(t)}
                                onAction={(a, v) => void runAction(a, v || "")}
                                onUpload={(f) => void uploadFile(f)}
                              />
                            ) : null}
                            <time className="bubble-time">{formatTime(m.created_at)}</time>
                          </div>
                        </div>
                      </div>
                    );
                  })
                )}
                {chatBusy ? (
                  <div className="bubble-row in">
                    <div className="bubble in">
                      <p className="bubble-text pir-typing-row">
                        در حال نوشتن
                        <span className="chat-typing-dots" aria-hidden>
                          <i />
                          <i />
                          <i />
                        </span>
                      </p>
                    </div>
                  </div>
                ) : null}
              </div>

              <form
                className="chat-composer"
                onSubmit={(e) => {
                  e.preventDefault();
                  void sendChat(text);
                }}
              >
                <textarea
                  ref={inputRef}
                  rows={1}
                  value={text}
                  onChange={(e) => {
                    setText(e.target.value);
                    const el = e.target;
                    el.style.height = "auto";
                    el.style.height = `${Math.min(el.scrollHeight, 120)}px`;
                  }}
                  placeholder={strip ? "جواب را اینجا بنویسید…" : "پیام…"}
                  dir="rtl"
                  disabled={chatBusy}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && !e.shiftKey) {
                      e.preventDefault();
                      void sendChat(text);
                    }
                  }}
                />
                <Button type="submit" disabled={chatBusy || !text.trim()} loading={chatBusy}>
                  ارسال
                </Button>
              </form>
            </>
          )}
        </section>
      </div>

      <Modal
        open={infoOpen}
        title={PASHMAK_NAME}
        onClose={() => setInfoOpen(false)}
        presentation="auto"
        footer={
          <>
            <Button type="button" variant="secondary" onClick={() => setInfoOpen(false)}>
              بستن
            </Button>
            {activeId ? (
              <Button
                type="button"
                variant="danger"
                loading={busy}
                onClick={() => void clearActiveChat()}
              >
                پاک کردن این گفتگو
              </Button>
            ) : null}
          </>
        }
      >
        <div className="pir-info-modal">
          <div className="pir-info-hero">
            <CoachAvatar size={72} />
            <div>
              <strong>{PASHMAK_NAME}</strong>
              <p>ایجنت هوشمند داخلی — فقط برای تیم شما، نه مشتری.</p>
            </div>
          </div>
          <dl className="pir-info-facts">
            <div>
              <dt>حوزه</dt>
              <dd dir="auto">{profile.niche || "—"}</dd>
            </div>
            <div>
              <dt>لحن</dt>
              <dd dir="auto">{profile.tone || "—"}</dd>
            </div>
            <div>
              <dt>اهداف</dt>
              <dd dir="auto">{goalLabels || "—"}</dd>
            </div>
            <div>
              <dt>راه‌اندازی</dt>
              <dd dir="auto">
                {strip
                  ? `مرحله ${strip.index} از ${strip.total}`
                  : "تکمیل شده"}
              </dd>
            </div>
          </dl>
          <div className="pir-info-actions">
            <Link href="/ai-settings" className="btn secondary" onClick={() => setInfoOpen(false)}>
              تنظیمات AI
            </Link>
            {onb && !onb.active && onb.role === "owner" ? (
              <Link href="/ai-coach?replay=1" className="btn" onClick={() => setInfoOpen(false)}>
                شروع دوباره آنبوردینگ
              </Link>
            ) : null}
          </div>
        </div>
      </Modal>
    </Shell>
  );
}
