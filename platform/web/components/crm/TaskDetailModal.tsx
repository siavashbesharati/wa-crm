"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Card";
import { Modal } from "@/components/ui/Modal";
import { PersianDateField } from "@/components/ui/PersianDateField";
import { MentionText, MentionTextarea, type MentionPerson } from "@/components/ui/MentionTextarea";
import { SearchSelect } from "@/components/ui/SearchSelect";
import { api, downloadFile, mediaUrl } from "@/lib/api";
import { loadOrgMe } from "@/lib/me-cache";
import { useMutation } from "@/lib/useApi";
import { formatJalali } from "@/lib/jalali";
import {
  PRIORITY_LABELS,
  TASK_HISTORY_LABELS,
  TASK_STATUSES,
  TASK_STATUS_LABELS,
  isSetupChannelTask,
  initials,
  leadDisplayName,
  leadPhone,
  MemberAvatar,
  memberLabel,
  priorityLabel,
  taskKey,
  type CrmSprint,
  type CrmTask,
  type CrmTaskDetail,
  type Lead,
  type Member,
  type TaskAttachment
} from "./shared";
import { PriorityChip, TagInput, formatBytes } from "./workItems";

type Props = {
  open: boolean;
  task: CrmTask | null;
  members: Member[];
  leads: Lead[];
  onClose: () => void;
  onChanged: () => void | Promise<void>;
};

const MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024;

type TabKey = "details" | "discussion" | "attachments" | "history";

const TAB_LABELS: Record<TabKey, string> = {
  details: "جزئیات",
  discussion: "بحث",
  attachments: "پیوست‌ها",
  history: "تاریخچه"
};

function toDateInput(iso: string | null | undefined) {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return iso.slice(0, 10);
}

function fileIcon(mime: string) {
  const value = (mime || "").toLowerCase();
  if (value.startsWith("image/")) return "fa-file-image";
  if (value.includes("pdf")) return "fa-file-pdf";
  if (value.includes("sheet") || value.includes("excel") || value.includes("csv"))
    return "fa-file-excel";
  if (value.includes("word") || value.includes("document")) return "fa-file-word";
  if (value.includes("zip") || value.includes("compressed")) return "fa-file-zipper";
  return "fa-file";
}

export function TaskDetailModal({
  open,
  task,
  members,
  leads,
  onClose,
  onChanged
}: Props) {
  const [activeId, setActiveId] = useState(task?.id || "");
  const [detail, setDetail] = useState<CrmTaskDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [tab, setTab] = useState<TabKey>("details");
  const [title, setTitle] = useState("");
  const [message, setMessage] = useState("");
  const [acceptance, setAcceptance] = useState("");
  const [assigneeId, setAssigneeId] = useState("");
  const [leadId, setLeadId] = useState("");
  const [sprintId, setSprintId] = useState("");
  const [parentId, setParentId] = useState("");
  const [dueAt, setDueAt] = useState("");
  const [startAt, setStartAt] = useState("");
  const [status, setStatus] = useState("open");
  const [priority, setPriority] = useState(2);
  const [storyPoints, setStoryPoints] = useState("");
  const [remainingWork, setRemainingWork] = useState("");
  const [tags, setTags] = useState<string[]>([]);
  const [commentDraft, setCommentDraft] = useState("");
  const [postingComment, setPostingComment] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [downloadingId, setDownloadingId] = useState<string | null>(null);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [canDelete, setCanDelete] = useState(false);
  const [sprints, setSprints] = useState<CrmSprint[]>([]);
  const [allTasks, setAllTasks] = useState<CrmTask[]>([]);
  const [memberOptions, setMemberOptions] = useState<Member[]>(members);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const { busy, run } = useMutation();

  useEffect(() => {
    if (!open) return;
    setActiveId(task?.id || "");
    setTab("details");
    setDeleteOpen(false);
    setCommentDraft("");
  }, [open, task?.id]);

  useEffect(() => {
    if (!open) return;
    let alive = true;
    loadOrgMe()
      .then((me) => {
        if (alive) setCanDelete(me.role === "owner" || me.role === "admin");
      })
      .catch(() => {
        /* non-blocking */
      });
    return () => {
      alive = false;
    };
  }, [open]);

  const loadDetail = useCallback(async (id: string) => {
    if (!id) return;
    setLoading(true);
    try {
      const data = await api<CrmTaskDetail>(`/tasks/${id}`);
      setDetail(data);
      setTitle(data.title || "");
      setMessage(data.message || "");
      setAcceptance(data.acceptance || "");
      setAssigneeId(data.assignee_id || "");
      setLeadId(data.lead_id || "");
      setSprintId(data.sprint_id || "");
      setParentId(data.parent_id || "");
      setDueAt(toDateInput(data.due_at));
      setStartAt(toDateInput(data.start_at));
      setStatus(data.status || "open");
      setPriority(data.priority || 2);
      setStoryPoints(
        data.story_points === null || data.story_points === undefined
          ? ""
          : String(data.story_points)
      );
      setRemainingWork(
        data.remaining_work === null || data.remaining_work === undefined
          ? ""
          : String(data.remaining_work)
      );
      setTags(data.tags || []);
    } catch (e) {
      void e;
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!open || !activeId) return;
    void loadDetail(activeId);
  }, [open, activeId, loadDetail]);

  useEffect(() => {
    setMemberOptions(members);
  }, [members]);

  useEffect(() => {
    if (!open) return;
    let alive = true;
    (async () => {
      try {
        const [sprintList, tasks, memberList] = await Promise.all([
          api<CrmSprint[]>("/sprints"),
          api<CrmTask[]>("/tasks"),
          api<Member[]>("/orgs/members")
        ]);
        if (!alive) return;
        setSprints(sprintList);
        setAllTasks(tasks);
        // Refresh so teammate display-name changes show up without a page reload.
        setMemberOptions(memberList);
      } catch {
        /* non-blocking */
      }
    })();
    return () => {
      alive = false;
    };
  }, [open]);

  const memberById = useMemo(() => {
    const map = new Map<string, Member>();
    for (const m of memberOptions) map.set(m.user_id, m);
    return map;
  }, [memberOptions]);

  const mentionPeople = useMemo<MentionPerson[]>(
    () =>
      memberOptions.map((m) => ({
        id: m.user_id,
        label: memberLabel(m) || m.phone,
        hint: m.display_name ? m.phone : ""
      })),
    [memberOptions]
  );

  const taskById = useMemo(() => {
    const map = new Map<string, CrmTask>();
    for (const t of allTasks) map.set(t.id, t);
    return map;
  }, [allTasks]);

  function memberMeta(value: string) {
    const m = memberById.get(value);
    if (!m) return undefined;
    return {
      avatar: mediaUrl(m.avatar_url) || undefined,
      initial: initials(memberLabel(m)),
      hint: m.phone
    };
  }

  function leadMeta(value: string) {
    const lead = leads.find((item) => item.id === value);
    if (!lead) return undefined;
    return {
      avatar: mediaUrl(lead.avatar_url) || undefined,
      initial: initials(leadDisplayName(lead)),
      hint: leadPhone(lead)
    };
  }

  const current = detail || task;
  const canAct = status === "open" || status === "in_progress";
  const parentOptions = allTasks.filter((t) => t.id !== activeId);
  const children = detail?.children || [];

  function actorName(id: string | null | undefined) {
    if (!id) return "سیستم";
    const m = memberById.get(id);
    return m ? memberLabel(m) || "کاربر" : "کاربر";
  }

  function historyValue(field: string, value: string) {
    if (!value) return "—";
    if (field === "status") return TASK_STATUS_LABELS[value] || value;
    if (field === "assignee") return actorName(value);
    if (field === "parent") return taskById.get(value)?.title || value;
    if (field === "sprint") return sprints.find((s) => s.id === value)?.title || value;
    if (field === "due_at" || field === "start_at") return formatJalali(value);
    if (field === "priority") return priorityLabel(Number(value));
    return value;
  }

  async function refreshAll() {
    await onChanged();
    if (activeId) await loadDetail(activeId);
  }

  async function save() {
    if (!title.trim() || !current) return;
    const ok = await run(
      () =>
        api(`/tasks/${current.id}`, {
          method: "PATCH",
          body: JSON.stringify({
            title: title.trim(),
            message,
            acceptance,
            assignee_id: assigneeId || null,
            lead_id: leadId || null,
            sprint_id: sprintId || null,
            parent_id: parentId || null,
            due_at: dueAt || null,
            start_at: startAt || null,
            status,
            priority,
            story_points: storyPoints ? Number(storyPoints) : null,
            remaining_work: remainingWork ? Number(remainingWork) : null,
            tags
          })
        }),
      { success: "وظیفه به‌روز شد" }
    );
    if (ok) await refreshAll();
  }

  async function markDone() {
    if (!current) return;
    const ok = await run(
      () => api(`/tasks/${current.id}/done`, { method: "POST" }),
      { success: "وظیفه انجام شد" }
    );
    if (ok) {
      await onChanged();
      onClose();
    }
  }

  async function markCancel() {
    if (!current) return;
    const ok = await run(
      () => api(`/tasks/${current.id}/cancel`, { method: "POST" }),
      { success: "وظیفه لغو شد" }
    );
    if (ok) {
      await onChanged();
      onClose();
    }
  }

  async function removeTask() {
    if (!current) return;
    const ok = await run(
      () => api(`/tasks/${current.id}`, { method: "DELETE" }),
      { success: "وظیفه حذف شد" }
    );
    if (ok) {
      setDeleteOpen(false);
      await onChanged();
      onClose();
    }
  }

  async function postComment() {
    if (!current || !commentDraft.trim()) return;
    setPostingComment(true);
    try {
      await api(`/tasks/${current.id}/comments`, {
        method: "POST",
        body: JSON.stringify({ body: commentDraft.trim() })
      });
      setCommentDraft("");
      await refreshAll();
    } catch (e) {
      void e;
    } finally {
      setPostingComment(false);
    }
  }

  async function deleteComment(commentId: string) {
    if (!current) return;
    try {
      await api(`/tasks/${current.id}/comments/${commentId}`, { method: "DELETE" });
      await refreshAll();
    } catch (e) {
      void e;
    }
  }

  async function uploadFile(file: File | null | undefined) {
    if (!current || !file) return;
    if (file.size > MAX_ATTACHMENT_BYTES) {
      window.alert("حجم فایل بیش از ۱۰ مگابایت است");
      return;
    }
    setUploading(true);
    try {
      const body = new FormData();
      body.append("file", file);
      await api(`/tasks/${current.id}/attachments`, { method: "POST", body });
      await refreshAll();
    } catch (e) {
      void e;
    } finally {
      setUploading(false);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  }

  async function deleteAttachment(item: TaskAttachment) {
    if (!current) return;
    try {
      await api(`/tasks/${current.id}/attachments/${item.id}`, { method: "DELETE" });
      await refreshAll();
    } catch (e) {
      void e;
    }
  }

  async function downloadAttachment(item: TaskAttachment) {
    setDownloadingId(item.id);
    try {
      const blob = await downloadFile(item.url);
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = item.name || "attachment";
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(url);
    } catch (e) {
      void e;
    } finally {
      setDownloadingId(null);
    }
  }

  if (!task) return null;

  const counts = {
    details: 0,
    discussion: detail?.comments.length || 0,
    attachments: detail?.attachments.length || 0,
    history: detail?.history.length || 0
  };

  return (
    <>
      <Modal
        open={open && !deleteOpen}
        title={current?.title || "جزئیات وظیفه"}
        onClose={onClose}
        presentation="auto"
        panelClassName="lead-modal-panel work-item-modal"
        headerActions={
          <span className="lead-modal-header-tag">
            <span dir="ltr">{taskKey(activeId)}</span>
          </span>
        }
        footer={
          <>
            <Button loading={busy} onClick={save}>
              <i className="fa-solid fa-floppy-disk" aria-hidden /> ذخیره
            </Button>
            {canAct ? (
              <Button variant="secondary" loading={busy} onClick={markDone}>
                انجام شد
              </Button>
            ) : null}
            {canAct ? (
              <Button variant="danger" loading={busy} onClick={markCancel}>
                لغو وظیفه
              </Button>
            ) : null}
            {canDelete ? (
              <Button
                variant="ghost"
                size="sm"
                className="task-delete-btn"
                onClick={() => setDeleteOpen(true)}
              >
                <i className="fa-solid fa-trash-can" aria-hidden /> حذف
              </Button>
            ) : null}
          </>
        }
      >
        <div className="work-item-head">
          <PriorityChip priority={priority} />
          <Badge
            tone={
              status === "done" ? "success" : status === "cancelled" ? "danger" : "accent"
            }
          >
            {TASK_STATUS_LABELS[status] || status}
          </Badge>
          {detail?.parent_id ? (
            <button
              type="button"
              className="work-item-parent-link"
              onClick={() => setActiveId(detail.parent_id || "")}
            >
              <i className="fa-solid fa-sitemap" aria-hidden /> والد:{" "}
              {detail.parent_title || taskById.get(detail.parent_id)?.title || "—"}
            </button>
          ) : null}
        </div>

        <div className="work-item-tabs" role="tablist">
          {(Object.keys(TAB_LABELS) as TabKey[]).map((key) => (
            <button
              key={key}
              type="button"
              role="tab"
              aria-selected={tab === key}
              className={tab === key ? "active" : ""}
              onClick={() => setTab(key)}
            >
              {TAB_LABELS[key]}
              {counts[key] ? <span className="work-item-tab-count">{counts[key]}</span> : null}
            </button>
          ))}
        </div>

        {loading && !detail ? (
          <p className="hint">در حال بارگذاری…</p>
        ) : tab === "details" ? (
          <div className="form-grid work-item-form lead-modal-form">
            <label className="full">
              عنوان
              <input value={title} onChange={(e) => setTitle(e.target.value)} autoFocus />
            </label>
            <label>
              وضعیت
              <SearchSelect value={status} onChange={setStatus} ariaLabel="وضعیت">
                {TASK_STATUSES.map((s) => (
                  <option key={s} value={s}>
                    {TASK_STATUS_LABELS[s]}
                  </option>
                ))}
              </SearchSelect>
            </label>
            <label>
              اولویت
              <SearchSelect
                value={priority}
                onChange={(value) => setPriority(Number(value))}
                ariaLabel="اولویت"
              >
                {[1, 2, 3, 4].map((value) => (
                  <option key={value} value={value}>
                    {PRIORITY_LABELS[value]}
                  </option>
                ))}
              </SearchSelect>
            </label>
            <label>
              ارجاع به
              <SearchSelect
                value={assigneeId}
                onChange={setAssigneeId}
                placeholder="بدون ارجاع"
                ariaLabel="ارجاع به"
                optionMeta={memberMeta}
              >
                <option value="">بدون ارجاع</option>
                {memberOptions.map((m) => (
                  <option key={m.user_id} value={m.user_id}>
                    {memberLabel(m)}
                  </option>
                ))}
              </SearchSelect>
            </label>
            <label>
              مخاطب مرتبط
              <SearchSelect
                value={leadId}
                onChange={setLeadId}
                placeholder="بدون مخاطب"
                ariaLabel="مخاطب مرتبط"
                optionMeta={leadMeta}
              >
                <option value="">بدون مخاطب</option>
                {leads.map((l) => (
                  <option key={l.id} value={l.id}>
                    {leadDisplayName(l)}
                  </option>
                ))}
              </SearchSelect>
            </label>
            <label>
              اسپرینت
              <SearchSelect
                value={sprintId}
                onChange={setSprintId}
                placeholder="بدون اسپرینت"
                ariaLabel="اسپرینت"
              >
                <option value="">بدون اسپرینت</option>
                {sprints.map((sprint) => (
                  <option key={sprint.id} value={sprint.id}>
                    {sprint.title}
                  </option>
                ))}
              </SearchSelect>
            </label>
            <label>
              والد
              <SearchSelect
                value={parentId}
                onChange={setParentId}
                placeholder="بدون والد"
                ariaLabel="والد"
              >
                <option value="">بدون والد</option>
                {parentOptions.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.title} ({taskKey(t.id)})
                  </option>
                ))}
              </SearchSelect>
            </label>
            <PersianDateField value={startAt} onChange={setStartAt} label="تاریخ شروع" />
            <PersianDateField value={dueAt} onChange={setDueAt} />
            <label>
              Story Points
              <input
                dir="ltr"
                inputMode="decimal"
                value={storyPoints}
                onChange={(e) => setStoryPoints(e.target.value)}
              />
            </label>
            <label>
              کار باقی‌مانده (ساعت)
              <input
                dir="ltr"
                inputMode="decimal"
                value={remainingWork}
                onChange={(e) => setRemainingWork(e.target.value)}
              />
            </label>
            <label className="full">
              برچسب‌ها
              <TagInput value={tags} onChange={setTags} />
            </label>
            <label className="full">
              توضیحات
              <MentionTextarea
                rows={4}
                value={message}
                onChange={setMessage}
                people={mentionPeople}
                placeholder="توضیحات کار — با @ هم‌تیمی را منشن کنید"
              />
            </label>
            <label className="full">
              معیار پذیرش
              <textarea
                rows={3}
                value={acceptance}
                onChange={(e) => setAcceptance(e.target.value)}
                placeholder="چه شرایطی یعنی این کار تمام شده است؟"
              />
            </label>
            {children.length ? (
              <div className="full work-item-children">
                <span className="work-item-section-title">زیرکارها ({children.length})</span>
                <div className="work-item-child-list">
                  {children.map((child) => (
                    <button
                      key={child.id}
                      type="button"
                      className="work-item-child"
                      onClick={() => setActiveId(child.id)}
                    >
                      <span className="work-item-child-title">{child.title}</span>
                      <span className="hint">{TASK_STATUS_LABELS[child.status] || child.status}</span>
                    </button>
                  ))}
                </div>
              </div>
            ) : null}
            <div className="full work-item-meta-tiles">
              <div>
                <span>منبع</span>
                <strong>
                  {isSetupChannelTask(current || {})
                    ? "راه‌اندازی کانال"
                    : current?.source === "ai"
                      ? "هوش مصنوعی"
                      : "دستی"}
                </strong>
              </div>
              <div>
                <span>ایجاد</span>
                <strong>{detail?.created_at ? formatJalali(detail.created_at) : "—"}</strong>
              </div>
              <div>
                <span>آخرین تغییر</span>
                <strong>{detail?.updated_at ? formatJalali(detail.updated_at) : "—"}</strong>
              </div>
            </div>
          </div>
        ) : tab === "discussion" ? (
          <div className="work-item-discussion">
            {detail?.comments.length ? (
              <div className="work-item-comments">
                {detail.comments.map((comment) => (
                  <article key={comment.id} className="work-item-comment">
                    <div className="work-item-comment-head">
                      <MemberAvatar member={memberById.get(comment.author_id || "")} />
                      <strong>{actorName(comment.author_id)}</strong>
                      <span className="hint">{formatJalali(comment.created_at)}</span>
                      <button
                        type="button"
                        className="work-item-comment-delete"
                        aria-label="حذف نظر"
                        onClick={() => void deleteComment(comment.id)}
                      >
                        <i className="fa-solid fa-trash-can" aria-hidden />
                      </button>
                    </div>
                    <p>
                      <MentionText text={comment.body} people={mentionPeople} />
                    </p>
                  </article>
                ))}
              </div>
            ) : (
              <p className="hint">هنوز نظری ثبت نشده است.</p>
            )}
            <div className="work-item-comment-composer">
              <MentionTextarea
                rows={3}
                value={commentDraft}
                onChange={setCommentDraft}
                people={mentionPeople}
                placeholder="نظر یا به‌روزرسانی بنویسید… با @ هم‌تیمی را منشن کنید"
                menuPlacement="top"
              />
              <Button
                size="sm"
                loading={postingComment}
                disabled={!commentDraft.trim()}
                onClick={() => void postComment()}
              >
                <i className="fa-solid fa-paper-plane" aria-hidden /> ارسال
              </Button>
            </div>
          </div>
        ) : tab === "attachments" ? (
          <div className="work-item-attachments">
            <input
              ref={fileInputRef}
              type="file"
              hidden
              onChange={(e) => void uploadFile(e.target.files?.[0])}
            />
            <div className="work-item-attach-head">
              <span className="hint">حداکثر ۱۰ مگابایت برای هر فایل</span>
              <Button
                size="sm"
                variant="secondary"
                loading={uploading}
                onClick={() => fileInputRef.current?.click()}
              >
                <i className="fa-solid fa-paperclip" aria-hidden /> افزودن پیوست
              </Button>
            </div>
            {detail?.attachments.length ? (
              <ul className="work-item-attach-list">
                {detail.attachments.map((item) => (
                  <li key={item.id}>
                    <span className={`work-item-attach-icon ${item.mime || ""}`}>
                      <i className={`fa-solid ${fileIcon(item.mime)}`} aria-hidden />
                    </span>
                    <div className="work-item-attach-info">
                      <strong>{item.name}</strong>
                      <span className="hint">
                        {formatBytes(item.size)} · {actorName(item.uploaded_by_id)} ·{" "}
                        {formatJalali(item.created_at)}
                      </span>
                    </div>
                    <div className="row-actions">
                      <button
                        type="button"
                        className="icon-btn"
                        aria-label="دانلود"
                        disabled={downloadingId === item.id}
                        onClick={() => void downloadAttachment(item)}
                      >
                        <i className="fa-solid fa-download" aria-hidden />
                      </button>
                      <button
                        type="button"
                        className="icon-btn work-item-danger-icon"
                        aria-label="حذف پیوست"
                        onClick={() => void deleteAttachment(item)}
                      >
                        <i className="fa-solid fa-trash-can" aria-hidden />
                      </button>
                    </div>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="hint">هنوز فایلی پیوست نشده است.</p>
            )}
          </div>
        ) : (
          <div className="work-item-history">
            {detail?.history.length ? (
              <ol>
                {detail.history.map((entry) => (
                  <li key={entry.id}>
                    <span className="work-item-history-dot" />
                    <div>
                      <p>
                        <strong>{actorName(entry.actor_id)}</strong>{" "}
                        {entry.field === "created"
                          ? "وظیفه را ایجاد کرد"
                          : entry.field === "comment"
                            ? "نظر داد"
                            : entry.field === "attachment"
                              ? "فایل پیوست کرد"
                              : entry.field === "attachment_removed"
                                ? "پیوست را حذف کرد"
                                : `${TASK_HISTORY_LABELS[entry.field] || entry.field} را تغییر داد`}
                      </p>
                      {entry.field !== "created" &&
                      (entry.from_value || entry.to_value) ? (
                        <span className="work-item-history-values">
                          {entry.from_value ? (
                            <del>{historyValue(entry.field, entry.from_value)}</del>
                          ) : null}
                          {entry.from_value && entry.to_value ? " ← " : null}
                          {entry.to_value ? (
                            <ins>{historyValue(entry.field, entry.to_value)}</ins>
                          ) : null}
                        </span>
                      ) : null}
                      <span className="hint">{formatJalali(entry.created_at)}</span>
                    </div>
                  </li>
                ))}
              </ol>
            ) : (
              <p className="hint">تاریخچه‌ای ثبت نشده است.</p>
            )}
          </div>
        )}
      </Modal>

      <Modal
        open={deleteOpen}
        title="حذف وظیفه"
        onClose={() => setDeleteOpen(false)}
        presentation="auto"
        panelClassName="lead-modal-panel"
        footer={
          <>
            <Button variant="danger" loading={busy} onClick={removeTask}>
              <i className="fa-solid fa-trash-can" aria-hidden /> حذف قطعی
            </Button>
            <Button variant="secondary" disabled={busy} onClick={() => setDeleteOpen(false)}>
              انصراف
            </Button>
          </>
        }
      >
        <div className="delete-confirm-body">
          <p className="delete-confirm-text">
            «<strong>{current?.title}</strong>» برای همیشه حذف می‌شود. کامنت‌ها و پیوست‌ها هم
            پاک می‌شوند و این کار برگشت‌پذیر نیست.
          </p>
        </div>
      </Modal>
    </>
  );
}
