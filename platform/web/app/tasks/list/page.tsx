"use client";

import Link from "next/link";
import { Suspense, useEffect, useMemo, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import Shell from "@/components/Shell";
import { Button } from "@/components/ui/Button";
import { Badge, Card, EmptyState } from "@/components/ui/Card";
import { PageLoading } from "@/components/ui/Spinner";
import { TaskCreateModal } from "@/components/crm/TaskCreateModal";
import { TaskDetailModal } from "@/components/crm/TaskDetailModal";
import { TaskFilters } from "@/components/crm/TaskFilters";
import { api } from "@/lib/api";
import { loadOrgMe } from "@/lib/me-cache";
import { useToast } from "@/components/ui/Toast";
import { formatJalali } from "@/lib/jalali";
import {
  TaskViewToggle,
  TASK_STATUS_LABELS,
  memberLabel,
  MemberAvatar,
  tagLabel,
  tasksBoardHref,
  activeSprintId,
  setupTaskHref,
  syncOpenTaskWithList,
  type CrmTask,
  type CrmSprint,
  type LeadChoice,
  type Member
} from "@/components/crm/shared";
import { PriorityChip, WorkItemStats } from "@/components/crm/workItems";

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

function TasksListPageInner() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const leadFilter = searchParams.get("lead") || "";
  const tagFromUrl = searchParams.get("tag") || "";
  const priorityFromUrl = searchParams.get("priority") || "";
  const assigneeFromUrl = searchParams.get("assignee") || "";
  const dueFromUrl = searchParams.get("due") || "";
  const sprintFromUrl = searchParams.get("sprint");
  const [tasks, setTasks] = useState<CrmTask[]>([]);
  const [members, setMembers] = useState<Member[]>([]);
  const [sprints, setSprints] = useState<CrmSprint[]>([]);
  const [createOpen, setCreateOpen] = useState(false);
  const [detailTask, setDetailTask] = useState<CrmTask | null>(null);
  const [contactFilter, setContactFilter] = useState(leadFilter);
  const [contactLead, setContactLead] = useState<LeadChoice | null>(null);
  const [loading, setLoading] = useState(true);
  const [doneId, setDoneId] = useState<string | null>(null);
  const [tagFilter, setTagFilter] = useState(tagFromUrl);
  const [priorityFilter, setPriorityFilter] = useState(priorityFromUrl);
  const [dueFilter, setDueFilter] = useState(dueFromUrl);
  const [assigneeFilter, setAssigneeFilter] = useState(assigneeFromUrl);
  const [meId, setMeId] = useState("");
  const [sprintFilter, setSprintFilter] = useState<string | null>(() =>
    sprintFromUrl === null ? null : sprintFromUrl === "all" ? "" : sprintFromUrl
  );
  const toast = useToast();

  async function load() {
    setLoading(true);
    try {
      const [t, m, sprintList, me] = await Promise.all([
        api<CrmTask[]>("/tasks"),
        api<Member[]>("/orgs/members"),
        api<CrmSprint[]>("/sprints"),
        loadOrgMe()
      ]);
      setTasks(t);
      setMembers(m);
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
  }

  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    setTagFilter(tagFromUrl);
  }, [tagFromUrl]);

  useEffect(() => {
    setContactFilter(leadFilter);
  }, [leadFilter]);

  useEffect(() => {
    setDetailTask((prev) => syncOpenTaskWithList(prev, tasks));
  }, [tasks]);

  function openTask(t: CrmTask) {
    const href = setupTaskHref(t);
    if (href) {
      router.push(href);
      return;
    }
    setDetailTask(t);
  }

  const tagOptions = useMemo(() => {
    const set = new Set<string>();
    for (const t of tasks) {
      for (const tag of t.lead_tags || []) {
        if (tag) set.add(tag);
      }
    }
    return Array.from(set).sort((a, b) => tagLabel(a).localeCompare(tagLabel(b), "fa"));
  }, [tasks]);

  const visible = useMemo(() => {
    return tasks.filter((t) => {
      if (contactFilter === "__none__") {
        if (t.lead_id) return false;
      } else if (contactFilter && t.lead_id !== contactFilter) {
        return false;
      }
      if (priorityFilter && String(t.priority || 2) !== priorityFilter) return false;
      if (assigneeFilter === "__me__") {
        if (!meId || t.assignee_id !== meId) return false;
      } else if (assigneeFilter === "__none__") {
        if (t.assignee_id) return false;
      } else if (assigneeFilter && t.assignee_id !== assigneeFilter) {
        return false;
      }
      if (tagFilter && !(t.lead_tags || []).includes(tagFilter)) return false;
      if (dueFilter && !sameCalendarDay(t.due_at, dueFilter)) return false;
      if (sprintFilter === "__none__" && t.sprint_id) return false;
      if (sprintFilter && sprintFilter !== "__none__" && t.sprint_id !== sprintFilter) return false;
      return true;
    });
  }, [tasks, contactFilter, tagFilter, sprintFilter, priorityFilter, assigneeFilter, meId, dueFilter]);

  async function markDone(id: string) {
    setDoneId(id);
    try {
      await api(`/tasks/${id}/done`, { method: "POST" });
      toast.push("انجام شد", "ok");
      await load();
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    } finally {
      setDoneId(null);
    }
  }

  const selectedContact =
    contactFilter && contactFilter !== "__none__" && contactLead?.id === contactFilter
      ? contactLead
      : undefined;

  return (
    <Shell
      title="فهرست وظایف"
      sub="کارهای پیگیری — می‌توانید هر وظیفه را به یک مخاطب وصل کنید"
      actions={
        <div className="task-toolbar">
          <TaskViewToggle
            mode="list"
            leadId={contactFilter || null}
            tag={tagFilter || null}
            sprintId={sprintFilter}
            priority={priorityFilter || null}
            assignee={assigneeFilter || null}
            due={dueFilter || null}
          />
        </div>
      }
    >
      {loading ? (
        <PageLoading />
      ) : (
        <>
          <TaskFilters
            sprints={sprints}
            members={members}
            meId={meId}
            tagOptions={tagOptions}
            sprintFilter={sprintFilter}
            setSprintFilter={setSprintFilter}
            dueFilter={dueFilter}
            setDueFilter={setDueFilter}
            contactFilter={contactFilter}
            setContactFilter={setContactFilter}
            selectedLead={contactLead}
            setSelectedLead={setContactLead}
            tagFilter={tagFilter}
            setTagFilter={setTagFilter}
            priorityFilter={priorityFilter}
            setPriorityFilter={setPriorityFilter}
            assigneeFilter={assigneeFilter}
            setAssigneeFilter={setAssigneeFilter}
            onAddTask={() => setCreateOpen(true)}
          />

          {selectedContact || tagFilter ? (
            <div className="task-lead-filter-bar">
              <span>
                {selectedContact ? (
                  <>
                    فیلتر فهرست: وظایف «<strong>{selectedContact.name}</strong>»
                  </>
                ) : null}
                {selectedContact && tagFilter ? " — " : null}
                {tagFilter ? (
                  <>
                    برچسب «<strong>{tagLabel(tagFilter)}</strong>»
                  </>
                ) : null}
              </span>
              <div className="row-actions">
                <Link className="btn secondary sm" href="/tasks/list">
                  همه وظایف
                </Link>
              </div>
            </div>
          ) : null}

          <Card
            title={
              selectedContact
                ? `وظایف «${selectedContact.name}»`
                : tagFilter
                  ? `وظایف با برچسب «${tagLabel(tagFilter)}»`
                  : "فهرست وظایف"
            }
            help={{
              title: "فهرست وظایف",
              body: "روی وظیفه کلیک کنید تا جزئیات مخاطب یا خود وظیفه باز شود."
            }}
            actions={
              <Link
                className="btn secondary sm"
                href={tasksBoardHref(contactFilter || null, tagFilter || null, sprintFilter, {
                  priority: priorityFilter || null,
                  assignee: assigneeFilter || null,
                  due: dueFilter || null
                })}
              >
                نمایش برد
              </Link>
            }
          >
            {visible.length === 0 ? (
              <EmptyState
                title="وظیفه‌ای نیست"
                text="با دکمه + یک وظیفه بسازید."
                action={<Button onClick={() => setCreateOpen(true)}>وظیفه جدید</Button>}
              />
            ) : (
              <>
                <div className="leads-desktop-only">
                  <table>
                    <thead>
                      <tr>
                        <th>عنوان</th>
                        <th>مخاطب</th>
                        <th>ارجاع</th>
                        <th>سررسید</th>
                        <th>وضعیت</th>
                        <th></th>
                      </tr>
                    </thead>
                    <tbody>
                      {visible.map((t) => {
                        const who = members.find((m) => m.user_id === t.assignee_id);
                        return (
                          <tr
                            key={t.id}
                            className="clickable-row"
                            onClick={() => openTask(t)}
                            role="button"
                            tabIndex={0}
                            onKeyDown={(e) => {
                              if (e.key === "Enter" || e.key === " ") {
                                e.preventDefault();
                                openTask(t);
                              }
                            }}
                          >
                            <td>
                              <div className="work-item-title-cell">
                                <strong>{t.title}</strong>
                              </div>
                              <div className="work-item-chip-row">
                                <PriorityChip priority={t.priority} />
                                {(t.tags || []).slice(0, 3).map((tag) => (
                                  <span key={tag} className="tag-chip tag-chip--static">
                                    {tag}
                                  </span>
                                ))}
                                <WorkItemStats task={t} />
                                {t.story_points ? (
                                  <span className="work-item-sp">{t.story_points} SP</span>
                                ) : null}
                              </div>
                              {t.message ? <div className="hint">{t.message}</div> : null}
                            </td>
                            <td>
                              {t.lead_name ? (
                                t.lead_name
                              ) : (
                                <span className="hint">بدون مخاطب</span>
                              )}
                            </td>
                            <td>
                              {who ? (
                                <span className="member-cell">
                                  <MemberAvatar member={who} />
                                  {memberLabel(who)}
                                </span>
                              ) : (
                                "—"
                              )}
                            </td>
                            <td>{t.due_at ? formatJalali(t.due_at) : "—"}</td>
                            <td>
                              <Badge
                                tone={
                                  t.status === "open"
                                    ? "accent"
                                    : t.status === "done"
                                      ? "success"
                                      : "accent"
                                }
                              >
                                {TASK_STATUS_LABELS[t.status] || t.status}
                              </Badge>
                            </td>
                            <td className="row-actions" onClick={(e) => e.stopPropagation()}>
                              {t.status === "open" || t.status === "in_progress" ? (
                                <Button
                                  variant="secondary"
                                  size="sm"
                                  loading={doneId === t.id}
                                  onClick={() => markDone(t.id)}
                                >
                                  انجام شد
                                </Button>
                              ) : null}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
                <div className="leads-mobile-only">
                  <div className="leads-card-list">
                    {visible.map((t) => {
                      const who = members.find((m) => m.user_id === t.assignee_id);
                      return (
                        <article
                          key={t.id}
                          className="leads-card"
                          onClick={() => openTask(t)}
                          role="button"
                          tabIndex={0}
                          onKeyDown={(e) => {
                            if (e.key === "Enter" || e.key === " ") {
                              e.preventDefault();
                              openTask(t);
                            }
                          }}
                        >
                          <div className="leads-card-top">
                            <div>
                              <div className="work-item-card-top">
                                <PriorityChip priority={t.priority} />
                              </div>
                              <h3 className="leads-card-name">{t.title}</h3>
                              {t.message ? <div className="hint">{t.message}</div> : null}
                              <div className="leads-card-meta">
                                {t.lead_name ? (
                                  <span className="lead-task-link">{t.lead_name}</span>
                                ) : (
                                  <span className="hint">بدون مخاطب</span>
                                )}
                                <span className="member-cell">
                                  {who ? <MemberAvatar member={who} /> : null}
                                  {who ? memberLabel(who) : "—"}
                                </span>
                                <span>{t.due_at ? formatJalali(t.due_at) : "—"}</span>
                                <Badge
                                  tone={
                                    t.status === "open"
                                      ? "accent"
                                      : t.status === "done"
                                        ? "success"
                                        : "accent"
                                  }
                                >
                                  {TASK_STATUS_LABELS[t.status] || t.status}
                                </Badge>
                              </div>
                              <div className="work-item-chip-row">
                                {(t.tags || []).map((tag) => (
                                  <span key={tag} className="tag-chip tag-chip--static">
                                    {tag}
                                  </span>
                                ))}
                                <WorkItemStats task={t} />
                                {t.story_points ? (
                                  <span className="work-item-sp">{t.story_points} SP</span>
                                ) : null}
                              </div>
                            </div>
                            {t.status === "open" || t.status === "in_progress" ? (
                              <Button
                                variant="secondary"
                                size="sm"
                                loading={doneId === t.id}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  void markDone(t.id);
                                }}
                              >
                                انجام شد
                              </Button>
                            ) : null}
                          </div>
                        </article>
                      );
                    })}
                  </div>
                </div>
              </>
            )}
          </Card>
        </>
      )}
      <TaskDetailModal
        open={!!detailTask}
        task={detailTask}
        members={members}
        onClose={() => setDetailTask(null)}
        onChanged={load}
      />
      <TaskCreateModal
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        onCreated={load}
        members={members}
        sprints={sprints}
        defaultLeadId={leadFilter}
        defaultSprintId={sprintFilter && sprintFilter !== "__none__" ? sprintFilter : ""}
      />
    </Shell>
  );
}

/**
 * output: export prerenders this page, and useSearchParams() has no value during a static
 * render, so Next requires the consumer to sit inside a Suspense boundary.
 */
export default function TasksListPage() {
  return (
    <Suspense fallback={null}>
      <TasksListPageInner />
    </Suspense>
  );
}
