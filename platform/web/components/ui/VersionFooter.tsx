"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import { useToast } from "@/components/ui/Toast";
import { IS_DESKTOP } from "@/lib/build-target";
import {
  APP_VERSION,
  BUILD_STAMP,
  UPDATE_SERVER,
  isUpdateAvailable,
  versionLabel,
  type ReleasesOut
} from "@/lib/version";

type UpdateState = "idle" | "checking" | "downloading" | "ready" | "restarting" | "failed";

type UpdateStatus = {
  ok: boolean;
  state: UpdateState;
  version?: string;
  error?: string;
  progress?: number | null;
};

const CHECK_INTERVAL_MS = 15 * 60 * 1000;

export default function VersionFooter() {
  const toast = useToast();
  const [updateVersion, setUpdateVersion] = useState<string | null>(null);
  const [bannerDismissed, setBannerDismissed] = useState(false);
  const [phase, setPhase] = useState<UpdateState>("idle");
  const [progress, setProgress] = useState<number | null>(null);
  const phaseRef = useRef<UpdateState>("idle");

  useEffect(() => {
    phaseRef.current = phase;
  }, [phase]);

  const check = useCallback(async () => {
    const res = await fetch(`${UPDATE_SERVER}/api/desktop/releases`);
    if (!res.ok) throw new Error(String(res.status));
    const data = (await res.json()) as ReleasesOut;
    if (isUpdateAvailable(data, APP_VERSION, BUILD_STAMP)) {
      setUpdateVersion(data.latest);
      return true;
    }
    setUpdateVersion(null);
    return false;
  }, []);

  // Background check: once at startup, then every 15 minutes. Failures stay silent —
  // the customer machine is often offline and the app must not nag about it.
  useEffect(() => {
    if (!IS_DESKTOP) return;
    const run = () => void check().catch(() => undefined);
    run();
    const id = window.setInterval(run, CHECK_INTERVAL_MS);
    return () => window.clearInterval(id);
  }, [check]);

  const pollStatus = useCallback(() => {
    const id = window.setInterval(() => {
      void (async () => {
        try {
          const st = await api<UpdateStatus>("/desktop/update/status");
          setProgress(st.progress ?? null);
          if (st.state !== phaseRef.current) setPhase(st.state);
          if (st.state === "failed") {
            window.clearInterval(id);
            toast.push(st.error || "بروزرسانی ناموفق بود", "err");
            setPhase("idle");
          }
          if (st.state === "ready") {
            window.clearInterval(id);
            setPhase("restarting");
            try {
              await api("/desktop/update/apply", { method: "POST" });
            } catch {
              /* the process may exit mid-request; the helper still runs */
            }
            toast.push("بروزرسانی نصب شد؛ برنامه ری‌استارت می‌شود…", "ok");
          }
        } catch {
          /* server restarting after apply — the helper brings the app back */
        }
      })();
    }, 1000);
    return id;
  }, [toast]);

  const startInstall = useCallback(async () => {
    if (!updateVersion) return;
    setPhase("downloading");
    setProgress(null);
    try {
      const res = await api<{ state: UpdateState }>("/desktop/update/install", {
        method: "POST",
        body: JSON.stringify({ version: updateVersion, current: APP_VERSION })
      });
      if (res.state === "idle") {
        setPhase("idle");
        setUpdateVersion(null);
        toast.push("همین حالا آخرین نسخه را دارید", "ok");
        return;
      }
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "شروع بروزرسانی ناموفق بود", "err");
      setPhase("idle");
      return;
    }
    pollStatus();
  }, [toast, updateVersion, pollStatus]);

  const manualCheck = useCallback(async () => {
    try {
      const available = await check();
      if (available) {
        await startInstall();
      } else {
        toast.push("همین حالا آخرین نسخه را دارید", "ok");
      }
    } catch {
      toast.push("بررسی بروزرسانی ممکن نشد", "err");
    }
  }, [check, startInstall, toast]);

  const busy = phase === "downloading" || phase === "restarting";

  return (
    <>
      <div className="version-foot">
        {IS_DESKTOP ? (
          <button
            type="button"
            className={`btn secondary version-check${updateVersion ? " has-update" : ""}`}
            onClick={() => void manualCheck()}
            disabled={busy}
          >
            {busy
              ? "در حال بروزرسانی…"
              : updateVersion
                ? `بروزرسانی به ${updateVersion}`
                : "بررسی بروزرسانی"}
          </button>
        ) : null}
        <div className="version-line">
          {versionLabel(IS_DESKTOP)}
          {IS_DESKTOP && BUILD_STAMP ? ` · ${BUILD_STAMP}` : ""}
        </div>
      </div>
      {IS_DESKTOP && updateVersion && !bannerDismissed ? (
        <div className="update-banner" role="status">
          <span className="update-banner-text">
            نسخه جدید <strong>{updateVersion}</strong> آماده است — بروزرسانی شود؟
          </span>
          {phase === "downloading" ? (
            <span className="update-banner-progress">
              در حال دانلود {progress != null ? `${progress}٪` : "…"}
            </span>
          ) : phase === "restarting" ? (
            <span className="update-banner-progress">در حال راه‌اندازی مجدد…</span>
          ) : (
            <button type="button" className="btn update-banner-btn" onClick={() => void startInstall()}>
              بروزرسانی
            </button>
          )}
          <button
            type="button"
            className="update-banner-close"
            aria-label="بستن"
            onClick={() => setBannerDismissed(true)}
          >
            ✕
          </button>
        </div>
      ) : null}
    </>
  );
}
