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
const STATUS_POLL_MS = 1000;
// After asking the server to swap the exe, how long we wait for the relaunched app before we
// stop insisting and tell the customer to start it by hand. The helper itself waits up to 90s
// for this process to die, then retries the copy for another 60s, so this covers both.
const RESTART_GRACE_MS = 150 * 1000;
// A download whose byte counter has not moved for this long is treated as stalled.
const DOWNLOAD_STALL_MS = 90 * 1000;

export default function VersionFooter() {
  const toast = useToast();
  const [updateVersion, setUpdateVersion] = useState<string | null>(null);
  const [phase, setPhase] = useState<UpdateState>("idle");
  const [progress, setProgress] = useState<number | null>(null);
  const [notice, setNotice] = useState("");

  const phaseRef = useRef<UpdateState>("idle");
  const pollRef = useRef<number | null>(null);
  const inFlightRef = useRef(false);
  const progressValRef = useRef<number | null>(null);
  const progressAtRef = useRef(0);
  const restartAtRef = useRef(0);

  useEffect(() => {
    phaseRef.current = phase;
  }, [phase]);

  const stopPoll = useCallback(() => {
    if (pollRef.current !== null) {
      window.clearInterval(pollRef.current);
      pollRef.current = null;
    }
  }, []);

  useEffect(() => stopPoll, [stopPoll]);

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

  const fail = useCallback(
    (message: string, silent = false) => {
      stopPoll();
      setPhase("failed");
      setNotice(message);
      if (!silent) toast.push(message, "err");
    },
    [stopPoll, toast]
  );

  /** One status round trip. Never lets two overlap — the server exits mid-request during a swap. */
  const tick = useCallback(async () => {
    if (inFlightRef.current) return;
    inFlightRef.current = true;
    try {
      const st = await api<UpdateStatus>("/desktop/update/status");
      const value = st.progress ?? null;
      if (value !== progressValRef.current) {
        progressValRef.current = value;
        progressAtRef.current = Date.now();
      }
      setProgress(value);
      if (st.state !== phaseRef.current) setPhase(st.state);

      if (st.state === "failed") {
        fail(st.error || "بروزرسانی ناموفق بود");
        return;
      }

      if (phaseRef.current === "restarting") {
        // The relaunched app answers "idle" on its first request; that is the signal the
        // window is now serving the new build, so the page must reload to pick it up.
        if (st.state === "idle") {
          window.location.reload();
          return;
        }
        if (Date.now() - restartAtRef.current > RESTART_GRACE_MS) {
          stopPoll();
          setNotice(
            "برنامه دوباره باز نشد. لطفاً «بیدار» را دستی اجرا کنید و سپس این صفحه را بازخوانی کنید."
          );
        }
        return;
      }

      if (st.state === "downloading" && Date.now() - progressAtRef.current > DOWNLOAD_STALL_MS) {
        fail("دانلود بروزرسانی متوقف شد — دوباره تلاش کنید");
        return;
      }

      if (st.state === "ready") {
        setPhase("restarting");
        setNotice("");
        restartAtRef.current = Date.now();
        try {
          await api("/desktop/update/apply", { method: "POST" });
        } catch {
          /* the process may exit mid-request; the helper still runs */
        }
        toast.push("بروزرسانی نصب شد؛ برنامه ری‌استارت می‌شود…", "ok");
      }
    } catch {
      // Server unreachable. Expected while the helper swaps the exe; a stall anywhere else.
      if (phaseRef.current === "restarting") {
        if (Date.now() - restartAtRef.current > RESTART_GRACE_MS) {
          stopPoll();
          setNotice(
            "برنامه دوباره باز نشد. لطفاً «بیدار» را دستی اجرا کنید و سپس این صفحه را بازخوانی کنید."
          );
        }
        return;
      }
      if (
        phaseRef.current === "downloading" &&
        Date.now() - progressAtRef.current > DOWNLOAD_STALL_MS
      ) {
        fail("ارتباط با سرور بروزرسانی قطع شد");
      }
    } finally {
      inFlightRef.current = false;
    }
  }, [fail, stopPoll, toast]);

  const startPoll = useCallback(() => {
    stopPoll();
    void tick();
    pollRef.current = window.setInterval(() => void tick(), STATUS_POLL_MS);
  }, [stopPoll, tick]);

  const startInstall = useCallback(async () => {
    if (!updateVersion) return;
    setPhase("downloading");
    setProgress(null);
    setNotice("");
    progressValRef.current = null;
    progressAtRef.current = Date.now();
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
      const msg = e instanceof Error ? e.message : "شروع بروزرسانی ناموفق بود";
      setPhase("idle");
      setNotice(msg);
      toast.push(msg, "err");
      return;
    }
    startPoll();
  }, [toast, updateVersion, startPoll]);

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
      {IS_DESKTOP && updateVersion ? (
        <div
          className="update-modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-labelledby="update-modal-title"
        >
          <div className="update-modal">
            <h2 id="update-modal-title" className="update-modal-title">
              بروزرسانی بیدار
            </h2>
            <p className="update-modal-text">
              نسخه جدید <strong>{updateVersion}</strong> آماده است — برای ادامه، بروزرسانی کنید.
            </p>

            {phase === "downloading" ? (
              <div className="update-modal-progress">
                <div className="update-modal-bar">
                  <div
                    className="update-modal-bar-fill"
                    style={{ width: progress != null ? `${progress}%` : "35%" }}
                    aria-hidden
                  />
                </div>
                <span>در حال دانلود {progress != null ? `${progress}٪` : "…"}</span>
              </div>
            ) : phase === "restarting" ? (
              <div className="update-modal-progress">
                <span>در حال راه‌اندازی مجدد…</span>
              </div>
            ) : null}

            {notice ? <p className="update-modal-error">{notice}</p> : null}

            <div className="update-modal-actions">
              {busy ? null : (
                <button type="button" className="btn" onClick={() => void startInstall()}>
                  {phase === "failed" ? "تلاش دوباره" : "بروزرسانی"}
                </button>
              )}
              {phase === "restarting" && notice ? (
                <button
                  type="button"
                  className="btn secondary"
                  onClick={() => window.location.reload()}
                >
                  بازخوانی صفحه
                </button>
              ) : null}
            </div>

            <p className="update-modal-foot">
              {phase === "restarting"
                ? "پس از راه‌اندازی مجدد، این صفحه به‌طور خودکار بازخوانی می‌شود."
                : "تا پایان بروزرسانی، امکان استفاده از برنامه وجود ندارد."}
            </p>
          </div>
        </div>
      ) : null}
    </>
  );
}
