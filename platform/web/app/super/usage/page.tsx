"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import SuperShell from "@/components/SuperShell";
import { api } from "@/lib/api";
import { Badge, Card } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { PageLoading } from "@/components/ui/Spinner";
import { SearchSelect } from "@/components/ui/SearchSelect";
import { useToast } from "@/components/ui/Toast";

type Tokens = { total: number; prompt: number; completion: number; cached: number };
type GroupRow = { key: string; calls: number; cost_toman: number; tokens: Tokens; failed: number };
type DayRow = { day: string; calls: number; tokens: number; cost_toman: number };
type Report = {
  window_days: number;
  calls: number;
  tokens: Tokens;
  cost_toman: number;
  cost_usd: number;
  last_synced_at: string;
  by_model: GroupRow[];
  by_endpoint: GroupRow[];
  by_provider: GroupRow[];
  daily: DayRow[];
};
type SttRow = {
  id: string;
  created_at: string;
  model: string;
  lead: string;
  seconds: number;
  cost_toman: number;
  duration_ms: number;
  success: boolean;
  error: string;
  is_test: boolean;
};
type SttLedger = {
  notes: number;
  notes_ok: number;
  seconds_total: number;
  cost_toman_total: number;
  avg_seconds: number;
  avg_cost_toman: number;
  by_model: { model: string; notes: number; seconds: number; cost_toman: number }[];
  recent: SttRow[];
};
type Summary = Record<string, unknown>;
type Live = { ok?: boolean; reason?: string; usage_summary?: Summary; wallet_summary?: Summary };
type Data = { report: Report; live: Live; stt: SttLedger; prices: Record<string, number> };

const fmt = (value: number, digits = 0) =>
  (Number.isFinite(value) ? value : 0).toLocaleString("fa-IR", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits
  });

const WINDOWS = [
  { value: "7", label: "۷ روز" },
  { value: "30", label: "۳۰ روز" },
  { value: "90", label: "۹۰ روز" },
  { value: "365", label: "یک سال" }
];

function Kpi({
  label,
  value,
  sub,
  accent = false
}: {
  label: string;
  value: string;
  sub?: string;
  accent?: boolean;
}) {
  return (
    <div className={`dash-kpi${accent ? " accent" : ""}`}>
      <small>{label}</small>
      <strong>{value}</strong>
      <em>{sub || " "}</em>
    </div>
  );
}

/** Provider summaries come from a third-party shape — print whatever it reports. */
function SummaryList({ title, rows }: { title: string; rows?: Summary }) {
  const entries = Object.entries(rows || {}).filter(([, v]) => typeof v !== "object");
  return (
    <div>
      <h4 style={{ margin: "0 0 8px", fontSize: 13 }}>{title}</h4>
      {entries.length ? (
        <table>
          <tbody>
            {entries.map(([k, v]) => (
              <tr key={k}>
                <td dir="ltr" style={{ color: "var(--label-secondary)", fontSize: 12 }}>
                  {k}
                </td>
                <td style={{ fontWeight: 700 }}>
                  {typeof v === "number" ? fmt(v, Number.isInteger(v) ? 0 : 4) : String(v ?? "—")}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <p className="hint" style={{ margin: 0 }}>
          چیزی برنگشت
        </p>
      )}
    </div>
  );
}

function GroupTable({ title, rows }: { title: string; rows: GroupRow[] }) {
  return (
    <Card title={title} flat>
      {rows.length ? (
        <table>
          <thead>
            <tr>
              <th>کلید</th>
              <th>فراخوانی</th>
              <th>توکن ورودی</th>
              <th>توکن خروجی</th>
              <th>کل توکن</th>
              <th>هزینه (تومان)</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.key || "—"}>
                <td dir="ltr" style={{ fontSize: 12 }}>
                  {r.key || "—"}
                  {r.failed ? (
                    <Badge tone="danger">{fmt(r.failed)} خطا</Badge>
                  ) : null}
                </td>
                <td>{fmt(r.calls)}</td>
                <td>{fmt(r.tokens?.prompt || 0)}</td>
                <td>{fmt(r.tokens?.completion || 0)}</td>
                <td>{fmt(r.tokens?.total || 0)}</td>
                <td>{fmt(r.cost_toman, 2)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <p className="hint" style={{ margin: 0 }}>
          هنوز ردی همگام نشده — دکمهٔ «همگام‌سازی» را بزنید.
        </p>
      )}
    </Card>
  );
}

export default function SuperUsagePage() {
  const toast = useToast();
  const [days, setDays] = useState("30");
  const [data, setData] = useState<Data | null>(null);
  const [loading, setLoading] = useState(true);
  const [syncing, setSyncing] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setData(await api<Data>(`/admin/ai-usage?days=${days}`, { platform: true }));
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا در خواندن حسابت", "err");
    } finally {
      setLoading(false);
    }
  }, [days, toast]);

  useEffect(() => {
    load();
  }, [load]);

  async function sync() {
    setSyncing(true);
    try {
      const res = await api<{ ok: boolean; inserted?: number; fetched?: number; reason?: string }>(
        "/admin/ai-usage/sync",
        { method: "POST", platform: true }
      );
      if (!res.ok) {
        toast.push(`همگام‌سازی ناموفق: ${res.reason || "ارائه‌دهنده"}`, "err");
      } else {
        toast.push(`${fmt(res.inserted || 0)} ردیف تازه از ${fmt(res.fetched || 0)} فراخوانی`, "ok");
      }
      await load();
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا در همگام‌سازی", "err");
    } finally {
      setSyncing(false);
    }
  }

  const r = data?.report;
  const wallet = (data?.live?.wallet_summary || {}) as Summary;
  const balance = Number(wallet.balance_toman ?? wallet.balance ?? 0);
  const sttCost = data?.stt?.cost_toman_total || 0;

  return (
    <SuperShell
      title="حساب AI"
      sub="توکن و هزینهٔ هر فراخوانی، همان‌طور که ارائه‌دهنده ثبت کرده — به‌علاوهٔ هزینهٔ گفتار به متن"
      actions={
        <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
          <div style={{ minWidth: 140 }}>
            <SearchSelect
              value={days}
              onChange={setDays}
              ariaLabel="بازهٔ زمانی"
              placeholder="۳۰ روز"
            >
              {WINDOWS.map((w) => (
                <option key={w.value} value={w.value}>
                  {w.label}
                </option>
              ))}
            </SearchSelect>
          </div>
          <Button variant="secondary" loading={syncing} onClick={() => void sync()}>
            همگام‌سازی از ارائه‌دهنده
          </Button>
        </div>
      }
    >
      {loading || !data || !r ? (
        <PageLoading />
      ) : (
        <div style={{ display: "grid", gap: 16 }}>
          <div className="dash-kpi-grid">
            <Kpi
              label="فراخوانی‌ها"
              value={fmt(r.calls)}
              sub={`در ${fmt(r.window_days)} روز`}
              accent
            />
            <Kpi
              label="کل توکن"
              value={fmt(r.tokens.total)}
              sub={`ورودی ${fmt(r.tokens.prompt)} · خروجی ${fmt(r.tokens.completion)}`}
            />
            <Kpi
              label="هزینه (تومان)"
              value={fmt(r.cost_toman, 2)}
              sub={`معادل $${(r.cost_usd || 0).toFixed(4)}`}
            />
            <Kpi
              label="توکن کش‌شده"
              value={fmt(r.tokens.cached)}
              sub={
                r.tokens.total
                  ? `${fmt((r.tokens.cached / r.tokens.total) * 100, 1)}٪ از مصرف`
                  : "—"
              }
            />
            <Kpi
              label="موجودی کیف پول"
              value={fmt(balance)}
              sub="تومان — نزد ارائه‌دهنده"
            />
            <Kpi
              label="هزینهٔ صوت"
              value={fmt(sttCost, 2)}
              sub={`${fmt(data.stt?.notes || 0)} یادداشت صوتی`}
            />
          </div>

          <div className="hint" style={{ margin: 0 }}>
            آخرین همگام‌سازی:{" "}
            {r.last_synced_at ? new Date(r.last_synced_at).toLocaleString("fa-IR") : "هرگز"} · این
            صفحه فقط فهرست مصرف را می‌خواند و هیچ مدلی را اجرا نمی‌کند.
          </div>

          <GroupTable title="بر پایهٔ مدل" rows={r.by_model || []} />

          <div className="dash-grid-2" style={{ display: "grid", gap: 16, gridTemplateColumns: "1fr 1fr" }}>
            <GroupTable title="بر پایهٔ مسیر (endpoint)" rows={r.by_endpoint || []} />
            <GroupTable title="بر پایهٔ ارائه‌دهندهٔ پشت پرده" rows={r.by_provider || []} />
          </div>

          <div className="dash-grid-2" style={{ display: "grid", gap: 16, gridTemplateColumns: "1fr 1fr" }}>
            <Card title="تصویر لحظه‌ای از ارائه‌دهنده" flat>
              <div style={{ display: "grid", gap: 14 }}>
                <SummaryList title="خلاصهٔ مصرف (زنده از ارائه‌دهنده)" rows={data.live?.usage_summary} />
                <SummaryList title="خلاصهٔ کیف پول (زنده)" rows={data.live?.wallet_summary} />
              </div>
            </Card>
            <Card title="روند روزانه" flat>
              {(r.daily || []).length ? (
                <table>
                  <thead>
                    <tr>
                      <th>روز</th>
                      <th>فراخوانی</th>
                      <th>توکن</th>
                      <th>هزینه (تومان)</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(r.daily || [])
                      .slice(-14)
                      .reverse()
                      .map((d) => (
                        <tr key={d.day}>
                          <td>{new Date(d.day).toLocaleDateString("fa-IR")}</td>
                          <td>{fmt(d.calls)}</td>
                          <td>{fmt(d.tokens)}</td>
                          <td>{fmt(d.cost_toman, 2)}</td>
                        </tr>
                      ))}
                  </tbody>
                </table>
              ) : (
                <p className="hint" style={{ margin: 0 }}>
                  داده‌ای برای این بازه نیست.
                </p>
              )}
            </Card>
          </div>

          <Card
            title="گفتار به متن"
            flat
            actions={
              <Link href="/super/ai" className="btn secondary" style={{ fontSize: 13 }}>
                انتخاب مدل و آزمون
              </Link>
            }
          >
            <div className="dash-kpi-grid">
              <Kpi
                label="یادداشت‌ها"
                value={fmt(data.stt?.notes || 0)}
                sub={`${fmt(data.stt?.notes_ok || 0)} با متن`}
              />
              <Kpi
                label="مجموع ثانیه"
                value={fmt(data.stt?.seconds_total || 0, 1)}
                sub={`میانگین ${fmt(data.stt?.avg_seconds || 0, 1)} ثانیه`}
              />
              <Kpi
                label="میانگین هزینهٔ هر صوت"
                value={fmt(data.stt?.avg_cost_toman || 0, 2)}
                sub="تومان"
                accent
              />
            </div>
            {(data.stt?.by_model || []).length ? (
              <table>
                <thead>
                  <tr>
                    <th>مدل</th>
                    <th>صوت‌ها</th>
                    <th>ثانیه</th>
                    <th>هزینه (تومان)</th>
                    <th>قیمت هر دقیقه</th>
                  </tr>
                </thead>
                <tbody>
                  {(data.stt?.by_model || []).map((m) => (
                    <tr key={m.model || "—"}>
                      <td dir="ltr">{m.model || "—"}</td>
                      <td>{fmt(m.notes)}</td>
                      <td>{fmt(m.seconds, 1)}</td>
                      <td>{fmt(m.cost_toman, 2)}</td>
                      <td>{fmt(data.prices?.[m.model] || 0)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : null}
            {(data.stt?.recent || []).length ? (
              <table>
                <thead>
                  <tr>
                    <th>زمان</th>
                    <th>منبع</th>
                    <th>مدل</th>
                    <th>ثانیه</th>
                    <th>هزینه</th>
                    <th>نتیجه</th>
                  </tr>
                </thead>
                <tbody>
                  {(data.stt?.recent || []).map((row) => (
                    <tr key={row.id}>
                      <td>{new Date(row.created_at).toLocaleString("fa-IR")}</td>
                      <td>{row.is_test ? "آزمون" : row.lead || "مشتری"}</td>
                      <td dir="ltr">{row.model}</td>
                      <td>{fmt(row.seconds, 1)}</td>
                      <td>{fmt(row.cost_toman, 2)}</td>
                      <td>{row.success ? "متن نوشته شد" : row.error || "خطا"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : null}
          </Card>
        </div>
      )}
    </SuperShell>
  );
}
