"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { api, clearSession, getSession, saveSession, isNetworkErrorMessage } from "@/lib/api";
import { clearReferral, readReferral } from "@/lib/referral";
import { loadOrgMe } from "@/lib/me-cache";
import { AuthLayout, AuthEntering, type AuthLayoutHandle } from "@/components/auth/AuthLayout";
import { OtpBoxes, ResendCountdown } from "@/components/auth/OtpBoxes";
import { AuthBusy } from "@/components/auth/AuthBusy";
import { Button } from "@/components/ui/Button";
import { useToast } from "@/components/ui/Toast";
import { IS_DESKTOP } from "@/lib/build-target";
import { versionLabel } from "@/lib/version";

type Step = "phone" | "otp";
const OTP_TTL = 60;

type DemoStatus = {
  enabled: boolean;
  org_name?: string;
  variants?: { key: string; org_name: string }[];
};

export default function BusinessLoginPage() {
  const router = useRouter();
  const toast = useToast();
  const [step, setStep] = useState<Step>("phone");
  const [phone, setPhone] = useState("");
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [entering, setEntering] = useState(() => !!getSession());
  const [enterCopy, setEnterCopy] = useState({
    title: "در حال ورود…",
    sub: "در حال باز کردن پنل…"
  });
  const [exists, setExists] = useState<boolean | null>(null);
  const [secondsLeft, setSecondsLeft] = useState(0);
  const [shake, setShake] = useState(false);
  const [demoStatus, setDemoStatus] = useState<DemoStatus | null>(null);
  const [demoBusy, setDemoBusy] = useState(false);
  const autoSubmitRef = useRef("");
  const verifyingRef = useRef(false);
  const layoutRef = useRef<AuthLayoutHandle>(null);

  useEffect(() => {
    const session = getSession();
    if (!session) return;
    let cancelled = false;
    loadOrgMe(true)
      .then((me) => {
        if (cancelled) return;
        if (me.needs_onboarding || (me.onboarding_step && me.onboarding_step !== "done")) {
          setEnterCopy({ title: "ورود موفق", sub: "در حال باز کردن راه‌اندازی…" });
          setEntering(true);
          router.replace("/on-boarding");
          return;
        }
        setEnterCopy({ title: "ورود موفق", sub: "در حال باز کردن میز کار…" });
        setEntering(true);
        router.replace("/home");
      })
      .catch((err) => {
        const msg = err instanceof Error ? err.message : "";
        if (!isNetworkErrorMessage(msg) && !getSession()) {
          clearSession();
        }
        if (!cancelled) setEntering(false);
      });
    return () => {
      cancelled = true;
    };
  }, [router]);

  useEffect(() => {
    if (secondsLeft <= 0) return;
    const t = window.setTimeout(() => setSecondsLeft((s) => s - 1), 1000);
    return () => window.clearTimeout(t);
  }, [secondsLeft]);

  useEffect(() => {
    const clean = code.replace(/\D/g, "");
    if (clean.length < 6) {
      autoSubmitRef.current = "";
      return;
    }
    if (busy || entering || step !== "otp" || verifyingRef.current) return;
    if (autoSubmitRef.current === clean) return;
    autoSubmitRef.current = clean;
    const t = window.setTimeout(() => {
      void verifyOtp(clean);
    }, 120);
    return () => window.clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [code, step]);

  // Probe the demo endpoint once (only when we're on the phone step).
  useEffect(() => {
    if (step !== "phone") return;
    let cancelled = false;
    void api<DemoStatus>("/auth/demo/status", { auth: false })
      .then((s) => {
        if (!cancelled) setDemoStatus(s);
      })
      .catch(() => {
        // Demo probe is best-effort — silently hide the button on failure.
        if (!cancelled) setDemoStatus({ enabled: false });
      });
    return () => {
      cancelled = true;
    };
  }, [step]);

  function bumpShake() {
    setShake(true);
    window.setTimeout(() => setShake(false), 450);
  }

  async function requestOtp() {
    const normalized = phone.trim();
    if (normalized.length < 8) {
      toast.push("شماره موبایل معتبر وارد کنید", "err");
      bumpShake();
      return;
    }
    setBusy(true);
    try {
      const res = await api<{
        ok: boolean;
        exists?: boolean;
      }>("/auth/otp/request", {
        method: "POST",
        auth: false,
        body: JSON.stringify({ phone: normalized })
      });
      setExists(!!res.exists);
      setCode("");
      autoSubmitRef.current = "";
      setStep("otp");
      setSecondsLeft(OTP_TTL);
      toast.push(res.exists ? "کد ورود پیامک شد" : "کد ثبت‌نام پیامک شد", "ok");
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
      bumpShake();
    } finally {
      setBusy(false);
    }
  }

  async function verifyOtp(overrideCode?: string) {
    const finalCode = (overrideCode ?? code).replace(/\D/g, "");
    if (finalCode.length < 6) {
      toast.push("کد ۶ رقمی را کامل وارد کنید", "err");
      bumpShake();
      return;
    }
    if (verifyingRef.current) return;
    verifyingRef.current = true;
    setBusy(true);
    try {
      const tok = await api<{
        access_token: string;
        refresh_token: string;
        user_id: string;
        org_id: string;
        role: string;
        is_new?: boolean;
        onboarding_step?: string;
      }>("/auth/otp/verify", {
        method: "POST",
        auth: false,
        body: JSON.stringify({
          phone: phone.trim(),
          code: finalCode,
          referral_code: readReferral()?.code || ""
        })
      });
      if (tok.is_new) clearReferral();
      saveSession(tok);
      layoutRef.current?.playMascot();
      const stepNow = tok.onboarding_step || "done";
      const toOnboarding = tok.is_new || stepNow !== "done";
      setEnterCopy({
        title: "ورود موفق",
        sub: toOnboarding ? "در حال باز کردن راه‌اندازی…" : "در حال باز کردن میز کار…"
      });
      setEntering(true);
      toast.push(
        toOnboarding
          ? tok.is_new
            ? "خوش آمدید — ایجنت شما را راه می‌اندازد"
            : "ادامه راه‌اندازی"
          : "وارد پنل شدید",
        "ok"
      );
      router.replace(toOnboarding ? "/on-boarding" : "/home");
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
      bumpShake();
      autoSubmitRef.current = finalCode;
      setCode("");
      setBusy(false);
      verifyingRef.current = false;
    }
  }

  async function loginAsDemo(variant: "default" | "travel" = "default") {
    if (demoBusy) return;
    setDemoBusy(true);
    try {
      const q = variant === "travel" ? "?variant=travel" : "";
      const tok = await api<{
        access_token: string;
        refresh_token: string;
        user_id: string;
        org_id: string;
        role: string;
        is_demo?: boolean;
        onboarding_step?: string;
      }>(`/auth/demo/login${q}`, { method: "POST", auth: false });
      saveSession(tok);
      layoutRef.current?.playMascot();
      setEnterCopy({ title: "ورود موفق", sub: "در حال باز کردن حساب دمو…" });
      setEntering(true);
      toast.push(
        variant === "travel"
          ? "به دموی آژانس مسافرتی خوش آمدید"
          : "به حساب دمو خوش آمدید",
        "ok"
      );
      router.replace("/home");
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا در ورود دمو", "err");
      bumpShake();
    } finally {
      setDemoBusy(false);
    }
  }

  const busyTitle = demoBusy
    ? "در حال باز کردن حساب دمو…"
    : step === "otp"
      ? "در حال بررسی کد…"
      : "در حال فرستادن کد…";

  return (
    <AuthLayout
      ref={layoutRef}
      variant="business"
      brand="بیدار"
      footer={
        <>
          <Link className="auth-link-btn" href="/product">آشنایی با بیدار</Link>
          {!IS_DESKTOP && (
            <>
              <span aria-hidden> · </span>
              <Link className="auth-link-btn" href="/blog">مطالب وبلاگ بیدار</Link>
            </>
          )}
          <span aria-hidden> · </span>
          <span>{versionLabel(IS_DESKTOP)}</span>
        </>
      }
    >
      <div key={entering ? "entering" : step} className={`auth-flow ${shake ? "is-shake" : ""}`}>
        {entering ? (
          <AuthEntering title={enterCopy.title} sub={enterCopy.sub} />
        ) : step === "phone" ? (
          <>
            <label className="auth-field">
              <input
                type="tel"
                value={phone}
                onChange={(e) => setPhone(e.target.value)}
                placeholder="شماره موبایل"
                inputMode="tel"
                autoComplete="tel"
                autoFocus
                onKeyDown={(e) => {
                  if (e.key === "Enter") requestOtp();
                }}
              />
            </label>
            <Button className="auth-submit" loading={busy} onClick={requestOtp}>
              دریافت کد تأیید
            </Button>
            {demoStatus?.enabled && step === "phone" && (
              <>
                <div className="auth-divider" role="separator">
                  <span>یا</span>
                </div>
                <button
                  type="button"
                  className="auth-demo-btn"
                  onClick={() => loginAsDemo("default")}
                  disabled={demoBusy}
                  aria-busy={demoBusy}
                >
                  <span className="auth-demo-btn-ico" aria-hidden>
                    ✦
                  </span>
                  <span className="auth-demo-btn-text">
                    <strong>ورود به عنوان دمو</strong>
                    <em>
                      نمونهٔ کامل «دپارتمان ملک پارامیس» — بدون نیاز به ثبت‌نام
                    </em>
                  </span>
                </button>
                {demoStatus.variants?.some((v) => v.key === "travel") && (
                  <button
                    type="button"
                    className="auth-demo-btn"
                    onClick={() => loginAsDemo("travel")}
                    disabled={demoBusy}
                    aria-busy={demoBusy}
                  >
                    <span className="auth-demo-btn-ico" aria-hidden>
                      ✈
                    </span>
                    <span className="auth-demo-btn-text">
                      <strong>ورود به دموی آژانس مسافرتی</strong>
                      <em>
                        نمونهٔ کامل «آژانس مسافرتی آریا گشت» — بدون نیاز به ثبت‌نام
                      </em>
                    </span>
                  </button>
                )}
              </>
            )}
          </>
        ) : (
          <>
            <p className="auth-hint-line">کد به {phone} ارسال شد</p>
            <OtpBoxes value={code} onChange={setCode} disabled={busy} autoFocus />
            <ResendCountdown
              secondsLeft={secondsLeft}
              busy={busy}
              onResend={requestOtp}
            />
            <Button className="auth-submit" loading={busy} onClick={() => verifyOtp()}>
              تأیید و ورود
            </Button>
            <button
              type="button"
              className="auth-link-btn"
              onClick={() => {
                setStep("phone");
                setCode("");
                setSecondsLeft(0);
                autoSubmitRef.current = "";
              }}
            >
              تغییر شماره
            </button>
          </>
        )}
      </div>

      {(busy || demoBusy) && !entering && <AuthBusy title={busyTitle} />}
    </AuthLayout>
  );
}
