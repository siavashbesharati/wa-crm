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
  kind: "setup" | "exe" | "zip";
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

function kindLabel(kind: string) {
  if (kind === "setup") return "نصب‌کننده، دو کلیک";
  if (kind === "exe") return "تک‌فایل، دو کلیک";
  return "zip، باید استخراج شود";
}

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
  purchased_at: string | null;
  phone: string;
  install_id: string;
  llm_calls: number;
  note: string;
  last_seen_at: string | null;
};

type Membership = {
  id: string;
  phone: string;
  holder: string;
  org_id: string;
  note: string;
  active: boolean;
  status: string;
  started_at: string | null;
  period_start: string | null;
  period_end: string | null;
  days_remaining: number;
  quota_limit: number;
  quota_used: number;
  quota_remaining: number;
  periods?: { id: string; period_start: string | null; period_end: string | null; status: string }[];
};

function faDay(iso: string | null) {
  if (!iso) return "—";
  const d = new Date(iso.endsWith("Z") ? iso : `${iso}Z`);
  return Number.isNaN(d.getTime()) ? "—" : d.toLocaleDateString("fa-IR");
}

function membershipLabel(m: Membership) {
  if (m.active) return "فعال";
  if (m.status === "expired") return "منقضی";
  if (m.status === "cancelled") return "لغو شده";
  return m.status || "—";
}

function Allowlist() {
  const toast = useToast();
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState("");
  const [rows, setRows] = useState<Licence[]>([]);
  const [memberships, setMemberships] = useState<Membership[]>([]);
  const [form, setForm] = useState({ phone: "", holder: "", note: "" });
  const [memberForm, setMemberForm] = useState({ phone: "", holder: "", months: "1", note: "" });

  const load = useCallback(async () => {
    const [lic, mem] = await Promise.all([
      api<{ licences: Licence[] }>("/admin/licences", { platform: true }),
      api<{ memberships: Membership[] }>("/admin/memberships", { platform: true }).catch(() => ({ memberships: [] })),
    ]);
    setRows(lic.licences || []);
    setMemberships(mem.memberships || []);
  }, []);

  useEffect(() => {
    (async () => {
      try {
        await load();
      } catch (e) {
        toast.push(e instanceof Error ? e.message : "خطا", "err");
      } finally {
        setLoading(false);
      }
    })();
  }, [load, toast]);

  async function createLicence() {
    const phone = form.phone.trim();
    if (!phone) {
      toast.push("شماره موبایل را وارد کنید", "err");
      return;
    }
    setBusy("licence");
    try {
      const out = await api<{ licence: Licence }>("/admin/licences", {
        method: "POST",
        platform: true,
        body: JSON.stringify({
          phone,
          holder: form.holder.trim(),
          plan: "software_lifetime",
          note: form.note.trim(),
        }),
      });
      setForm((f) => ({ ...f, phone: "", holder: "", note: "" }));
      await load();
      toast.push(`مجوز مادام‌العمر ${out.licence.phone || phone} فعال شد`, "ok");
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    } finally {
      setBusy("");
    }
  }

  async function patchLicence(row: Licence, body: Record<string, unknown>, message: string) {
    setBusy(row.id);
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
      setBusy("");
    }
  }

  async function createMembership() {
    const phone = memberForm.phone.trim();
    if (!phone) {
      toast.push("شماره موبایل را وارد کنید", "err");
      return;
    }
    setBusy("membership");
    try {
      await api("/admin/memberships", {
        method: "POST",
        platform: true,
        body: JSON.stringify({
          phone,
          holder: memberForm.holder.trim(),
          months: Math.max(1, Number(memberForm.months) || 1),
          note: memberForm.note.trim(),
        }),
      });
      setMemberForm((f) => ({ ...f, phone: "", holder: "", note: "", months: "1" }));
      await load();
      toast.push("عضویت ماهانه فعال شد", "ok");
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    } finally {
      setBusy("");
    }
  }

  async function extendMembership(row: Membership, months = 1) {
    setBusy(row.id);
    try {
      await api(`/admin/memberships/${row.id}/extend`, {
        method: "POST",
        platform: true,
        body: JSON.stringify({ months }),
      });
      await load();
      toast.push(`${months} ماه به عضویت ${row.phone} اضافه شد`, "ok");
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    } finally {
      setBusy("");
    }
  }

  async function patchMembership(row: Membership, status: string, message: string) {
    setBusy(row.id);
    try {
      await api(`/admin/memberships/${row.id}`, {
        method: "PATCH",
        platform: true,
        body: JSON.stringify({ status }),
      });
      await load();
      toast.push(message, "ok");
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    } finally {
      setBusy("");
    }
  }

  async function copyPhone(phone: string) {
    try {
      await navigator.clipboard.writeText(phone);
      toast.push("شماره کپی شد", "ok");
    } catch {
      toast.push(phone, "ok");
    }
  }

  if (loading) {
    return (
      <Card title="مجوزها و عضویت‌ها">
        <PageLoading />
      </Card>
    );
  }

  const seen = rows.filter((r) => r.last_seen_at).length;

  return (
    <div style={{ display: "grid", gap: 16 }}>
      <Card
        title={`مجوزهای مادام‌العمر نرم‌افزار (${rows.length})`}
        help={{
          title: "مجوز نرم‌افزار",
          body: "خرید نرم‌افزار یک‌باره و مادام‌العمر است. این مجوز با پایان عضویت ماهانه لغو نمی‌شود و تاریخ انقضا ندارد. برنامه دسکتاپ با همان شماره موبایل OTP وارد می‌شود.",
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
          <Button loading={busy === "licence"} onClick={createLicence}>
            صدور مجوز مادام‌العمر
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
                  <th>وضعیت</th>
                  <th>دستگاه</th>
                  <th>خرید / آخرین تماس</th>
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
                          <button type="button" className="btn btn-sm" onClick={() => copyPhone(row.phone)}>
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
                      {row.status === "active" ? (
                        <Badge tone="success">فعال</Badge>
                      ) : (
                        <Badge tone="danger">لغو شده</Badge>
                      )}
                      <div style={{ opacity: 0.65, fontSize: 12 }}>مادام‌العمر</div>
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
                      <div style={{ opacity: 0.75, fontSize: 12 }}>خرید: {faDay(row.purchased_at)}</div>
                      <div style={{ opacity: 0.65, fontSize: 12 }}>آخرین تماس: {faDay(row.last_seen_at)}</div>
                    </td>
                    <td>
                      <div className="row-actions">
                        {row.status === "active" ? (
                          <Button
                            variant="secondary"
                            disabled={busy === row.id}
                            onClick={() => patchLicence(row, { status: "revoked" }, "مجوز لغو شد")}
                          >
                            لغو
                          </Button>
                        ) : (
                          <Button
                            variant="secondary"
                            disabled={busy === row.id}
                            onClick={() => patchLicence(row, { status: "active" }, "مجوز فعال شد")}
                          >
                            بازگرداندن
                          </Button>
                        )}
                        <Button
                          variant="secondary"
                          disabled={busy === row.id}
                          onClick={() => patchLicence(row, { reset_device: true }, "دستگاه آزاد شد")}
                        >
                          آزاد کردن دستگاه
                        </Button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        ) : (
          <p style={{ margin: "14px 0 0", opacity: 0.75 }}>
            هنوز مجوز نرم‌افزاری صادر نشده است. خرید آنلاین مشتری یا افزودن دستی همین‌جا مجوز را
            فعال می‌کند.
          </p>
        )}
      </Card>

      <Card
        title={`عضویت‌های ماهانه خدمات (${memberships.length})`}
        help={{
          title: "عضویت ماهانه اختیاری",
          body: "هر دوره ۳۰ روزه است و سهمیه ۳۰۰۰ مکالمه Server AI در هر دوره جداگانه محاسبه و در شروع دوره بعدی خودکار بازنشانی می‌شود. تمدید، دوره جدید را از پایان آخرین دوره اضافه می‌کند.",
        }}
      >
        <div className="form-grid">
          <label>
            شماره موبایل
            <input
              dir="ltr"
              value={memberForm.phone}
              onChange={(e) => setMemberForm((f) => ({ ...f, phone: e.target.value }))}
              placeholder="09121234567"
            />
          </label>
          <label>
            دارنده
            <input
              value={memberForm.holder}
              onChange={(e) => setMemberForm((f) => ({ ...f, holder: e.target.value }))}
              placeholder="نام مشتری"
            />
          </label>
          <label>
            تعداد ماه
            <input
              type="number"
              min={1}
              max={36}
              value={memberForm.months}
              onChange={(e) => setMemberForm((f) => ({ ...f, months: e.target.value }))}
            />
          </label>
          <label>
            یادداشت
            <input
              value={memberForm.note}
              onChange={(e) => setMemberForm((f) => ({ ...f, note: e.target.value }))}
              placeholder="اختیاری"
            />
          </label>
        </div>
        <div className="row-actions" style={{ marginTop: 12 }}>
          <Button loading={busy === "membership"} onClick={createMembership}>
            فعال‌سازی عضویت ماهانه
          </Button>
        </div>

        {memberships.length ? (
          <table>
            <thead>
              <tr>
                <th>شماره</th>
                <th>دارنده</th>
                <th>وضعیت</th>
                <th>دوره فعلی</th>
                <th>سهمیه این دوره</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {memberships.map((m) => (
                <tr key={m.id}>
                  <td>
                    <div dir="ltr" style={{ display: "flex", gap: 6, alignItems: "center" }}>
                      <code style={{ fontSize: 12 }}>{m.phone}</code>
                      <button type="button" className="btn btn-sm" onClick={() => copyPhone(m.phone)}>
                        کپی
                      </button>
                    </div>
                    {m.note ? <div style={{ opacity: 0.65, fontSize: 12 }}>{m.note}</div> : null}
                  </td>
                  <td>{m.holder || "—"}</td>
                  <td>
                    <Badge tone={m.active ? "success" : "danger"}>{membershipLabel(m)}</Badge>
                    <div style={{ opacity: 0.65, fontSize: 12 }}>شروع: {faDay(m.started_at)}</div>
                  </td>
                  <td>
                    <div style={{ fontSize: 12 }}>
                      {faDay(m.period_start)} تا {faDay(m.period_end)}
                    </div>
                    <div style={{ opacity: 0.65, fontSize: 12 }}>
                      {m.active
                        ? `${Number(m.days_remaining || 0).toLocaleString("fa-IR")} روز باقی‌مانده`
                        : "غیرفعال"}
                    </div>
                  </td>
                  <td>
                    {Number(m.quota_used || 0).toLocaleString("fa-IR")} از{" "}
                    {Number(m.quota_limit || 0).toLocaleString("fa-IR")}
                    <div style={{ opacity: 0.65, fontSize: 12 }}>
                      {Number(m.quota_remaining || 0).toLocaleString("fa-IR")} باقی‌مانده
                    </div>
                  </td>
                  <td>
                    <div className="row-actions">
                      <Button
                        variant="secondary"
                        disabled={busy === m.id}
                        onClick={() => extendMembership(m, 1)}
                      >
                        تمدید ۱ ماهه
                      </Button>
                      {m.active ? (
                        <Button
                          variant="secondary"
                          disabled={busy === m.id}
                          onClick={() => patchMembership(m, "cancelled", "عضویت لغو شد")}
                        >
                          لغو عضویت
                        </Button>
                      ) : null}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p style={{ margin: "14px 0 0", opacity: 0.75 }}>
            هنوز عضویت ماهانه‌ای ثبت نشده است.
          </p>
        )}
      </Card>
    </div>
  );
}

type EdgeAccount = {
  id: string;
  org: string;
  channel: string;
  connector_type: string;
  label: string;
  external_id: string;
  hosting: string;
  install_id: string;
  machine: string;
  machine_seen_at: string | null;
  pairing_state: string;
  status: string;
  pair_error: string;
  has_session: boolean;
  session_at: string | null;
};

const CHANNEL_FA: Record<string, string> = { whatsapp: "واتساپ", divar: "دیوار", bale: "بله" };

const PAIR_FA: Record<string, string> = {
  disconnected: "قطع",
  qr_pending: "منتظر اسکن QR",
  code_pending: "منتظر کد",
  otp_pending: "منتظر کد",
  connected: "وصل",
  reconnecting: "در حال اتصال",
  auth_required: "نشست باطل",
};

function Accounts() {
  const toast = useToast();
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState("");
  const [rows, setRows] = useState<EdgeAccount[]>([]);

  const load = useCallback(async () => {
    const out = await api<{ accounts: EdgeAccount[] }>("/admin/edge/accounts", { platform: true });
    setRows(out.accounts || []);
  }, []);

  useEffect(() => {
    (async () => {
      try {
        await load();
      } catch (e) {
        toast.push(e instanceof Error ? e.message : "خطا", "err");
      } finally {
        setLoading(false);
      }
    })();
  }, [load, toast]);

  async function move(row: EdgeAccount, hosting: "edge" | "server", again = false) {
    const name = row.external_id || row.label || row.id.slice(0, 8);
    const toLaptop = hosting === "edge";
    const text = again
      ? `نشست جاماندهٔ «${name}» روی این سرور پاک شود؟`
      : toLaptop
        ? `«${name}» روی لپ‌تاپ مشتری اجرا شود؟\n\نشست فعلی همین سرور پاک می‌شود و تا مشتری روی لپ‌تاپش دوباره جفت نشود (QR تازه، یا کد OTP دیوار/بله) این خط خاموش است. هیچ کلید و کوکی و توکنی از اینجا به آن ماشین نمی‌رود.`
        : `«${name}» به همین سرور برگردد؟\n\نشست لپ‌تاپ مشتری از اینجا پاک نمی‌شود — اگر همان شماره هنوز روی لپ‌تاپ وصل بماند، دو نشست هم‌زمان همدیگر را می‌بندند، پس اول از پنل لپ‌تاپ خارجش کنید. بعد از این کار باید QR روی همین پنل اسکن شود.`;
    if (!window.confirm(text)) return;
    setBusy(row.id);
    try {
      await api(`/admin/edge/accounts/${row.id}/hosting`, {
        method: "POST",
        platform: true,
        body: JSON.stringify({ hosting }),
      });
      await load();
      toast.push(
        again
          ? "نشست پاک شد"
          : toLaptop
            ? "این خط حالا مال لپ‌تاپ مشتری است — روی همان دستگاه جفتش کنید"
            : "خط به سرور برگشت — باید اینجا جفت شود",
        "ok",
      );
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    } finally {
      setBusy("");
    }
  }

  if (loading) {
    return (
      <Card title="کانال‌ها و میزبانانشان">
        <PageLoading />
      </Card>
    );
  }

  const onEdge = rows.filter((r) => r.hosting === "edge").length;

  return (
    <Card
      title={`کانال‌ها و میزبانانشان (${rows.length})`}
      help={{
        title: "جابه‌جایی یعنی حذف، نه کپی",
        body: "کلید نشست واتساپ، کوکی دیوار و توکن بله هیچ‌وقت بین این سرور و ماشین مشتری مسافرت نمی‌کند. خطی که به مشتری می‌دهید باید روی لپ‌تاپ خودش اسکن شود و خطی که پس می‌گیرید باید دوباره اینجا جفت شود؛ تا آن لحظه هیچ پیامی رد و بدل نمی‌شود. دو نشست هم‌زمان برای یک شماره همدیگر را می‌بندند، پس ترتیب مهم است.",
      }}
    >
      {rows.length ? (
        <>
          <p style={{ margin: "0 0 12px", opacity: 0.7, fontSize: 13 }}>
            {onEdge} خط روی ماشین مشتری می‌چرخد، {rows.length - onEdge} خط روی این سرور.
          </p>
          <table>
            <thead>
              <tr>
                <th>کانال</th>
                <th>کسب‌وکار</th>
                <th>میزبان</th>
                <th>وضعیت</th>
                <th>نشست</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => {
                const name = row.external_id || row.label || row.id.slice(0, 8);
                const edge = row.hosting === "edge";
                const stale = edge && row.has_session;
                return (
                  <tr key={row.id}>
                    <td>
                      {CHANNEL_FA[row.channel] || row.channel}
                      <div dir="ltr" style={{ opacity: 0.7, fontSize: 12 }}>
                        {name}
                      </div>
                      {row.label && row.external_id ? (
                        <div style={{ opacity: 0.6, fontSize: 12 }}>{row.label}</div>
                      ) : null}
                    </td>
                    <td>{row.org || "—"}</td>
                    <td>
                      {edge ? (
                        <Badge tone="accent">لپ‌تاپ مشتری</Badge>
                      ) : (
                        <Badge tone="default">این سرور</Badge>
                      )}
                      {row.machine ? (
                        <div dir="ltr" style={{ opacity: 0.65, fontSize: 12 }}>
                          …{row.machine.slice(-8)}
                        </div>
                      ) : null}
                    </td>
                    <td>
                      <Badge tone={row.status === "online" || row.pairing_state === "connected" ? "online" : "offline"}>
                        {PAIR_FA[row.pairing_state] || row.pairing_state || "—"}
                      </Badge>
                      {row.machine_seen_at ? (
                        <div style={{ opacity: 0.6, fontSize: 12 }}>
                          آخرین تماس: {new Date(row.machine_seen_at).toLocaleString("fa-IR")}
                        </div>
                      ) : null}
                      {row.pair_error ? (
                        <div dir="ltr" style={{ opacity: 0.6, fontSize: 11 }}>
                          {row.pair_error}
                        </div>
                      ) : null}
                    </td>
                    <td>
                      {stale ? (
                        <Badge tone="danger">جامانده روی سرور</Badge>
                      ) : row.has_session ? (
                        <Badge tone="success">مخزن شده</Badge>
                      ) : (
                        <Badge tone="default">بی‌نشست</Badge>
                      )}
                      {row.session_at ? (
                        <div style={{ opacity: 0.6, fontSize: 11 }}>{faDay(row.session_at)}</div>
                      ) : null}
                    </td>
                    <td>
                      <div className="row-actions">
                        {edge ? (
                          <>
                            {stale ? (
                              <Button
                                variant="secondary"
                                disabled={busy === row.id}
                                onClick={() => move(row, "edge", true)}
                              >
                                پاک کردن نشست سرور
                              </Button>
                            ) : null}
                            <Button
                              variant="secondary"
                              disabled={busy === row.id}
                              onClick={() => move(row, "server")}
                            >
                              به سرور برگردان
                            </Button>
                          </>
                        ) : (
                          <Button
                            variant="secondary"
                            disabled={busy === row.id}
                            onClick={() => move(row, "edge")}
                          >
                            به لپ‌تاپ مشتری منتقل کن
                          </Button>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </>
      ) : (
        <p style={{ margin: 0, opacity: 0.75 }}>هنوز هیچ کانالی ثبت نشده است.</p>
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
        <Accounts />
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
                  <th>قالب</th>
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
                    <td>{kindLabel(release.kind)}</td>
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
                {sizeLabel(releases[0].size_bytes)} · {kindLabel(releases[0].kind)}
              </span>
              <button type="button" className="btn btn-sm" onClick={() => copyLink(LATEST_DOWNLOAD_URL)}>
                کپی لینک
              </button>
            </div>
          </Card>
        ) : null}
        {releases.some((r) => r.kind === "setup" || r.kind === "zip") ? (
          <Card
            title="دستور نصب برای مشتری"
            help={{
              title: "چطور کار می‌کند",
              body: "مشتری همین یک خط را در cmd اجرا می‌کند: نصب‌کنندهٔ آخر را از همین سرور می‌گیرد، sha256 را می‌سنجد و بی‌سؤال نصبش می‌کند؛ برنامه در Program Files و دیتابیس و نشست کانال‌ها در %LOCALAPPDATA%\\Bidar. اجرای دوباره همان خط یعنی آپدیت. اگر فقط zip منتشر شده باشد همان را نصب می‌کند. پایتون و نود لازم نیست؛ برای نصب‌کننده یک بار تأیید UAC می‌آید."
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
