"use client";

import Link from "next/link";
import { Suspense, useCallback, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import Shell from "@/components/Shell";
import { TaskCreateModal } from "@/components/crm/TaskCreateModal";
import { TaskDetailModal } from "@/components/crm/TaskDetailModal";
import type { CrmSprint, CrmTask, Lead, Member } from "@/components/crm/shared";
import { TASK_STATUS_LABELS, syncOpenTaskWithList } from "@/components/crm/shared";
import { Badge, Card, EmptyState } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { PageLoading } from "@/components/ui/Spinner";
import { useToast } from "@/components/ui/Toast";
import { api } from "@/lib/api";
import { formatJalali } from "@/lib/jalali";

function SprintDetailPageInner() {
  const sprintId = useSearchParams().get("sprint") || "";
  const [sprint, setSprint] = useState<CrmSprint | null>(null);
  const [tasks, setTasks] = useState<CrmTask[]>([]);
  const [members, setMembers] = useState<Member[]>([]);
  const [leads, setLeads] = useState<Lead[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [createOpen, setCreateOpen] = useState(false);
  const [detailTask, setDetailTask] = useState<CrmTask | null>(null);
  const toast = useToast();

  const load = useCallback(async () => {
    setLoading(true);
    setLoadError("");
    try {
      const [nextSprint, nextTasks, nextMembers, nextLeads] = await Promise.all([
        api<CrmSprint>(`/sprints/${encodeURIComponent(sprintId)}`),
        api<CrmTask[]>(`/tasks?sprint_id=${encodeURIComponent(sprintId)}`),
        api<Member[]>("/orgs/members"),
        api<Lead[]>("/leads")
      ]);
      setSprint(nextSprint);
      setTasks(nextTasks);
      setMembers(nextMembers);
      setLeads(nextLeads);
    } catch (error) {
      const message = error instanceof Error ? error.message : "خطا";
      setLoadError(message);
      toast.push(message, "err");
    } finally {
      setLoading(false);
    }
  }, [sprintId, toast]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    setDetailTask((current) => syncOpenTaskWithList(current, tasks));
  }, [tasks]);

  if (loading && !sprint) {
    return <Shell title="اسپرینت" sub=""><PageLoading /></Shell>;
  }

  if (loadError && !sprint) {
    return (
      <Shell title="خطا در دریافت اسپرینت" sub="">
        <Card>
          <EmptyState
            title={loadError}
            action={
              <div className="row-actions">
                <Button onClick={() => void load()}>تلاش دوباره</Button>
                <Link className="btn secondary" href="/sprints">بازگشت</Link>
              </div>
            }
          />
        </Card>
      </Shell>
    );
  }

  if (!sprint) {
    return (
      <Shell title="اسپرینت یافت نشد" sub="">
        <Card>
          <EmptyState
            title="این اسپرینت در دسترس نیست"
            action={<Link className="btn secondary" href="/sprints">بازگشت به اسپرینت‌ها</Link>}
          />
        </Card>
      </Shell>
    );
  }

  return (
    <Shell
      title={sprint.title}
      sub={sprint.goal || "وظایف این اسپرینت"}
      actions={<Button onClick={() => setCreateOpen(true)}>وظیفه جدید</Button>}
    >
      <Card
        title="وظایف"
        actions={
          sprint.starts_on || sprint.ends_on ? (
            <span className="hint">
              {sprint.starts_on ? formatJalali(sprint.starts_on) : "—"} تا{" "}
              {sprint.ends_on ? formatJalali(sprint.ends_on) : "—"}
            </span>
          ) : null
        }
      >
        {tasks.length === 0 ? (
          <EmptyState
            title="هنوز وظیفه‌ای در این اسپرینت نیست"
            text="وظیفه‌ها را بسازید و در صورت نیاز به مخاطب مرتبط وصل کنید."
            action={<Button onClick={() => setCreateOpen(true)}>افزودن وظیفه</Button>}
          />
        ) : (
          <div className="leads-card-list">
            {tasks.map((task) => {
              const lead = task.lead_id ? leads.find((item) => item.id === task.lead_id) : null;
              const assignee = members.find((item) => item.user_id === task.assignee_id);
              return (
                <article
                  className="leads-card clickable-row"
                  key={task.id}
                  onClick={() => setDetailTask(task)}
                  role="button"
                  tabIndex={0}
                  onKeyDown={(event) => {
                    if (event.key === "Enter" || event.key === " ") {
                      event.preventDefault();
                      setDetailTask(task);
                    }
                  }}
                >
                  <div className="leads-card-top">
                    <div>
                      <h3 className="leads-card-name">{task.title}</h3>
                      {task.message ? <p className="hint">{task.message}</p> : null}
                      <div className="leads-card-meta">
                        <span>{lead?.name || "بدون مخاطب"}</span>
                        <span>{assignee?.display_name || assignee?.phone || "بدون ارجاع"}</span>
                        <span>{task.due_at ? formatJalali(task.due_at) : "بدون سررسید"}</span>
                      </div>
                    </div>
                    <Badge tone={task.status === "done" ? "success" : "accent"}>
                      {TASK_STATUS_LABELS[task.status] || task.status}
                    </Badge>
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </Card>

      <TaskCreateModal
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        onCreated={load}
        members={members}
        sprints={[sprint]}
        defaultSprintId={sprint.id}
        defaultSprintTitle={sprint.title}
      />
      <TaskDetailModal
        open={!!detailTask}
        task={detailTask}
        members={members}
        onClose={() => setDetailTask(null)}
        onChanged={load}
      />
    </Shell>
  );
}

/**
 * output: export prerenders this page, and useSearchParams() has no value during a static
 * render, so Next requires the consumer to sit inside a Suspense boundary.
 */
export default function SprintDetailPage() {
  return (
    <Suspense fallback={null}>
      <SprintDetailPageInner />
    </Suspense>
  );
}
