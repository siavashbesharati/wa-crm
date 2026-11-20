"use client";

import { useEffect, useMemo, useState } from "react";
import Shell from "@/components/Shell";
import { Button } from "@/components/ui/Button";
import { Badge, Card, EmptyState } from "@/components/ui/Card";
import { Modal } from "@/components/ui/Modal";
import { ActionSheet } from "@/components/ui/ActionSheet";
import { Switch } from "@/components/ui/Switch";
import { PageLoading } from "@/components/ui/Spinner";
import { SearchSelect } from "@/components/ui/SearchSelect";
import { IconPlus } from "@/components/ui/Icons";
import { STAGES, TAG_LABELS_FA, tagLabel } from "@/components/crm/shared";
import { CampaignReportModal } from "@/components/campaigns/CampaignReportModal";
import { api, type CampaignReport } from "@/lib/api";
import { useMutation } from "@/lib/useApi";
import { useToast } from "@/components/ui/Toast";

type Account = {
  id: string;
  label?: string;
  channel?: string;
  phone?: string;
};

type Campaign = {
  id: string;
  name: string;
  status: string;
  segment: {
    tags?: string[];
    stages?: string[];
    min_score?: number;
    include_groups?: boolean;
  };
  message_template: string;
  channel_account_id: string | null;
  sends_total: number;
  sends_queued: number;
  sends_sent: number;
  sends_failed: number;
  sends_skipped: number;
  audience_count?: number;
};

const STATUS_FA: Record<string, string> = {
  draft: "پیش‌نویس",
  running: "در حال ارسال",
  paused: "متوقف",
  done: "تمام‌شده",
  completed: "تمام‌شده",
  queued: "در صف"
};

type StatusGroup = "running" | "draft" | "paused" | "done" | "other";

function statusGroup(status: string): StatusGroup {
  if (status === "running" || status === "queued") return "running";
  if (status === "draft") return "draft";
  if (status === "paused") return "paused";
  if (status === "done" || status === "completed") return "done";
  return "other";
}

const STATUS_TONE: Record<StatusGroup, "default" | "accent" | "success" | "danger"> = {
  draft: "default",
  running: "accent",
  paused: "danger",
  done: "success",
  other: "default"
};

type FilterId = "all" | Exclude<StatusGroup, "other">;

const FILTERS: { id: FilterId; label: string }[] = [
  { id: "all", label: "همه" },
  { id: "running", label: "در حال ارسال" },
  { id: "draft", label: "پیش‌نویس" },
  { id: "paused", label: "متوقف" },
  { id: "done", label: "تمام‌شده" }
];

const TAG_KEYS = Object.keys(TAG_LABELS_FA).filter((k) => k !== "handoff");

function faNum(n: number) {
  return n.toLocaleString("fa-IR");
}

export default function CampaignsPage() {
  const [rows, setRows] = useState<Campaign[]>([]);
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [loading, setLoading] = useState(true);
  const [name, setName] = useState("");
  const [message, setMessage] = useState("");
  const [accountId, setAccountId] = useState("");
  const [tags, setTags] = useState<string[]>([]);
  const [stages, setStages] = useState<string[]>([]);
  const [minScore, setMinScore] = useState(0);
  const [includeGroups, setIncludeGroups] = useState(false);
  const [reportCampaignId, setReportCampaignId] = useState<string | null>(null);
  const [report, setReport] = useState<CampaignReport | null>(null);
  const [reportLoading, setReportLoading] = useState(false);
  const [previewCount, setPreviewCount] = useState<number | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [menuCampaign, setMenuCampaign] = useState<Campaign | null>(null);
  const [statusFilter, setStatusFilter] = useState<FilterId>("all");
  const [query, setQuery] = useState("");
  const { busy, run } = useMutation();
  const toast = useToast();

  async function load() {
    setLoading(true);
    try {
      const [camps, accs] = await Promise.all([
        api<Campaign[]>("/campaigns"),
        api<Account[]>("/channels/accounts").catch(() => [] as Account[])
      ]);
      setRows(camps);
      setAccounts(accs);
      if (!accountId && accs[0]?.id) setAccountId(accs[0].id);
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Keep progress alive while campaigns are sending — survives route leave/return via API
  const needsPoll = rows.some(
    (c) =>
      c.status === "running" ||
      c.status === "queued" ||
      c.sends_queued > 0
  );
  useEffect(() => {
    if (!needsPoll) return;
    const id = window.setInterval(() => {
      void api<Campaign[]>("/campaigns")
        .then((camps) => setRows(camps))
        .catch(() => undefined);
    }, 2500);
    return () => window.clearInterval(id);
  }, [needsPoll]);

  const accountLabel = useMemo(() => {
    const map: Record<string, string> = {};
    for (const a of accounts) {
      map[a.id] = a.label || a.phone || a.channel || a.id.slice(0, 8);
    }
    return map;
  }, [accounts]);

  const counts = useMemo(() => {
    const base: Record<FilterId, number> = {
      all: rows.length,
      running: 0,
      draft: 0,
      paused: 0,
      done: 0
    };
    for (const r of rows) {
      const g = statusGroup(r.status);
      if (g !== "other") base[g] += 1;
    }
    return base;
  }, [rows]);

  const overview = useMemo(() => {
    let audience = 0;
    let sent = 0;
    for (const r of rows) {
      audience += r.audience_count ?? 0;
      sent += r.sends_sent ?? 0;
    }
    return { audience, sent };
  }, [rows]);

  const anyActive = useMemo(
    () => rows.some((x) => x.status === "running" || x.status === "queued"),
    [rows]
  );

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return rows.filter((c) => {
      if (statusFilter !== "all" && statusGroup(c.status) !== statusFilter) return false;
      if (!q) return true;
      const haystack = [
        c.name,
        c.message_template,
        accountLabel[c.channel_account_id || ""] || "",
        ...(c.segment.tags || []),
        ...(c.segment.stages || [])
      ]
        .join(" ")
        .toLowerCase();
      return haystack.includes(q);
    });
  }, [rows, statusFilter, query, accountLabel]);

  function toggleTag(key: string) {
    setTags((cur) => (cur.includes(key) ? cur.filter((t) => t !== key) : [...cur, key]));
  }

  function toggleStage(stage: string) {
    setStages((cur) => (cur.includes(stage) ? cur.filter((s) => s !== stage) : [...cur, stage]));
  }

  function resetForm() {
    setName("");
    setMessage("");
    setTags([]);
    setStages([]);
    setMinScore(0);
    setPreviewCount(null);
  }

  async function create() {
    if (!name.trim() || !message.trim()) {
      toast.push("نام و متن پیام لازم است", "err");
      return;
    }
    if (!accountId) {
      toast.push("اکانت کانال را انتخاب کنید", "err");
      return;
    }
    const ok = await run(
      () =>
        api("/campaigns", {
          method: "POST",
          body: JSON.stringify({
            name: name.trim(),
            message_template: message.trim(),
            channel_account_id: accountId,
            segment: {
              tags,
              stages,
              min_score: minScore,
              include_groups: includeGroups
            }
          })
        }),
      { success: "کمپین ساخته شد" }
    );
    if (ok) {
      resetForm();
      setCreateOpen(false);
      await load();
    }
  }

  async function start(id: string) {
    const ok = await run(
      () => api(`/campaigns/${id}/start`, { method: "POST" }),
      { success: "ارسال کمپین شروع شد" }
    );
    if (ok) await load();
  }

  async function pause(id: string) {
    const ok = await run(
      () => api(`/campaigns/${id}/pause`, { method: "POST" }),
      { success: "کمپین متوقف شد" }
    );
    if (ok) await load();
  }

  async function remove(id: string) {
    const ok = await run(
      () => api(`/campaigns/${id}`, { method: "DELETE" }),
      { success: "کمپین حذف شد" }
    );
    if (ok) await load();
  }

  async function openReport(id: string) {
    setReportCampaignId(id);
    setReport(null);
    setReportLoading(true);
    try {
      const data = await api<CampaignReport>(`/campaigns/${id}/report`);
      setReport(data);
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا در دریافت گزارش", "err");
    } finally {
      setReportLoading(false);
    }
  }

  function closeReport() {
    setReportCampaignId(null);
    setReport(null);
  }

  async function previewExisting(id: string) {
    const prev = await run(
      () => api<{ count: number }>(`/campaigns/${id}/preview`, { method: "POST" }),
      { silent: true }
    );
    if (prev) {
      toast.push(`${prev.count} مخاطب مطابق فیلتر`, "ok");
      await load();
    }
  }

  async function previewDraft() {
    if (!name.trim() || !message.trim() || !accountId) {
      toast.push("نام، اکانت کانال و متن پیام را کامل کنید", "err");
      return;
    }
    try {
      const created = await api<Campaign>("/campaigns", {
        method: "POST",
        body: JSON.stringify({
          name: name.trim(),
          message_template: message.trim(),
          channel_account_id: accountId,
          segment: { tags, stages, min_score: minScore, include_groups: includeGroups }
        })
      });
      const prev = await api<{ count: number }>(`/campaigns/${created.id}/preview`, {
        method: "POST"
      });
      setPreviewCount(prev.count);
      resetForm();
      setCreateOpen(false);
      await load();
      toast.push(`پیش‌نویس ساخته شد · ${prev.count} مخاطب مطابق فیلتر`, "ok");
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    }
  }

  const createForm = (
    <div className="campaign-form">
      <section className="campaign-form-section">
        <div className="campaign-form-head">
          <span className="campaign-form-step" aria-hidden>
            ۱
          </span>
          <div className="campaign-form-head-copy">
            <h4>اطلاعات کمپین</h4>
            <p>نام کمپین و کانالی که پیام‌ها از آن ارسال می‌شوند.</p>
          </div>
        </div>
        <div className="form-grid" style={{ gap: 12 }}>
          <label className="full">
            نام کمپین
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="مثلاً پیگیری قصد خرید بالا"
            />
          </label>
          <label className="full">
            اکانت کانال
            <SearchSelect
              value={accountId}
              onChange={setAccountId}
              placeholder="انتخاب کنید"
              ariaLabel="اکانت کانال"
            >
              <option value="">انتخاب کنید</option>
              {accounts.map((a) => (
                <option key={a.id} value={a.id}>
                  {accountLabel[a.id]}
                </option>
              ))}
            </SearchSelect>
          </label>
        </div>
      </section>

      <section className="campaign-form-section">
        <div className="campaign-form-head">
          <span className="campaign-form-step" aria-hidden>
            ۲
          </span>
          <div className="campaign-form-head-copy">
            <h4>مخاطبین هدف</h4>
            <p>هیچ فیلتری انتخاب نکنید تا همهٔ مخاطبین در کمپین قرار بگیرند.</p>
          </div>
        </div>
        <div className="campaign-form-field">
          <strong>برچسب‌ها</strong>
          <span className="hint">انتخاب چند برچسب = حداقل یکی از آن‌ها</span>
          <div className="ai-stage-chips">
            {TAG_KEYS.map((key) => (
              <button
                key={key}
                type="button"
                className={`ai-stage-chip${tags.includes(key) ? " active" : ""}`}
                onClick={() => toggleTag(key)}
              >
                {tagLabel(key)}
              </button>
            ))}
          </div>
        </div>
        <div className="campaign-form-field">
          <strong>مراحل</strong>
          <span className="hint">خالی = همهٔ مراحل</span>
          <div className="ai-stage-chips">
            {STAGES.map((stage) => (
              <button
                key={stage}
                type="button"
                className={`ai-stage-chip${stages.includes(stage) ? " active" : ""}`}
                onClick={() => toggleStage(stage)}
              >
                {stage}
              </button>
            ))}
          </div>
        </div>
        <div className="campaigns-actions-row">
          <label className="campaigns-actions-field">
            حداقل امتیاز AI
            <input
              type="number"
              min={0}
              max={100}
              value={minScore}
              onChange={(e) => setMinScore(Number(e.target.value) || 0)}
            />
          </label>
          <Switch
            className="campaigns-actions-switch"
            label="شامل گروه‌ها"
            checked={includeGroups}
            onChange={setIncludeGroups}
          />
        </div>
      </section>

      <section className="campaign-form-section">
        <div className="campaign-form-head">
          <span className="campaign-form-step" aria-hidden>
            ۳
          </span>
          <div className="campaign-form-head-copy">
            <h4>متن پیام</h4>
            <p>
              جای‌نگهدارها: {"{{name}}"} نام مخاطب و {"{{phone}}"} شمارهٔ او را جایگزین
              می‌کند.
            </p>
          </div>
        </div>
        <div className="form-grid">
          <label className="full">
            <textarea
              rows={5}
              value={message}
              onChange={(e) => setMessage(e.target.value)}
              placeholder="سلام {{name}}، …"
            />
          </label>
        </div>
      </section>
    </div>
  );

  return (
    <Shell
      title="کمپین‌ها"
      sub="ساخت، ارسال و پیگیری پیام گروهی به مخاطبین هدف"
      search={query}
      onSearch={setQuery}
      actions={
        <Button size="sm" onClick={() => setCreateOpen(true)} aria-label="کمپین جدید">
          <IconPlus size={18} />
          <span className="campaign-new-label">جدید</span>
        </Button>
      }
    >
      {loading ? (
        <PageLoading />
      ) : (
        <div className="campaigns-page">
          <div className="campaigns-overview">
            <div className="campaign-kpi">
              <span>کمپین‌ها</span>
              <strong>{faNum(rows.length)}</strong>
            </div>
            <div className="campaign-kpi accent">
              <span>در حال ارسال</span>
              <strong>{faNum(counts.running)}</strong>
            </div>
            <div className="campaign-kpi">
              <span>مخاطب هدف</span>
              <strong>{faNum(overview.audience)}</strong>
            </div>
            <div className="campaign-kpi success">
              <span>ارسال موفق</span>
              <strong>{faNum(overview.sent)}</strong>
            </div>
          </div>

          <div className="campaigns-toolbar">
            <div className="campaigns-filter" role="tablist" aria-label="فیلتر وضعیت">
              {FILTERS.map((f) => (
                <button
                  key={f.id}
                  type="button"
                  role="tab"
                  aria-selected={statusFilter === f.id}
                  className={`campaigns-filter-chip${statusFilter === f.id ? " active" : ""}`}
                  onClick={() => setStatusFilter(f.id)}
                >
                  {f.label}
                  <span className="count">{faNum(counts[f.id])}</span>
                </button>
              ))}
            </div>
            <span className="campaigns-result-count">
              {faNum(filtered.length)} از {faNum(rows.length)} کمپین
            </span>
          </div>

          {rows.length === 0 ? (
            <Card>
              <EmptyState
                title="هنوز کمپینی نساخته‌اید"
                text="با یک کمپین پیگیری شروع کنید؛ مخاطبین را با برچسب، مرحله و امتیاز AI محدود کنید."
                action={
                  <Button onClick={() => setCreateOpen(true)}>
                    <IconPlus size={18} />
                    کمپین جدید
                  </Button>
                }
              />
            </Card>
          ) : filtered.length === 0 ? (
            <Card>
              <EmptyState
                title="کمپینی با این فیلتر پیدا نشد"
                text="فیلتر یا عبارت جستجو را تغییر دهید."
                action={
                  <Button
                    variant="secondary"
                    onClick={() => {
                      setStatusFilter("all");
                      setQuery("");
                    }}
                  >
                    پاک کردن فیلترها
                  </Button>
                }
              />
            </Card>
          ) : (
            <div className="campaign-list">
              {filtered.map((c) => {
                const group = statusGroup(c.status);
                const audience = c.audience_count ?? 0;
                const total = Math.max(c.sends_total, 0);
                const done = c.sends_sent + c.sends_failed + c.sends_skipped;
                const pct = total > 0 ? Math.min(100, Math.round((done / total) * 100)) : 0;
                const showProgress = total > 0 || group === "running";
                const canStart =
                  (group === "draft" || group === "paused" || group === "done") &&
                  audience > 0 &&
                  !anyActive;
                const hasSegment =
                  (c.segment.tags || []).length > 0 ||
                  (c.segment.stages || []).length > 0 ||
                  (c.segment.min_score || 0) > 0 ||
                  !!c.segment.include_groups;
                return (
                  <article
                    key={c.id}
                    className={`campaign-card${group === "running" ? " is-active" : ""}`}
                  >
                    <div className="campaign-card-head">
                      <div className="campaign-card-head-main">
                        <h3 className="campaign-card-title">{c.name}</h3>
                        <span className="campaign-card-account">
                          <i className="fa-solid fa-satellite-dish" aria-hidden />
                          {accountLabel[c.channel_account_id || ""] || "بدون اکانت"}
                        </span>
                      </div>
                      <div className="campaign-card-head-trail">
                        <Badge tone={STATUS_TONE[group]}>
                          {STATUS_FA[c.status] || STATUS_FA[group] || c.status}
                        </Badge>
                        <Button
                          className="campaign-more-btn"
                          variant="secondary"
                          size="sm"
                          aria-label="عملیات کمپین"
                          onClick={() => setMenuCampaign(c)}
                        >
                          ⋯
                        </Button>
                      </div>
                    </div>

                    <div className="campaign-metrics">
                      <div className="campaign-metric">
                        <span>مخاطب هدف</span>
                        <strong>{faNum(audience)}</strong>
                      </div>
                      {total > 0 ? (
                        <>
                          <div className="campaign-metric">
                            <span>موفق</span>
                            <strong>{faNum(c.sends_sent)}</strong>
                          </div>
                          <div className="campaign-metric">
                            <span>در صف</span>
                            <strong>{faNum(c.sends_queued)}</strong>
                          </div>
                          <div className="campaign-metric">
                            <span>ناموفق</span>
                            <strong className={c.sends_failed > 0 ? "is-bad" : undefined}>
                              {faNum(c.sends_failed)}
                            </strong>
                          </div>
                        </>
                      ) : (
                        <div className="campaign-metric wide">
                          <span>وضعیت ارسال</span>
                          <strong className="is-muted">
                            {group === "running" ? "در حال آماده‌سازی" : "هنوز شروع نشده"}
                          </strong>
                        </div>
                      )}
                    </div>

                    {showProgress ? (
                      <div
                        className="campaign-progress"
                        role="progressbar"
                        aria-valuenow={pct}
                        aria-valuemin={0}
                        aria-valuemax={100}
                        aria-label={`پیشرفت ارسال ${pct} درصد`}
                      >
                        <div className="campaign-progress-track">
                          <div
                            className={`campaign-progress-fill${
                              c.sends_failed > 0 ? " has-fail" : ""
                            }${group === "done" ? " done" : ""}`}
                            style={{ width: `${pct}%` }}
                          />
                        </div>
                        <div className="campaign-progress-legend">
                          <span>
                            {faNum(done)} از {total > 0 ? faNum(total) : "—"}
                            {c.sends_skipped > 0 ? ` · رد‌شده ${faNum(c.sends_skipped)}` : ""}
                          </span>
                          <span>{faNum(pct)}٪</span>
                        </div>
                      </div>
                    ) : null}

                    <div className="campaign-segment">
                      <span className="campaign-segment-label">سگمنت</span>
                      <div className="campaign-card-tags">
                        {(c.segment.tags || []).map((t) => (
                          <span key={t} className="campaign-chip">
                            {tagLabel(t)}
                          </span>
                        ))}
                        {(c.segment.stages || []).map((s) => (
                          <span key={s} className="campaign-chip stage">
                            {s}
                          </span>
                        ))}
                        {(c.segment.min_score || 0) > 0 ? (
                          <span className="campaign-chip">امتیاز ≥ {c.segment.min_score}</span>
                        ) : null}
                        {c.segment.include_groups ? (
                          <span className="campaign-chip">شامل گروه</span>
                        ) : null}
                        {!hasSegment ? (
                          <span className="campaign-chip muted">همهٔ مخاطبین</span>
                        ) : null}
                      </div>
                    </div>

                    <p className="campaign-card-msg" dir="auto" title={c.message_template}>
                      {c.message_template}
                    </p>

                    <div className="campaign-card-actions campaign-card-actions-desktop">
                      <div className="campaign-actions-main">
                        {group === "draft" || group === "paused" || group === "done" ? (
                          <Button
                            className="campaign-action-btn"
                            size="sm"
                            loading={busy}
                            disabled={!canStart}
                            title={
                              anyActive
                                ? "تا پایان کمپین در حال اجرا صبر کنید"
                                : audience === 0
                                  ? "مخاطبی نیست؛ ابتدا شمارش مخاطب را اجرا کنید"
                                  : undefined
                            }
                            onClick={() => void start(c.id)}
                          >
                            <i className="fa-solid fa-play" aria-hidden />
                            شروع ارسال
                          </Button>
                        ) : null}
                        {group === "running" && c.status === "running" ? (
                          <Button
                            className="campaign-action-btn"
                            size="sm"
                            variant="secondary"
                            loading={busy}
                            onClick={() => void pause(c.id)}
                          >
                            <i className="fa-solid fa-pause" aria-hidden />
                            توقف
                          </Button>
                        ) : null}
                        <Button
                          className="campaign-action-btn"
                          size="sm"
                          variant="secondary"
                          loading={busy}
                          onClick={() => void previewExisting(c.id)}
                        >
                          <i className="fa-solid fa-users" aria-hidden />
                          شمارش مخاطب
                        </Button>
                        <Button
                          className="campaign-action-btn"
                          size="sm"
                          variant="secondary"
                          loading={reportLoading}
                          onClick={() => void openReport(c.id)}
                        >
                          <i className="fa-solid fa-chart-simple" aria-hidden />
                          گزارش
                        </Button>
                      </div>
                      <Button
                        className="campaign-delete-btn"
                        size="sm"
                        variant="ghost"
                        loading={busy}
                        onClick={() => void remove(c.id)}
                      >
                        <i className="fa-solid fa-trash-can" aria-hidden />
                        حذف
                      </Button>
                    </div>
                  </article>
                );
              })}
            </div>
          )}
        </div>
      )}

      <Modal
        open={createOpen}
        title="کمپین جدید"
        onClose={() => setCreateOpen(false)}
        presentation="auto"
        footer={
          <>
            <Button loading={busy} onClick={() => void create()}>
              ذخیره پیش‌نویس
            </Button>
            <Button variant="secondary" loading={busy} onClick={() => void previewDraft()}>
              ذخیره و شمارش مخاطب
              {previewCount != null ? ` (${faNum(previewCount)})` : ""}
            </Button>
            <Button variant="ghost" onClick={() => setCreateOpen(false)}>
              انصراف
            </Button>
          </>
        }
      >
        {createForm}
      </Modal>

      <ActionSheet
        open={!!menuCampaign}
        title={menuCampaign?.name}
        onClose={() => setMenuCampaign(null)}
        items={
          menuCampaign
            ? [
                ...(statusGroup(menuCampaign.status) === "draft" ||
                statusGroup(menuCampaign.status) === "paused" ||
                statusGroup(menuCampaign.status) === "done"
                  ? [
                      {
                        id: "start",
                        label: "شروع ارسال",
                        tone: "accent" as const,
                        disabled:
                          busy ||
                          (menuCampaign.audience_count ?? 0) <= 0 ||
                          rows.some((x) => x.status === "running" || x.status === "queued"),
                        onSelect: () => void start(menuCampaign.id)
                      }
                    ]
                  : []),
                ...(menuCampaign.status === "running"
                  ? [
                      {
                        id: "pause",
                        label: "توقف",
                        onSelect: () => void pause(menuCampaign.id)
                      }
                    ]
                  : []),
                {
                  id: "preview",
                  label: "شمارش مخاطب",
                  onSelect: () => void previewExisting(menuCampaign.id)
                },
                {
                  id: "report",
                  label: "گزارش",
                  onSelect: () => void openReport(menuCampaign.id)
                },
                {
                  id: "delete",
                  label: "حذف",
                  tone: "danger" as const,
                  onSelect: () => void remove(menuCampaign.id)
                }
              ]
            : []
        }
      />

      <CampaignReportModal
        open={reportCampaignId !== null}
        onClose={closeReport}
        report={report}
        loading={reportLoading}
      />
    </Shell>
  );
}
