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

/**
 * The one number this machine must not get wrong: is it still allowed to use Bidar.
 * The desktop API keeps the answer fresh (app/services/entitlement_keeper.py); this only reads it.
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
  return (
    <div className={`entitlement-banner ${banned ? "is-banned" : "is-soft"}`} role="status">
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
