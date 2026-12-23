"use client";

import { useCallback, useEffect, useState } from "react";
import SuperShell from "@/components/SuperShell";
import { api } from "@/lib/api";
import { Button } from "@/components/ui/Button";
import { Badge, Card } from "@/components/ui/Card";
import { PageLoading } from "@/components/ui/Spinner";
import { useToast } from "@/components/ui/Toast";

type Release = {
  version: string;
  filename: string;
  kind: "exe" | "zip";
  size_bytes: number;
  built_at: number;
  sha256: string;
  download_url: string;
};

type ReleasesOut = {
  ok: boolean;
  count: number;
  latest: string;
  releases: Release[];
};

const LATEST_DOWNLOAD_URL = "/api/desktop/download/latest";

function sizeLabel(bytes: number) {
  if (!bytes) return "—";
  const mb = bytes / 1024 / 1024;
  return mb >= 1 ? `${mb.toFixed(1)} MB` : `${(bytes / 1024).toFixed(0)} KB`;
}

type Licence = {
  id: string;
  holder: string;
  plan: string;
  status: string;
  perpetual: boolean;
  expires_at: string | null;
  phone: string;
  seats: number;
  install_id: string;
  llm_calls: number;
  note: string;
  last_seen_at: string | null;
};

const FALLBACK_PLANS = ["starter", "growth", "scale"];

function faDay(iso: string | null) {
  if (!iso) return "—";
  const d = new Date(iso.endsWith("Z") ? iso : `${iso}Z`);
  return Number.isNaN(d.getTime()) ? "—" : d.toLocaleDateString("fa-IR");
}

function Allowlist() {
  const toast = useToast();
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [rows, setRows] = useState<Licence[]>([]);
  const [plans, setPlans] = useState<string[]>(FALLBACK_PLANS);
  const [form, setForm] = useState({ phone: "", holder: "", plan: "scale", months: "", note: "" });

  const load = useCallback(async () => {
    const out = await api<{ licences: Licence[] }>("/admin/licences", { platform: true });
    setRows(out.licences || []);
  }, []);

  useEffect(() => {
    (async () => {
      try {
        const [lic, pl] = await Promise.all([
          api<{ licences: Licence[] }>("/admin/licences", { platform: true }),
          api<{ plans: { id: string }[] }>("/admin/plans", { platform: true }).catch(() => null),
        ]);
        setRows(lic.licences || []);
        const ids = (pl?.plans || []).map((p) => p.id).filter(Boolean);
        if (ids.length) setPlans(ids);
      } catch (e) {
        toast.push(e instanceof Error ? e.message : "خطا", "err");
      } finally {
        setLoading(false);
      }
    })();
  }, [toast]);

  async function create() {
    const phone = form.phone.trim();
    if (!phone) {
      toast.push("شماره موبایل را وارد کنید", "err");
      return;
    }
    setBusy(true);
    try {
      const out = await api<{ licence: Licence }>("/admin/licences", {
        method: "POST",
        platform: true,
        body: JSON.stringify({
          phone,
          holder: form.holder.trim(),
          plan: form.plan,
          months: form.months.trim() ? Number(form.months) : null,
          note: form.note.trim(),
        }),
      });
      setForm((f) => ({ ...f, phone: "", holder: "", note: "", months: "" }));
      await load();
      toast.push(`${out.licence.phone || phone} مجاز شد`, "ok");
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    } finally {
      setBusy(false);
    }
  }

  async function patch(row: Licence, body: Record<string, unknown>, message: string) {
    setBusy(true);
    try {
      await api(`/admin/licences/${row.id}`, {
        method: "PATCH",
        platform: true,
        body: JSON.stringify(body),
      });
      await load();
      toast.push(message, "ok");
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    } finally {
      setBusy(false);
    }
  }

  async function copyPhone(row: Licence) {
    try {
      await navigator.clipboard.writeText(row.phone);
      toast.push("شماره کپی شد", "ok");
    } catch {
      toast.push(row.phone, "ok");
    }
  }

  if (loading) {
    return (
      <Card title="فهرست مجاز">
        <PageLoading />
      </Card>
    );
  }

  const options = plans.length ? plans : FALLBACK_PLANS;
  const seen = rows.filter((r) => r.last_seen_at).length;

  return (
    <Card
      title={`فهرست مجاز شماره‌ها (${rows.length})`}
      help={{
        title: "همین فهرست، تنها شرط دسترسی است",
        body: "کلید لایسنس حذف شده: نسخهٔ ویندوز چیزی برای تایپ کردن ندارد و با همان شماره‌ای که OTP گرفته باز می‌شود. شماره‌ای معتبر است که یک ردیف active با همان شماره در این جدول داشته باشد. برنامهٔ دسکتاپ هر نیم ساعت دوباره می‌پرسد، پس «لغو» حداکثر تا سی دقیقه بعد هوش مصنوعی را روی ماشین مشتری قطع می‌کند؛ برای قطع فوری، دکمهٔ «بررسی دوبارهٔ بنر» در خود برنامه هست.",
      }}
    >
      <div className="form-grid">
        <label>
          شماره موبایل
          <input
            dir="ltr"
            value={form.phone}
            onChange={(e) => setForm((f) => ({ ...f, phone: e.target.value }))}
            placeholder="09121234567"
          />
        </label>
        <label>
          دارنده
          <input
            value={form.holder}
            onChange={(e) => setForm((f) => ({ ...f, holder: e.target.value }))}
            placeholder="نام مشتری یا صنف"
          />
        </label>
        <label>
          پلن
          <select value={form.plan} onChange={(e) => setForm((f) => ({ ...f, plan: e.target.value }))}>
            {options.map((p) => (
              <option key={p} value={p}>
                {p}
              </option>
            ))}
          </select>
        </label>
        <label>
          مدت (ماه)
          <input
            type="number"
            min={1}
            max={120}
            value={form.months}
            onChange={(e) => setForm((f) => ({ ...f, months: e.target.value }))}
            placeholder="خالی = همیشگی"
          />
        </label>
        <label style={{ gridColumn: "1 / -1" }}>
          یادداشت
          <input
            value={form.note}
            onChange={(e) => setForm((f) => ({ ...f, note: e.target.value }))}
            placeholder="مثلاً فاکتور ۱۴۰۴/…"
          />
        </label>
      </div>
      <div className="row-actions" style={{ marginTop: 12 }}>
        <Button loading={busy} onClick={create}>
          افزودن شماره
        </Button>
      </div>

      {rows.length ? (
        <>
          <p style={{ margin: "14px 0 0", opacity: 0.7, fontSize: 13 }}>
            {seen} شماره از این فهرست از روی ماشین مشتری به سرور رسیده است.
          </p>
          <table>
            <thead>
              <tr>
                <th>شماره</th>
                <th>دارنده</th>
                <th>پلن</th>
                <th>وضعیت</th>
                <th>دستگاه</th>
                <th>اعتبار</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.id}>
                  <td>
                    {row.phone ? (
                      <div dir="ltr" style={{ display: "flex", gap: 6, alignItems: "center" }}>
                        <code style={{ fontSize: 12 }}>{row.phone}</code>
                        <button type="button" className="btn btn-sm" onClick={() => copyPhone(row)}>
                          کپی
                        </button>
                      </div>
                    ) : (
                      <Badge tone="danger">بدون شماره</Badge>
                    )}
                    {row.note ? <div style={{ opacity: 0.65, fontSize: 12 }}>{row.note}</div> : null}
                  </td>
                  <td>{row.holder || "—"}</td>
                  <td>
                    {row.plan}
                    <div style={{ opacity: 0.65, fontSize: 12 }}>{row.seats} کاربر</div>
                  </td>
                  <td>
                    {row.status === "active" ? <Badge tone="success">فعال</Badge> : <Badge tone="danger">لغو شده</Badge>}
                  </td>
                  <td>
                    {row.install_id ? (
                      <span dir="ltr" style={{ fontSize: 12 }}>
                        …{row.install_id.slice(-8)}
                      </span>
                    ) : (
                      "آزاد"
                    )}
                    <div style={{ opacity: 0.65, fontSize: 12 }}>{row.llm_calls} درخواست هوش مصنوعی</div>
                  </td>
                  <td>
                    {row.perpetual ? (
                      <Badge tone="accent">همیشگی</Badge>
                    ) : (
                      <>
                        {faDay(row.expires_at)}
                        {new Date(row.expires_at || 0).getTime() < Date.now() ? (
                          <Badge tone="danger">منقضی</Badge>
                        ) : null}
                      </>
                    )}
                    <div style={{ opacity: 0.65, fontSize: 12 }}>آخرین تماس: {faDay(row.last_seen_at)}</div>
                  </td>
                  <td>
                    <div className="row-actions">
                      {row.status === "active" ? (
                        <Button variant="secondary" disabled={busy} onClick={() => patch(row, { status: "revoked" }, "دسترسی لغو شد")}>
                          لغو
                        </Button>
                      ) : (
                        <Button variant="secondary" disabled={busy} onClick={() => patch(row, { status: "active" }, "دسترسی برگشت")}>
                          بازگرداندن
                        </Button>
                      )}
                      <Button
                        variant="secondary"
                        disabled={busy}
                        onClick={() => patch(row, { reset_device: true }, "دستگاه آزاد شد")}
                      >
                        آزاد کردن دستگاه
                      </Button>
                      {row.perpetual ? null : (
                        <Button variant="secondary" disabled={busy} onClick={() => patch(row, { extend_days: 30 }, "۳۰ روز اضافه شد")}>
                          تمدید ۳۰ روزه
                        </Button>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      ) : (
        <p style={{ margin: "14px 0 0", opacity: 0.75 }}>
          هنوز شماره‌ای در فهرست نیست. تا وقتی سخت‌گیری روشن است، هیچ نسخهٔ دسکتاپی هوش مصنوعی نخواهد داشت —
          اولین شماره را همین‌جا اضافه کنید.
        </p>
      )}
    </Card>
  );
}

export default function SuperDesktopPage() {
  const toast = useToast();
  const [loading, setLoading] = useState(true);
  const [data, setData] = useState<ReleasesOut | null>(null);

  useEffect(() => {
    (async () => {
      try {
        setData(await api<ReleasesOut>("/desktop/releases"));
      } catch (e) {
        toast.push(e instanceof Error ? e.message : "خطا", "err");
      } finally {
        setLoading(false);
      }
    })();
  }, [toast]);

  async function copyLink(downloadPath: string) {
    const url = `${window.location.origin}${downloadPath}`;
    try {
      await navigator.clipboard.writeText(url);
      toast.push("لینک دانلود کپی شد", "ok");
    } catch {
      toast.push(url, "ok");
    }
  }

  async function copyInstall() {
    try {
      await navigator.clipboard.writeText(installCommand);
      toast.push("دستور نصب کپی شد", "ok");
    } catch {
      toast.push("کلیپ‌بورد در دسترس نیست", "err");
    }
  }

  if (loading) {
    return (
      <SuperShell title="نسخه دسکتاپ" sub="نسخه‌های آماده دانلود">
        <PageLoading />
      </SuperShell>
    );
  }

  const releases = data?.releases || [];
  const installCommand = `powershell -NoProfile -ExecutionPolicy Bypass -Command "iwr ${window.location.origin}/api/desktop/install.ps1 -UseBasicParsing | iex"`;

  return (
    <SuperShell title="نسخه دسکتاپ" sub="نسخه‌های ویندوز که روی سرور منتشر شده‌اند">
      <div className="stack" style={{ display: "grid", gap: 16 }}>
        <Allowlist />
        {!releases.length ? (
          <Card
            title="هنوز فایلی منتشر نشده"
            help={{
              title: "چرا خالی است",
              body: "این API فقط پوشه انتشار را می‌خواند؛ چیزی می‌سازد یا امضا نمی‌کند. دو راه بیلد هست: platform/desktop/build-payload.sh روی همین سرور (CPython قابل‌حمل ویندوز + وین‌های آماده، بدون ماشین ویندوز) یا platform/desktop/build.ps1 روی ویندوز با PyInstaller."
            }}
          >
            <p style={{ margin: 0 }}>
              روی سرور <code>platform/desktop/build-payload.sh</code> را اجرا کنید و فایل zip به‌همراه{" "}
              <code>.zip.sha256</code> را در <code>BIDAR_RELEASES_DIR</code> (پیش‌فرض{" "}
              <code>/var/lib/bidar/releases</code>) بگذارید.
            </p>
          </Card>
        ) : (
          <Card
            title={`انتشارها (${releases.length})`}
            help={{
              title: "راستی‌آزمایی",
              body: "SHA-256 از فایل sidecar کنار zip خوانده می‌شود و در نبود آن محاسبه و کش می‌شود. لینک دانلود عمومی است؛ دسترسی به فهرست شماره‌های مجاز سپرده می‌شود، نه به فایل."
            }}
          >
            <table>
              <thead>
                <tr>
                  <th>نسخه</th>
                  <th>حجم</th>
                  <th>ساخت</th>
                  <th>SHA-256</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {releases.map((release) => (
                  <tr key={release.filename}>
                    <td>
                      <strong>{release.version}</strong>
                      {release.version === data?.latest ? (
                        <>
                          {" · "}
                          <Badge tone="accent">آخرین</Badge>
                        </>
                      ) : null}
                    </td>
                    <td>{sizeLabel(release.size_bytes)}</td>
                    <td>{new Date(release.built_at * 1000).toLocaleString("fa-IR")}</td>
                    <td>
                      <code style={{ fontSize: 11 }}>{release.sha256.slice(0, 12)}…</code>
                    </td>
                    <td>
                      <a className="btn btn-sm" href={release.download_url}>
                        دانلود
                      </a>{" "}
                      <button type="button" className="btn btn-sm" onClick={() => copyLink(release.download_url)}>
                        کپی لینک
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>
        )}
        {releases[0] ? (
          <Card
            title={`آخرین نسخه: ${releases[0].version}`}
            help={{
              title: "این لینک عمومی است",
              body: "هر کس لینک را داشته باشد فایل را می‌گیرد؛ نسخه دسکتاپ هیچ راز سروری با خود نمی‌برد. کنترل دسترسی به همان فهرست مجازِ شماره‌ها سپرده می‌شود، نه به فایل یا فهرست انتشارها."
            }}
          >
            <div dir="ltr" style={{ display: "flex", gap: 12, alignItems: "center", flexWrap: "wrap" }}>
              <a className="btn" href={LATEST_DOWNLOAD_URL} style={{ fontWeight: 700 }}>
                ↓ {releases[0].filename}
              </a>
              <span style={{ opacity: 0.75 }}>
                {sizeLabel(releases[0].size_bytes)} · {releases[0].kind === "exe" ? "تک‌فایل، دو کلیک" : "zip، باید استخراج شود"}
              </span>
              <button type="button" className="btn btn-sm" onClick={() => copyLink(LATEST_DOWNLOAD_URL)}>
                کپی لینک
              </button>
            </div>
          </Card>
        ) : null}
        {releases.some((r) => r.kind === "zip") ? (
          <Card
            title="دستور نصب برای مشتری"
            help={{
              title: "چطور کار می‌کند",
              body: "مشتری همین یک خط را در cmd اجرا می‌کند: نسخه آخر را از همین سرور می‌گیرد، sha256 را می‌سنجد، در %LOCALAPPDATA%\\Bidar باز می‌کند و برنامه را بالا می‌آورد. اجرای دوباره همان خط یعنی آپدیت. نه ادمین لازم دارد، نه پایتون یا نود."
            }}
          >
            <div dir="ltr" style={{ display: "flex", gap: 8, alignItems: "stretch", flexWrap: "wrap" }}>
              <code
                style={{
                  flex: "1 1 420px",
                  fontSize: 11,
                  wordBreak: "break-all",
                  padding: "8px 10px",
                  border: "1px solid var(--line)",
                  borderRadius: 8,
                }}
              >
                {installCommand}
              </code>
              <button type="button" className="btn btn-sm" onClick={copyInstall}>
                کپی دستور
              </button>
            </div>
          </Card>
        ) : null}
      </div>
    </SuperShell>
  );
}
