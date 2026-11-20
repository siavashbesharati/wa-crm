"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import Shell from "@/components/Shell";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Card";
import { TaskCreateModal } from "@/components/crm/TaskCreateModal";
import { TaskDetailModal } from "@/components/crm/TaskDetailModal";
import { LeadModal } from "@/components/crm/LeadModal";
import { PersianDateField } from "@/components/ui/PersianDateField";
import { PageLoading } from "@/components/ui/Spinner";
import { SearchSelect } from "@/components/ui/SearchSelect";
import { api, mediaUrl } from "@/lib/api";
import { loadOrgMe } from "@/lib/me-cache";
import { useMutation } from "@/lib/useApi";
import { useToast } from "@/components/ui/Toast";
import { formatJalali } from "@/lib/jalali";
import {
  buildTaskBoardReorder,
  tasksInStatus,
  type TaskBoardOrderUpdate
} from "@/components/crm/task-board";
import {
  TaskViewToggle,
  TASK_STATUSES,
  TASK_STATUS_DOT,
  TASK_STATUS_LABELS,
  MemberAvatar,
  memberLabel,
  taskKey,
  tagLabel,
  leadDisplayName,
  leadPhone,
  initials,
  activeSprintId,
  setupTaskHref,
  isSetupChannelTask,
  leadHref,
  type CrmTask,
  type CrmSprint,
  type Lead,
  type Member
} from "@/components/crm/shared";
import { PriorityChip, WorkItemStats } from "@/components/crm/workItems";

function dueIsPast(iso: string | null | undefined) {
  if (!iso) return false;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return false;
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  return d < today;
}

function sameCalendarDay(a: string | null | undefined, b: string | null | undefined) {
  if (!a || !b) return false;
  const da = new Date(a);
  const db = new Date(b);
  if (Number.isNaN(da.getTime()) || Number.isNaN(db.getTime())) return false;
  return (
    da.getFullYear() === db.getFullYear() &&
    da.getMonth() === db.getMonth() &&
    da.getDate() === db.getDate()
  );
}

export default function TasksBoardPage() {
  const searchParams = useSearchParams();
  const router = useRouter();
  const leadFilter = searchParams.get("lead") || "";
  const tagFromUrl = searchParams.get("tag") || "";
  const sprintFromUrl = searchParams.get("sprint");
  const priorityFromUrl = searchParams.get("priority") || "";
  const assigneeFromUrl = searchParams.get("assignee") || "";
  const dueFromUrl = searchParams.get("due") || "";
  const preferBoard = searchParams.get("layout") === "board";
  const [tasks, setTasks] = useState<CrmTask[]>([]);
  const [members, setMembers] = useState<Member[]>([]);
  const [leads, setLeads] = useState<Lead[]>([]);
  const [sprints, setSprints] = useState<CrmSprint[]>([]);
  const [loading, setLoading] = useState(true);
  const [q, setQ] = useState("");
  const [createOpen, setCreateOpen] = useState(false);
  const [dueFilter, setDueFilter] = useState(dueFromUrl);
  const [sprintFilter, setSprintFilter] = useState<string | null>(() =>
    sprintFromUrl === null ? null : sprintFromUrl === "all" ? "" : sprintFromUrl
  );
  const [contactFilter, setContactFilter] = useState(leadFilter);
  const [tagFilter, setTagFilter] = useState(tagFromUrl);
  const [priorityFilter, setPriorityFilter] = useState(priorityFromUrl);
  const [assigneeFilter, setAssigneeFilter] = useState(assigneeFromUrl);
  const [meId, setMeId] = useState("");
  const [dragId, setDragId] = useState<string | null>(null);
  const [overStatus, setOverStatus] = useState<string | null>(null);
  const [overCardId, setOverCardId] = useState<string | null>(null);
  const [dropBefore, setDropBefore] = useState(true);
  const [detailTask, setDetailTask] = useState<CrmTask | null>(null);
  const [detailLead, setDetailLead] = useState<Lead | null>(null);
  const dragMovedRef = useRef(false);
  const { busy, run } = useMutation();
  const toast = useToast();

  function openTask(t: CrmTask) {
    const href = setupTaskHref(t);
    if (href) {
      router.push(href);
      return;
    }
    setDetailLead(null);
    setDetailTask(t);
  }

  // Mobile default: list view (kanban stays available via toggle with ?layout=board)
  useEffect(() => {
    if (preferBoard) return;
    const mq = window.matchMedia("(max-width: 960px)");
    if (!mq.matches) return;
    const params = new URLSearchParams();
    if (leadFilter) params.set("lead", leadFilter);
    if (tagFromUrl) params.set("tag", tagFromUrl);
    if (sprintFromUrl) params.set("sprint", sprintFromUrl);
    const qs = params.toString();
    router.replace(`/tasks/list${qs ? `?${qs}` : ""}`);
  }, [preferBoard, leadFilter, tagFromUrl, sprintFromUrl, router]);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [t, m, l, sprintList, me] = await Promise.all([
        api<CrmTask[]>("/tasks"),
        api<Member[]>("/orgs/members"),
        api<Lead[]>("/leads"),
        api<CrmSprint[]>("/sprints"),
        loadOrgMe()
      ]);
      setTasks(t);
      setMembers(m);
      setLeads(l);
      setSprints(sprintList);
      setMeId(me.user.id || "");
      setSprintFilter((current) => {
        if (current === null) return activeSprintId(sprintList);
        if (current && !sprintList.some((sprint) => sprint.id === current)) {
          return activeSprintId(sprintList);
        }
        return current;
      });
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    } finally {
      setLoading(false);
    }
  }, [toast]);

  const refresh = useCallback(async () => {
    try {
      const [t, m, l, sprintList, me] = await Promise.all([
        api<CrmTask[]>("/tasks"),
        api<Member[]>("/orgs/members"),
        api<Lead[]>("/leads"),
        api<CrmSprint[]>("/sprints"),
        loadOrgMe()
      ]);
      setTasks(t);
      setMembers(m);
      setLeads(l);
      setSprints(sprintList);
      setMeId(me.user.id || "");
      setSprintFilter((current) => {
        if (current === null) return activeSprintId(sprintList);
        if (current && !sprintList.some((sprint) => sprint.id === current)) {
          return activeSprintId(sprintList);
        }
        return current;
      });
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    }
  }, [toast]);

  useEffect(() => {
    load();
  }, [load]);

  useEffect(() => {
    setContactFilter(leadFilter);
  }, [leadFilter]);

  useEffect(() => {
    setTagFilter(tagFromUrl);
  }, [tagFromUrl]);

  const leadById = useMemo(() => {
    const map = new Map<string, Lead>();
    for (const l of leads) map.set(l.id, l);
    return map;
  }, [leads]);

  useEffect(() => {
    setDetailTask((prev) => {
      if (!prev) return prev;
      return tasks.find((t) => t.id === prev.id) || null;
    });
  }, [tasks]);

  useEffect(() => {
    setDetailLead((prev) => {
      if (!prev) return prev;
      return leadById.get(prev.id) || prev;
    });
  }, [leadById]);

  const tagOptions = useMemo(() => {
    const set = new Set<string>();
    for (const l of leads) {
      for (const t of l.tags || []) {
        if (t) set.add(t);
      }
    }
    return Array.from(set).sort((a, b) => tagLabel(a).localeCompare(tagLabel(b), "fa"));
  }, [leads]);

  function leadMeta(value: string) {
    const lead = leads.find((item) => item.id === value);
    if (!lead) return undefined;
    return {
      avatar: mediaUrl(lead.avatar_url) || undefined,
      initial: initials(leadDisplayName(lead)),
      hint: leadPhone(lead)
    };
  }

  function memberMeta(value: string) {
    const target = value === "__me__" ? meId : value;
    const member = members.find((item) => item.user_id === target);
    if (!member) return undefined;
    return {
      avatar: mediaUrl(member.avatar_url) || undefined,
      initial: initials(memberLabel(member)),
      hint: member.phone
    };
  }

  const filtered = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return tasks.filter((t) => {
      if (assigneeFilter === "__me__") {
        if (!meId || t.assignee_id !== meId) return false;
      } else if (assigneeFilter === "__none__") {
        if (t.assignee_id) return false;
      } else if (assigneeFilter && t.assignee_id !== assigneeFilter) {
        return false;
      }
      if (contactFilter === "__none__") {
        if (t.lead_id) return false;
      } else if (contactFilter && t.lead_id !== contactFilter) {
        return false;
      }
      if (tagFilter) {
        const lead = t.lead_id ? leadById.get(t.lead_id) : undefined;
        if (!lead || !(lead.tags || []).includes(tagFilter)) return false;
      }
      if (sprintFilter === "__none__" && t.sprint_id) return false;
      if (sprintFilter && sprintFilter !== "__none__" && t.sprint_id !== sprintFilter) return false;
      if (priorityFilter && String(t.priority || 2) !== priorityFilter) return false;
      if (dueFilter && !sameCalendarDay(t.due_at, dueFilter)) return false;
      if (!needle) return true;
      const leadName = t.lead_id ? leadById.get(t.lead_id)?.name || "" : "";
      return (
        t.title.toLowerCase().includes(needle) ||
        (t.message || "").toLowerCase().includes(needle) ||
        leadName.toLowerCase().includes(needle)
      );
    });
  }, [tasks, q, leadById, contactFilter, tagFilter, dueFilter, sprintFilter, priorityFilter, assigneeFilter, meId]);

  async function persistBoardOrder(updates: TaskBoardOrderUpdate[], prev: CrmTask[]) {
    if (updates.length === 0) return;
    const ok = await run(
      () =>
        api("/tasks/board-order", {
          method: "POST",
          body: JSON.stringify({ updates })
        }),
      { silent: true }
    );
    if (!ok) {
      setTasks(prev);
      toast.push("ترتیب کارت‌ها ذخیره نشد", "err");
    }
  }

  async function applyBoardDrop(
    dragTaskId: string,
    targetStatus: string,
    targetId: string | null,
    insertBefore: boolean
  ) {
    const prev = tasks;
    const { next, updates } = buildTaskBoardReorder(
      tasks,
      dragTaskId,
      targetStatus,
      targetId,
      insertBefore
    );
    if (updates.length === 0) return;
    const merged = tasks.map((t) => next.find((n) => n.id === t.id) || t);
    setTasks(merged);
    await persistBoardOrder(updates, prev);
  }

  function resetDragState() {
    setDragId(null);
    setOverStatus(null);
    setOverCardId(null);
    setDropBefore(true);
  }

  function handleCardDragOver(
    e: React.DragEvent<HTMLDivElement>,
    status: string,
    cardId: string
  ) {
    e.preventDefault();
    e.stopPropagation();
    const rect = e.currentTarget.getBoundingClientRect();
    const before = e.clientY < rect.top + rect.height / 2;
    setOverStatus(status);
    setOverCardId(cardId);
    setDropBefore(before);
  }

  const selectedContact =
    contactFilter && contactFilter !== "__none__" ? leadById.get(contactFilter) : undefined;

  const createLeadId = selectedContact?.id || "";

  const boardTitle = selectedContact
    ? `برد وظایف — ${selectedContact.name}`
    : tagFilter
      ? `برد وظایف — ${tagLabel(tagFilter)}`
      : "برد وظایف";
  const boardSub = selectedContact
    ? "فقط کارهای همین مخاطب — کارت‌ها را بکشید برای تغییر وضعیت یا اولویت"
    : tagFilter
      ? `فقط وظایف مخاطبینی با برچسب «${tagLabel(tagFilter)}»`
      : "کارت‌ها را بکشید برای تغییر وضعیت یا اولویت";

  return (
    <Shell
      title={boardTitle}
      sub={boardSub}
      search={q}
      onSearch={setQ}
      actions={
        <TaskViewToggle
          mode="board"
          leadId={createLeadId || null}
          tag={tagFilter || null}
          sprintId={sprintFilter}
          priority={priorityFilter || null}
          assignee={assigneeFilter || null}
          due={dueFilter || null}
        />
      }
    >
      {loading ? (
        <PageLoading />
      ) : (
        <div className="task-board">
          <div className="task-board-filters">
            <label>
              اسپرینت
              <SearchSelect
                value={sprintFilter || ""}
                onChange={setSprintFilter}
                placeholder="همه اسپرینت‌ها"
                ariaLabel="اسپرینت"
              >
                <option value="">همه اسپرینت‌ها</option>
                <option value="__none__">بدون اسپرینت</option>
                {sprints.map((sprint) => (
                  <option key={sprint.id} value={sprint.id}>
                    {sprint.title}
                  </option>
                ))}
              </SearchSelect>
            </label>
            <PersianDateField value={dueFilter} onChange={setDueFilter} />
            <label>
              مخاطب مرتبط
              <SearchSelect
                value={contactFilter}
                onChange={setContactFilter}
                placeholder="همه مخاطبین"
                ariaLabel="مخاطب مرتبط"
                optionMeta={leadMeta}
              >
                <option value="">همه مخاطبین</option>
                <option value="__none__">بدون مخاطب</option>
                {leads.map((l) => (
                  <option key={l.id} value={l.id}>
                    {leadDisplayName(l)}
                  </option>
                ))}
              </SearchSelect>
            </label>
            <label>
              ارجاع به
              <SearchSelect
                value={assigneeFilter}
                onChange={setAssigneeFilter}
                placeholder="همه افراد"
                ariaLabel="ارجاع به"
                optionMeta={memberMeta}
              >
                <option value="">همه افراد</option>
                <option value="__me__">فقط من</option>
                <option value="__none__">بدون مسئول</option>
                {members
                  .filter((m) => m.user_id !== meId)
                  .map((m) => (
                    <option key={m.user_id} value={m.user_id}>
                      {memberLabel(m)}
                    </option>
                  ))}
              </SearchSelect>
            </label>
            <label>
              برچسب
              <SearchSelect
                value={tagFilter}
                onChange={setTagFilter}
                placeholder="همه برچسب‌ها"
                ariaLabel="برچسب"
              >
                <option value="">همه برچسب‌ها</option>
                {tagOptions.map((t) => (
                  <option key={t} value={t}>
                    {tagLabel(t)}
                  </option>
                ))}
              </SearchSelect>
            </label>
            <label>
              اولویت
              <SearchSelect
                value={priorityFilter}
                onChange={setPriorityFilter}
                placeholder="همه اولویت‌ها"
                ariaLabel="اولویت"
              >
                <option value="">همه اولویت‌ها</option>
                <option value="1">بحرانی</option>
                <option value="2">بالا</option>
                <option value="3">متوسط</option>
                <option value="4">پایین</option>
              </SearchSelect>
            </label>
            {selectedContact ? (
              <Link className="btn secondary sm" href={leadHref(selectedContact.id)}>
                کارت مخاطب
              </Link>
            ) : null}
            {tagFilter ? (
              <button
                type="button"
                className="btn secondary sm"
                onClick={() => setTagFilter("")}
              >
                پاک برچسب ({tagLabel(tagFilter)})
              </button>
            ) : null}
            <button
              type="button"
              className="icon-btn task-add-btn"
              aria-label="وظیفه جدید"
              onClick={() => setCreateOpen(true)}
            >
              +
            </button>
          </div>

          <div className="pipeline">
              {TASK_STATUSES.map((status) => {
                const items = tasksInStatus(filtered, status);
                return (
                  <div
                    key={status}
                    className={`pipeline-col ${overStatus === status && !overCardId ? "drag-over" : ""}`}
                    onDragOver={(e) => {
                      e.preventDefault();
                      setOverStatus(status);
                      setOverCardId(null);
                    }}
                    onDragLeave={() => {
                      setOverStatus((s) => (s === status ? null : s));
                      setOverCardId(null);
                    }}
                    onDrop={async (e) => {
                      e.preventDefault();
                      const id = e.dataTransfer.getData("text/task-id") || dragId;
                      const targetId = overCardId;
                      const insertBefore = dropBefore;
                      resetDragState();
                      if (id) {
                        await applyBoardDrop(id, status, targetId, insertBefore);
                      }
                    }}
                  >
                    <div className="pipeline-col-head">
                      <h3>
                        <span className={`stage-dot ${TASK_STATUS_DOT[status] || "new"}`} />
                        {TASK_STATUS_LABELS[status]}
                      </h3>
                      <span className="col-count">{items.length}</span>
                    </div>
                    {items.length === 0 ? (
                      <p className="hint" style={{ margin: "8px 4px" }}>
                        خالی
                      </p>
                    ) : null}
                    {items.map((t) => {
                      const assignee = members.find((m) => m.user_id === t.assignee_id);
                      const lead = t.lead_id ? leadById.get(t.lead_id) : undefined;
                      const isDropTarget = overCardId === t.id;
                      return (
                        <div
                          key={t.id}
                          className={`pipeline-card ${dragId === t.id ? "dragging" : ""}${
                            isDropTarget ? (dropBefore ? " drop-before" : " drop-after") : ""
                          }`}
                          draggable={!busy}
                          onDragStart={(e) => {
                            dragMovedRef.current = false;
                            setDragId(t.id);
                            e.dataTransfer.setData("text/task-id", t.id);
                            e.dataTransfer.effectAllowed = "move";
                          }}
                          onDrag={(e) => {
                            if (e.clientX !== 0 || e.clientY !== 0) {
                              dragMovedRef.current = true;
                            }
                          }}
                          onDragOver={(e) => handleCardDragOver(e, status, t.id)}
                          onDrop={async (e) => {
                            e.preventDefault();
                            e.stopPropagation();
                            const id = e.dataTransfer.getData("text/task-id") || dragId;
                            resetDragState();
                            if (id && id !== t.id) {
                              await applyBoardDrop(id, status, t.id, dropBefore);
                            }
                          }}
                          onDragEnd={resetDragState}
                          onClick={() => {
                            if (dragMovedRef.current) return;
                            openTask(t);
                          }}
                          role="button"
                          tabIndex={0}
                          onKeyDown={(e) => {
                            if (e.key === "Enter" || e.key === " ") {
                              e.preventDefault();
                              openTask(t);
                            }
                          }}
                        >
                          <div className="work-item-card-top">
                            <PriorityChip priority={t.priority} />
                            {t.story_points ? (
                              <span className="work-item-sp">{t.story_points} SP</span>
                            ) : null}
                          </div>
                          <p className="card-title">{t.title}</p>
                          <div className="card-meta">
                            {lead && contactFilter !== lead.id ? (
                              <Badge tone="accent">{lead.name}</Badge>
                            ) : null}
                            {isSetupChannelTask(t) ? <Badge tone="accent">راه‌اندازی</Badge> : null}
                            {t.due_at ? (
                              <Badge tone={dueIsPast(t.due_at) ? "danger" : "accent"}>
                                {formatJalali(t.due_at)}
                              </Badge>
                            ) : null}
                            {(t.tags || []).slice(0, 2).map((tag) => (
                              <span key={tag} className="tag-chip tag-chip--static">
                                {tag}
                              </span>
                            ))}
                            {t.message ? <Badge>{t.message.slice(0, 42)}</Badge> : null}
                          </div>
                          <div className="card-foot">
                            {assignee ? (
                              <MemberAvatar member={assignee} />
                            ) : (
                              <span className="hint" style={{ fontSize: 11 }}>
                                بدون ارجاع
                              </span>
                            )}
                            <WorkItemStats task={t} />
                          </div>
                        </div>
                      );
                    })}
                  </div>
                );
              })}
            </div>
        </div>
      )}

      <LeadModal
        open={!!detailLead}
        lead={detailLead}
        members={members}
        onClose={() => setDetailLead(null)}
        onChanged={refresh}
        onTaskOpen={(task) => {
          setDetailLead(null);
          setDetailTask(task);
        }}
      />
      <TaskDetailModal
        open={!!detailTask}
        task={detailTask}
        members={members}
        onClose={() => setDetailTask(null)}
        onChanged={refresh}
      />
      <TaskCreateModal
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        onCreated={refresh}
        members={members}
        sprints={sprints}
        defaultLeadId={createLeadId}
        defaultSprintId={sprintFilter && sprintFilter !== "__none__" ? sprintFilter : ""}
      />
    </Shell>
  );
}
