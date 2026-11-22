"use client";

import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/Button";
import { Modal } from "@/components/ui/Modal";
import { PersianDateField } from "@/components/ui/PersianDateField";
import { MentionTextarea } from "@/components/ui/MentionTextarea";
import { useToast } from "@/components/ui/Toast";
import { SearchSelect } from "@/components/ui/SearchSelect";
import { LeadSearchSelect } from "./LeadSearchSelect";
import { api, mediaUrl } from "@/lib/api";
import { useMutation } from "@/lib/useApi";
import {
  PRIORITY_LABELS,
  activeSprintId,
  initials,
  memberLabel,
  taskKey,
  type CrmSprint,
  type CrmTask,
  type Member
} from "./shared";
import { TagInput, formatBytes } from "./workItems";

type Props = {
  open: boolean;
  onClose: () => void;
  onCreated: () => void | Promise<void>;
  members: Member[];
  sprints?: CrmSprint[];
  defaultLeadId?: string;
  defaultSprintId?: string;
  defaultSprintTitle?: string;
  defaultParentId?: string;
  defaultParentTitle?: string;
  defaultDueAt?: string;
};

export function TaskCreateModal({
  open,
  onClose,
  onCreated,
  members,
  sprints = [],
  defaultLeadId = "",
  defaultSprintId = "",
  defaultSprintTitle = "",
  defaultParentId = "",
  defaultParentTitle = "",
  defaultDueAt = ""
}: Props) {
  const [title, setTitle] = useState("");
  const [message, setMessage] = useState("");
  const [acceptance, setAcceptance] = useState("");
  const [assigneeId, setAssigneeId] = useState("");
  const [leadId, setLeadId] = useState(defaultLeadId);
  const [sprintId, setSprintId] = useState(defaultSprintId);
  const [parentId, setParentId] = useState(defaultParentId);
  const [priority, setPriority] = useState(2);
  const [storyPoints, setStoryPoints] = useState("");
  const [remainingWork, setRemainingWork] = useState("");
  const [tags, setTags] = useState<string[]>([]);
  const [startAt, setStartAt] = useState("");
  const [dueAt, setDueAt] = useState(defaultDueAt);
  const [files, setFiles] = useState<File[]>([]);
  const [tasks, setTasks] = useState<CrmTask[]>([]);
  const [sprintOptions, setSprintOptions] = useState<CrmSprint[]>(sprints);
  const [memberOptions, setMemberOptions] = useState<Member[]>(members);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const { busy, run } = useMutation();
  const toast = useToast();
  const mentionPeople = memberOptions.map((m) => ({
    id: m.user_id,
    label: memberLabel(m) || m.phone,
    hint: m.display_name ? m.phone : ""
  }));

  function memberMeta(value: string) {
    const m = memberOptions.find((item) => item.user_id === value);
    if (!m) return undefined;
    return {
      avatar: mediaUrl(m.avatar_url) || undefined,
      initial: initials(memberLabel(m)),
      hint: m.phone
    };
  }

  useEffect(() => {
    setMemberOptions(members);
  }, [members]);

  useEffect(() => {
    if (!open) return;
    setTitle("");
    setMessage("");
    setAcceptance("");
    setAssigneeId("");
    setDueAt(defaultDueAt);
    setStartAt("");
    setLeadId(defaultLeadId || "");
    setSprintId(defaultSprintId || "");
    setParentId(defaultParentId || "");
    setPriority(2);
    setStoryPoints("");
    setRemainingWork("");
    setTags([]);
    setFiles([]);
  }, [open, defaultLeadId, defaultSprintId, defaultParentId, defaultDueAt]);

  useEffect(() => {
    if (open && !defaultSprintId) {
      setSprintId((current) => current || activeSprintId(sprintOptions));
    }
  }, [open, defaultSprintId, sprintOptions]);

  useEffect(() => {
    if (!open) return;
    let alive = true;
    (async () => {
      try {
        const [list, sprintList, memberList] = await Promise.all([
          api<CrmTask[]>("/tasks"),
          sprints.length ? Promise.resolve(sprints) : api<CrmSprint[]>("/sprints"),
          api<Member[]>("/orgs/members")
        ]);
        if (!alive) return;
        setTasks(list);
        setSprintOptions(sprintList);
        // Refresh so teammate display-name changes show up without a page reload.
        setMemberOptions(memberList);
      } catch {
        /* filters stay usable with what the parent page already passed */
      }
    })();
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const MAX_FILE_BYTES = 10 * 1024 * 1024;
  const selectedSprint = sprintOptions.find((sprint) => sprint.id === sprintId);

  function dateOutsideSprint(value: string) {
    if (!value || !selectedSprint) return false;
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return false;
    const taskDate = [
      date.getFullYear(),
      String(date.getMonth() + 1).padStart(2, "0"),
      String(date.getDate()).padStart(2, "0")
    ].join("-");
    const start = selectedSprint.starts_on?.slice(0, 10);
    const end = selectedSprint.ends_on?.slice(0, 10);
    return (!!start && taskDate < start) || (!!end && taskDate > end);
  }

  const sprintDateError =
    dateOutsideSprint(startAt) || dateOutsideSprint(dueAt)
      ? `تاریخ شروع و سررسید باید در بازه اسپرینت «${selectedSprint?.title || ""}» باشد.`
      : "";

  function pickFiles(list: FileList | null) {
    if (!list) return;
    const accepted: File[] = [];
    for (const file of Array.from(list)) {
      if (file.size > MAX_FILE_BYTES) {
        toast.push(`«${file.name}» بیشتر از ۱۰ مگابایت است`, "err");
        continue;
      }
      accepted.push(file);
    }
    if (accepted.length) setFiles((prev) => [...prev, ...accepted]);
    if (fileInputRef.current) fileInputRef.current.value = "";
  }

  async function create() {
    if (sprintDateError) {
      toast.push(sprintDateError, "err");
      return;
    }
    if (!title.trim()) return;
    const created = await run(
      () =>
        api<{ id: string }>("/tasks", {
          method: "POST",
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
            priority,
            story_points: storyPoints ? Number(storyPoints) : null,
            remaining_work: remainingWork ? Number(remainingWork) : null,
            tags
          })
        }),
      { success: files.length ? undefined : "وظیفه ایجاد شد" }
    );
    if (!created) return;
    if (files.length) {
      let uploaded = 0;
      for (const file of files) {
        try {
          const body = new FormData();
          body.append("file", file);
          await api(`/tasks/${created.id}/attachments`, { method: "POST", body });
          uploaded += 1;
        } catch {
          /* reported below */
        }
      }
      if (uploaded === files.length) {
        toast.push(
          `وظیفه ایجاد شد — ${uploaded.toLocaleString("fa-IR")} پیوست اضافه شد`,
          "ok"
        );
      } else {
        toast.push(
          "وظیفه ایجاد شد اما برخی پیوست‌ها آپلود نشدند",
          "err"
        );
      }
    }
    onClose();
    await onCreated();
  }

  const parentOptions = tasks;

  return (
    <Modal
      open={open}
      title="آیتم کاری جدید"
      onClose={onClose}
      focusFirstFieldOnOpen={false}
      presentation="auto"
      panelClassName="work-item-modal"
      headerActions={<span className="lead-modal-header-tag">وظیفه</span>}
      footer={
        <>
          <Button loading={busy} disabled={!!sprintDateError} onClick={create}>
            ایجاد
          </Button>
          <Button variant="secondary" onClick={onClose}>
            انصراف
          </Button>
        </>
      }
    >
      <div className="form-grid work-item-form">
        {sprintDateError ? (
          <p className="form-error full" role="alert">
            {sprintDateError}
          </p>
        ) : null}
        <label className="full">
          عنوان
          <input
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="مثلاً پیگیری پیشنهاد قیمت"
          />
        </label>
        <label className="full">
          توضیحات
          <MentionTextarea
            rows={3}
            value={message}
            onChange={setMessage}
            people={mentionPeople}
            placeholder="توضیحات کار — با @ هم‌تیمی را منشن کنید"
          />
        </label>
        <label>
          ارجاع به
          <SearchSelect
            value={assigneeId}
            onChange={setAssigneeId}
            placeholder="خودم"
            ariaLabel="ارجاع به"
            optionMeta={memberMeta}
          >
            <option value="">خودم</option>
            {memberOptions.map((m) => (
              <option key={m.user_id} value={m.user_id}>
                {memberLabel(m)}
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
          مخاطب مرتبط
          <LeadSearchSelect
            value={leadId}
            onChange={setLeadId}
            disabled={!!defaultLeadId}
            placeholder="بدون مخاطب"
            ariaLabel="مخاطب مرتبط"
          />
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
            {sprintOptions.map((sprint) => (
              <option key={sprint.id} value={sprint.id}>
                {sprint.title}
              </option>
            ))}
            {defaultSprintId &&
            !sprintOptions.some((sprint) => sprint.id === defaultSprintId) ? (
              <option value={defaultSprintId}>{defaultSprintTitle || "اسپرینت"}</option>
            ) : null}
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
            {parentOptions.map((task) => (
              <option key={task.id} value={task.id}>
                {task.title} ({taskKey(task.id)})
              </option>
            ))}
            {defaultParentId && !tasks.some((task) => task.id === defaultParentId) ? (
              <option value={defaultParentId}>{defaultParentTitle || "والد"}</option>
            ) : null}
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
            placeholder="مثلاً 3"
          />
        </label>
        <label>
          کار باقی‌مانده (ساعت)
          <input
            dir="ltr"
            inputMode="decimal"
            value={remainingWork}
            onChange={(e) => setRemainingWork(e.target.value)}
            placeholder="مثلاً 4"
          />
        </label>
        <label className="full">
          برچسب‌ها
          <TagInput value={tags} onChange={setTags} />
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
        <div className="full work-item-attach-field">
          <span>پیوست‌ها</span>
          <div className="work-item-attach-pick">
            <input
              ref={fileInputRef}
              type="file"
              multiple
              hidden
              onChange={(e) => pickFiles(e.target.files)}
            />
            <button
              type="button"
              className="btn secondary sm"
              onClick={() => fileInputRef.current?.click()}
            >
              <i className="fa-solid fa-paperclip" aria-hidden /> افزودن فایل
            </button>
            <span className="hint">حداکثر ۱۰ مگابایت برای هر فایل</span>
          </div>
          {files.length ? (
            <div className="work-item-file-chips">
              {files.map((file, index) => (
                <span key={`${file.name}-${index}`} className="tag-chip">
                  <i className="fa-solid fa-paperclip" aria-hidden />
                  {file.name}
                  <span className="hint">{formatBytes(file.size)}</span>
                  <button
                    type="button"
                    aria-label={`حذف ${file.name}`}
                    onClick={() => setFiles((prev) => prev.filter((_, i) => i !== index))}
                  >
                    ×
                  </button>
                </span>
              ))}
            </div>
          ) : null}
        </div>
      </div>
    </Modal>
  );
}
