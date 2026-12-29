"use client";

import { Suspense, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import Shell from "@/components/Shell";
import { Badge, Card, EmptyState } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { Modal } from "@/components/ui/Modal";
import { PageLoading } from "@/components/ui/Spinner";
import { Switch } from "@/components/ui/Switch";
import { IconPlus, IconWiki } from "@/components/ui/Icons";
import { api } from "@/lib/api";
import { useToast } from "@/components/ui/Toast";

type Rules = {
  auto_send_mode: string;
  business_hours_mode: string;
  hours_start: string;
  hours_end: string;
  min_confidence_override: number;
  allowed_stages: string[];
  stages_follow_org: boolean;
  fallback_message: string;
};

type Effective = {
  auto_send_enabled: boolean;
  business_hours_only: boolean;
  hours_start: string;
  hours_end: string;
  min_confidence: number;
  allowed_stages: string[];
  fallback_message: string;
  auto_apply_stage: boolean;
  auto_send_capped_by_org: boolean;
  auto_send_capped_by_plan: boolean;
  org_min_confidence: number;
  org_allowed_stages: string[];
  org_hours_start: string;
  org_hours_end: string;
  org_hours_only: boolean;
  org_fallback_message: string;
};

type Summary = {
  id: string;
  name: string;
  agent_role: string;
  account_count: number;
  doc_count: number;
};

type Workspace = Summary & {
  rules: Rules;
  effective: Effective;
  accounts: Attached[];
  docs: Doc[];
};

type Attached = { id: string; label: string; channel: string; external_id: string };
type Doc = { id: string; title: string };
type OrgAccount = {
  id: string;
  label: string;
  channel: string;
  external_id: string;
  persona_id: string;
  status: string;
};

function faNum(n: number) {
  return n.toLocaleString("fa-IR");
}

const FA = "۰۱۲۳۴۵۶۷۸۹";

/** "09:00" and "0.55" are stored latin (the API parses them); the sentence around them is not. */
function faDigits(v: string | number) {
  return String(v).replace(/[0-9]/g, (d) => FA[Number(d)]).replace(".", "٫");
}

function channelLabel(c: string) {
  if (c === "whatsapp") return "واتساپ";
  if (c === "divar") return "دیوار";
  if (c === "bale") return "بله";
  return c || "—";
}

/** The sentence the customer is actually reading: what the next inbound message will be gated by. */
function nowLine(e: Effective) {
  const bits = [e.auto_send_enabled ? "پاسخ خودکار روشن" : "پاسخ خودکار خاموش"];
  if (e.business_hours_only) bits.push(`فقط ${faDigits(e.hours_start || "—")} تا ${faDigits(e.hours_end || "—")}`);
  bits.push(`حداقل اطمینان ${faDigits(e.min_confidence.toFixed(2))}`);
  bits.push(e.allowed_stages.length ? `مراحل: ${e.allowed_stages.join("، ")}` : "هیچ مرحله‌ای مجاز نیست");
  return bits.join(" · ");
}

function startForm(w: Workspace): Rules {
  return { ...w.rules, allowed_stages: [...w.rules.allowed_stages] };
}

function WorkspacesPageInner() {
  const toast = useToast();
  const router = useRouter();
  const searchParams = useSearchParams();
  const wanted = searchParams.get("id") || "";

  const [list, setList] = useState<Summary[]>([]);
  const [loading, setLoading] = useState(true);
  const [orgAccounts, setOrgAccounts] = useState<OrgAccount[]>([]);
  const [activeId, setActiveId] = useState("");
  const [detail, setDetail] = useState<Workspace | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const seq = useRef(0);

  const [form, setForm] = useState<Rules | null>(null);
  const [savingRules, setSavingRules] = useState(false);

  const [editor, setEditor] = useState<{ id: string; name: string; agent_role: string } | null>(null);
  const [deleting, setDeleting] = useState<Summary | null>(null);
  const [forced, setForced] = useState(false);
  const [busy, setBusy] = useState(false);
  const [addOpen, setAddOpen] = useState(false);
  const [addPick, setAddPick] = useState<string[]>([]);

  useEffect(() => {
    void load();
  }, []);

  async function load() {
    try {
      const [rows, accounts] = await Promise.all([
        api<Summary[]>("/ai/personas"),
        api<OrgAccount[]>("/channels/accounts").catch(() => [] as OrgAccount[]),
      ]);
      setList(rows);
      setOrgAccounts(accounts);
      setActiveId((cur) => cur || wanted || rows[0]?.id || "");
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "فضاهای کاری بارگذاری نشد", "err");
    } finally {
      setLoading(false);
    }
  }

  // ?id= is a deep link from the channel chip; without it the first workspace opens.
  useEffect(() => {
    if (wanted && wanted !== activeId) setActiveId(wanted);
  }, [wanted, activeId]);

  useEffect(() => {
    if (!activeId) {
      setDetail(null);
      setForm(null);
      return;
    }
    const mine = ++seq.current;
    setDetailLoading(true);
    api<Workspace>(`/ai/personas/${activeId}`)
      .then((w) => {
        if (seq.current !== mine) return;
        setDetail(w);
        setForm(startForm(w));
        setForced(false);
      })
      .catch((e) => {
        if (seq.current !== mine) return;
        setDetail(null);
        toast.push(e instanceof Error ? e.message : "این فضای کاری باز نشد", "err");
      })
      .finally(() => {
        if (seq.current === mine) setDetailLoading(false);
      });
  }, [activeId]);

  function select(id: string) {
    setActiveId(id);
    if (id) router.replace(`/workspaces?id=${id}`, { scroll: false });
  }

  const available = useMemo(() => {
    const taken = new Set((detail?.accounts || []).map((a) => a.id));
    return orgAccounts.filter((a) => !taken.has(a.id));
  }, [orgAccounts, detail]);

  async function createWorkspace() {
    const name = (editor?.name || "").trim();
    if (!name) {
      toast.push("نام فضای کاری لازم است", "err");
      return;
    }
    setBusy(true);
    try {
      const made = await api<{ id: string }>("/ai/personas", {
        method: "POST",
        body: JSON.stringify({ name, agent_role: editor?.agent_role || "" }),
      });
      setEditor(null);
      toast.push("فضای کاری ساخته شد", "ok");
      const rows = await api<Summary[]>("/ai/personas").catch(() => list);
      setList(rows);
      select(made.id);
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "ذخیره نشد", "err");
    } finally {
      setBusy(false);
    }
  }

  async function saveWorkspace() {
    if (!editor || !editor.id) return;
    const name = editor.name.trim();
    if (!name) {
      toast.push("نام فضای کاری لازم است", "err");
      return;
    }
    setBusy(true);
    try {
      await api(`/ai/personas/${editor.id}`, {
        method: "PATCH",
        body: JSON.stringify({ name, agent_role: editor.agent_role }),
      });
      setEditor(null);
      toast.push("فضای کاری ذخیره شد", "ok");
      setList(await api<Summary[]>("/ai/personas").catch(() => list));
      const w = await api<Workspace>(`/ai/personas/${editor.id}`).catch(() => null);
      if (w) {
        setDetail(w);
        setForm(startForm(w));
      }
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "ذخیره نشد", "err");
    } finally {
      setBusy(false);
    }
  }

  async function saveRules() {
    if (!detail || !form) return;
    setSavingRules(true);
    try {
      const res = await api<{ rules: Rules; effective: Effective }>(`/ai/personas/${detail.id}/rules`, {
        method: "PATCH",
        body: JSON.stringify({
          auto_send_mode: form.auto_send_mode,
          business_hours_mode: form.business_hours_mode,
          hours_start: form.hours_start,
          hours_end: form.hours_end,
          min_confidence_override: form.min_confidence_override,
          allowed_stages: form.stages_follow_org ? [] : form.allowed_stages,
          fallback_message: form.fallback_message,
        }),
      });
      setDetail({ ...detail, rules: res.rules, effective: res.effective });
      setForm(startForm({ ...detail, rules: res.rules }));
      toast.push("قوانین ذخیره شد", "ok");
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "قوانین ذخیره نشد", "err");
    } finally {
      setSavingRules(false);
    }
  }

  async function moveNumbers(accountIds: string[], personaId: string) {
    if (!accountIds.length) return;
    setSavingRules(true);
    try {
      const res = await api<{ moved: number }>("/channels/accounts/workspace", {
        method: "POST",
        body: JSON.stringify({ account_ids: accountIds, persona_id: personaId }),
      });
      toast.push(
        personaId
          ? `${faNum(res.moved)} شماره به این فضای کاری منتقل شد`
          : `${faNum(res.moved)} شماره از این فضای کاری جدا شد`,
        "ok"
      );
      const mine = activeId;
      setList(await api<Summary[]>("/ai/personas").catch(() => list));
      setOrgAccounts(await api<OrgAccount[]>("/channels/accounts").catch(() => orgAccounts));
      if (mine) {
        const w = await api<Workspace>(`/ai/personas/${mine}`).catch(() => null);
        if (w) {
          setDetail(w);
          setForm(startForm(w));
        }
      }
      setAddPick([]);
      setAddOpen(false);
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "انتقال انجام نشد", "err");
    } finally {
      setSavingRules(false);
    }
  }

  async function deleteWorkspace() {
    if (!deleting) return;
    setBusy(true);
    try {
      await api(`/ai/personas/${deleting.id}${forced ? "?force=1" : ""}`, { method: "DELETE" });
      toast.push(
        forced
          ? "فضای کاری حذف شد؛ صفحه‌های دانشش برای همه باز شد"
          : "فضای کاری حذف شد",
        "ok"
      );
      const rows = await api<Summary[]>("/ai/personas").catch(() => list.filter((p) => p.id !== deleting.id));
      setList(rows);
      setDeleting(null);
      setForced(false);
      select(rows[0]?.id || "");
      setOrgAccounts(await api<OrgAccount[]>("/channels/accounts").catch(() => orgAccounts));
    } catch (e) {
      const status = (e as { status?: number }).status;
      if (status === 409 && !forced) {
        setForced(true);
        toast.push(e instanceof Error ? e.message : "حذف انجام نشد", "err");
      } else {
        toast.push(e instanceof Error ? e.message : "حذف انجام نشد", "err");
      }
    } finally {
      setBusy(false);
    }
  }

  const e = detail?.effective;
  const blocked = !!(detail && (detail.account_count > 0 || detail.doc_count > 0));

  return (
    <Shell
      title="فضاهای کاری"
      sub="هر فضای کاری یک کسب‌وکار کوچک داخل همین سازمان است"
      actions={
        <Button
          onClick={() => {
            setEditor({ id: "", name: "", agent_role: "" });
          }}
          aria-label="فضای کاری جدید"
        >
          <IconPlus size={13} />
          فضای کاری جدید
        </Button>
      }
    >
      {loading ? (
        <PageLoading />
      ) : list.length === 0 ? (
        <EmptyState
          title="هنوز فضای کاری‌ای نساخته‌اید"
          text="با یک فضای کاری، بعضی شماره‌های شما دستور و دانش جداگانه‌ی خودشان را دارند — مثلاً کلینیک دندان‌پزشکی جدا از فروشگاه. تا زمانی که نسازید، همه با دستور خودِ سازمان پاسخ می‌دهند."
          action={
            <Button onClick={() => setEditor({ id: "", name: "", agent_role: "" })}>فضای کاری جدید</Button>
          }
        />
      ) : (
        <div className="wiki-page">
          <aside className="wiki-index" aria-label="فضاهای کاری">
            <div className="wiki-index-head">
              <span>فضاهای کاری</span>
              <span className="wiki-index-count">{faNum(list.length)}</span>
            </div>
            <div className="wiki-index-list">
              {list.map((p) => (
                <button
                  key={p.id}
                  type="button"
                  className={`wiki-index-item${p.id === activeId ? " active" : ""}`}
                  onClick={() => select(p.id)}
                  aria-current={p.id === activeId ? "true" : undefined}
                >
                  <span className="wiki-index-title">
                    <IconWiki size={12} />
                    <span>{p.name}</span>
                  </span>
                  <span className="wiki-index-date">
                    {faNum(p.account_count)} شماره · {faNum(p.doc_count)} صفحۀ دانش
                  </span>
                </button>
              ))}
            </div>
            <div className="wiki-index-foot">
              <IconWiki size={11} />
              <span>یک شماره می‌تواند به هیچ فضای کاری وصل نباشد</span>
            </div>
          </aside>

          <section className="wiki-main" aria-live="polite">
            {detailLoading ? (
              <div className="wiki-pane">
                <PageLoading label="بارگذاری فضای کاری…" />
              </div>
            ) : !detail || !form || !e ? (
              <div className="wiki-pane">
                <EmptyState
                  title="فضای کاری انتخاب نشده است"
                  text="از فهرست کنار، یکی را انتخاب کنید."
                />
              </div>
            ) : (
              <div className="ai-settings-stack">
                <article className="wiki-article">
                  <header className="wiki-article-head">
                    <div className="wiki-article-title">
                      <h2>{detail.name}</h2>
                      <p className="wiki-article-meta">
                        <span>{faNum(detail.account_count)} شماره</span>
                        <span className="wiki-meta-dot" aria-hidden>
                          ·
                        </span>
                        <span>{faNum(detail.doc_count)} صفحۀ دانش</span>
                        <span className="wiki-meta-dot" aria-hidden>
                          ·
                        </span>
                        <span>{detail.agent_role.trim() ? "دستور جدا" : "بدون دستور — نقش سازمانی"}</span>
                      </p>
                    </div>
                    <div className="wiki-article-actions">
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() =>
                          setEditor({ id: detail.id, name: detail.name, agent_role: detail.agent_role })
                        }
                      >
                        تغییر نام و دستور
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => {
                          setForced(false);
                          setDeleting(detail);
                        }}
                      >
                        حذف
                      </Button>
                    </div>
                  </header>
                  <div className="wiki-article-body">
                    <p className="pair-lead">
                      {detail.accounts.length
                        ? "الان برای شماره‌های این فضای کاری: "
                        : "این فضای کاری هنوز شماره ندارد، پس این هم خط پایدی است که خواهد داشت: "}
                      <strong>{nowLine(e)}</strong>
                    </p>
                    {detail.accounts.length === 0 ? (
                      <p className="hint">
                        تا وقتی شمارۀ به آن وصل نکنید، روی هیچ پاسخی اثر نمی‌گذارد.
                      </p>
                    ) : null}
                  </div>
                </article>

                <Card
                  title="قوانین این فضای کاری"
                  help={{
                    title: "فضای کاری فقط می‌تواند محتاط‌تر باشد",
                    body: "هر چه اینجا انتخاب کنید، فقط روی شماره‌های همین فضای کاری اثر می‌گذارد و هیچ‌وقت از سازمان جلو نمی‌زند.",
                    tips: [
                      "«مانند سازمان» یعنی همین چیزی که امروز اتفاق می‌افتد — تا وقتی چیزی را عوض نکرده‌اید.",
                      "اگر پاسخ خودکار در سطح سازمان خاموش باشد، اینجا هم روشن نمی‌شود.",
                      "این قوانین ارسال دستی و کمپین‌ها را متوقف نمی‌کند؛ فقط پاسخ خودکار را."
                    ]
                  }}
                >
                  <div className="form-grid">
                    <label>
                      پاسخ خودکار
                      <select
                        dir="auto"
                        value={form.auto_send_mode}
                        onChange={(ev) => setForm({ ...form, auto_send_mode: ev.target.value })}
                      >
                        <option value="">مانند سازمان</option>
                        <option value="off">خاموش برای این فضای کاری</option>
                        <option value="on">روشن، هرچه سازمان اجازه می‌دهد</option>
                      </select>
                      <span className="hint">
                        «خاموش» یعنی پیام‌های این شماره‌ها فقط دستی پاسخ می‌گیرند.
                      </span>
                    </label>

                    <label>
                      ساعت کاری
                      <select
                        dir="auto"
                        value={form.business_hours_mode}
                        onChange={(ev) => setForm({ ...form, business_hours_mode: ev.target.value })}
                      >
                        <option value="">مانند سازمان</option>
                        <option value="on">فقط در ساعت‌های زیر</option>
                      </select>
                      <span className="hint">
                        {e.org_hours_only
                          ? `سازمان ${faDigits(e.org_hours_start || "—")} تا ${faDigits(e.org_hours_end || "—")} را باز گذاشته است.`
                          : "سازمان ساعت کاری را محدود نکرده؛ اینجا می‌توانید محدودش کنید."}
                      </span>
                    </label>

                    <label>
                      از ساعت
                      <input
                        type="time"
                        dir="ltr"
                        value={form.hours_start}
                        disabled={form.business_hours_mode !== "on"}
                        onChange={(ev) => setForm({ ...form, hours_start: ev.target.value })}
                      />
                    </label>
                    <label>
                      تا ساعت
                      <input
                        type="time"
                        dir="ltr"
                        value={form.hours_end}
                        disabled={form.business_hours_mode !== "on"}
                        onChange={(ev) => setForm({ ...form, hours_end: ev.target.value })}
                      />
                    </label>

                    <Switch
                      label="حداقل اطمینان مانند سازمان"
                      hint={`زیر این مقدار، پاسخ خودکار فرستاده نمی‌شود. سازمان: ${faDigits(e.org_min_confidence.toFixed(2))}`}
                      checked={form.min_confidence_override < 0}
                      onChange={(next) =>
                        setForm({ ...form, min_confidence_override: next ? -1 : Math.max(0.5, e.org_min_confidence) })
                      }
                    />
                    <label>
                      حداقل اطمینان این فضای کاری
                      <input
                        type="number"
                        dir="ltr"
                        min={e.org_min_confidence}
                        max={1}
                        step={0.05}
                        value={form.min_confidence_override < 0 ? "" : form.min_confidence_override}
                        disabled={form.min_confidence_override < 0}
                        onChange={(ev) =>
                          setForm({ ...form, min_confidence_override: Number(ev.target.value) })
                        }
                      />
                      <span className="hint">فضای کاری فقط می‌تواند سخت‌گیرتر باشد، نه آسان‌گیر.</span>
                    </label>

                    <Switch
                      label="مراحل مجاز مانند سازمان"
                      hint={
                        e.org_allowed_stages.length
                          ? e.org_allowed_stages.join("، ")
                          : "سازمان هیچ مرحله‌ای را برای پاسخ خودکار باز نگه نداشته است"
                      }
                      checked={form.stages_follow_org}
                      onChange={(next) =>
                        setForm({
                          ...form,
                          stages_follow_org: next,
                          allowed_stages: next ? [...e.org_allowed_stages] : []
                        })
                      }
                    />
                    {form.stages_follow_org ? null : (
                      <div style={{ gridColumn: "1 / -1" }}>
                        <div className="form-grid">
                          {e.org_allowed_stages.map((s) => (
                            <label key={s} className="check">
                              <input
                                type="checkbox"
                                checked={form.allowed_stages.includes(s)}
                                onChange={(ev) =>
                                  setForm({
                                    ...form,
                                    allowed_stages: ev.target.checked
                                      ? [...form.allowed_stages, s]
                                      : form.allowed_stages.filter((x) => x !== s)
                                  })
                                }
                              />
                              {s}
                            </label>
                          ))}
                        </div>
                        <span className="hint">
                          هیچ مرحله‌ای را نمی‌توانید باز کنید که سازمان نبسته باشد.
                        </span>
                      </div>
                    )}

                    <label className="full">
                      پیام جایگزین این فضای کاری
                      <textarea
                        rows={3}
                        dir="auto"
                        maxLength={4000}
                        value={form.fallback_message}
                        placeholder={e.org_fallback_message || "متنی برای وقتی که پاسخ آماده نیست"}
                        onChange={(ev) => setForm({ ...form, fallback_message: ev.target.value })}
                      />
                      <span className="hint">
                        خالی بگذارید تا متن سازمان استفاده شود.
                      </span>
                    </label>
                  </div>

                  {e.auto_send_capped_by_org || e.auto_send_capped_by_plan ? (
                    <p className="field-hint">
                      {e.auto_send_capped_by_plan
                        ? "پاسخ خودکار در اشتراک فعلی باز نیست — از صفحۀ اشتراک بازش کنید."
                        : "پاسخ خودکار در سطح سازمان خاموش است؛ اینجا نمی‌توان آن را روشن کرد."}
                    </p>
                  ) : null}

                  <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center", marginTop: 12 }}>
                    <Button
                      loading={savingRules}
                      disabled={savingRules}
                      onClick={() => void saveRules()}
                    >
                      ذخیره قوانین
                    </Button>
                    <Button variant="secondary" onClick={() => setForm(startForm(detail))}>
                      بازگرداندن تغییرات
                    </Button>
                    <span className="hint">«مانند سازمان» را می‌توانید با خالی‌گذاشتن همان فیلد برگردانید.</span>
                  </div>
                </Card>

                <Card
                  title="شماره‌های این فضای کاری"
                  help={{
                    title: "وصل‌کردن شماره",
                    body: "انتقال فقط این را عوض می‌کند که چه دستوری به هوش مصنوعی داده می‌شود؛ اتصال، نشست ورود و شماره دست‌نخورده می‌مانند.",
                    tips: [
                      "یک شماره می‌تواند به هیچ فضای کاری وصل نباشد و با دستور سازمان پاسخ دهد.",
                      "از صفحۀ کانال‌ها هم می‌توانید همین کار را بکنید."
                    ]
                  }}
                >
                  {detail.accounts.length === 0 ? (
                    <p className="hint">هنوز شمارۀ به این فضای کاری وصل نیست.</p>
                  ) : (
                    <div className="persona-list">
                      {detail.accounts.map((a) => (
                        <div className="persona-row" key={a.id}>
                          <div className="persona-row-main">
                            <strong>{a.label || a.external_id}</strong>
                            <span className="hint" dir="ltr">
                              {a.external_id || a.id}
                            </span>
                          </div>
                          <div className="persona-row-actions">
                            <Badge tone="default">{channelLabel(a.channel)}</Badge>
                            <select
                              aria-label={`انتقال ${a.label || a.external_id}`}
                              dir="auto"
                              value={detail.id}
                              disabled={savingRules}
                              onChange={(ev) => void moveNumbers([a.id], ev.target.value)}
                            >
                              {list.map((p) => (
                                <option key={p.id} value={p.id}>
                                  {p.id === detail.id ? `مانده در «${p.name}»` : `انتقال به «${p.name}»`}
                                </option>
                              ))}
                              <option value="">خارج‌کردن — دستور خودِ سازمان</option>
                            </select>
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                  <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 12 }}>
                    <Button
                      variant="secondary"
                      onClick={() => {
                        setAddPick([]);
                        setAddOpen(true);
                      }}
                    >
                      افزودن شماره
                    </Button>
                    <Link href="/channels" className="btn secondary">
                      صفحۀ کانال‌ها
                    </Link>
                  </div>
                </Card>

                <Card
                  title="صفحه‌های دانش این فضای کاری"
                  help={{
                    title: "دانش اختصاصی",
                    body: "این صفحه‌ها را فقط شماره‌های همین فضای کاری می‌خوانند. بقیۀ صفحه‌های ویکی برای همه باز است.",
                    tips: ["اختصاص یا آزادکردن صفحۀ دانش از صفحۀ ویکی انجام می‌شود."]
                  }}
                >
                  {detail.docs.length === 0 ? (
                    <p className="hint">این فضای کاری صفحۀ دانش اختصاصی ندارد.</p>
                  ) : (
                    <div className="persona-list">
                      {detail.docs.map((d) => (
                        <div className="persona-row" key={d.id}>
                          <div className="persona-row-main">
                            <strong>{d.title || "بدون عنوان"}</strong>
                            <span className="hint">فقط شماره‌های این فضای کاری</span>
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                  <Link href="/knowledge" className="btn secondary" style={{ marginTop: 12 }}>
                    اختصاص صفحه در ویکی
                  </Link>
                </Card>
              </div>
            )}
          </section>
        </div>
      )}

      <Modal
        open={!!editor}
        title={editor?.id ? "ویرایش فضای کاری" : "فضای کاری جدید"}
        onClose={() => {
          if (!busy) setEditor(null);
        }}
        presentation="sheet"
        panelClassName="pair-modal"
        footer={
          <>
            <Button variant="secondary" disabled={busy} onClick={() => setEditor(null)}>
              انصراف
            </Button>
            <Button
              loading={busy}
              disabled={!(editor?.name || "").trim()}
              onClick={() => void (editor?.id ? saveWorkspace() : createWorkspace())}
            >
              {editor?.id ? "ذخیره فضای کاری" : "ساختن فضای کاری"}
            </Button>
          </>
        }
      >
        {editor ? (
          <div className="pair-form">
            <p className="pair-lead">
              نام را کوتاه و به زبان خودتان بگذارید: همین نام در صفحۀ کانال‌ها و کنار صفحۀ دانش نمایش
              داده می‌شود.
            </p>
            <label>
              نام فضای کاری
              <input
                autoFocus
                value={editor.name}
                maxLength={120}
                dir="auto"
                placeholder="مثلاً کلینیک دکتر لطفی"
                onChange={(ev) => setEditor({ ...editor, name: ev.target.value })}
              />
            </label>
            <label>
              دستور و لحن این کسب‌وکار
              <textarea
                rows={7}
                value={editor.agent_role}
                dir="auto"
                placeholder="این شماره برای چه کاری است، چه چیزی می‌فروشد، قیمت و ضمانت را چطور بگوید، و هرگز چه چیزی را وعده ندهد."
                onChange={(ev) => setEditor({ ...editor, agent_role: ev.target.value })}
              />
            </label>
            <p className="hint">
              پرکردن این متن، «نقش دستیار» سازمان را برای شماره‌های این فضای کاری کنار می‌گذارد؛ خالی
              بگذاریدید همان نقش سازمانی می‌ماند و فقط دانش جدا می‌شود.
            </p>
          </div>
        ) : null}
      </Modal>

      <Modal
        open={addOpen}
        title="افزودن شماره به این فضای کاری"
        onClose={() => {
          if (!savingRules) setAddOpen(false);
        }}
        presentation="sheet"
        panelClassName="pair-modal"
        footer={
          <>
            <Button variant="secondary" disabled={savingRules} onClick={() => setAddOpen(false)}>
              انصراف
            </Button>
            <Button
              loading={savingRules}
              disabled={addPick.length === 0}
              onClick={() => void moveNumbers(addPick, detail?.id || "")}
            >
              {addPick.length ? `انتقال ${faNum(addPick.length)} شماره` : "انتقال"}
            </Button>
          </>
        }
      >
        <div className="pair-form">
          <p className="pair-lead">
            اتصال، نشست ورود و تاریخچۀ گفت‌وگو دست نمی‌خورد؛ از این به بعد با دستور این فضای کاری پاسخ
            می‌شود.
          </p>
          {available.length === 0 ? (
            <p className="hint">شمارۀ دیگری برای انتقال نمانده است.</p>
          ) : (
            <div className="form-grid">
              {available.map((a) => (
                <label key={a.id} className="check">
                  <input
                    type="checkbox"
                    checked={addPick.includes(a.id)}
                    onChange={(ev) =>
                      setAddPick(
                        ev.target.checked ? [...addPick, a.id] : addPick.filter((x) => x !== a.id)
                      )
                    }
                  />
                  {a.label || a.external_id || a.id}
                  <span className="hint">{channelLabel(a.channel)}</span>
                </label>
              ))}
            </div>
          )}
        </div>
      </Modal>

      <Modal
        open={!!deleting}
        title="حذف فضای کاری"
        onClose={() => {
          if (!busy) {
            setDeleting(null);
            setForced(false);
          }
        }}
        presentation="sheet"
        panelClassName="pair-modal"
        footer={
          <>
            <Button
              variant="secondary"
              disabled={busy}
              onClick={() => {
                setDeleting(null);
                setForced(false);
              }}
            >
              نگه‌داشتن
            </Button>
            <Button variant="danger" loading={busy} onClick={() => void deleteWorkspace()}>
              {forced ? "حذف با وجود این" : "حذف فضای کاری"}
            </Button>
          </>
        }
      >
        {deleting ? (
          <div className="pair-form">
            {blocked ? (
              <>
                <p className="pair-lead">
                  «{deleting.name}» هنوز <strong>{faNum(deleting.account_count)}</strong> شماره و{" "}
                  <strong>{faNum(deleting.doc_count)}</strong> صفحۀ دانش اختصاصی دارد.
                </p>
                <p className="hint">
                  راه بی‌خطر: اول از این صفحه شماره‌ها را جدا کنید (یا به فضای کاری دیگری ببرید) و
                  صفحه‌های دانش را در ویکی به جای دیگری منتقل کنید؛ بعد فضای کاری را حذف کنید.
                </p>
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                  <Link href="/knowledge" className="btn secondary">
                    منتقل‌کردن صفحه‌های دانش
                  </Link>
                </div>
                <p className="field-hint">
                  اگر با وجود این حذفش کنید، شماره‌هایش با دستور خودِ سازمان پاسخ می‌دهند و{" "}
                  {faNum(deleting.doc_count)} صفحۀ دانشش برای همهٔ شماره‌های سازمان باز می‌شود — یعنی
                  مطب و قیمت‌های آن را بقیه هم می‌خوانند. هیچ صفحه‌ای پاک نمی‌شود.
                </p>
              </>
            ) : (
              <p className="pair-lead">
                «{deleting.name}» حذف شود؟ شماره‌ای و صفحۀ دانش اختصاصی ندارد، پس چیزی مشترک نمی‌شود.
              </p>
            )}
          </div>
        ) : null}
      </Modal>
    </Shell>
  );
}

export default function WorkspacesPage() {
  return (
    <Suspense fallback={null}>
      <WorkspacesPageInner />
    </Suspense>
  );
}
