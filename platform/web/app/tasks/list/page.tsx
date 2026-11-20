"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import Shell from "@/components/Shell";
import { Button } from "@/components/ui/Button";
import { Badge, Card, EmptyState } from "@/components/ui/Card";
import { PageLoading } from "@/components/ui/Spinner";
import { TaskCreateModal } from "@/components/crm/TaskCreateModal";
import { TaskDetailModal } from "@/components/crm/TaskDetailModal";
import { LeadModal } from "@/components/crm/LeadModal";
import { api, mediaUrl } from "@/lib/api";
import { loadOrgMe } from "@/lib/me-cache";
import { useToast } from "@/components/ui/Toast";
import { formatJalali } from "@/lib/jalali";
import {
  TaskViewToggle,
  TASK_STATUS_LABELS,
  memberLabel,
  initials,
  MemberAvatar,
  tagLabel,
  tasksBoardHref,
  activeSprintId,
  setupTaskHref,
  leadHref,
  type CrmTask,
  type CrmSprint,
  type Lead,
  type Member
} from "@/components/crm/shared";
import { SearchSelect } from "@/components/ui/SearchSelect";
import { PriorityChip, WorkItemStats } from "@/components/crm/workItems";

export default function TasksListPage() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const leadFilter = searchParams.get("lead") || "";
  const tagFromUrl = searchParams.get("tag") || "";
  const sprintFromUrl = searchParams.get("sprint");
  const [tasks, setTasks] = useState<CrmTask[]>([]);
  const [members, setMembers] = useState<Member[]>([]);
  const [leads, setLeads] = useState<Lead[]>([]);
  const [sprints, setSprints] = useState<CrmSprint[]>([]);
  const [createOpen, setCreateOpen] = useState(false);
  const [detailTask, setDetailTask] = useState<CrmTask | null>(null);
  const [detailLead, setDetailLead] = useState<Lead | null>(null);
  const [loading, setLoading] = useState(true);
  const [doneId, setDoneId] = useState<string | null>(null);
  const [tagFilter, setTagFilter] = useState(tagFromUrl);
  const [priorityFilter, setPriorityFilter] = useState("");
  const [assigneeFilter, setAssigneeFilter] = useState("");
  const [meId, setMeId] = useState("");
  const [sprintFilter, setSprintFilter] = useState<string | null>(() =>
    sprintFromUrl === null ? null : sprintFromUrl === "all" ? "" : sprintFromUrl
  );
  const toast = useToast();

  async function load() {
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
  }

  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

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

  function openTask(t: CrmTask) {
    const href = setupTaskHref(t);
    if (href) {
      router.push(href);
      return;
    }
    setDetailLead(null);
    setDetailTask(t);
  }

  const tagOptions = useMemo(() => {
    const set = new Set<string>();
    for (const l of leads) {
      for (const t of l.tags || []) {
        if (t) set.add(t);
      }
    }
    return Array.from(set).sort((a, b) => tagLabel(a).localeCompare(tagLabel(b), "fa"));
  }, [leads]);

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

  const visible = useMemo(() => {
    return tasks.filter((t) => {
      if (leadFilter && t.lead_id !== leadFilter) return false;
      if (priorityFilter && String(t.priority || 2) !== priorityFilter) return false;
      if (assigneeFilter === "__me__") {
        if (!meId || t.assignee_id !== meId) return false;
      } else if (assigneeFilter === "__none__") {
        if (t.assignee_id) return false;
      } else if (assigneeFilter && t.assignee_id !== assigneeFilter) {
        return false;
      }
      if (tagFilter) {
        const lead = t.lead_id ? leadById.get(t.lead_id) : undefined;
        if (!lead || !(lead.tags || []).includes(tagFilter)) return false;
      }
      if (sprintFilter === "__none__" && t.sprint_id) return false;
      if (sprintFilter && sprintFilter !== "__none__" && t.sprint_id !== sprintFilter) return false;
      return true;
    });
  }, [tasks, leadFilter, tagFilter, leadById, sprintFilter, priorityFilter, assigneeFilter, meId]);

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

  const filterLead = leadFilter ? leadById.get(leadFilter) : undefined;

  return (
    <Shell
      title="فهرست وظایف"
      sub="کارهای پیگیری — می‌توانید هر وظیفه را به یک مخاطب وصل کنید"
      actions={
        <div className="task-toolbar">
          <button
            type="button"
            className="icon-btn task-add-btn"
            aria-label="وظیفه جدید"
            onClick={() => setCreateOpen(true)}
          >
            +
          </button>
          <TaskViewToggle
            mode="list"
            leadId={leadFilter || null}
            tag={tagFilter || null}
            sprintId={sprintFilter}
          />
        </div>
      }
    >
      {loading ? (
        <PageLoading />
      ) : (
        <>
          <div className="task-list-filters">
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
            {tagFilter ? (
              <button type="button" className="btn secondary sm" onClick={() => setTagFilter("")}>
                پاک برچسب
              </button>
            ) : null}
          </div>

          {filterLead || tagFilter ? (
            <div className="task-lead-filter-bar">
              <span>
                {filterLead ? (
                  <>
                    فیلتر فهرست: وظایف «<strong>{filterLead.name}</strong>»
                  </>
                ) : null}
                {filterLead && tagFilter ? " — " : null}
                {tagFilter ? (
                  <>
                    برچسب «<strong>{tagLabel(tagFilter)}</strong>»
                  </>
                ) : null}
              </span>
              <div className="row-actions">
                {filterLead ? (
                  <Link className="btn secondary sm" href={leadHref(filterLead.id)}>
                    کارت مخاطب
                  </Link>
                ) : null}
                <Link className="btn secondary sm" href="/tasks/list">
                  همه وظایف
                </Link>
              </div>
            </div>
          ) : null}

          <Card
            title={
              filterLead
                ? `وظایف «${filterLead.name}»`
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
                href={tasksBoardHref(leadFilter || null, tagFilter || null, sprintFilter)}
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
                        const lead = t.lead_id ? leadById.get(t.lead_id) : undefined;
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
                              {lead ? lead.name : <span className="hint">بدون مخاطب</span>}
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
                      const lead = t.lead_id ? leadById.get(t.lead_id) : undefined;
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
                                {lead ? (
                                  <span className="lead-task-link">{lead.name}</span>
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
      <LeadModal
        open={!!detailLead}
        lead={detailLead}
        members={members}
        onClose={() => setDetailLead(null)}
        onChanged={load}
        onTaskOpen={(task) => {
          setDetailLead(null);
          setDetailTask(task);
        }}
      />
      <TaskDetailModal
        open={!!detailTask}
        task={detailTask}
        members={members}
        leads={leads}
        onClose={() => setDetailTask(null)}
        onChanged={load}
      />
      <TaskCreateModal
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        onCreated={load}
        members={members}
        leads={leads}
        sprints={sprints}
        defaultLeadId={leadFilter}
      />
    </Shell>
  );
}
