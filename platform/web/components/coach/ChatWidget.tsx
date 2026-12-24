"use client";

import { useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";

export type WidgetAction = { id: string; label: string };
export type WidgetOption = { label: string; value: string };
export type WidgetPlan = {
  id: string;
  label: string;
  price_label: string;
  price_irr: number;
  max_seats: number;
  features: string[];
  badge?: string;
};
export type WidgetItem = { id: string; label: string; state: string };

export type ChatWidgetData = {
  kind: string;
  options?: WidgetOption[];
  multi?: boolean;
  plans?: WidgetPlan[];
  actions?: WidgetAction[];
  items?: WidgetItem[];
  index?: number;
  total?: number;
  account_id?: string;
  channel?: string;
  code?: string;
  hint?: string;
  url?: string;
  label?: string;
  ref?: string;
  amount_irr?: number;
  state?: string;
  title?: string;
  poll?: { path: string; every_ms: number };
  upload?: { path: string; accept: string; max_mb: number };
};

type Props = {
  widget: ChatWidgetData;
  busy?: boolean;
  onSend: (text: string) => void;
  onAction: (action: string, value?: string) => void;
  onUpload?: (file: File) => void;
  /** false for every bubble except the newest assistant one */
  live?: boolean;
};

function fa(n: number) {
  return (n || 0).toLocaleString("fa-IR");
}

function toman(amountIrr: number) {
  return `${fa(Math.round((amountIrr || 0) / 10000))} تومان`;
}

const QR_STATES: Record<string, string> = {
  rate_limited: "چند دقیقه صبر کن، بعد خودم کد جدید می‌گیرم.",
  waiting: "در حال گرفتن کد…",
};

function PairCard({
  widget,
  busy,
  live,
  onSend,
  onAction,
}: {
  widget: ChatWidgetData;
  busy?: boolean;
  live: boolean;
  onSend: (text: string) => void;
  onAction: (action: string, value?: string) => void;
}) {
  const [pair, setPair] = useState<{ pairing_state: string; qr_payload: string; phone?: string; message?: string } | null>(null);
  const [otp, setOtp] = useState("");
  const fired = useRef(false);
  const isOtp = widget.kind === "otp_input";

  useEffect(() => {
    // Only the newest pairing bubble stays armed; history must never chat back.
    if (!live || isOtp || !widget.account_id) return;
    let alive = true;
    let timer: ReturnType<typeof setInterval> | null = null;
    const stop = () => {
      if (timer) clearInterval(timer);
      timer = null;
    };
    const tick = async () => {
      try {
        const st = await api<{ pairing_state: string; qr_payload: string; phone?: string }>(
          `/channels/accounts/${widget.account_id}/pair/status`
        );
        if (!alive) return;
        setPair(st);
        if (st.pairing_state === "connected" && !fired.current) {
          fired.current = true;
          stop();
          onSend(widget.channel === "whatsapp" ? "وصل شد" : "کد درست بود");
        }
      } catch {
        /* connector offline — keep polling */
      }
    };
    void tick();
    timer = setInterval(tick, widget.poll?.every_ms || 2000);
    return () => {
      alive = false;
      stop();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [widget.account_id, widget.kind, widget.poll?.every_ms, live]);

  if (isOtp) {
    return (
      <div className="chat-widget chat-widget-otp">
        <input
          className="chat-widget-input"
          inputMode="numeric"
          autoComplete="one-time-code"
          placeholder="کد را اینجا بنویس"
          value={otp}
          disabled={busy}
          onChange={(e) => setOtp(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && otp.trim()) {
              e.preventDefault();
              onSend(otp.trim());
              setOtp("");
            }
          }}
        />
        <button
          type="button"
          className="chat-widget-btn primary"
          disabled={busy || !otp.trim()}
          onClick={() => {
            onSend(otp.trim());
            setOtp("");
          }}
        >
          ثبت کد
        </button>
        {(widget.actions || []).map((a) => (
          <button
            key={a.id}
            type="button"
            className="chat-widget-btn"
            disabled={busy}
            onClick={() => (a.id === "skip_channel" ? onSend("بعداً") : onAction(a.id))}
          >
            {a.label}
          </button>
        ))}
      </div>
    );
  }

  const payload = pair?.qr_payload || "";
  const isImage = payload.startsWith("data:");
  const state = pair?.pairing_state || widget.state || "waiting";
  const shownCode = widget.kind === "pair_code" ? widget.code || pair?.qr_payload || "" : "";

  return (
    <div className="chat-widget chat-widget-qr">
      {state === "connected" ? (
        <p className="chat-widget-ok">وصل شد ✓</p>
      ) : isImage ? (
        // eslint-disable-next-line @next/next/no-img-element
        <img src={payload} alt="کد QR واتساپ" width={224} height={224} className="chat-widget-qrimg" />
      ) : shownCode ? (
        <p className="chat-widget-code" dir="ltr">
          {shownCode}
        </p>
      ) : (
        <p className="chat-widget-muted">{QR_STATES[state] || QR_STATES.waiting}</p>
      )}
      {widget.hint ? <p className="chat-widget-hint">{widget.hint}</p> : null}
      {(widget.actions || []).map((a) => (
        <button
          key={a.id}
          type="button"
          className="chat-widget-btn"
          disabled={busy}
          onClick={() => (a.id === "skip_channel" ? onSend("بعداً") : onAction(a.id, widget.code || ""))}
        >
          {a.label}
        </button>
      ))}
    </div>
  );
}

export default function ChatWidget({ widget, busy, live = true, onSend, onAction, onUpload }: Props) {
  const [picked, setPicked] = useState<string[]>([]);
  const fileRef = useRef<HTMLInputElement>(null);

  if (!widget || !widget.kind) return null;

  if (widget.kind === "qr" || widget.kind === "pair_code" || widget.kind === "otp_input") {
    return <PairCard widget={widget} busy={busy} live={live} onSend={onSend} onAction={onAction} />;
  }

  if (widget.kind === "chips") {
    const opts = widget.options || [];
    if (!opts.length && !widget.upload) return null;
    if (!widget.multi) {
      return (
        <div className="chat-widget chat-widget-chips">
          {opts.map((o) => (
            <button
              key={o.value}
              type="button"
              className="chat-widget-chip"
              disabled={busy}
              onClick={() => onSend(o.value)}
            >
              {o.label}
            </button>
          ))}
          {widget.upload ? (
            <>
              <button
                type="button"
                className="chat-widget-chip"
                disabled={busy}
                onClick={() => fileRef.current?.click()}
              >
                <i className="fa-solid fa-paperclip" aria-hidden /> فایل می‌فرستم
              </button>
              <input
                ref={fileRef}
                type="file"
                accept={widget.upload.accept}
                hidden
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f && f.size <= widget.upload!.max_mb * 1024 * 1024) onUpload?.(f);
                  e.target.value = "";
                }}
              />
            </>
          ) : null}
        </div>
      );
    }
    return (
      <div className="chat-widget chat-widget-chips">
        {opts.map((o) => {
          const on = picked.includes(o.value);
          return (
            <button
              key={o.value}
              type="button"
              className={`chat-widget-chip${on ? " on" : ""}`}
              disabled={busy}
              onClick={() => setPicked((cur) => (on ? cur.filter((x) => x !== o.value) : [...cur, o.value]))}
            >
              {o.label}
            </button>
          );
        })}
        <button
          type="button"
          className="chat-widget-chip primary"
          disabled={busy || picked.length === 0}
          onClick={() => {
            onSend(picked.join("، "));
            setPicked([]);
          }}
        >
          ثبت انتخاب
        </button>
      </div>
    );
  }

  if (widget.kind === "plan_card") {
    return (
      <div className="chat-widget chat-widget-plans">
        {(widget.plans || []).map((p) => (
          <div key={p.id} className={`chat-widget-plan${p.badge ? " recommended" : ""}`}>
            {p.badge ? <span className="chat-widget-plan-badge">{p.badge}</span> : null}
            <div className="chat-widget-plan-head">
              <strong>{p.label}</strong>
              <span>{p.price_label || toman(p.price_irr)}</span>
            </div>
            <ul>
              {(p.features || []).slice(0, 4).map((f) => (
                <li key={f}>{f}</li>
              ))}
            </ul>
            <button
              type="button"
              className="chat-widget-btn primary"
              disabled={busy}
              onClick={() => onSend(p.label)}
            >
              انتخاب {p.label}
            </button>
          </div>
        ))}
      </div>
    );
  }

  if (widget.kind === "receipt") {
    return (
      <div className="chat-widget chat-widget-receipt">
        <p>
          <strong>{widget.label || "پرداخت انجام شد"}</strong>
        </p>
        {widget.amount_irr ? <p>{toman(widget.amount_irr)}</p> : null}
        {widget.ref ? (
          <p className="chat-widget-muted" dir="ltr">
            {widget.ref}
          </p>
        ) : null}
        {(widget.actions || []).map((a) => (
          <button
            key={a.id}
            type="button"
            className="chat-widget-btn primary"
            disabled={busy}
            onClick={() => onSend(a.label)}
          >
            {a.label}
          </button>
        ))}
      </div>
    );
  }

  if (widget.kind === "pay_link") {
    return (
      <div className="chat-widget chat-widget-pay">
        <a
          className="chat-widget-btn primary"
          href={widget.url}
          target="_blank"
          rel="noopener noreferrer"
        >
          پرداخت {widget.amount_irr ? toman(widget.amount_irr) : ""}
        </a>
        {(widget.actions || []).map((a) => (
          <button
            key={a.id}
            type="button"
            className="chat-widget-btn"
            disabled={busy}
            onClick={() => onAction(a.id)}
          >
            {a.label}
          </button>
        ))}
      </div>
    );
  }

  if (widget.kind === "progress") {
    const items = widget.items || [];
    const done = items.filter((i) => i.state === "done").length;
    const pct = items.length ? Math.round((done / items.length) * 100) : 100;
    return (
      <div className="pir-progress">
        <div className="pir-progress-bar" role="presentation">
          <span style={{ width: `${pct}%` }} />
        </div>
        <ul>
          {items.map((i) => (
            <li key={i.id} className={`pir-progress-item ${i.state}`}>
              <i
                className={`fa-solid ${i.state === "done" ? "fa-circle-check" : i.state === "now" ? "fa-circle-dot" : "fa-circle"}`}
                aria-hidden
              />
              {i.label}
            </li>
          ))}
        </ul>
      </div>
    );
  }

  return null;
}
