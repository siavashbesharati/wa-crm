"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import Shell from "@/components/Shell";
import { Button } from "@/components/ui/Button";
import { Modal } from "@/components/ui/Modal";
import { PageLoading } from "@/components/ui/Spinner";
import { MarkdownContent } from "@/components/ui/MarkdownContent";
import { IconEdit, IconPaperclip, IconPlus, IconWiki } from "@/components/ui/Icons";
import { api } from "@/lib/api";
import { useToast } from "@/components/ui/Toast";

type Doc = {
  id: string;
  title: string;
  source: string;
  created_at: string;
  chunk_count?: number;
  persona_id?: string;
};

type DocDetail = {
  id: string;
  title: string;
  source: string;
  created_at: string;
  content: string;
  chunk_count: number;
  persona_id?: string;
};

type Persona = { id: string; name: string };

type WebJob = {
  id: string;
  kind: "web" | "excel";
  url: string;
  filename: string;
  title: string;
  status: "pending" | "running" | "done" | "error";
  error: string;
  doc_id: string;
  chars: number;
  chunks: number;
  sync_enabled: boolean;
  interval_hours: number;
  last_synced_at: string;
  created_at: string;
  finished_at: string;
};

function faNum(n: number) {
  return n.toLocaleString("fa-IR");
}

function webStatusLabel(s: string) {
  if (s === "pending") return "در صف";
  if (s === "running") return "در حال استخراج…";
  if (s === "done") return "انجام شد";
  return "خطا";
}

function shortUrl(u: string) {
  try {
    const parsed = new URL(u);
    return parsed.host + (parsed.pathname === "/" ? "" : parsed.pathname);
  } catch {
    return u;
  }
}

function formatDate(iso: string) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleDateString("fa-IR", { year: "numeric", month: "long", day: "numeric" });
}

/** Wiki pages have no title field — the first line of the markdown is the title. */
function deriveTitle(markdown: string) {
  const firstLine =
    markdown
      .split(/\r?\n/)
      .map((line) => line.trim())
      .find(Boolean) || "";

  const cleaned = firstLine
    .replace(/^#{1,6}\s+/, "")
    .replace(/^>\s*/, "")
    .replace(/^[-+*]\s+/, "")
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/[*_`~]/g, "")
    .replace(/\s+/g, " ")
    .trim();

  if (!cleaned) return "صفحهٔ بدون عنوان";
  return cleaned.length > 80 ? `${cleaned.slice(0, 77).trimEnd()}…` : cleaned;
}

export default function WikiPage() {
  const [docs, setDocs] = useState<Doc[]>([]);
  const [loading, setLoading] = useState(true);
  const [query, setQuery] = useState("");
  const [activeId, setActiveId] = useState<string | null>(null);
  const [detail, setDetail] = useState<DocDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [editorOpen, setEditorOpen] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [personas, setPersonas] = useState<Persona[]>([]);
  const [personaPick, setPersonaPick] = useState("");
  const [tab, setTab] = useState<"write" | "preview">("write");
  const [saving, setSaving] = useState(false);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [webOpen, setWebOpen] = useState(false);
  const [webUrl, setWebUrl] = useState("");
  const [webJobs, setWebJobs] = useState<WebJob[]>([]);
  const [webSubmitting, setWebSubmitting] = useState(false);
  const [excelUploading, setExcelUploading] = useState(false);
  const excelInputRef = useRef<HTMLInputElement>(null);
  const webPrevStatuses = useRef<Record<string, string>>({});
  const toast = useToast();
  const requestSeq = useRef(0);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return docs;
    return docs.filter((d) => (d.title || "").toLowerCase().includes(q));
  }, [docs, query]);

  const canSave = draft.trim().length >= 10;

  async function openDoc(id: string) {
    const seq = ++requestSeq.current;
    setActiveId(id);
    setDetail(null);
    setDetailLoading(true);
    try {
      const d = await api<DocDetail>(`/ai/knowledge/${id}`);
      if (seq !== requestSeq.current) return;
      setDetail(d);
    } catch (e) {
      if (seq !== requestSeq.current) return;
      toast.push(e instanceof Error ? e.message : "خطا در بارگذاری صفحه", "err");
      setActiveId(null);
    } finally {
      if (seq === requestSeq.current) setDetailLoading(false);
    }
  }

  const personaNames = useMemo(
    () => Object.fromEntries(personas.map((p) => [p.id, p.name])),
    [personas]
  );

  useEffect(() => {
    // Reading the wiki must not depend on the persona list loading.
    void api<Persona[]>("/ai/personas")
      .then((rows) => setPersonas(rows || []))
      .catch(() => setPersonas([]));
  }, []);

  async function refreshDocs() {
    try {
      setDocs(await api<Doc[]>("/ai/knowledge"));
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا در بارگذاری فهرست", "err");
    }
  }

  async function fetchWebJobs() {
    try {
      const rows = await api<WebJob[]>("/ai/knowledge/import/jobs");
      const prev = webPrevStatuses.current;
      const becameDone = rows.some(
        (r) => prev[r.id] && prev[r.id] !== "done" && r.status === "done"
      );
      webPrevStatuses.current = Object.fromEntries(rows.map((r) => [r.id, r.status]));
      setWebJobs(rows);
      if (becameDone) await refreshDocs();
    } catch {
      // the job list is best-effort — the doc list errors are surfaced elsewhere
    }
  }

  useEffect(() => {
    if (!webOpen) return;
    void fetchWebJobs();
    const t = setInterval(() => void fetchWebJobs(), 3000);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [webOpen]);

  async function submitWeb() {
    const url = webUrl.trim();
    if (!url) return;
    setWebSubmitting(true);
    try {
      await api<{ ok: boolean; job_id: string }>("/ai/knowledge/import/web", {
        method: "POST",
        body: JSON.stringify({ url })
      });
      setWebUrl("");
      toast.push("به صف استخراج اضافه شد", "ok");
      await fetchWebJobs();
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا در ثبت آدرس", "err");
    } finally {
      setWebSubmitting(false);
    }
  }

  async function uploadExcel(file: File) {
    setExcelUploading(true);
    try {
      const form = new FormData();
      form.append("file", file);
      await api<{ ok: boolean; job_id: string }>("/ai/knowledge/import/excel", {
        method: "POST",
        body: form
      });
      toast.push("فایل به صف استخراج اضافه شد", "ok");
      await fetchWebJobs();
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا در آپلود فایل", "err");
    } finally {
      setExcelUploading(false);
      if (excelInputRef.current) excelInputRef.current.value = "";
    }
  }

  async function toggleSync(job: WebJob) {
    const next = !job.sync_enabled;
    try {
      await api(`/ai/knowledge/import/jobs/${job.id}`, {
        method: "PATCH",
        body: JSON.stringify({ sync_enabled: next })
      });
      toast.push(next ? "همگام‌سازی خودکار روشن شد" : "همگام‌سازی خودکار خاموش شد", "ok");
      await fetchWebJobs();
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا در تغییر تنظیمات", "err");
    }
  }

  async function changeInterval(job: WebJob, hours: number) {
    if (!Number.isFinite(hours) || hours < 1 || hours > 720) return;
    try {
      await api(`/ai/knowledge/import/jobs/${job.id}`, {
        method: "PATCH",
        body: JSON.stringify({ interval_hours: Math.round(hours) })
      });
      await fetchWebJobs();
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا در تغییر فاصله", "err");
    }
  }

  async function syncNow(job: WebJob) {
    try {
      await api(`/ai/knowledge/import/jobs/${job.id}/sync`, { method: "POST" });
      toast.push("به‌روزرسانی به صف اضافه شد", "ok");
      await fetchWebJobs();
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا در به‌روزرسانی", "err");
    }
  }

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const rows = await api<Doc[]>("/ai/knowledge");
        if (!alive) return;
        setDocs(rows);
        if (rows[0]) void openDoc(rows[0].id);
      } catch (e) {
        if (alive) toast.push(e instanceof Error ? e.message : "خطا", "err");
      } finally {
        if (alive) setLoading(false);
      }
    })();
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function startCreate() {
    setEditingId(null);
    setDraft("");
    setPersonaPick("");
    setTab("write");
    setEditorOpen(true);
  }

  function startEdit() {
    if (!detail) return;
    setEditingId(detail.id);
    setDraft(detail.content || "");
    setPersonaPick(detail.persona_id || "");
    setTab("write");
    setEditorOpen(true);
  }

  async function savePage() {
    const content = draft.trim();
    if (content.length < 10) {
      toast.push("متن صفحه باید حداقل ۱۰ کاراکتر باشد", "err");
      return;
    }
    const payload = { title: deriveTitle(content), content, persona_id: personaPick };
    setSaving(true);
    try {
      if (editingId) {
        const res = await api<{ ok: boolean; doc: DocDetail }>(`/ai/knowledge/${editingId}`, {
          method: "PUT",
          body: JSON.stringify(payload)
        });
        setDetail(res.doc);
        setEditorOpen(false);
        toast.push("تغییرات ذخیره شد", "ok");
        await refreshDocs();
      } else {
        const res = await api<{ ok: boolean; doc_id: string }>("/ai/knowledge", {
          method: "POST",
          body: JSON.stringify(payload)
        });
        setEditorOpen(false);
        setQuery("");
        toast.push("صفحه ساخته شد", "ok");
        await refreshDocs();
        if (res.doc_id) await openDoc(res.doc_id);
      }
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا در ذخیره صفحه", "err");
    } finally {
      setSaving(false);
    }
  }

  async function removeActive() {
    if (!detail) return;
    if (!window.confirm(`صفحهٔ «${detail.title}» حذف شود؟`)) return;
    const removedId = detail.id;
    setDeletingId(removedId);
    try {
      await api(`/ai/knowledge/${removedId}`, { method: "DELETE" });
      const remaining = docs.filter((d) => d.id !== removedId);
      setDocs(remaining);
      requestSeq.current += 1;
      setActiveId(null);
      setDetail(null);
      toast.push("صفحه حذف شد", "ok");
      if (remaining[0]) void openDoc(remaining[0].id);
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا در حذف", "err");
    } finally {
      setDeletingId(null);
    }
  }

  return (
    <Shell
      title="ویکی"
      sub="صفحات دانش سازمان، با Markdown"
      search={query}
      onSearch={setQuery}
      actions={
        <>
          <Button
            variant="secondary"
            onClick={() => {
              setWebUrl("");
              setWebOpen(true);
            }}
            aria-label="افزودن از وب یا اکسل"
          >
            <IconWiki size={13} />
            <span className="wiki-new-label">وب / اکسل</span>
          </Button>
          <Button onClick={startCreate} aria-label="صفحه جدید">
            <IconPlus size={13} />
            <span className="wiki-new-label">صفحه جدید</span>
          </Button>
        </>
      }
    >
      {loading ? (
        <PageLoading />
      ) : (
        <div className="wiki-page">
          <aside className="wiki-index" aria-label="صفحه‌های ویکی">
            <div className="wiki-index-head">
              <span>صفحه‌ها</span>
              <span className="wiki-index-count">
                {query.trim()
                  ? `${faNum(filtered.length)} از ${faNum(docs.length)}`
                  : faNum(docs.length)}
              </span>
            </div>
            <div className="wiki-index-list">
              {docs.length === 0 ? (
                <p className="wiki-index-empty">هنوز صفحه‌ای ندارید.</p>
              ) : filtered.length === 0 ? (
                <p className="wiki-index-empty">صفحه‌ای با این عنوان پیدا نشد.</p>
              ) : (
                filtered.map((d) => (
                  <button
                    key={d.id}
                    type="button"
                    className={`wiki-index-item${d.id === activeId ? " active" : ""}`}
                    onClick={() => void openDoc(d.id)}
                    aria-current={d.id === activeId ? "true" : undefined}
                  >
                    <span className="wiki-index-title">
                      <IconWiki size={12} />
                      <span>{d.title || "بدون عنوان"}</span>
                      {d.persona_id && personaNames[d.persona_id] ? (
                        <span className="wiki-persona-badge">{personaNames[d.persona_id]}</span>
                      ) : null}
                    </span>
                    <span className="wiki-index-date">{formatDate(d.created_at)}</span>
                  </button>
                ))
              )}
            </div>
            <div className="wiki-index-foot">
              <IconWiki size={11} />
              <span>دستیار AI از این صفحه‌ها استفاده می‌کند</span>
            </div>
          </aside>

          <section className="wiki-main" aria-live="polite">
            {detailLoading ? (
              <div className="wiki-pane">
                <PageLoading label="بارگذاری صفحه…" />
              </div>
            ) : detail ? (
              <article className="wiki-article">
                <header className="wiki-article-head">
                  <div className="wiki-article-title">
                    <h2>{detail.title}</h2>
                    <p className="wiki-article-meta">
                      <span>ایجاد: {formatDate(detail.created_at)}</span>
                      <span className="wiki-meta-dot" aria-hidden>
                        ·
                      </span>
                      <span>Markdown</span>
                      {detail.persona_id && personaNames[detail.persona_id] ? (
                        <>
                          <span className="wiki-meta-dot" aria-hidden>
                            ·
                          </span>
                          <span>
                            فقط برای «{personaNames[detail.persona_id]}» — شماره‌های دیگر این صفحه را
                            نمی‌خوانند
                          </span>
                        </>
                      ) : null}
                    </p>
                  </div>
                  <div className="wiki-article-actions">
                    <Button variant="secondary" size="sm" onClick={startEdit}>
                      <IconEdit size={12} />
                      ویرایش
                    </Button>
                    <Button
                      variant="ghost"
                      size="sm"
                      className="wiki-delete-btn"
                      loading={deletingId === detail.id}
                      disabled={!!deletingId}
                      onClick={() => void removeActive()}
                    >
                      حذف
                    </Button>
                  </div>
                </header>
                <div className="wiki-article-body">
                  <MarkdownContent text={detail.content} />
                </div>
                <footer className="wiki-footnote">
                  این صفحه بخشی از ویکی سازمان است و دستیار هوش مصنوعی می‌تواند از آن در پاسخ‌ها
                  استفاده کند.
                </footer>
              </article>
            ) : (
              <div className="wiki-empty">
                <IconWiki size={34} />
                <h3>{docs.length === 0 ? "ویکی شما خالی است" : "یک صفحه را انتخاب کنید"}</h3>
                <p>
                  {docs.length === 0
                    ? "اولین صفحه را بنویسید؛ عنوان از خط اول متن ساخته می‌شود."
                    : "از فهرست کنار، صفحه‌ای را برای خواندن یا ویرایش باز کنید."}
                </p>
                {docs.length === 0 ? (
                  <Button onClick={startCreate}>
                    <IconPlus size={13} />
                    اولین صفحه
                  </Button>
                ) : null}
              </div>
            )}
          </section>
        </div>
      )}

      <Modal
        open={webOpen}
        title="افزودن دانش از وب یا اکسل"
        onClose={() => {
          if (!webSubmitting && !excelUploading) setWebOpen(false);
        }}
        presentation="auto"
      >
        <div className="wiki-web">
          <div className="wiki-web-form">
            <input
              className="wiki-web-input"
              dir="ltr"
              type="url"
              placeholder="https://example.com/about"
              value={webUrl}
              onChange={(e) => setWebUrl(e.target.value)}
              aria-label="آدرس صفحه"
            />
            <Button
              loading={webSubmitting}
              disabled={!webUrl.trim()}
              onClick={() => void submitWeb()}
            >
              افزودن به صف
            </Button>
          </div>
          <div className="wiki-web-form">
            <input
              ref={excelInputRef}
              type="file"
              accept=".xlsx"
              hidden
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) void uploadExcel(f);
              }}
            />
            <Button
              variant="secondary"
              loading={excelUploading}
              onClick={() => excelInputRef.current?.click()}
            >
              <IconPaperclip size={13} />
              فایل اکسل (.xlsx)
            </Button>
            <span className="wiki-web-note">
              هر ردیف با عنوان ستون‌هایش یک خط دانش می‌شود؛ سطر اول باید عنوان ستون‌ها باشد.
            </span>
          </div>
          <p className="hint">
            صفحه در پس‌زمینه استخراج، به متن ساده تبدیل و به دانش سازمان اضافه می‌شود. برای
            سایت‌هایی که کامل با جاوااسکریپت رندر می‌شوند ممکن است متنی استخراج نشود.
          </p>
          <div className="wiki-web-jobs">
            {webJobs.length === 0 ? (
              <p className="hint">هنوز منبعی از وب یا اکسل اضافه نشده است.</p>
            ) : (
              webJobs.map((j) => (
                <div
                  key={j.id}
                  className={`wiki-web-job${j.status === "done" && j.doc_id ? " done-link" : ""}`}
                >
                  <span className="wiki-web-row">
                    <span
                      className="wiki-web-url"
                      dir={j.kind === "excel" ? "auto" : "ltr"}
                      role={j.status === "done" && j.doc_id ? "button" : undefined}
                      tabIndex={j.status === "done" && j.doc_id ? 0 : undefined}
                      onClick={() => {
                        if (j.status === "done" && j.doc_id) {
                          setWebOpen(false);
                          void openDoc(j.doc_id);
                        }
                      }}
                    >
                      {j.kind === "excel" ? j.filename : shortUrl(j.url)}
                    </span>
                    <span className={`wiki-web-status s-${j.status}`}>
                      {webStatusLabel(j.status)}
                    </span>
                  </span>
                  {j.status === "done" ? (
                    <span className="wiki-web-meta">
                      {j.title || j.url}
                      {" · "}
                      {faNum(j.chunks)} قطعه
                      {j.kind === "web" && j.sync_enabled && j.last_synced_at
                        ? " · آخرین به‌روزرسانی: " + formatDate(j.last_synced_at)
                        : ""}
                    </span>
                  ) : j.status === "error" ? (
                    <span className="wiki-web-meta">{j.error}</span>
                  ) : null}
                  {j.kind === "web" ? (
                    <span className="wiki-web-sync">
                      <button
                        type="button"
                        className={`wiki-web-sync-pill${j.sync_enabled ? " on" : ""}`}
                        onClick={() => void toggleSync(j)}
                        title={j.sync_enabled ? "خاموش‌کردن همگام‌سازی خودکار" : "روشن‌کردن همگام‌سازی خودکار"}
                      >
                        خودکار
                      </button>
                      {j.sync_enabled ? (
                        <label className="wiki-web-sync-interval">
                          هر
                          <input
                            type="number"
                            min={1}
                            max={720}
                            defaultValue={j.interval_hours}
                            key={`${j.id}-${j.interval_hours}`}
                            onBlur={(e) => void changeInterval(j, Number(e.target.value))}
                          />
                          ساعت
                        </label>
                      ) : null}
                      <button
                        type="button"
                        className="wiki-web-sync-now"
                        disabled={j.status === "pending" || j.status === "running"}
                        onClick={() => void syncNow(j)}
                        title="به‌روزرسانی الان"
                      >
                        ⟳
                      </button>
                    </span>
                  ) : null}
                </div>
              ))
            )}
          </div>
        </div>
      </Modal>

      <Modal
        open={editorOpen}
        title={editingId ? "ویرایش صفحه" : "صفحهٔ جدید"}
        onClose={() => {
          if (!saving) setEditorOpen(false);
        }}
        presentation="auto"
        panelClassName="wiki-editor-modal"
        footer={
          <>
            <Button
              variant="secondary"
              onClick={() => setEditorOpen(false)}
              disabled={saving}
            >
              انصراف
            </Button>
            <Button loading={saving} disabled={!canSave} onClick={() => void savePage()}>
              {editingId ? "ذخیره تغییرات" : "انتشار صفحه"}
            </Button>
          </>
        }
      >
        <div className="wiki-editor">
          <div className="wiki-editor-tabs" role="tablist" aria-label="حالت ویرایش">
            <button
              type="button"
              role="tab"
              aria-selected={tab === "write"}
              className={`wiki-editor-tab${tab === "write" ? " on" : ""}`}
              onClick={() => setTab("write")}
            >
              نوشتن
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === "preview"}
              className={`wiki-editor-tab${tab === "preview" ? " on" : ""}`}
              onClick={() => setTab("preview")}
            >
              پیش‌نمایش
            </button>
          </div>

          {tab === "write" ? (
            <textarea
              className="wiki-editor-input"
              dir="auto"
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              placeholder={"# عنوان صفحه\n\nمتن صفحه را با Markdown بنویسید…"}
              aria-label="متن صفحهٔ ویکی"
            />
          ) : (
            <div className="wiki-editor-preview">
              {draft.trim() ? (
                <MarkdownContent text={draft} />
              ) : (
                <p className="hint">هنوز چیزی نوشته نشده است.</p>
              )}
            </div>
          )}

          <label className="wiki-editor-persona">
            این صفحه را چه شماره‌هایی بخوانند؟
            <select
              value={personaPick}
              onChange={(e) => setPersonaPick(e.target.value)}
              dir="auto"
              disabled={saving}
            >
              <option value="">همه (مشترک)</option>
              {personas.map((p) => (
                <option key={p.id} value={p.id}>
                  فقط «{p.name}»
                </option>
              ))}
            </select>
          </label>

          <div className="wiki-editor-foot">
            <span className="wiki-editor-title-hint">
              عنوان از خط اول ساخته می‌شود: <strong>{deriveTitle(draft)}</strong>
            </span>
            <span className={`wiki-editor-count${canSave ? "" : " short"}`}>
              {faNum(draft.trim().length)} کاراکتر
            </span>
          </div>
        </div>
      </Modal>
    </Shell>
  );
}
