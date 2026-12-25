"use client";

import { useCallback, useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { Badge, Card, EmptyState } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { PageLoading } from "@/components/ui/Spinner";
import { api } from "@/lib/api";
import { useToast } from "@/components/ui/Toast";
import { formatJalali } from "@/lib/jalali";

type AffiliateMe = {
  referral_code: string;
  referral_url: string;
  commission_percent: number;
  commission_percent_override: number | null;
  is_active: boolean;
  window_days: number;
  stats: {
    referred_count: number;
    commissions_count: number;
    earned_total_irr: number;
    paid_irr: number;
    pending_irr: number;
    payable_irr: number;
  };
};

type CommissionRow = {
  id: string;
  payment_amount_irr: number;
  percent: number;
  commission_irr: number;
  status: string;
  created_at: string | null;
};

const STATUS_FA: Record<string, string> = {
  pending: "در انتظار تسویه",
  paid: "تسویه‌شده",
  cancelled: "لغو شده"
};

function statusTone(s: string): "accent" | "success" | "danger" | "default" {
  if (s === "pending") return "accent";
  if (s === "paid") return "success";
  if (s === "cancelled") return "danger";
  return "default";
}

const money = (n: number) => `${(n || 0).toLocaleString("fa-IR")} تومان`;

export default function ReferralPage() {
  const toast = useToast();
  const [loading, setLoading] = useState(true);
  const [me, setMe] = useState<AffiliateMe | null>(null);
  const [rows, setRows] = useState<CommissionRow[]>([]);

  const load = useCallback(async () => {
    try {
      const [a, c] = await Promise.all([
        api<AffiliateMe>("/affiliate/me"),
        api<{ items: CommissionRow[] }>("/affiliate/me/commissions?limit=50")
      ]);
      setMe(a);
      setRows(c.items || []);
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا در دریافت اطلاعات", "err");
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function copyLink() {
    if (!me?.referral_url) return;
    try {
      await navigator.clipboard.writeText(me.referral_url);
    } catch {
      const el = document.createElement("textarea");
      el.value = me.referral_url;
      document.body.appendChild(el);
      el.select();
      document.execCommand("copy");
      document.body.removeChild(el);
    }
    toast.push("لینک کپی شد", "ok");
  }

  return (
    <Shell title="همکاری در فروش" sub="لینک معرفی خود را به اشتراک بگذارید و از فروش کمیسیون بگیرید">
      {loading ? (
        <PageLoading />
      ) : !me ? (
        <EmptyState title="اطلاعاتی برای نمایش نیست" />
      ) : (
        <div className="referral-page">
          {!me.is_active ? (
            <div className="referral-inactive">
              حساب همکاری شما موقتاً غیرفعال است. برای پیگیری با پشتیبانی تماس بگیرید.
            </div>
          ) : null}

          <Card
            title="لینک معرفی شما"
            help="هر کس با این لینک ثبت‌نام کند، برای همیشه به‌عنوان مشتری معرفی‌شدهٔ شما ثبت می‌شود"
          >
            <div className="ref-link-box">
              <input className="ref-link-input" dir="ltr" readOnly value={me.referral_url || "—"} />
              <Button size="sm" onClick={() => void copyLink()}>
                کپی لینک
              </Button>
            </div>
            <p className="ref-note">
              کمیسیون شما: <strong>{me.commission_percent.toLocaleString("fa-IR")}٪</strong> از هر
              پرداخت مشتری معرفی‌شده
              {me.window_days > 0
                ? ` — تا ${me.window_days.toLocaleString("fa-IR")} روز پس از ثبت‌نام مشتری`
                : ""}
            </p>
          </Card>

          <div className="camp-report-kpis referral-kpis">
            <div className="camp-kpi">
              <div className="camp-kpi-label">مشتریان معرفی‌شده</div>
              <div className="camp-kpi-value">{me.stats.referred_count.toLocaleString("fa-IR")}</div>
            </div>
            <div className="camp-kpi">
              <div className="camp-kpi-label">درآمد کل</div>
              <div className="camp-kpi-value">
                {me.stats.earned_total_irr.toLocaleString("fa-IR")}
              </div>
              <div className="camp-kpi-meta">تومان</div>
            </div>
            <div className="camp-kpi">
              <div className="camp-kpi-label">در انتظار تسویه</div>
              <div className="camp-kpi-value">
                {me.stats.pending_irr.toLocaleString("fa-IR")}
              </div>
              <div className="camp-kpi-meta">تومان</div>
            </div>
            <div className="camp-kpi">
              <div className="camp-kpi-label">تسویه‌شده</div>
              <div className="camp-kpi-value">{me.stats.paid_irr.toLocaleString("fa-IR")}</div>
              <div className="camp-kpi-meta">تومان</div>
            </div>
          </div>

          <Card title="کمیسیون‌های اخیر">
            {rows.length === 0 ? (
              <EmptyState
                title="هنوز کمیسیونی ثبت نشده"
                text="با اشتراک‌گذاری لینک، اولین مشتری معرفی‌شده را داشته باشید"
              />
            ) : (
              <ul className="ref-commissions">
                {rows.map((r) => (
                  <li key={r.id} className="ref-commission-row">
                    <div className="ref-commission-main">
                      <strong>{money(r.commission_irr)}</strong>
                      <span className="ref-commission-meta">
                        {r.percent.toLocaleString("fa-IR")}٪ از {money(r.payment_amount_irr)}
                      </span>
                    </div>
                    <div className="ref-commission-side">
                      {r.created_at ? <span>{formatJalali(r.created_at)}</span> : null}
                      <Badge tone={statusTone(r.status)}>{STATUS_FA[r.status] || r.status}</Badge>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </div>
      )}
    </Shell>
  );
}
