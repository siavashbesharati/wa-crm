"use client";

import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import Shell from "@/components/Shell";
import { TaskCreateModal } from "@/components/crm/TaskCreateModal";
import { TaskDetailModal } from "@/components/crm/TaskDetailModal";
import { PageLoading } from "@/components/ui/Spinner";
import { useToast } from "@/components/ui/Toast";
import { api } from "@/lib/api";
import {
  gregorianToJalali,
  jalaliMonthLength,
  jalaliToGregorian,
  jalaliToIso,
  PERSIAN_MONTHS,
  todayJalali
} from "@/lib/jalali";
import {
  TaskViewToggle,
  TASK_STATUS_DOT,
  TASK_STATUS_LABELS,
  setupTaskHref,
  type CrmTask,
  type Member
} from "@/components/crm/shared";

const WEEKDAYS = ["شنبه", "یکشنبه", "دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه"];
const FA_DIGITS = ["۰", "۱", "۲", "۳", "۴", "۵", "۶", "۷", "۸", "۹"];
type JalaliDate = [number, number, number];

function fa(value: number | string) {
  return String(value).replace(/\d/g, (digit) => FA_DIGITS[Number(digit)]);
}

function dateParam(date: JalaliDate) {
  return `${date[0]}-${String(date[1]).padStart(2, "0")}-${String(date[2]).padStart(2, "0")}`;
}

function parseDate(value: string | null): JalaliDate | null {
  if (!value) return null;
  const match = value.match(/^(\d{3,4})-(\d{1,2})-(\d{1,2})$/);
  if (!match) return null;
  const date: JalaliDate = [Number(match[1]), Number(match[2]), Number(match[3])];
  if (
    date[1] < 1 ||
    date[1] > 12 ||
    date[2] < 1 ||
    date[2] > jalaliMonthLength(date[0], date[1])
  ) {
    return null;
  }
  return date;
}

function gregorianKey(year: number, month: number, day: number) {
  return `${year}-${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
}

function taskDateKey(task: CrmTask) {
  if (!task.due_at) return "";
  const date = new Date(task.due_at);
  if (Number.isNaN(date.getTime())) return "";
  const jalali = gregorianToJalali(date.getFullYear(), date.getMonth() + 1, date.getDate());
  return dateParam(jalali);
}

function TasksCalendarPageInner() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const toast = useToast();
  const [tasks, setTasks] = useState<CrmTask[]>([]);
  const [members, setMembers] = useState<Member[]>([]);
  const [selectedTask, setSelectedTask] = useState<CrmTask | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [createDueAt, setCreateDueAt] = useState("");
  const [selectedDate, setSelectedDate] = useState<JalaliDate | null>(null);
  const [view, setView] = useState<"month" | "day">("month");
  const [loading, setLoading] = useState(true);

  const load = useCallback(
    async (showLoading = true) => {
      if (showLoading) setLoading(true);
      try {
        const [taskList, memberList] = await Promise.all([
          api<CrmTask[]>("/tasks"),
          api<Member[]>("/orgs/members")
        ]);
        setTasks(taskList);
        setMembers(memberList);
      } catch (error) {
        toast.push(error instanceof Error ? error.message : "خطا", "err");
      } finally {
        if (showLoading) setLoading(false);
      }
    },
    [toast]
  );

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    const urlView = searchParams.get("view");
    setView(urlView === "day" ? "day" : "month");
    setSelectedDate(parseDate(searchParams.get("date")) || todayJalali());
  }, [searchParams]);

  const tasksByDate = useMemo(() => {
    const grouped = new Map<string, CrmTask[]>();
    for (const task of tasks) {
      const key = taskDateKey(task);
      if (!key) continue;
      const dayTasks = grouped.get(key) || [];
      dayTasks.push(task);
      grouped.set(key, dayTasks);
    }
    for (const dayTasks of grouped.values()) {
      dayTasks.sort((a, b) => (a.due_at || "").localeCompare(b.due_at || ""));
    }
    return grouped;
  }, [tasks]);

  const calendarDays = useMemo(() => {
    if (!selectedDate) return [];
    const [year, month] = selectedDate;
    const [gy, gm, gd] = jalaliToGregorian(year, month, 1);
    const firstDayOffset = (new Date(gy, gm - 1, gd).getDay() + 1) % 7;
    return Array.from({ length: 42 }, (_, index) => {
      const day = index - firstDayOffset + 1;
      const date = new Date(gy, gm - 1, day);
      const jalali = gregorianToJalali(
        date.getFullYear(),
        date.getMonth() + 1,
        date.getDate()
      );
      return { date: jalali, inMonth: jalali[0] === year && jalali[1] === month };
    });
  }, [selectedDate]);

  function navigateTo(date: JalaliDate, nextView: "month" | "day") {
    setSelectedDate(date);
    setView(nextView);
    const params = new URLSearchParams();
    params.set("view", nextView);
    params.set("date", dateParam(date));
    router.replace(`/tasks/calendar?${params.toString()}`, { scroll: false });
  }

  function movePeriod(direction: -1 | 1) {
    if (!selectedDate) return;
    const [year, month, day] = selectedDate;
    if (view === "month") {
      const nextMonth = month + direction;
      const nextYear = year + (nextMonth < 1 ? -1 : nextMonth > 12 ? 1 : 0);
      const normalizedMonth = nextMonth < 1 ? 12 : nextMonth > 12 ? 1 : nextMonth;
      navigateTo(
        [nextYear, normalizedMonth, Math.min(day, jalaliMonthLength(nextYear, normalizedMonth))],
        view
      );
      return;
    }

    const [gy, gm, gd] = jalaliToGregorian(year, month, day);
    const nextDate = new Date(gy, gm - 1, gd + direction);
    navigateTo(
      gregorianToJalali(nextDate.getFullYear(), nextDate.getMonth() + 1, nextDate.getDate()),
      view
    );
  }

  function openTask(task: CrmTask) {
    const href = setupTaskHref(task);
    if (href) {
      router.push(href);
      return;
    }
    setSelectedTask(task);
  }

  function openCreate(date: JalaliDate) {
    setCreateDueAt(jalaliToIso(date[0], date[1], date[2]));
    setCreateOpen(true);
  }

  if (loading || !selectedDate) {
    return (
      <Shell title="تقویم وظایف" sub="وظایف سررسیددار را در تقویم شمسی ببینید">
        <PageLoading />
      </Shell>
    );
  }

  const [year, month, day] = selectedDate;
  const selectedDateKey = dateParam(selectedDate);
  const currentTasks = tasksByDate.get(selectedDateKey) || [];
  const isToday = dateParam(todayJalali()) === selectedDateKey;
  const title =
    view === "month"
      ? `${PERSIAN_MONTHS[month - 1]} ${fa(year)}`
      : `${fa(day)} ${PERSIAN_MONTHS[month - 1]} ${fa(year)}`;

  return (
    <Shell
      title="تقویم وظایف"
      sub="وظایف سررسیددار را در تقویم شمسی ببینید"
      actions={<TaskViewToggle mode="calendar" />}
    >
      <section className="task-calendar" aria-label="تقویم وظایف">
        <div className="task-calendar-toolbar">
          <div className="task-calendar-navigation">
            <button type="button" className="btn secondary sm" onClick={() => movePeriod(-1)}>
              قبلی
            </button>
            <button type="button" className="btn secondary sm" onClick={() => movePeriod(1)}>
              بعدی
            </button>
            <button
              type="button"
              className="btn secondary sm"
              onClick={() => navigateTo(todayJalali(), view)}
            >
              امروز
            </button>
          </div>
          <h2>{title}</h2>
          <div className="view-toggle task-calendar-mode">
            <button
              type="button"
              className={view === "day" ? "active" : ""}
              onClick={() => navigateTo(selectedDate, "day")}
            >
              روز
            </button>
            <button
              type="button"
              className={view === "month" ? "active" : ""}
              onClick={() => navigateTo(selectedDate, "month")}
            >
              ماه
            </button>
          </div>
        </div>

        {view === "month" ? (
          <div className="task-calendar-month" role="grid" aria-label={title}>
            {WEEKDAYS.map((weekday) => (
              <div className="task-calendar-weekday" role="columnheader" key={weekday}>
                {weekday}
              </div>
            ))}
            {calendarDays.map(({ date, inMonth }, index) => {
              const key = dateParam(date);
              const dayTasks = tasksByDate.get(key) || [];
              return (
                <div
                  className={`task-calendar-cell${inMonth ? "" : " outside"}${key === selectedDateKey ? " selected" : ""}`}
                  role="gridcell"
                  key={`${key}-${index}`}
                  title={dayTasks.length ? `${fa(dayTasks.length)} وظیفه` : "افزودن وظیفه"}
                  onClick={(event) => {
                    const target = event.target;
                    if (!(target instanceof Element)) return;
                    if (target.closest("button, .task-calendar-more")) return;
                    openCreate(date);
                  }}
                  onKeyDown={(event) => {
                    if (
                      event.target === event.currentTarget &&
                      (event.key === "Enter" || event.key === " ")
                    ) {
                      event.preventDefault();
                      openCreate(date);
                    }
                  }}
                  tabIndex={0}
                >
                  <button
                    type="button"
                    className={`task-calendar-date${key === dateParam(todayJalali()) ? " today" : ""}`}
                    aria-label={`${date[2]} ${PERSIAN_MONTHS[date[1] - 1]} ${date[0]}`}
                    onClick={() => navigateTo(date, "day")}
                  >
                    {fa(date[2])}
                  </button>
                  <div className="task-calendar-cell-tasks">
                    {dayTasks.slice(0, 3).map((task) => (
                      <button
                        key={task.id}
                        type="button"
                        className={`task-calendar-item status-${TASK_STATUS_DOT[task.status] || "new"}`}
                        title={`${task.title} — ${TASK_STATUS_LABELS[task.status] || task.status}`}
                        onClick={() => openTask(task)}
                      >
                        {task.title}
                      </button>
                    ))}
                    {dayTasks.length > 3 ? (
                      <span className="task-calendar-more">
                        {fa(`+${dayTasks.length - 3} مورد دیگر`)}
                      </span>
                    ) : null}
                  </div>
                </div>
              );
            })}
          </div>
        ) : (
          <div className="task-calendar-day">
            <div className="task-calendar-day-heading">
              <span>{WEEKDAYS[(new Date(...jalaliToGregorian(year, month, day)).getDay() + 1) % 7]}</span>
              <strong>{fa(day)}</strong>
              <span>{PERSIAN_MONTHS[month - 1]} {fa(year)}</span>
              {isToday ? <span className="task-calendar-today-label">امروز</span> : null}
              <button
                type="button"
                className="btn task-calendar-add-task"
                onClick={() => openCreate(selectedDate)}
              >
                افزودن وظیفه
              </button>
            </div>
            {currentTasks.length ? (
              <div className="task-calendar-day-list">
                {currentTasks.map((task) => (
                  <button
                    type="button"
                    key={task.id}
                    className={`task-calendar-day-task status-${TASK_STATUS_DOT[task.status] || "new"}`}
                    onClick={() => openTask(task)}
                  >
                    <span className="task-calendar-task-dot" />
                    <span className="task-calendar-task-copy">
                      <strong>{task.title}</strong>
                      {task.lead_name ? <small>{task.lead_name}</small> : null}
                    </span>
                    <span className="task-calendar-task-status">
                      {TASK_STATUS_LABELS[task.status] || task.status}
                    </span>
                  </button>
                ))}
              </div>
            ) : (
              <div className="task-calendar-empty">برای این روز وظیفه‌ای ثبت نشده است.</div>
            )}
          </div>
        )}
      </section>
      <TaskDetailModal
        open={!!selectedTask}
        task={selectedTask}
        members={members}
        onClose={() => setSelectedTask(null)}
        onChanged={() => load(false)}
      />
      <TaskCreateModal
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        onCreated={() => load(false)}
        members={members}
        defaultDueAt={createDueAt}
      />
    </Shell>
  );
}

/**
 * output: export prerenders this page, and useSearchParams() has no value during a static
 * render, so Next requires the consumer to sit inside a Suspense boundary.
 */
export default function TasksCalendarPage() {
  return (
    <Suspense fallback={null}>
      <TasksCalendarPageInner />
    </Suspense>
  );
}
