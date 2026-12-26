"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";
import { IS_DESKTOP } from "@/lib/build-target";
import { EDGE_POLL_MS, edgeNotice, type EdgeInstallRow } from "@/lib/edge";

/**
 * Hosted-only. Since the connectors can run on the customer's own machine, a laptop that is
 * switched off stops delivering everything — nothing arrives, so nothing gets answered, and no
 * error is raised anywhere. This is that missing error.
 */
export default function LaptopOfflineBanner() {
  const [rows, setRows] = useState<EdgeInstallRow[] | null>(null);

  const load = useCallback(async () => {
    try {
      setRows(await api<EdgeInstallRow[]>("/edge/my-installs"));
    } catch {
      /* a panel that cannot reach /edge keeps showing whatever it last knew */
    }
  }, []);

  useEffect(() => {
    if (IS_DESKTOP) return;
    void load();
    const id = window.setInterval(() => void load(), EDGE_POLL_MS);
    return () => window.clearInterval(id);
  }, [load]);

  const notice = edgeNotice(rows);
  if (!notice) return null;

  return (
    <div className="entitlement-banner is-banned" role="status">
      <span className="entitlement-banner-dot" aria-hidden />
      <span className="entitlement-banner-label">{notice.label}</span>
      <span className="entitlement-banner-text">
        {notice.text}
        {notice.detail ? ` ${notice.detail}` : ""}
      </span>
      <button
        type="button"
        className="btn entitlement-banner-btn"
        onClick={() => void load()}
      >
        بررسی دوباره
      </button>
    </div>
  );
}
