"use client";

import { useCallback, useEffect, useState } from "react";
import SuperShell from "@/components/SuperShell";
import { Badge, Card, EmptyState } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { Modal } from "@/components/ui/Modal";
import { PageLoading } from "@/components/ui/Spinner";
import { api } from "@/lib/api";
import { useToast } from "@/components/ui/Toast";

type AffiliateRow = {
  user_id: string;
  phone: string;
  display_name: string;
  referral_code: string;
  commission_percent: number;
  commission_percent_override: number | null;
  is_active: boolean;
  payout_note: string;
  referred_count: number;
  earned_total_irr: number;
  paid_irr: number;
  pending_irr: number;
  payable_irr: number;
};

type CommissionRow = {
  id: string;
  payment_id: string;
  payment_amount_irr: number;
  percent: number;
  commission_irr: number;
  status: string;
  payout_id: string | null;
  referred_phone: string;
  referred_name: string;
  created_at: string | null;
};

type ReferredRow = {
  user_id: string;
  phone: string;
  display_name: string;
  created_at: string | null;
  orgs: { id: string; name: string; plan: string; plan_expires_at: string | null }[];
};

type PayoutRow = {
  id: string;
  amount_irr: number;
  note: string;
  paid_at: string | null;
};

type AffiliateSettings = { default_percent: number; window_days: number };

const COMMISSION_STATUS_FA: Record<string, string> = {
  pending: "در انتظار تسویه",
  paid: "تسویه‌شده",
  cancelled: "لغو شده"
};

function commissionTone(s: string): "accent" | "success" | "danger" | "default" {
  if (s === "pending") return "accent";
  if (s === "paid") return "success";
  if (s === "cancelled") return "danger";
  return "default";
}

const fmt = (n: number) => Math.round(n || 0).toLocaleString("fa-IR");
const fmtDate = (s: string | null) => (s ? new Date(s).toLocaleString("fa-IR") : "—");

export default function SuperAffiliatesPage() {
  const toast = useToast();
  const [loading, setLoading] = useState(true);
  const [rows, setRows] = useState<AffiliateRow[]>([]);
  const [q, setQ] = useState("");
  const [settings, setSettings] = useState<AffiliateSettings>({
    default_percent: 10,
    window_days: 365
  });

  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<{
    commissions: CommissionRow[];
    referred: ReferredRow[];
    payouts: PayoutRow[];
  } | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);

  const [payoutFor, setPayoutFor] = useState<AffiliateRow | null>(null);
  const [payoutAmount, setPayoutAmount] = useState("");
  const [payoutNote, setPayoutNote] = useState("");
  const [payoutBusy, setPayoutBusy] = useState(false);

  const [percentDrafts, setPercentDrafts] = useState<Record<string, string>>({});

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [list, conf] = await Promise.all([
        api<{ items: AffiliateRow[] }>(
          `/admin/affiliates${q.trim() ? `?q=${encodeURIComponent(q.trim())}` : ""}`,
          { platform: true }
        ),
        api<AffiliateSettings>("/admin/affiliates/settings", { platform: true })
      ]);
      setRows(list.items || []);
      setSettings(conf);
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q]);

  useEffect(() => {
    load();
  }, [load]);

  const openDetail = useCallback(
    async (row: AffiliateRow) => {
      setExpandedId(row.user_id);
      setDetailLoading(true);
      setDetail(null);
      try {
        const [c, r, p] = await Promise.all([
          api<{ items: CommissionRow[] }>(`/admin/affiliates/${row.user_id}/commissions`, {
            platform: true
          }),
          api<{ items: ReferredRow[] }>(`/admin/affiliates/${row.user_id}/referred`, {
            platform: true
          }),
          api<{ items: PayoutRow[] }>(`/admin/affiliates/${row.user_id}/payouts`, {
            platform: true
          })
        ]);
        setDetail({ commissions: c.items || [], referred: r.items || [], payouts: p.items || [] });
      } catch (e) {
        toast.push(e instanceof Error ? e.message : "خطا", "err");
      } finally {
        setDetailLoading(false);
      }
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    []
  );

  async function savePercent(row: AffiliateRow) {
    const raw = (percentDrafts[row.user_id] ?? "").trim();
    if (!raw) return;
    const value = Number(raw.replace(/[^\d.]/g, ""));
    if (Number.isNaN(value) || value < 0 || value > 90) {
      toast.push("درصد باید بین ۰ تا ۹۰ باشد", "err");
      return;
    }
    try {
      const updated = await api<AffiliateRow>(`/admin/affiliates/${row.user_id}`, {
        method: "PATCH",
        platform: true,
        body: JSON.stringify({ commission_percent: value })
      });
      setRows((prev) => prev.map((r) => (r.user_id === row.user_id ? updated : r)));
      setPercentDrafts((prev) => ({ ...prev, [row.user_id]: "" }));
      toast.push("درصد کمیسیون ذخیره شد", "ok");
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    }
  }

  async function toggleActive(row: AffiliateRow) {
    try {
      const updated = await api<AffiliateRow>(`/admin/affiliates/${row.user_id}`, {
        method: "PATCH",
        platform: true,
        body: JSON.stringify({ is_active: !row.is_active })
      });
      setRows((prev) => prev.map((r) => (r.user_id === row.user_id ? updated : r)));
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    }
  }

  async function saveSettings() {
    const p = Number(settings.default_percent);
    const w = Number(settings.window_days);
    if (Number.isNaN(p) || p < 0 || p > 90) {
      toast.push("درصد پیش‌فرض باید بین ۰ تا ۹۰ باشد", "err");
      return;
    }
    if (Number.isNaN(w) || w < 0 || w > 3650) {
      toast.push("پنجرهٔ روزها باید بین ۰ تا ۳۶۵۰ باشد", "err");
      return;
    }
    try {
      const conf = await api<AffiliateSettings>("/admin/affiliates/settings", {
        method: "PUT",
        platform: true,
        body: JSON.stringify({ default_percent: p, window_days: w })
      });
      setSettings(conf);
      toast.push("تنظیمات ذخیره شد", "ok");
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    }
  }

  function openPayout(row: AffiliateRow) {
    setPayoutFor(row);
    setPayoutAmount(String(row.payable_irr || ""));
    setPayoutNote("");
  }

  async function submitPayout() {
    if (!payoutFor) return;
    const amount = Number(payoutAmount.replace(/[^\d]/g, ""));
    if (!amount || amount <= 0) {
      toast.push("مبلغ را وارد کنید", "err");
      return;
    }
    if (amount > payoutFor.payable_irr) {
      toast.push("مبلغ بیشتر از موجودی قابل پرداخت است", "err");
      return;
    }
    setPayoutBusy(true);
    try {
      await api<{ payout_id: string }>(`/admin/affiliates/${payoutFor.user_id}/payouts`, {
        method: "POST",
        platform: true,
        body: JSON.stringify({ amount_irr: amount, note: payoutNote })
      });
      toast.push("تسویه ثبت شد", "ok");
      setPayoutFor(null);
      await load();
      if (expandedId === payoutFor.user_id) {
        const row = rows.find((r) => r.user_id === payoutFor.user_id);
        if (row) await openDetail(row);
      }
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    } finally {
      setPayoutBusy(false);
    }
  }

  return (
    <SuperShell title="افیلیت‌ها" sub="مدیریت همکاری در فروش: نرخ کمیسیون، مشتریان معرفی‌شده و تسویه">
      {loading ? (
        <PageLoading />
      ) : (
        <div style={{ display: "grid", gap: 16 }}>
          <Card title="تنظیمات کلی" help="اگر برای افیلیت درصد خاصی تعیین نشده باشد، این درصد اعمال می‌شود. پنجرهٔ ۰ یعنی بدون محدودیت زمانی.">
            <div style={{ display: "flex", flexWrap: "wrap", gap: 12, alignItems: "flex-end" }}>
              <label style={{ display: "grid", gap: 4, fontSize: 13 }}>
                درصد پیش‌فرض کمیسیون
                <input
                  type="number"
                  min={0}
                  max={90}
                  value={settings.default_percent}
                  onChange={(e) =>
                    setSettings((s) => ({ ...s, default_percent: Number(e.target.value) }))
                  }
                  style={{ width: 120, padding: "8px 10px", border: "1px solid var(--border)", borderRadius: 8 }}
                />
              </label>
              <label style={{ display: "grid", gap: 4, fontSize: 13 }}>
                پنجرهٔ کمیسیون (روز)
                <input
                  type="number"
                  min={0}
                  max={3650}
                  value={settings.window_days}
                  onChange={(e) =>
                    setSettings((s) => ({ ...s, window_days: Number(e.target.value) }))
                  }
                  style={{ width: 120, padding: "8px 10px", border: "1px solid var(--border)", borderRadius: 8 }}
                />
              </label>
              <Button onClick={() => void saveSettings()}>ذخیره</Button>
            </div>
          </Card>

          <Card
            title={`افیلیت‌ها (${rows.length.toLocaleString("fa-IR")})`}
            actions={
              <input
                value={q}
                onChange={(e) => setQ(e.target.value)}
                placeholder="جستجو: نام، شماره یا کد"
                style={{ padding: "6px 10px", border: "1px solid var(--border)", borderRadius: 8, fontSize: 13, minWidth: 200 }}
              />
            }
          >
            {!rows.length ? (
              <EmptyState title="افیلیتی نیست" text="کد رفرال هر کاربر در پنل خودش ساخته می‌شود." />
            ) : (
              <div style={{ overflowX: "auto" }}>
                <table>
                  <thead>
                    <tr>
                      <th>کاربر</th>
                      <th>کد</th>
                      <th>درصد</th>
                      <th>وضعیت</th>
                      <th>معرفی</th>
                      <th>در انتظار</th>
                      <th>تسویه‌شده</th>
                      <th>قابل پرداخت</th>
                      <th></th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((r) => (
                      <tr key={r.user_id}>
                        <td>
                          <strong>{r.display_name || "—"}</strong>
                          <div className="hint" style={{ margin: 0 }} dir="ltr">
                            {r.phone}
                          </div>
                        </td>
                        <td dir="ltr">{r.referral_code || "—"}</td>
                        <td>
                          <span style={{ display: "inline-flex", gap: 4, alignItems: "center" }}>
                            <input
                              value={percentDrafts[r.user_id] ?? (r.commission_percent_override != null ? String(r.commission_percent_override) : "")}
                              placeholder={r.commission_percent_override == null ? `پیش‌فرض ${fmt(r.commission_percent)}٪` : ""}
                              onChange={(e) =>
                                setPercentDrafts((prev) => ({ ...prev, [r.user_id]: e.target.value }))
                              }
                              style={{ width: 74, padding: "5px 8px", border: "1px solid var(--border)", borderRadius: 8 }}
                            />
                            {(percentDrafts[r.user_id] ?? "").trim() ? (
                              <Button size="sm" variant="secondary" onClick={() => void savePercent(r)}>
                                ثبت
                              </Button>
                            ) : null}
                          </span>
                        </td>
                        <td>
                          <Badge tone={r.is_active ? "success" : "danger"}>
                            {r.is_active ? "فعال" : "غیرفعال"}
                          </Badge>
                        </td>
                        <td>{fmt(r.referred_count)}</td>
                        <td>{fmt(r.pending_irr)}</td>
                        <td>{fmt(r.paid_irr)}</td>
                        <td>
                          <strong>{fmt(r.payable_irr)}</strong>
                        </td>
                        <td>
                          <span style={{ display: "inline-flex", gap: 6 }}>
                            <Button variant="secondary" size="sm" onClick={() => void openDetail(r)}>
                              جزئیات
                            </Button>
                            <Button
                              variant="secondary"
                              size="sm"
                              onClick={() => void toggleActive(r)}
                            >
                              {r.is_active ? "غیرفعال" : "فعال"}
                            </Button>
                            <Button size="sm" onClick={() => openPayout(r)}>
                              تسویه
                            </Button>
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>

          {expandedId ? (
            <Card
              title="جزئیات افیلیت"
              actions={
                <Button variant="secondary" onClick={() => setExpandedId(null)}>
                  بستن
                </Button>
              }
            >
              {detailLoading || !detail ? (
                <PageLoading />
              ) : (
                <div style={{ display: "grid", gap: 18 }}>
                  <div>
                    <h4 style={{ margin: "0 0 8px" }}>مشتریان معرفی‌شده ({fmt(detail.referred.length)})</h4>
                    {!detail.referred.length ? (
                      <div className="hint">مشتری معرفی‌شده‌ای نیست.</div>
                    ) : (
                      <ul style={{ listStyle: "none", margin: 0, padding: 0, display: "grid", gap: 8 }}>
                        {detail.referred.map((u) => (
                          <li key={u.user_id} style={{ borderBottom: "1px solid var(--border)", paddingBottom: 8 }}>
                            <strong>{u.display_name || "—"}</strong>{" "}
                            <span className="hint" dir="ltr">
                              {u.phone}
                            </span>{" "}
                            <span className="hint">· عضویت: {fmtDate(u.created_at)}</span>
                            {u.orgs?.length ? (
                              <div className="hint" style={{ marginTop: 2 }}>
                                {u.orgs.map((o) => `${o.name} (${o.plan})`).join(" · ")}
                              </div>
                            ) : null}
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>

                  <div>
                    <h4 style={{ margin: "0 0 8px" }}>کمیسیون‌ها ({fmt(detail.commissions.length)})</h4>
                    {!detail.commissions.length ? (
                      <div className="hint">کمیسیونی ثبت نشده.</div>
                    ) : (
                      <div style={{ overflowX: "auto" }}>
                        <table>
                          <thead>
                            <tr>
                              <th>مشتری</th>
                              <th>مبلغ پرداخت</th>
                              <th>درصد</th>
                              <th>کمیسیون</th>
                              <th>وضعیت</th>
                              <th>زمان</th>
                            </tr>
                          </thead>
                          <tbody>
                            {detail.commissions.map((c) => (
                              <tr key={c.id}>
                                <td dir="ltr">{c.referred_phone}</td>
                                <td>{fmt(c.payment_amount_irr)}</td>
                                <td>{fmt(c.percent)}٪</td>
                                <td>
                                  <strong>{fmt(c.commission_irr)}</strong>
                                </td>
                                <td>
                                  <Badge tone={commissionTone(c.status)}>
                                    {COMMISSION_STATUS_FA[c.status] || c.status}
                                  </Badge>
                                </td>
                                <td className="hint">{fmtDate(c.created_at)}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </div>

                  <div>
                    <h4 style={{ margin: "0 0 8px" }}>تاریخچه تسویه ({fmt(detail.payouts.length)})</h4>
                    {!detail.payouts.length ? (
                      <div className="hint">تسویه‌ای ثبت نشده.</div>
                    ) : (
                      <ul style={{ listStyle: "none", margin: 0, padding: 0, display: "grid", gap: 6 }}>
                        {detail.payouts.map((p) => (
                          <li key={p.id} style={{ borderBottom: "1px solid var(--border)", paddingBottom: 6 }}>
                            <strong>{fmt(p.amount_irr)} تومان</strong> · {fmtDate(p.paid_at)}
                            {p.note ? <div className="hint">{p.note}</div> : null}
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                </div>
              )}
            </Card>
          ) : null}
        </div>
      )}

      <Modal
        open={!!payoutFor}
        title="ثبت تسویه"
        onClose={() => setPayoutFor(null)}
        footer={
          <>
            <Button variant="secondary" onClick={() => setPayoutFor(null)}>
              انصراف
            </Button>
            <Button onClick={() => void submitPayout()} disabled={payoutBusy}>
              ثبت تسویه
            </Button>
          </>
        }
      >
        {payoutFor ? (
          <div style={{ display: "grid", gap: 10 }}>
            <div className="hint">
              {payoutFor.display_name || payoutFor.phone} · قابل پرداخت:{" "}
              <strong>{fmt(payoutFor.payable_irr)}</strong> تومان
            </div>
            <label style={{ display: "grid", gap: 4, fontSize: 13 }}>
              مبلغ (تومان)
              <input
                dir="ltr"
                value={payoutAmount}
                onChange={(e) => setPayoutAmount(e.target.value)}
                style={{ padding: "8px 10px", border: "1px solid var(--border)", borderRadius: 8 }}
              />
            </label>
            <label style={{ display: "grid", gap: 4, fontSize: 13 }}>
              یادداشت (اختیاری)
              <input
                value={payoutNote}
                onChange={(e) => setPayoutNote(e.target.value)}
                style={{ padding: "8px 10px", border: "1px solid var(--border)", borderRadius: 8 }}
              />
            </label>
          </div>
        ) : null}
      </Modal>
    </SuperShell>
  );
}
