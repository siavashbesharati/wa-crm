"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, getSession } from "@/lib/api";
import { formatJalaliDue, isoToJalali, jalaliToIso } from "@/lib/jalali";
import { IconBell } from "@/components/ui/Icons";

type DueItem = {
  id: string;
  title: string;
  due_at: string | null;
  overdue?: boolean;
  lead_name?: string;
  notified_at?: string | null;
  push?: { state?: string; detail?: string; job_status?: string; job_error?: string };
};

const POLL_MS = 60_000;
const POP_W = 320;
const EDGE = 12;
const FA_DIGITS = ["۰", "۱", "۲", "۳", "۴", "۵", "۶", "۷", "۸", "۹"] as const;

function fa(value: number | string) {
  return String(value).replace(/\d/g, (d) => FA_DIGITS[Number(d)]);
}

/* /tasks reads ?due= into its Jalali date field, so the link carries a day, not
   an instant — the same shape the picker writes. */
function dayHref(iso: string | null) {
  const parts = isoToJalali(iso);
  if (!parts) return "/tasks";
  return `/tasks?due=${encodeURIComponent(jalaliToIso(parts[0], parts[1], parts[2]))}`;
}

/* A due time that already fired but whose WhatsApp push never left is the case the
   badge used to be silent about; reminders.push_reminder now says which one it was. */
function pushNote(item: DueItem) {
  const push = item.push;
  if (!push?.state || !item.notified_at) return "";
  if (push.state === "queued") {
    const status = push.job_status || "";
    if (status !== "failed") return "";
    return `یادآوری ارسال نشد · ${push.job_error || status}`;
  }
  return push.detail || "یادآوری به واتساپ نرسید";
}

/**
 * Reminder badge. `/tasks/reminders/due` counts what is already late and lists
 * the week ahead, so it is polled once a minute and again when the tab is
 * refocused. Mounted on the topbar and inside the chat headers, hence the
 * measured popup position instead of an anchored one.
 */
export function ReminderBell({ tone = "plain" }: { tone?: "plain" | "wa" }) {
  const [due, setDue] = useState<DueItem[]>([]);
  const [count, setCount] = useState(0);
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<{ top: number; left: number } | null>(null);
  const btnRef = useRef<HTMLButtonElement | null>(null);
  const boxRef = useRef<HTMLDivElement | null>(null);

  const load = useCallback(async () => {
    if (!getSession()?.access_token) return;
    try {
      const feed = await api<{ count?: number; items?: DueItem[] }>("/tasks/reminders/due");
      const items = Array.isArray(feed?.items) ? feed.items : [];
      setDue(items);
      setCount(Number(feed?.count) || items.filter((i) => i.overdue).length);
    } catch {
      /* keep the last count; the next tick retries */
    }
  }, []);

  useEffect(() => {
    load();
    const timer = window.setInterval(load, POLL_MS);
    const onVisibility = () => {
      if (document.visibilityState === "visible") load();
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [load]);

  const place = useCallback(() => {
    const rect = btnRef.current?.getBoundingClientRect();
    if (!rect) return;
    const width = Math.min(POP_W, window.innerWidth - EDGE * 2);
    const left = Math.min(
      Math.max(rect.right - width, EDGE),
      Math.max(window.innerWidth - width - EDGE, EDGE)
    );
    setPos({ top: rect.bottom + 8, left });
  }, []);

  useEffect(() => {
    if (!open) return;
    place();
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    const onDown = (event: MouseEvent) => {
      if (
        !boxRef.current?.contains(event.target as Node) &&
        !btnRef.current?.contains(event.target as Node)
      ) {
        setOpen(false);
      }
    };
    document.addEventListener("keydown", onKey);
    document.addEventListener("mousedown", onDown);
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("mousedown", onDown);
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place, true);
    };
  }, [open, place]);

  if (count <= 0) return null;

  const late = due.filter((item) => item.overdue).length;
  const width = Math.min(POP_W, window.innerWidth - EDGE * 2);

  return (
    <div className={`reminder-bell${tone === "wa" ? " on-wa" : ""}`} ref={boxRef}>
      <button
        type="button"
        ref={btnRef}
        className="reminder-bell-btn"
        aria-expanded={open}
        aria-label={`${fa(count)} یادآوری رسیده`}
        title="یادآوری‌ها"
        onClick={() => setOpen((v) => !v)}
      >
        <IconBell size={17} />
        <span className={`reminder-bell-count${late ? " is-late" : ""}`}>
          {fa(count > 99 ? "99+" : count)}
        </span>
      </button>
      {open && pos ? (
        <div
          className="reminder-bell-pop"
          role="dialog"
          aria-label="یادآوری‌ها"
          style={{ top: pos.top, left: pos.left, width }}
        >
          <div className="reminder-bell-head">
            <span>یادآوری‌ها</span>
            {late ? <span className="reminder-bell-late">{fa(late)} گذشته</span> : null}
          </div>
          {due.length ? (
            <ul className="reminder-bell-list">
              {due.map((item) => {
                const note = pushNote(item);
                return (
                  <li key={item.id}>
                    <Link
                      href={dayHref(item.due_at)}
                      onClick={() => setOpen(false)}
                    >
                      <span className="reminder-bell-title">{item.title || "بی‌عنوان"}</span>
                      {item.lead_name ? <span className="reminder-bell-lead">{item.lead_name}</span> : null}
                      {note ? <span className="reminder-bell-push">{note}</span> : null}
                      <bdi className={`reminder-bell-due${item.overdue ? " is-late" : ""}`} dir="ltr">
                        {formatJalaliDue(item.due_at)}
                      </bdi>
                    </Link>
                  </li>
                );
              })}
            </ul>
          ) : (
            <p className="reminder-bell-empty">جزئیات در صفحهٔ وظایف.</p>
          )}
          <Link className="reminder-bell-all" href="/tasks" onClick={() => setOpen(false)}>
            همهٔ وظایف
          </Link>
        </div>
      ) : null}
    </div>
  );
}
