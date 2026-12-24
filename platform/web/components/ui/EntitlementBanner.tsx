"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";
import { IS_DESKTOP } from "@/lib/build-target";
import {
  BANNED_REASONS,
  ENTITLEMENT_POLL_MS,
  entitlementNotice,
  type EntitlementState
} from "@/lib/entitlement";

/** The desktop app has no payment gateway of its own — paying happens on the website. */
const BILLING_WEB_URL = "https://bidar-app.ir/billing";

/**
 * The one number this machine must not get wrong: is it still allowed to use Bidar.
 * The desktop API keeps the answer fresh (app/services/entitlement_keeper.py); this only reads it.
 *
 * A refused number may not use the panel at all — a brand-new customer pays on the website first,
 * and the same block lifts on the next check once that payment lands as a `licences` row. The
 * softer reasons (signed out, not yet verified) stay a banner: neither is a refusal.
 */
export default function EntitlementBanner() {
  const [state, setState] = useState<EntitlementState | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setState(await api<EntitlementState>("/desktop/entitlement"));
    } catch {
      /* the hosted edition 404s, and a desktop panel with no local API has nothing to show */
    }
  }, []);

  useEffect(() => {
    if (!IS_DESKTOP) return;
    void load();
    const id = window.setInterval(() => void load(), ENTITLEMENT_POLL_MS);
    return () => window.clearInterval(id);
  }, [load]);

  const recheck = useCallback(async () => {
    setBusy(true);
    try {
      setState(await api<EntitlementState>("/desktop/entitlement/check", { method: "POST" }));
    } catch {
      /* stay on the last known answer; the retry button is the message */
    } finally {
      setBusy(false);
    }
  }, []);

  const notice = IS_DESKTOP ? entitlementNotice(state) : null;
  if (!notice) return null;

  const banned = BANNED_REASONS.includes(notice.reason);

  if (banned) {
    return (
      <div
        className="update-modal-backdrop"
        role="dialog"
        aria-modal="true"
        aria-labelledby="entitlement-block-title"
      >
        <div className="update-modal">
          <h2 id="entitlement-block-title" className="update-modal-title">
            مجوز نرم‌افزار فعال نیست
          </h2>
          <p className="update-modal-text">{notice.text}</p>
          <p className="update-modal-text">
            برای فعال‌سازی، مجوز مادام‌العمر نرم‌افزار بیدار را در سایت خریداری کنید؛ بعد از
            پرداخت همین‌جا «بررسی دوباره» را بزنید.
          </p>
          <div className="update-modal-actions">
            <button type="button" className="btn" onClick={() => void recheck()} disabled={busy}>
              {busy ? "در حال بررسی…" : "بررسی دوباره"}
            </button>
            <a
              className="btn secondary"
              href={BILLING_WEB_URL}
              target="_blank"
              rel="noreferrer"
            >
              پرداخت در سایت بیدار
            </a>
          </div>
          <p className="update-modal-foot">شماره: {state?.phone || "—"}</p>
        </div>
      </div>
    );
  }

  return (
    <div className="entitlement-banner is-soft" role="status">
      <span className="entitlement-banner-dot" aria-hidden />
      <span className="entitlement-banner-label">{notice.label}</span>
      <span className="entitlement-banner-text">{notice.text}</span>
      <button
        type="button"
        className="btn entitlement-banner-btn"
        onClick={() => void recheck()}
        disabled={busy}
      >
        {busy ? "در حال بررسی…" : "بررسی دوباره"}
      </button>
    </div>
  );
}
