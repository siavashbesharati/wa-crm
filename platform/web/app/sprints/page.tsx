"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { Button } from "@/components/ui/Button";
import { Card, EmptyState } from "@/components/ui/Card";
import { Modal } from "@/components/ui/Modal";
import { PageLoading } from "@/components/ui/Spinner";
import { PersianDateRangeField } from "@/components/ui/PersianDateRangeField";
import { useToast } from "@/components/ui/Toast";
import { api } from "@/lib/api";
import { formatJalali } from "@/lib/jalali";
import type { CrmSprint } from "@/components/crm/shared";

function dateOnly(value: string) {
  return value ? value.slice(0, 10) : null;
}

const sprintNumberWords = [
  "",
  "یک",
  "دو",
  "سه",
  "چهار",
  "پنج",
  "شش",
  "هفت",
  "هشت",
  "نه",
  "ده"
];

function sprintTitleNumber(title: string) {
  const match = title.match(/^اسپرینت شماره (.+)$/);
  if (!match) return 0;
  const wordIndex = sprintNumberWords.indexOf(match[1]);
  if (wordIndex > 0) return wordIndex;
  const digits = match[1]
    .replace(/[۰-۹]/g, (digit) => String("۰۱۲۳۴۵۶۷۸۹".indexOf(digit)))
    .replace(/[٠-٩]/g, (digit) => String("٠١٢٣٤٥٦٧٨٩".indexOf(digit)));
  const number = Number(digits);
  return Number.isInteger(number) && number > 0 ? number : 0;
}

function nextSprintTitle(sprints: CrmSprint[]) {
  const lastNumber = Math.max(
    sprints.length,
    ...sprints.map((sprint) => sprintTitleNumber(sprint.title))
  );
  const number = lastNumber + 1;
  const name = sprintNumberWords[number] || new Intl.NumberFormat("fa-IR").format(number);
  return `اسپرینت شماره ${name}`;
}

export default function SprintsPage() {
  const [sprints, setSprints] = useState<CrmSprint[]>([]);
  const [goal, setGoal] = useState("");
  const [startsOn, setStartsOn] = useState("");
  const [endsOn, setEndsOn] = useState("");
  const [editingSprint, setEditingSprint] = useState<CrmSprint | null>(null);
  const [editTitle, setEditTitle] = useState("");
  const [editGoal, setEditGoal] = useState("");
  const [editStartsOn, setEditStartsOn] = useState("");
  const [editEndsOn, setEditEndsOn] = useState("");
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [saving, setSaving] = useState(false);
  const [savingEdit, setSavingEdit] = useState(false);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const toast = useToast();
  const createTitle = nextSprintTitle(sprints);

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
    setSaving(true);
    try {
      const createdSprint = await api<CrmSprint>("/sprints", {
        method: "POST",
        body: JSON.stringify({
          title: createTitle,
          goal: goal.trim(),
          starts_on: dateOnly(startsOn),
          ends_on: dateOnly(endsOn)
        })
      });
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

  function startEditing(sprint: CrmSprint) {
    setEditingSprint(sprint);
    setEditTitle(sprint.title);
    setEditGoal(sprint.goal || "");
    setEditStartsOn(sprint.starts_on || "");
    setEditEndsOn(sprint.ends_on || "");
  }

  async function updateSprint(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!editingSprint) return;
    setSavingEdit(true);
    try {
      await api<CrmSprint>(`/sprints/${editingSprint.id}`, {
        method: "PATCH",
        body: JSON.stringify({
          title: editTitle.trim(),
          goal: editGoal.trim(),
          starts_on: dateOnly(editStartsOn),
          ends_on: dateOnly(editEndsOn)
        })
      });
      setEditingSprint(null);
      toast.push("اسپرینت ویرایش شد", "ok");
      await load();
    } catch (error) {
      toast.push(error instanceof Error ? error.message : "خطا", "err");
    } finally {
      setSavingEdit(false);
    }
  }

  async function deleteSprint(sprint: CrmSprint) {
    const confirmed = window.confirm(
      `اسپرینت «${sprint.title}» حذف شود؟ وظایف آن باقی می‌مانند و از این اسپرینت جدا می‌شوند.`
    );
    if (!confirmed) return;
    setDeletingId(sprint.id);
    try {
      await api(`/sprints/${sprint.id}`, { method: "DELETE" });
      if (editingSprint?.id === sprint.id) setEditingSprint(null);
      toast.push("اسپرینت حذف شد", "ok");
      await load();
    } catch (error) {
      toast.push(error instanceof Error ? error.message : "خطا", "err");
    } finally {
      setDeletingId(null);
    }
  }

  return (
    <Shell title="اسپرینت‌ها" sub="یک بازه کاری بسازید و وظایف تیم را به آن اضافه کنید">
      <div className="dash-home">
        <Card title={`افزودن ${createTitle}`}>
          <form className="sprint-create-row" onSubmit={createSprint}>
            <label>
              هدف اسپرینت
              <input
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
            <Button type="submit" loading={saving} disabled={loading}>افزودن</Button>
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
                    <div className="row-actions sprint-actions">
                      <Link className="btn secondary sm" href={`/sprints/sprint?sprint=${sprint.id}`}>
                        وظایف اسپرینت
                      </Link>
                      <Button variant="secondary" size="sm" onClick={() => startEditing(sprint)}>
                        ویرایش
                      </Button>
                      <Button
                        variant="danger"
                        size="sm"
                        loading={deletingId === sprint.id}
                        disabled={deletingId !== null && deletingId !== sprint.id}
                        onClick={() => void deleteSprint(sprint)}
                      >
                        حذف
                      </Button>
                    </div>
                  </div>
                </article>
              ))}
            </div>
          )}
        </Card>
      </div>
      <Modal
        open={!!editingSprint}
        title="ویرایش اسپرینت"
        onClose={() => setEditingSprint(null)}
        presentation="sheet"
        footer={
          <>
            <Button type="submit" form="edit-sprint-form" loading={savingEdit}>ذخیره تغییرات</Button>
            <Button variant="secondary" onClick={() => setEditingSprint(null)}>انصراف</Button>
          </>
        }
      >
        <form id="edit-sprint-form" className="form-grid" onSubmit={updateSprint}>
          <label className="full">
            عنوان اسپرینت
            <input
              required
              maxLength={160}
              value={editTitle}
              onChange={(event) => setEditTitle(event.target.value)}
            />
          </label>
          <label className="full">
            هدف اسپرینت
            <input value={editGoal} onChange={(event) => setEditGoal(event.target.value)} />
          </label>
          <PersianDateRangeField
            startValue={editStartsOn}
            endValue={editEndsOn}
            onChange={(start, end) => {
              setEditStartsOn(start);
              setEditEndsOn(end);
            }}
            label="بازه اسپرینت"
          />
        </form>
      </Modal>
    </Shell>
  );
}
