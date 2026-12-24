"use client";

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import SuperShell from "@/components/SuperShell";
import { api, saveSession } from "@/lib/api";
import { Button } from "@/components/ui/Button";
import { Badge, Card, EmptyState } from "@/components/ui/Card";
import { PageLoading } from "@/components/ui/Spinner";
import { Modal } from "@/components/ui/Modal";
import { SearchSelect } from "@/components/ui/SearchSelect";
import { useToast } from "@/components/ui/Toast";

type Business = {
  org_id: string;
  name: string;
  plan: string;
  status: string;
  owner_phone: string;
  owner_name: string;
};

type PlanOpt = { id: string; label: string; is_active?: boolean };

export default function SuperBusinessesPage() {
  const router = useRouter();
  const toast = useToast();
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [rows, setRows] = useState<Business[]>([]);
  const [planOpts, setPlanOpts] = useState<PlanOpt[]>([]);
  const [name, setName] = useState("");
  const [phone, setPhone] = useState("");
  const [plan, setPlan] = useState("software_lifetime");
  const [doomed, setDoomed] = useState<Business | null>(null);
  const [typedName, setTypedName] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [biz, plansRes] = await Promise.all([
        api<Business[]>("/admin/businesses", { platform: true }),
        api<{ plans: PlanOpt[] }>("/admin/plans", { platform: true }).catch(() => ({
          plans: []
        }))
      ]);
      setRows(biz);
      const opts = (plansRes.plans || []).filter((p) => p.is_active !== false);
      setPlanOpts(opts.length ? opts : [{ id: "software_lifetime", label: "مجوز مادام‌العمر" }]);
      setPlan((prev) =>
        opts.some((p) => p.id === prev) ? prev : opts[0]?.id || "software_lifetime"
      );
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    } finally {
      setLoading(false);
    }
  }, [toast]);

  useEffect(() => {
    load();
  }, [load]);

  async function createBusiness() {
    if (!name.trim() || !phone.trim()) {
      toast.push("نام و شماره لازم است", "err");
      return;
    }
    setBusy(true);
    try {
      await api("/admin/businesses", {
        method: "POST",
        platform: true,
        body: JSON.stringify({ name: name.trim(), phone: phone.trim(), plan })
      });
      toast.push("کسب‌وکار ساخته شد", "ok");
      setName("");
      setPhone("");
      await load();
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    } finally {
      setBusy(false);
    }
  }

  async function setStatus(orgId: string, status: "active" | "suspended") {
    setBusy(true);
    try {
      await api(`/admin/businesses/${orgId}`, {
        method: "PATCH",
        platform: true,
        body: JSON.stringify({ status })
      });
      toast.push(status === "active" ? "فعال شد" : "تعلیق شد", "ok");
      await load();
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    } finally {
      setBusy(false);
    }
  }

  async function changePlan(orgId: string, nextPlan: string) {
    setBusy(true);
    try {
      await api(`/admin/businesses/${orgId}`, {
        method: "PATCH",
        platform: true,
        body: JSON.stringify({ plan: nextPlan })
      });
      toast.push("پلن به‌روز شد", "ok");
      await load();
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    } finally {
      setBusy(false);
    }
  }

  async function enterBusiness(orgId: string) {
    setBusy(true);
    try {
      const tok = await api<{
        access_token: string;
        refresh_token: string;
        user_id: string;
        org_id: string;
        role: string;
      }>("/admin/enter", {
        method: "POST",
        platform: true,
        body: JSON.stringify({ org_id: orgId })
      });
      saveSession(tok);
      toast.push("وارد پنل کسب‌وکار شدید", "ok");
      router.push("/home");
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    } finally {
      setBusy(false);
    }
  }

  async function deleteBusiness() {
    if (!doomed || typedName.trim() !== doomed.name) return;
    setBusy(true);
    try {
      const out = await api<{ rows: number }>(`/admin/businesses/${doomed.org_id}`, {
        method: "DELETE",
        platform: true,
        body: JSON.stringify({ confirm: doomed.name })
      });
      toast.push(`«${doomed.name}» و ${out.rows} ردیف آن حذف شد`, "ok");
      setDoomed(null);
      setTypedName("");
      await load();
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    } finally {
      setBusy(false);
    }
  }

  return (
    <SuperShell title="کسب‌وکارها" sub="ثبت، پلن، تعلیق، ورود پشتیبانی و حذف هر سازمان">
      <div className="stack" style={{ display: "grid", gap: 16 }}>
      
        <Card
          title="همه کسب‌وکارهای ثبت‌شده"
          help={{
            title: "لیست سازمان‌ها",
            body: "مدیریت پلن، تعلیق، و ورود پشتیبانی به پنل هر کسب‌وکار."
          }}
        >
          {loading ? (
            <PageLoading />
          ) : rows.length === 0 ? (
            <EmptyState title="هنوز کسب‌وکاری نیست" text="از فرم بالا یکی بسازید." />
          ) : (
            <>
              <div className="leads-desktop-only">
                <table>
                  <thead>
                    <tr>
                      <th>نام</th>
                      <th>مالک</th>
                      <th>پلن</th>
                      <th>وضعیت</th>
                      <th></th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((b) => (
                      <tr key={b.org_id}>
                        <td>
                          <strong>{b.name}</strong>
                          <div className="hint">{b.owner_name}</div>
                        </td>
                        <td>{b.owner_phone}</td>
                        <td>
                          <SearchSelect
                            value={b.plan}
                            disabled={busy}
                            onChange={(value) => changePlan(b.org_id, value)}
                            size="sm"
                            ariaLabel="پلن"
                          >
                            {[
                              ...planOpts,
                              ...(!planOpts.some((p) => p.id === b.plan)
                                ? [{ id: b.plan, label: b.plan }]
                                : [])
                            ].map((p) => (
                              <option key={p.id} value={p.id}>
                                {p.label}
                              </option>
                            ))}
                          </SearchSelect>
                        </td>
                        <td>
                          <Badge tone={b.status === "active" ? "accent" : "danger"}>
                            {b.status === "active" ? "فعال" : "تعلیق"}
                          </Badge>
                        </td>
                        <td>
                          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                            <Button
                              variant="secondary"
                              loading={busy}
                              onClick={() => enterBusiness(b.org_id)}
                            >
                              ورود به پنل
                            </Button>
                            {b.status === "active" ? (
                              <Button
                                variant="secondary"
                                loading={busy}
                                onClick={() => setStatus(b.org_id, "suspended")}
                              >
                                تعلیق
                              </Button>
                            ) : (
                              <Button
                                variant="secondary"
                                loading={busy}
                                onClick={() => setStatus(b.org_id, "active")}
                              >
                                فعال‌سازی
                              </Button>
                            )}
                            <Button
                              variant="danger"
                              loading={busy}
                              onClick={() => {
                                setDoomed(b);
                                setTypedName("");
                              }}
                            >
                              حذف
                            </Button>
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="leads-mobile-only">
                <div className="leads-card-list">
                  {rows.map((b) => (
                    <article key={b.org_id} className="leads-card">
                      <div className="leads-card-top">
                        <div>
                          <h3 className="leads-card-name">{b.name}</h3>
                          <div className="leads-card-meta">
                            <span>{b.owner_name}</span>
                            <span dir="ltr">{b.owner_phone}</span>
                            <Badge tone={b.status === "active" ? "accent" : "danger"}>
                              {b.status === "active" ? "فعال" : "تعلیق"}
                            </Badge>
                          </div>
                        </div>
                      </div>
                      <label>
                        پلن
                        <SearchSelect
                          value={b.plan}
                          disabled={busy}
                          onChange={(value) => changePlan(b.org_id, value)}
                          ariaLabel="پلن"
                        >
                          {[
                            ...planOpts,
                            ...(!planOpts.some((p) => p.id === b.plan)
                              ? [{ id: b.plan, label: b.plan }]
                              : [])
                          ].map((p) => (
                            <option key={p.id} value={p.id}>
                              {p.label}
                            </option>
                          ))}
                        </SearchSelect>
                      </label>
                      <div className="row-actions" style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                        <Button
                          variant="secondary"
                          size="sm"
                          loading={busy}
                          onClick={() => enterBusiness(b.org_id)}
                        >
                          ورود به پنل
                        </Button>
                        {b.status === "active" ? (
                          <Button
                            variant="secondary"
                            size="sm"
                            loading={busy}
                            onClick={() => setStatus(b.org_id, "suspended")}
                          >
                            تعلیق
                          </Button>
                        ) : (
                          <Button
                            variant="secondary"
                            size="sm"
                            loading={busy}
                            onClick={() => setStatus(b.org_id, "active")}
                          >
                            فعال‌سازی
                          </Button>
                        )}
                        <Button
                          variant="danger"
                          size="sm"
                          loading={busy}
                          onClick={() => {
                            setDoomed(b);
                            setTypedName("");
                          }}
                        >
                          حذف
                        </Button>
                      </div>
                    </article>
                  ))}
                </div>
              </div>
            </>
          )}
        </Card>
      </div>

      <Modal
        open={!!doomed}
        title={`حذف همیشگی «${doomed?.name ?? ""}»`}
        presentation="dialog"
        onClose={() => setDoomed(null)}
        footer={
          <>
            <Button
              variant="danger"
              loading={busy}
              disabled={!doomed || typedName.trim() !== doomed.name}
              onClick={deleteBusiness}
            >
              حذف همیشگی
            </Button>
            <Button variant="secondary" onClick={() => setDoomed(null)}>
              انصراف
            </Button>
          </>
        }
      >
        <p>
          پیام‌ها، سرنخ‌ها، کارها، دانش هوش مصنوعی، پرداخت‌ها و تاریخچه همین کسب‌وکار پاک می‌شود و
          به هیچ وجه برنمی‌گردد. اکانت‌های کاربری، پلن‌ها و فهرست اجازه‌های دسکتاپ دست نمی‌خورند.
        </p>
        <label style={{ display: "grid", gap: 6, marginTop: 12 }}>
          برای تأیید، نام کسب‌وکار را تایپ کنید
          <input
            value={typedName}
            onChange={(e) => setTypedName(e.target.value)}
            placeholder={doomed?.name}
            autoFocus
          />
        </label>
      </Modal>
    </SuperShell>
  );
}
