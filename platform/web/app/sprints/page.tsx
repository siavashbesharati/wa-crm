"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { Button } from "@/components/ui/Button";
import { Card, EmptyState } from "@/components/ui/Card";
import { PageLoading } from "@/components/ui/Spinner";
import { PersianDateRangeField } from "@/components/ui/PersianDateRangeField";
import { useToast } from "@/components/ui/Toast";
import { api } from "@/lib/api";
import { formatJalali } from "@/lib/jalali";
import type { CrmSprint } from "@/components/crm/shared";

function dateOnly(value: string) {
  return value ? value.slice(0, 10) : null;
}

export default function SprintsPage() {
  const [sprints, setSprints] = useState<CrmSprint[]>([]);
  const [title, setTitle] = useState("");
  const [goal, setGoal] = useState("");
  const [startsOn, setStartsOn] = useState("");
  const [endsOn, setEndsOn] = useState("");
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [saving, setSaving] = useState(false);
  const toast = useToast();

  const load = useCallback(async () => {
    setLoading(true);
    setLoadError("");
    try {
      const nextSprints = await api<CrmSprint[]>("/sprints");
      setSprints(nextSprints);
      const previousSprintEnds = nextSprints
        .map((sprint) => sprint.ends_on || "")
        .filter(Boolean)
        .sort();
      const previousSprintEnd = previousSprintEnds[previousSprintEnds.length - 1] || "";
      setStartsOn(previousSprintEnd);
    } catch (error) {
      const message = error instanceof Error ? error.message : "خطا";
      setLoadError(message);
      toast.push(message, "err");
    } finally {
      setLoading(false);
    }
  }, [toast]);

  useEffect(() => {
    void load();
  }, [load]);

  async function createSprint(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const cleanTitle = title.trim();
    if (!cleanTitle) {
      toast.push("عنوان اسپرینت را وارد کنید", "err");
      return;
    }

    setSaving(true);
    try {
      const createdSprint = await api<CrmSprint>("/sprints", {
        method: "POST",
        body: JSON.stringify({
          title: cleanTitle,
          goal: goal.trim(),
          starts_on: dateOnly(startsOn),
          ends_on: dateOnly(endsOn)
        })
      });
      setTitle("");
      setGoal("");
      setStartsOn(createdSprint.ends_on || "");
      setEndsOn("");
      toast.push("اسپرینت ایجاد شد", "ok");
      await load();
    } catch (error) {
      toast.push(error instanceof Error ? error.message : "خطا", "err");
    } finally {
      setSaving(false);
    }
  }

  return (
    <Shell title="اسپرینت‌ها" sub="یک بازه کاری بسازید و وظایف تیم را به آن اضافه کنید">
      <div className="dash-home">
        <Card title="اسپرینت جدید">
          <form className="form-grid" onSubmit={createSprint}>
            <label>
              عنوان
              <input
                required
                maxLength={160}
                value={title}
                onChange={(event) => setTitle(event.target.value)}
                placeholder="مثلاً برنامه‌های این هفته"
              />
            </label>
            <label className="full">
              هدف اسپرینت
              <textarea
                rows={2}
                value={goal}
                onChange={(event) => setGoal(event.target.value)}
                placeholder="در این بازه می‌خواهیم به چه نتیجه‌ای برسیم؟"
              />
            </label>
            <PersianDateRangeField
              startValue={startsOn}
              endValue={endsOn}
              onChange={(start, end) => {
                setStartsOn(start);
                setEndsOn(end);
              }}
              label="بازه اسپرینت"
            />
            <div className="full">
              <Button type="submit" loading={saving}>ایجاد اسپرینت</Button>
            </div>
          </form>
        </Card>

        <Card title="اسپرینت‌های ساخته‌شده">
          {loading ? (
            <PageLoading />
          ) : loadError && sprints.length === 0 ? (
            <EmptyState
              title={loadError}
              action={
                <div className="row-actions">
                  <Button onClick={() => void load()}>تلاش دوباره</Button>
                  <Link className="btn secondary" href="/home">بازگشت</Link>
                </div>
              }
            />
          ) : sprints.length === 0 ? (
            <EmptyState title="هنوز اسپرینتی ندارید" text="از فرم بالا اولین اسپرینت را بسازید." />
          ) : (
            <div className="leads-card-list">
              {sprints.map((sprint) => (
                <article className="leads-card" key={sprint.id}>
                  <div className="leads-card-top">
                    <div>
                      <h3 className="leads-card-name">{sprint.title}</h3>
                      {sprint.goal ? <p className="hint">{sprint.goal}</p> : null}
                      {sprint.starts_on || sprint.ends_on ? (
                        <div className="leads-card-meta">
                          <span>شروع: {sprint.starts_on ? formatJalali(sprint.starts_on) : "—"}</span>
                          <span>پایان: {sprint.ends_on ? formatJalali(sprint.ends_on) : "—"}</span>
                        </div>
                      ) : null}
                    </div>
                    <Link className="btn secondary sm" href={`/sprints/${sprint.id}`}>
                      وظایف اسپرینت
                    </Link>
                  </div>
                </article>
              ))}
            </div>
          )}
        </Card>
      </div>
    </Shell>
  );
}
