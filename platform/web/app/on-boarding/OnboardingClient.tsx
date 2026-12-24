"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { api, getSession } from "@/lib/api";
import { MarkdownContent } from "@/components/ui/MarkdownContent";
import ChatWidget, { type ChatWidgetData } from "@/components/coach/ChatWidget";

type CoachMsg = {
  id: string;
  role: string;
  body: string;
  created_at: string;
  thread_id?: string;
  meta?: { widget?: ChatWidgetData; onboarding?: OnbSnapshot };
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
type OnbState = OnbInfo & { status: string };
type TurnOut = {
  reply: string;
  message: CoachMsg;
  thread_id?: string;
  onboarding?: OnbSnapshot | null;
  widget?: ChatWidgetData | null;
};

function fa(n: number) {
  return (n || 0).toLocaleString("fa-IR");
}

export default function OnboardingClient() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const replay = searchParams.get("replay") === "1";

  const [loading, setLoading] = useState(true);
  const [fatal, setFatal] = useState("");
  const [reloadKey, setReloadKey] = useState(0);
  const [onb, setOnb] = useState<OnbState | null>(null);
  const [activeId, setActiveId] = useState("");
  const [messages, setMessages] = useState<CoachMsg[]>([]);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const scroller = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  const applyOnbSnapshot = useCallback(
    (snapshot: OnbSnapshot, nextThreadId: string) => {
      setOnb((cur) => ({
        ...(cur || ({} as OnbState)),
        active: snapshot.status !== "done",
        status: snapshot.status,
        flow: snapshot.flow,
        step: snapshot.step,
        index: snapshot.index,
        total: snapshot.total,
        gate: snapshot.gate,
        thread_id: nextThreadId,
        progress: snapshot.progress || []
      }));
      if (nextThreadId) setActiveId(nextThreadId);
    },
    []
  );

  const applyTurn = useCallback(
    (res: TurnOut, fallbackThreadId: string) => {
      const assistant: CoachMsg = res.message
        ? {
            ...res.message,
            meta: {
              ...(res.message.meta || {}),
              widget: res.message.meta?.widget || res.widget || undefined,
              onboarding: res.message.meta?.onboarding || res.onboarding || undefined
            }
          }
        : {
            id: `a-${Date.now()}`,
            role: "assistant",
            body: res.reply,
            created_at: new Date().toISOString(),
            thread_id: res.thread_id || fallbackThreadId,
            meta: {
              widget: res.widget || undefined,
              onboarding: res.onboarding || undefined
            }
          };
      setMessages((m) => [...m, assistant]);
      if (res.onboarding) {
        applyOnbSnapshot(res.onboarding, res.thread_id || fallbackThreadId);
      } else if (res.thread_id) {
        setActiveId(res.thread_id);
      }
    },
    [applyOnbSnapshot]
  );

  useEffect(() => {
    let cancelled = false;
    let redirecting = false;
    async function boot() {
      if (!getSession()) {
        redirecting = true;
        router.replace("/login");
        return;
      }
      setLoading(true);
      setFatal("");
      try {
        const info = await api<OnbInfo>("/ai/pir/onboarding");
        if (cancelled) return;

        if (replay && info.role !== "owner") {
          redirecting = true;
          router.replace("/home");
          return;
        }
        if (!info.active && !replay) {
          redirecting = true;
          router.replace("/home");
          return;
        }

        setOnb({
          ...info,
          status: info.active ? "awaiting_answer" : "done"
        });

        let threadId = info.thread_id || "";
        let rows: CoachMsg[] = [];
        let started: TurnOut | null = null;

        if (replay) {
          started = await api<TurnOut>("/ai/pir/onboarding/start", {
            method: "POST",
            body: JSON.stringify({ force: true })
          });
        } else if (threadId) {
          const res = await api<{ messages: CoachMsg[] }>(
            `/ai/pir/messages?thread_id=${encodeURIComponent(threadId)}`
          ).catch(() => ({ messages: [] as CoachMsg[] }));
          rows = Array.isArray(res.messages) ? res.messages : [];
          if (rows.length === 0) {
            started = await api<TurnOut>("/ai/pir/onboarding/start", {
              method: "POST",
              body: JSON.stringify({ force: false })
            });
          }
        } else {
          started = await api<TurnOut>("/ai/pir/onboarding/start", {
            method: "POST",
            body: JSON.stringify({ force: false })
          });
        }

        if (cancelled) return;

        if (started) {
          const tid = started.thread_id || threadId;
          setOnb((cur) => ({ ...(cur || ({} as OnbState)), thread_id: tid }));
          setActiveId(tid);
          setMessages(started.message ? [started.message] : []);
          if (started.onboarding) applyOnbSnapshot(started.onboarding, tid);
          if (replay) {
            window.history.replaceState(null, "", "/on-boarding");
          }
          return;
        }

        const lastSnap = [...rows]
          .reverse()
          .find((m) => m.meta?.onboarding)?.meta?.onboarding;
        setActiveId(threadId);
        setMessages(rows);
        if (lastSnap) {
          setOnb((cur) => ({
            ...(cur || ({} as OnbState)),
            active: lastSnap.status !== "done",
            status: lastSnap.status,
            flow: lastSnap.flow,
            step: lastSnap.step,
            index: lastSnap.index,
            total: lastSnap.total,
            gate: lastSnap.gate,
            thread_id: threadId,
            progress: lastSnap.progress || []
          }));
        }
      } catch (e) {
        if (!cancelled) {
          setFatal(e instanceof Error ? e.message : "بارگذاری راه‌اندازی ناموفق بود");
        }
      } finally {
        if (!cancelled && !redirecting) setLoading(false);
      }
    }
    void boot();
    return () => {
      cancelled = true;
    };
  }, [replay, reloadKey, router, applyOnbSnapshot]);

  const scrollToEnd = useCallback((smooth = true) => {
    const el = scroller.current;
    if (!el) return;
    el.scrollTo({
      top: Math.max(0, el.scrollHeight - el.clientHeight),
      behavior: smooth ? "smooth" : "auto"
    });
  }, []);

  useEffect(() => {
    scrollToEnd(true);
  }, [messages.length, busy, loading, scrollToEnd]);

  useEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 148)}px`;
  }, [text]);

  const sendText = useCallback(
    async (raw: string) => {
      const body = raw.trim();
      if (!body || busy || !activeId) return;
      setText("");
      setBusy(true);
      setError("");
      const optimistic: CoachMsg = {
        id: `local-${Date.now()}`,
        role: "user",
        body,
        created_at: new Date().toISOString(),
        thread_id: activeId
      };
      setMessages((m) => [...m, optimistic]);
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
      } catch (e) {
        setMessages((m) => m.filter((x) => x.id !== optimistic.id));
        setError(e instanceof Error ? e.message : "ارسال پیام ناموفق بود");
      } finally {
        setBusy(false);
      }
    },
    [activeId, busy, applyTurn]
  );

  const runAction = useCallback(
    async (action: string, value = "") => {
      if (!activeId || busy) return;
      setBusy(true);
      setError("");
      try {
        const res = await api<TurnOut>("/ai/pir/onboarding/widget", {
          method: "POST",
          body: JSON.stringify({ thread_id: activeId, action, value })
        });
        applyTurn(res, activeId);
      } catch (e) {
        setError(e instanceof Error ? e.message : "این انتخاب انجام نشد");
      } finally {
        setBusy(false);
      }
    },
    [activeId, busy, applyTurn]
  );

  const uploadFile = useCallback(
    async (file: File) => {
      if (!activeId || busy) return;
      setBusy(true);
      setError("");
      try {
        const fd = new FormData();
        fd.append("thread_id", activeId);
        fd.append("file", file);
        const res = await api<TurnOut>("/ai/pir/onboarding/upload", {
          method: "POST",
          body: fd
        });
        applyTurn(res, activeId);
      } catch (e) {
        setError(e instanceof Error ? e.message : "ارسال فایل ناموفق بود");
      } finally {
        setBusy(false);
      }
    },
    [activeId, busy, applyTurn]
  );

  const lastAssistant = useMemo(
    () => messages.map((m) => m.role).lastIndexOf("assistant"),
    [messages]
  );
  const completed = onb?.status === "done" || onb?.step === "complete";
  const progressPct =
    completed || !onb || onb.total <= 0
      ? completed
        ? 100
        : 0
      : Math.max(0, Math.min(100, Math.round((onb.index / onb.total) * 100)));
  const stepLabel =
    onb?.progress?.find((p) => p.state === "now")?.label || "";

  if (loading) {
    return (
      <div className="onb-shell onb-shell--center" dir="rtl">
        <div className="onb-loading">
          <span className="onb-spinner" aria-hidden />
          <span>در حال آماده‌سازی فضای راه‌اندازی…</span>
        </div>
      </div>
    );
  }

  if (fatal) {
    return (
      <div className="onb-shell onb-shell--center" dir="rtl">
        <div className="onb-fatal" role="alert">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            src="/favicons/android-chrome-192x192.png"
            alt=""
            className="onb-fatal-logo"
            width={54}
            height={54}
          />
          <strong>اتصال برقرار نشد</strong>
          <p>{fatal}</p>
          <button
            type="button"
            className="onb-retry"
            onClick={() => setReloadKey((k) => k + 1)}
          >
            تلاش دوباره
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="onb-shell" dir="rtl">
      <div className="onb-progress-top" aria-hidden>
        <span style={{ width: `${progressPct}%` }} />
      </div>

      <div className="onb-frame">
        <header className="onb-head">
          <div className="onb-brand">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src="/favicons/android-chrome-192x192.png"
              alt=""
              className="onb-brand-logo"
              width={40}
              height={40}
            />
            <div className="onb-brand-copy">
              <strong>بیدار</strong>
              <span>راه‌اندازی هوشمند کسب‌وکار</span>
            </div>
          </div>

          <div className="onb-step">
            <span className="onb-step-count">
              <span className="onb-step-dot" aria-hidden />
              {completed ? (
                "تکمیل شد"
              ) : onb && onb.total > 0 ? (
                <>
                  مرحله <b>{fa(onb.index)}</b> از {fa(onb.total)}
                </>
              ) : (
                "راه‌اندازی"
              )}
            </span>
            {!completed && stepLabel ? (
              <span className="onb-step-label">{stepLabel}</span>
            ) : null}
          </div>
        </header>

        <main className="onb-thread" ref={scroller} aria-label="گفتگوی راه‌اندازی">
          {messages.map((m, i) => {
            const outbound = m.role === "user";
            const isLive = !outbound && i === lastAssistant;
            const widget = isLive ? m.meta?.widget : undefined;
            const isPast = outbound ? i < lastAssistant : !isLive;
            return (
              <div
                key={m.id}
                className={`onb-row ${outbound ? "out" : "in"}${isPast ? " is-past" : ""}${
                  isLive ? " is-live" : ""
                }`}
              >
                <div className="onb-msg">
                  {outbound ? (
                    <div className="onb-bubble" dir="auto">
                      {m.body}
                    </div>
                  ) : (
                    <div className="onb-card">
                      <MarkdownContent text={m.body} />
                      {widget ? (
                        <ChatWidget
                          widget={widget}
                          busy={busy}
                          live={isLive}
                          onSend={(t) => void sendText(t)}
                          onAction={(a, v) => void runAction(a, v || "")}
                          onUpload={(f) => void uploadFile(f)}
                        />
                      ) : null}
                    </div>
                  )}
                </div>
              </div>
            );
          })}

          {busy ? (
            <div className="onb-row in">
              <div className="onb-msg">
                <div className="onb-typing" aria-live="polite">
                  <span className="onb-typing-dots" aria-hidden>
                    <i />
                    <i />
                    <i />
                  </span>
                  در حال نوشتن…
                </div>
              </div>
            </div>
          ) : null}

          {error ? (
            <div className="onb-error" role="alert">
              <i className="fa-solid fa-circle-exclamation" aria-hidden />
              <span>{error}</span>
            </div>
          ) : null}
        </main>

        <footer className="onb-dock">
          {completed ? (
            <div className="onb-done">
              <Link href="/home" className="onb-done-btn">
                ورود به میز کار
                <i className="fa-solid fa-arrow-left" aria-hidden />
              </Link>
            </div>
          ) : (
            <>
              <form
                className="onb-composer-shell"
                onSubmit={(e) => {
                  e.preventDefault();
                  void sendText(text);
                }}
              >
                <textarea
                  ref={inputRef}
                  rows={1}
                  value={text}
                  onChange={(e) => setText(e.target.value)}
                  placeholder="پاسخت را بنویس…"
                  dir="rtl"
                  disabled={busy || !activeId}
                  enterKeyHint="send"
                  aria-label="پاسخ"
                  onKeyDown={(e) => {
                    if (
                      e.key === "Enter" &&
                      !e.shiftKey &&
                      !e.nativeEvent.isComposing
                    ) {
                      e.preventDefault();
                      void sendText(text);
                    }
                  }}
                />
                <button
                  type="submit"
                  className="onb-send"
                  disabled={busy || !text.trim() || !activeId}
                  aria-label="ارسال پاسخ"
                >
                  <i
                    className={`fa-solid ${busy ? "fa-spinner" : "fa-arrow-up"}`}
                    aria-hidden
                  />
                </button>
              </form>
              <p className="onb-hint">
                هرچه دقیق‌تر جواب بدهی، ایجنتت هوشمندتر راه می‌افتد.
              </p>
            </>
          )}
        </footer>
      </div>
    </div>
  );
}
