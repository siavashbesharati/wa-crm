"use client";

import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import Shell from "@/components/Shell";
import { Button } from "@/components/ui/Button";
import { Badge, Card } from "@/components/ui/Card";
import { List, ListItem } from "@/components/ui/List";
import { PageLoading } from "@/components/ui/Spinner";
import { TrustStrip } from "@/components/ui/TrustStrip";
import { api, getSession } from "@/lib/api";
import { useToast } from "@/components/ui/Toast";
import { ENTITLEMENT_POLL_MS, type EntitlementState } from "@/lib/entitlement";
import { IS_DESKTOP } from "@/lib/build-target";

/** The desktop app has no payment gateway of its own — paying happens on the website. */
const BILLING_WEB_URL = "https://bidar-app.ir/billing";

type Product = {
  id: string;
  label: string;
  product_type: string;
  duration_days: number;
  ai_monthly_quota: number;
  max_seats: number;
  price_irr: number;
  price_label: string;
  features?: string[];
};

type TrialState = {
  id: string;
  active: boolean;
  status: string;
  started_at: string | null;
  ends_at: string | null;
  remaining_seconds: number;
  quota_limit: number;
  quota_used: number;
  quota_remaining: number;
  services?: {
    active?: boolean;
    server_ai?: boolean;
    ai_server?: boolean;
    support?: boolean;
    courses?: boolean;
    vpn?: boolean;
    updates?: boolean;
    byok?: boolean;
  };
};

type WebEntitlements = {
  software: boolean;
  membership: boolean;
  trial?: boolean;
  ai_server: {
    active: boolean;
    quota_limit: number;
    quota_used: number;
    quota_remaining: number;
    period_start: string | null;
    period_end: string | null;
    source?: string;
  };
  vpn: boolean;
  support: boolean;
  updates: boolean;
  courses: boolean;
  byok: boolean;
  source?: string;
};

type BillingStatus = {
  phone: string;
  license: {
    active: boolean;
    status: string;
    lifetime: boolean;
    purchased_at: string | null;
    holder: string;
  };
  membership: {
    active: boolean;
    status: string;
    started_at: string | null;
    period_start: string | null;
    period_end: string | null;
    days_remaining: number;
    quota_limit: number;
    quota_used: number;
    quota_remaining: number;
    vpn_included: boolean;
    support_included: boolean;
    updates_included: boolean;
    courses_included: boolean;
  };
  entitlements: {
    software: boolean;
    membership: boolean;
    ai_server: {
      active: boolean;
      quota_limit: number;
      quota_used: number;
      quota_remaining: number;
      period_start: string | null;
      period_end: string | null;
    };
    vpn: boolean;
    support: boolean;
    updates: boolean;
    courses: boolean;
    byok: boolean;
  };
  web_entitlements?: WebEntitlements;
  trial?: {
    eligible: boolean;
    can_start: boolean;
    reason: string;
    trial: TrialState | null;
  };
};

type PayHistory = {
  id: string;
  purpose: string;
  plan: string;
  product_type?: string;
  label?: string;
  amount_irr: number;
  provider: string;
  status: string;
  ref_number: string;
  created_at: string | null;
};

const PRODUCT_ORDER = ["software_lifetime", "membership_monthly"];
const SOFTWARE_PLAN_ID = "software_lifetime";
const CLUB_PLAN_ID = "membership_monthly";
const BUNDLE_PLAN_ID = "software_plus_club";

const FALLBACK_SOFTWARE: Product = {
  id: SOFTWARE_PLAN_ID,
  label: "خرید نرم‌افزار بیدار",
  product_type: "software",
  duration_days: 0,
  ai_monthly_quota: 0,
  max_seats: 5,
  price_irr: 50_000_000,
  price_label: "۵٬۰۰۰٬۰۰۰ تومان — یک‌باره",
  features: ["پرداخت یک‌باره", "مجوز مادام‌العمر"]
};

const FALLBACK_CLUB: Product = {
  id: CLUB_PLAN_ID,
  label: "باشگاه مشتریان بیدار",
  product_type: "membership",
  duration_days: 30,
  ai_monthly_quota: 3000,
  max_seats: 5,
  price_irr: 20_000_000,
  price_label: "۲٬۰۰۰٬۰۰۰ تومان / ماه",
  features: [
    "VPN با IP ثابت",
    "۳۰۰۰ مکالمه هوش مصنوعی در ماه",
    "پشتیبانی",
    "آموزش‌های کسب‌وکار و هوش مصنوعی",
    "به‌روزرسانی نرم‌افزار"
  ]
};

const PRODUCT_FEATURES = [
  { icon: "fa-inbox", label: "اینباکس مشترک", detail: "واتساپ، تلگرام و دیوار در یک گفتگو" },
  { icon: "fa-user-check", label: "لید و پیگیری", detail: "مشتری‌ها گم نمی‌شوند؛ یادآوری خودکار می‌گیرد" },
  { icon: "fa-bullhorn", label: "کمپین و گروه‌ها", detail: "ارسال منظم، بدون بهم‌ریختگی پیام‌ها" },
  { icon: "fa-wand-magic-sparkles", label: "ایجنت هوش مصنوعی", detail: "پاسخ، خلاصه، گزارش و دستیار کسب‌وکار" },
  { icon: "fa-book-open-reader", label: "دانش سازمانی", detail: "FAQ و اطلاعات کسب‌وکار در یک جا" },
  { icon: "fa-key", label: "BYOK شخصی", detail: "هر زمان API Key خود را وصل کنید" }
];

function faDate(value?: string | null) {
  if (!value) return "—";
  try {
    return new Date(value).toLocaleDateString("fa-IR");
  } catch {
    return "—";
  }
}

function statusTone(active: boolean): "success" | "danger" {
  return active ? "success" : "danger";
}

function formatToman(priceIrr: number) {
  const toman = Math.max(0, Math.round((Number(priceIrr) || 0) / 10));
  return `${toman.toLocaleString("fa-IR")} تومان`;
}

function purposeLabel(purpose: string) {
  const labels: Record<string, string> = {
    purchase: "خرید",
    software: "نرم‌افزار",
    membership: "باشگاه مشتریان",
    software_membership: "نرم‌افزار + باشگاه",
    renew: "تمدید باشگاه",
    upgrade: "ارتقا",
    onboarding: "راه‌اندازی"
  };
  return labels[purpose] || purpose;
}

function formatTrialCountdown(seconds: number) {
  const total = Math.max(0, Math.floor(seconds));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const sec = total % 60;
  return [h, m, sec]
    .map((n) => n.toLocaleString("fa-IR", { minimumIntegerDigits: 2, useGrouping: false }))
    .join(":");
}

function trialReasonLabel(reason?: string) {
  if (reason === "membership_history") {
    return "این دوره آزمایشی مخصوص مشتریان جدید است؛ حساب شما سابقه عضویت ماهانه دارد.";
  }
  if (reason === "disabled") return "دوره آزمایشی در حال حاضر فعال نیست.";
  if (reason === "admin") return "دوره آزمایشی برای حساب‌های مدیریتی فعال نیست.";
  if (reason === "demo") return "دوره آزمایشی برای کسب‌وکار نمایشی فعال نیست.";
  if (reason === "trial_expired") return "دوره آزمایشی ۲۴ ساعته به پایان رسیده است.";
  if (reason === "trial_converted") return "دوره آزمایشی با عضویت ماهانه شما جایگزین شده است.";
  if (reason === "trial_active") return "دوره آزمایشی فعال است.";
  return "";
}

export default function BillingPage() {
  return (
    <Suspense
      fallback={
        <Shell title="پرداخت و باشگاه مشتریان" sub="یک انتخاب ساده: نرم‌افزار مادام‌العمر و عضویت اختیاری باشگاه">
          <PageLoading />
        </Shell>
      }
    >
      <BillingPageInner />
    </Suspense>
  );
}

function BillingPageInner() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const toast = useToast();
  const paidHandled = useRef(false);

  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState("");
  const [plans, setPlans] = useState<Product[]>([]);
  const [billing, setBilling] = useState<BillingStatus | null>(null);
  const [provider, setProvider] = useState<"mock" | "zibal">("mock");
  const [role, setRole] = useState("agent");
  const [lastReceipt, setLastReceipt] = useState<{
    ref: string;
    label: string;
    amount_irr: number;
  } | null>(null);
  const [history, setHistory] = useState<PayHistory[]>([]);
  const [nowMs, setNowMs] = useState(() => Date.now());
  const [includeClub, setIncludeClub] = useState(false);

  const load = useCallback(async () => {
    if (!getSession()) {
      router.replace("/login");
      return;
    }
    setLoading(true);
    try {
      const [p, st, me, cfg, hist] = await Promise.all([
        api<{ plans: Product[] }>("/orgs/plans"),
        api<BillingStatus>("/payments/status"),
        api<{ role: string }>("/auth/me"),
        api<{ provider?: string }>("/payments/config", { auth: false }).catch(() => ({
          provider: "mock"
        })),
        api<{ payments: PayHistory[] }>("/payments/history").catch(() => ({ payments: [] }))
      ]);
      const sorted = [...(p.plans || [])].sort((a, b) => {
        const ai = PRODUCT_ORDER.indexOf(a.id);
        const bi = PRODUCT_ORDER.indexOf(b.id);
        return (ai === -1 ? 99 : ai) - (bi === -1 ? 99 : bi);
      });
      setPlans(sorted);
      setBilling(st);
      setNowMs(Date.now());
      setHistory(hist.payments || []);
      setRole(me.role || "agent");
      const pr = (cfg.provider || "mock").toLowerCase();
      setProvider(pr === "zibal" ? "zibal" : "mock");
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    } finally {
      setLoading(false);
    }
  }, [router, toast]);

  useEffect(() => {
    void load();
  }, [load]);

  const signatureRef = useRef("");
  useEffect(() => {
    if (!billing) return;
    signatureRef.current = JSON.stringify({
      software: billing.license?.active,
      membership: billing.membership?.active,
      end: billing.membership?.period_end
    });
  }, [billing]);

  const syncEntitlement = useCallback(async () => {
    try {
      const st = await api<EntitlementState>("/desktop/entitlement/check", { method: "POST" });
      const sig = JSON.stringify({
        software: st.software ?? st.valid,
        membership: st.membership_active,
        end: st.membership_period_end
      });
      if (sig !== signatureRef.current) {
        toast.push("وضعیت نرم‌افزار و عضویت روی سرور به‌روز شد", "ok");
        await load();
      }
    } catch {
      /* offline or not signed in yet — the entitlement banner owns that wording */
    }
  }, [load, toast]);

  useEffect(() => {
    if (!IS_DESKTOP || loading) return;
    void syncEntitlement();
    const id = window.setInterval(() => void syncEntitlement(), ENTITLEMENT_POLL_MS);
    return () => window.clearInterval(id);
  }, [loading, syncEntitlement]);

  useEffect(() => {
    if (paidHandled.current || loading) return;
    const paid = searchParams.get("paid");
    if (paid !== "1" && paid !== "0") return;
    paidHandled.current = true;
    const error = searchParams.get("error");
    const ref = searchParams.get("ref");
    if (paid === "1") {
      toast.push(ref ? `پرداخت موفق — رسید ${ref}` : "پرداخت موفق", "ok");
      if (ref) setLastReceipt({ ref, label: "", amount_irr: 0 });
    } else {
      toast.push(error ? `پرداخت ناموفق: ${error}` : "پرداخت ناموفق", "err");
    }
    void load();
    router.replace("/billing");
  }, [loading, load, router, searchParams, toast]);

  const isOwner = role === "owner";
  const licenseActive = Boolean(billing?.license?.active);
  const membership = billing?.membership;
  const membershipActive = Boolean(membership?.active);
  const trialInfo = billing?.trial;
  const trial = trialInfo?.trial || null;
  const trialActive = Boolean(trial?.active);
  const ent = billing?.web_entitlements || billing?.entitlements;
  const trialRemaining = trial?.active
    ? trial.ends_at
      ? Math.max(0, Math.floor((new Date(trial.ends_at).getTime() - nowMs) / 1000))
      : Number(trial.remaining_seconds || 0)
    : 0;

  useEffect(() => {
    if (!trialActive || IS_DESKTOP) return;
    const id = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [trialActive]);

  const requestClubOnLoad = searchParams.get("club") === "1";
  useEffect(() => {
    if (requestClubOnLoad) setIncludeClub(true);
  }, [requestClubOnLoad]);

  useEffect(() => {
    if (membershipActive || ent?.membership) setIncludeClub(true);
  }, [membershipActive, ent?.membership]);

  async function startTrial() {
    if (IS_DESKTOP) return;
    if (!isOwner) {
      toast.push("فقط مالک می‌تواند دوره آزمایشی را شروع کند", "err");
      return;
    }
    setBusy("trial");
    try {
      const res = await api<{ created?: boolean; trial?: TrialState }>("/trial/start", {
        method: "POST"
      });
      toast.push(
        res.created === false ? "دوره آزمایشی شما هم‌اکنون فعال است" : "دوره آزمایشی ۲۴ ساعته شروع شد",
        "ok"
      );
      setNowMs(Date.now());
      await load();
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا در شروع دوره آزمایشی", "err");
    } finally {
      setBusy("");
    }
  }

  const softwareProduct =
    plans.find((p) => p.id === SOFTWARE_PLAN_ID || p.product_type === "software") ||
    FALLBACK_SOFTWARE;
  const clubProduct =
    plans.find((p) => p.id === CLUB_PLAN_ID || p.product_type === "membership") ||
    FALLBACK_CLUB;
  const needSoftware = !licenseActive;
  const checkoutMode = !isOwner
    ? "none"
    : needSoftware
      ? includeClub && !membershipActive
        ? "bundle"
        : "software"
      : includeClub
        ? membershipActive
          ? "renew"
          : "club"
        : "done";
  const softwareTerms: string[] =
    softwareProduct.features && softwareProduct.features.length > 0
      ? softwareProduct.features
      : FALLBACK_SOFTWARE.features || [];
  const clubBenefits: string[] =
    clubProduct.features && clubProduct.features.length > 0
      ? clubProduct.features
      : FALLBACK_CLUB.features || [];
  const bundleProduct: Product = {
    ...softwareProduct,
    id: BUNDLE_PLAN_ID,
    label: "نرم‌افزار بیدار + اولین ماه باشگاه مشتریان",
    product_type: "bundle",
    duration_days: clubProduct.duration_days,
    ai_monthly_quota: clubProduct.ai_monthly_quota,
    price_irr: softwareProduct.price_irr + clubProduct.price_irr,
    price_label: `${formatToman(softwareProduct.price_irr + clubProduct.price_irr)} — یک‌باره`,
    features: clubBenefits
  };
  const checkoutTotalIrr =
    checkoutMode === "bundle"
      ? bundleProduct.price_irr
      : checkoutMode === "software"
        ? softwareProduct.price_irr
        : checkoutMode === "club" || checkoutMode === "renew"
          ? clubProduct.price_irr
          : 0;
  const checkoutPriceNote =
    checkoutMode === "bundle"
      ? "یک پرداخت برای نرم‌افزار مادام‌العمر و اولین ماه باشگاه مشتریان"
      : checkoutMode === "software"
        ? "پرداخت یک‌باره · بدون نیاز به تمدید مجوز"
        : checkoutMode === "club"
          ? "فعال‌سازی اولین ماه باشگاه مشتریان"
          : checkoutMode === "renew"
            ? "تمدید ماهانه خدمات باشگاه مشتریان"
            : "وضعیت فعلی حساب شما کامل است";
  const checkoutLabel =
    IS_DESKTOP
      ? checkoutMode === "renew"
        ? "تمدید باشگاه در سایت بیدار"
        : checkoutMode === "club"
          ? "فعال‌سازی باشگاه در سایت بیدار"
          : checkoutMode === "bundle"
            ? "خرید پکیج در سایت بیدار"
            : "پرداخت در سایت بیدار"
      : checkoutMode === "bundle"
        ? `خرید نرم‌افزار و باشگاه در یک پرداخت${provider === "zibal" ? " با زیبال" : ""}`
        : checkoutMode === "software"
          ? `خرید نرم‌افزار${provider === "zibal" ? " با زیبال" : ""}`
          : checkoutMode === "club"
            ? `فعال‌سازی باشگاه مشتریان${provider === "zibal" ? " با زیبال" : ""}`
            : checkoutMode === "renew"
              ? `تمدید باشگاه مشتریان${provider === "zibal" ? " با زیبال" : ""}`
              : "همه محصولات فعال‌اند";

  async function startProductPayment(product: Product, purpose: string) {
    const res = await api<{
      paid?: boolean;
      payment_url?: string;
      receipt?: { ref: string; label: string; amount_irr: number };
    }>("/payments/start", {
      method: "POST",
      body: JSON.stringify({ purpose, plan: product.id })
    });
    if (res.payment_url) {
      window.location.href = res.payment_url;
      return true;
    }
    if (res.receipt) setLastReceipt(res.receipt);
    return false;
  }

  async function checkout() {
    if (!isOwner || checkoutMode === "none" || checkoutMode === "done") {
      if (!isOwner) toast.push("فقط مالک می‌تواند پرداخت کند", "err");
      return;
    }
    setBusy("checkout");
    try {
      const paymentTarget =
        checkoutMode === "bundle"
          ? { product: bundleProduct, purpose: "software_membership" }
          : checkoutMode === "software"
            ? { product: softwareProduct, purpose: "software" }
            : { product: clubProduct, purpose: checkoutMode === "renew" ? "renew" : "membership" };
      const redirected = await startProductPayment(paymentTarget.product, paymentTarget.purpose);
      if (!redirected) {
        toast.push(
          checkoutMode === "bundle"
            ? "نرم‌افزار و اولین ماه باشگاه مشتریان فعال شد"
            : checkoutMode === "software"
              ? "مجوز مادام‌العمر نرم‌افزار فعال شد"
              : checkoutMode === "renew"
                ? "باشگاه مشتریان تمدید شد"
                : "باشگاه مشتریان فعال شد",
          "ok"
        );
        await load();
      }
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا در شروع پرداخت", "err");
    } finally {
      setBusy("");
    }
  }

  return (
    <Shell title="پرداخت و باشگاه مشتریان" sub="یک انتخاب ساده: نرم‌افزار مادام‌العمر و عضویت اختیاری باشگاه">
      {loading || !billing ? (
        <PageLoading />
      ) : (
        <>
          <Card
            title="وضعیت فعلی"
            help={{
              title: "نرم‌افزار و باشگاه",
              body: "مجوز نرم‌افزار مادام‌العمر است و با پایان باشگاه مشتریان لغو نمی‌شود. عضویت باشگاه اختیاری است و خدمات ماهانه و سهمیه ۳۰۰۰ مکالمه Server AI را فعال می‌کند."
            }}
          >
            <div className="plan-grid">
              <div className="plan-tile">
                <strong>مجوز نرم‌افزار</strong>
                <Badge tone={statusTone(licenseActive)}>
                  {licenseActive ? "مادام‌العمر و فعال" : "فعال نیست"}
                </Badge>
                <span className="hint">
                  {licenseActive
                    ? `تاریخ خرید: ${faDate(billing.license?.purchased_at)} — بدون نیاز به تمدید`
                    : "برای استفاده از نرم‌افزار، مجوز یک‌باره را خریداری کنید."}
                </span>
              </div>
              <div className="plan-tile">
                <strong>عضویت باشگاه مشتریان</strong>
                <Badge tone={statusTone(membershipActive || trialActive)}>
                  {membershipActive
                    ? "فعال"
                    : trialActive
                      ? "دوره آزمایشی فعال"
                      : membership?.status === "expired"
                        ? "منقضی شده"
                        : membership?.status === "cancelled"
                          ? "لغو شده"
                          : "غیرفعال"}
                </Badge>
                <span className="hint">
                  {membershipActive
                    ? `تا ${faDate(membership?.period_end)} · ${Number(
                        membership?.days_remaining || 0
                      ).toLocaleString("fa-IR")} روز باقی‌مانده`
                    : trialActive && trial
                      ? `دوره آزمایشی رایگان تا ${faDate(trial.ends_at)}`
                      : "اختیاری است؛ نرم‌افزار بدون آن هم قابل استفاده است."}
                </span>
                {membershipActive ? (
                  <span className="hint">
                    سهمیه Server AI این دوره:{" "}
                    {Number(membership?.quota_used || 0).toLocaleString("fa-IR")} از{" "}
                    {Number(membership?.quota_limit || 0).toLocaleString("fa-IR")} مکالمه ·{" "}
                    {Number(membership?.quota_remaining || 0).toLocaleString("fa-IR")} باقی‌مانده
                  </span>
                ) : trialActive && trial ? (
                  <span className="hint">
                    سهمیه Server AI دوره آزمایشی:{" "}
                    {Number(trial.quota_used || 0).toLocaleString("fa-IR")} از{" "}
                    {Number(trial.quota_limit || 0).toLocaleString("fa-IR")} مکالمه ·{" "}
                    {Number(trial.quota_remaining || 0).toLocaleString("fa-IR")} باقی‌مانده
                  </span>
                ) : null}
              </div>
            </div>
            <div className="hint" style={{ marginTop: 12 }}>
              امکانات فعال: VPN {ent?.vpn ? "✓" : "—"} · پشتیبانی {ent?.support ? "✓" : "—"} ·
              به‌روزرسانی نرم‌افزار {ent?.updates ? "✓" : "—"} · آموزش‌ها{" "}
              {ent?.courses ? "✓" : "—"} · BYOK همیشه فعال
            </div>
            {lastReceipt ? (
              <p className="hint" style={{ marginTop: 10 }}>
                آخرین رسید: <strong>{lastReceipt.ref}</strong>
                {lastReceipt.label ? ` · ${lastReceipt.label}` : ""}
              </p>
            ) : null}
            {!isOwner ? (
              <p className="hint" style={{ marginTop: 10 }}>
                برای خرید یا تمدید با مالک سازمان هماهنگ کنید.
              </p>
            ) : null}
          </Card>

          {!IS_DESKTOP && trialInfo ? (
            <Card
              title="دوره آزمایشی رایگان ۲۴ ساعته"
              help={{
                title: "امتحان خدمات عضویت ماهانه",
                body: "دوره آزمایشی فقط برای نسخه وب است و خدمات عضویت ماهانه را به مدت ۲۴ ساعت از زمان فعال‌سازی در اختیار شما می‌گذارد. بعد از پایان، سرویس‌های آزمایشی به‌صورت خودکار متوقف می‌شوند و مجوز نرم‌افزار یا تنظیمات شما دست‌نخورده می‌ماند. با خرید عضویت ماهانه، تنظیمات و دانش سازمانی شما منتقل می‌شود."
              }}
            >
              <div className="plan-grid">
                <div className="plan-tile">
                  <strong>وضعیت دوره آزمایشی</strong>
                  <Badge tone={trialActive ? "success" : trial?.status === "expired" ? "danger" : "accent"}>
                    {trialActive
                      ? "فعال"
                      : trial?.status === "expired"
                        ? "به پایان رسیده"
                        : trial?.status === "converted"
                          ? "تبدیل به عضویت"
                          : trialInfo.can_start
                            ? "قابل شروع"
                            : "در دسترس نیست"}
                  </Badge>
                  {trialActive && trial ? (
                    <>
                      <span className="hint">
                        شروع: {faDate(trial.started_at)} تا {faDate(trial.ends_at)}
                      </span>
                      <strong style={{ direction: "ltr", fontVariantNumeric: "tabular-nums" }}>
                        {formatTrialCountdown(trialRemaining)}
                      </strong>
                      <span className="hint">زمان باقی‌مانده تا پایان خودکار دوره آزمایشی</span>
                      <span className="hint">
                        سهمیه Server AI:{" "}
                        {Number(trial.quota_used || 0).toLocaleString("fa-IR")} از{" "}
                        {Number(trial.quota_limit || 0).toLocaleString("fa-IR")} ·{" "}
                        {Number(trial.quota_remaining || 0).toLocaleString("fa-IR")} باقی‌مانده
                      </span>
                    </>
                  ) : trialInfo.can_start ? (
                    <>
                      <span className="hint">
                        یک روز کامل خدمات عضویت ماهانه در نسخه وب: Server AI، تنظیمات هوش مصنوعی،
                        پلی‌گراند و دانش سازمانی. بدون نیاز به کارت بانکی.
                      </span>
                      <Button
                        className="wizard-btn"
                        loading={busy === "trial"}
                        disabled={!isOwner}
                        onClick={() => void startTrial()}
                      >
                        شروع دوره آزمایشی رایگان
                      </Button>
                    </>
                  ) : (
                    <span className="hint">{trialReasonLabel(trialInfo.reason)}</span>
                  )}
                  {trialActive ? (
                    <p className="hint">
                      دوره آزمایشی فقط خدمات وب را فعال می‌کند؛ VPN با IP ثابت و به‌روزرسانی
                      نرم‌افزار مخصوص عضویت ماهانه پولی است. برای ادامه بعد از ۲۴ ساعت، عضویت
                      ماهانه را تهیه کنید.
                    </p>
                  ) : null}
                </div>
              </div>
            </Card>
          ) : null}

          <section className="buy-stage" dir="rtl" aria-labelledby="buy-stage-title">
            <div className="buy-stage-aura" aria-hidden>
              <span />
              <span />
              <span />
            </div>

            <div className="buy-stage-layout">
              <div className="buy-copy">
                <div className="buy-kicker">
                  <i className="fa-solid fa-cube" aria-hidden />
                  <span>معرفی محصول</span>
                </div>
                <h2 id="buy-stage-title">بیدار؛ فضای کاری هوشمند کسب‌وکار شما</h2>
                <p>
                  پیام‌های واتساپ، تلگرام و دیوار را در یک اینباکس منظم جمع کنید، مشتری‌ها را
                  پیگیری کنید و با ایجنت هوش مصنوعی، کمپین و یادآوری، فروش را از دست ندهید.
                </p>

                <div className="buy-feature-grid">
                  {PRODUCT_FEATURES.map((feature) => (
                    <article className="buy-feature" key={feature.label}>
                      <span className="buy-feature-ico" aria-hidden>
                        <i className={`fa-solid ${feature.icon}`} />
                      </span>
                      <div>
                        <strong>{feature.label}</strong>
                        <p>{feature.detail}</p>
                      </div>
                    </article>
                  ))}
                </div>

                <div className="buy-terms">
                  {softwareTerms.map((term) => (
                    <span className="buy-term" key={term}>
                      <i className="fa-solid fa-circle-check" aria-hidden />
                      {term}
                    </span>
                  ))}
                </div>
              </div>

              <aside className="buy-choice">
                <div className="buy-status" aria-label="وضعیت محصولات">
                  <span className="buy-status-pill" data-on={licenseActive ? "true" : "false"}>
                    <i className="fa-solid fa-lock" aria-hidden />
                    نرم‌افزار {licenseActive ? "فعال" : "قابل خرید"}
                  </span>
                  <span
                    className="buy-status-pill"
                    data-on={membershipActive ? "true" : trialActive ? "trial" : "false"}
                  >
                    <i className="fa-solid fa-crown" aria-hidden />
                    باشگاه {membershipActive ? "فعال" : trialActive ? "آزمایشی" : "اختیاری"}
                  </span>
                </div>

                <div className="buy-total">
                  <span>قابل پرداخت</span>
                  <strong>{checkoutTotalIrr > 0 ? formatToman(checkoutTotalIrr) : "—"}</strong>
                  <small>{checkoutPriceNote}</small>
                </div>

                <label className="buy-club-check">
                  <input
                    type="checkbox"
                    checked={includeClub}
                    onChange={(event) => setIncludeClub(event.target.checked)}
                    disabled={!isOwner || membershipActive}
                  />
                  <span className="buy-checkmark" aria-hidden>
                    <i className="fa-solid fa-check" />
                  </span>
                  <span className="buy-club-copy">
                    <strong>عضویت در باشگاه مشتریان بیدار</strong>
                    <span>VPN، Server AI، پشتیبانی، آموزش‌ها و به‌روزرسانی</span>
                  </span>
                  <em>
                    {membershipActive
                      ? "فعال — ماه بعد تمدید"
                      : trialActive
                        ? "آزمایشی"
                        : `${formatToman(clubProduct.price_irr)} / ماه`}
                  </em>
                </label>

                <div className="buy-club-panel" data-open={includeClub ? "true" : "false"}>
                  <div className="buy-club-inner">
                    <ul>
                      {clubBenefits.map((benefit) => (
                        <li key={benefit}>
                          <span aria-hidden>✓</span>
                          {benefit}
                        </li>
                      ))}
                    </ul>
                  </div>
                </div>

                {IS_DESKTOP ? (
                  <a
                    className="buy-cta"
                    href={`${BILLING_WEB_URL}${includeClub ? "?club=1" : ""}`}
                    target="_blank"
                    rel="noreferrer"
                  >
                    <i className="fa-solid fa-arrow-up-right-from-square" aria-hidden />
                    <span>{checkoutLabel}</span>
                  </a>
                ) : (
                  <button
                    type="button"
                    className="buy-cta"
                    disabled={busy === "checkout" || checkoutMode === "none" || checkoutMode === "done"}
                    onClick={() => void checkout()}
                  >
                    <i
                      className={`fa-solid ${busy === "checkout" ? "fa-spinner fa-spin" : "fa-bolt"}`}
                      aria-hidden
                    />
                    <span>{busy === "checkout" ? "در حال آماده‌سازی پرداخت…" : checkoutLabel}</span>
                  </button>
                )}

                <p className="buy-note">
                  {!isOwner
                    ? "برای پرداخت با مالک سازمان هماهنگ کنید."
                    : checkoutMode === "bundle"
                      ? "هر دو محصول با همین یک پرداخت فعال می‌شوند؛ ماه بعد فقط تمدید باشگاه نمایش داده می‌شود."
                      : checkoutMode === "renew"
                        ? "این پرداخت فقط باشگاه مشتریان را تمدید می‌کند؛ مجوز نرم‌افزار بدون تغییر فعال می‌ماند."
                      : checkoutMode === "done"
                        ? "مجوز نرم‌افزار و باشگاه مشتریان شما در حال حاضر فعال است."
                        : "پس از پرداخت موفق، محصول بلافاصله روی همین حساب فعال می‌شود."}
                </p>

                <ul className="buy-assurance">
                  <li><i className="fa-solid fa-shield-halved" aria-hidden /> پرداخت امن</li>
                  <li><i className="fa-solid fa-rotate-left" aria-hidden /> فعال‌سازی خودکار</li>
                  <li><i className="fa-solid fa-headset" aria-hidden /> پشتیبانی انسانی</li>
                </ul>
              </aside>
            </div>
            <TrustStrip />
          </section>

          {history.length > 0 ? (
            <Card
              title="تاریخچه پرداخت"
              help={{
                title: "تاریخچه",
                body: "تراکنش‌های موفق، ناموفق و در انتظار سازمان برای خرید نرم‌افزار و عضویت ماهانه."
              }}
            >
              <div className="leads-desktop-only">
                <table>
                  <thead>
                    <tr>
                      <th>محصول</th>
                      <th>هدف</th>
                      <th>مبلغ</th>
                      <th>وضعیت</th>
                      <th>زمان</th>
                    </tr>
                  </thead>
                  <tbody>
                    {history.slice(0, 30).map((h) => (
                      <tr key={h.id}>
                        <td>{h.label || h.plan}</td>
                        <td>{purposeLabel(h.purpose)}</td>
                        <td>{Math.round(h.amount_irr || 0).toLocaleString("fa-IR")} ریال</td>
                        <td>
                          <Badge
                            tone={
                              h.status === "paid"
                                ? "success"
                                : h.status === "failed"
                                  ? "danger"
                                  : "accent"
                            }
                          >
                            {h.status === "paid"
                              ? "موفق"
                              : h.status === "failed"
                                ? "ناموفق"
                                : h.status === "pending"
                                  ? "در انتظار"
                                  : h.status}
                          </Badge>
                        </td>
                        <td className="hint">
                          {h.created_at
                            ? new Date(h.created_at).toLocaleString("fa-IR")
                            : "—"}
                          {h.ref_number ? ` · ${h.ref_number}` : ""}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="leads-mobile-only">
                <List>
                  {history.slice(0, 30).map((h) => (
                    <ListItem
                      key={h.id}
                      title={`${h.label || h.plan} · ${purposeLabel(h.purpose)}`}
                      subtitle={`${Math.round(h.amount_irr || 0).toLocaleString("fa-IR")} ریال · ${
                        h.created_at
                          ? new Date(h.created_at).toLocaleString("fa-IR")
                          : "—"
                      }${h.ref_number ? ` · ${h.ref_number}` : ""}`}
                      trailing={
                        <Badge
                          tone={
                            h.status === "paid"
                              ? "success"
                              : h.status === "failed"
                                ? "danger"
                                : "accent"
                          }
                        >
                          {h.status === "paid"
                            ? "موفق"
                            : h.status === "failed"
                              ? "ناموفق"
                              : h.status === "pending"
                                ? "در انتظار"
                                : h.status}
                        </Badge>
                      }
                    />
                  ))}
                </List>
              </div>
            </Card>
          ) : null}

          <div className="row-actions">
            <Link className="btn secondary" href="/support">
              پشتیبانی
            </Link>
            <Link className="btn secondary" href="/team">
              تیم
            </Link>
            <Link className="btn secondary" href="/home">
              میز کار
            </Link>
          </div>
        </>
      )}
    </Shell>
  );
}
