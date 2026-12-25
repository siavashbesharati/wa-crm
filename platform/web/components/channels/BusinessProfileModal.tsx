"use client";

import { useCallback, useEffect, useState } from "react";
import { Modal } from "@/components/ui/Modal";
import { Button } from "@/components/ui/Button";
import { Spinner } from "@/components/ui/Spinner";
import { api } from "@/lib/api";
import { useToast } from "@/components/ui/Toast";

type BusinessHoursConfig = {
  day_of_week?: string;
  mode?: string;
  open_time?: string | number;
  close_time?: string | number;
};

type BusinessProfile = {
  description?: string;
  email?: string | null;
  address?: string;
  website?: string[];
  category?: string | null;
  business_hours?: { timezone?: string; business_config?: BusinessHoursConfig[] } | null;
};

type ProfileResponse = { ok: boolean; profile: BusinessProfile | null; about?: string | null };

const ABOUT_MAX = 139;

const DAYS: Array<{ key: string; label: string }> = [
  { key: "mon", label: "دوشنبه" },
  { key: "tue", label: "سه‌شنبه" },
  { key: "wed", label: "چهارشنبه" },
  { key: "thu", label: "پنجشنبه" },
  { key: "fri", label: "جمعه" },
  { key: "sat", label: "شنبه" },
  { key: "sun", label: "یکشنبه" }
];

const MODES: Array<{ key: string; label: string }> = [
  { key: "specific_hours", label: "ساعت مشخص" },
  { key: "open_24h", label: "۲۴ ساعته" },
  { key: "appointment_only", label: "فقط با هماهنگی" }
];

type DayState = { enabled: boolean; mode: string; open: string; close: string };

const EMPTY_DAY: DayState = { enabled: false, mode: "specific_hours", open: "09:00", close: "18:00" };

function hhmmToMinutes(v: string): number | null {
  const m = /^(\d{1,2}):(\d{2})$/.exec((v || "").trim());
  if (!m) return null;
  const h = Number(m[1]);
  const min = Number(m[2]);
  if (h > 23 || min > 59) return null;
  return h * 60 + min;
}

function minutesToHhmm(v: string | number | undefined): string {
  const n = typeof v === "string" ? parseInt(v, 10) : v;
  if (n === undefined || n === null || Number.isNaN(n)) return "09:00";
  const h = Math.floor(n / 60);
  const m = n % 60;
  return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}`;
}

export default function BusinessProfileModal({
  open,
  accountId,
  onClose
}: {
  open: boolean;
  accountId: string;
  onClose: () => void;
}) {
  const toast = useToast();
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [notBusiness, setNotBusiness] = useState(false);

  const [description, setDescription] = useState("");
  const [address, setAddress] = useState("");
  const [email, setEmail] = useState("");
  const [websites, setWebsites] = useState<string[]>([]);
  const [about, setAbout] = useState("");
  const [aboutTouched, setAboutTouched] = useState(false);
  const [category, setCategory] = useState("");
  const [hoursTimezone, setHoursTimezone] = useState("Asia/Tehran");
  const [hours, setHours] = useState<Record<string, DayState>>({});
  const [hoursTouched, setHoursTouched] = useState(false);

  const load = useCallback(async () => {
    if (!open || !accountId) return;
    setLoading(true);
    setNotBusiness(false);
    setAboutTouched(false);
    setHoursTouched(false);
    try {
      const res = await api<ProfileResponse>(
        `/channels/accounts/${accountId}/business-profile`
      );
      const p = res.profile;
      if (!p) {
        setNotBusiness(true);
        return;
      }
      setDescription(p.description || "");
      setAddress(p.address || "");
      setEmail(p.email || "");
      setWebsites((p.website || []).filter(Boolean));
      setCategory(p.category || "");
      setAbout(typeof res.about === "string" ? res.about : "");
      setHoursTimezone(p.business_hours?.timezone || "Asia/Tehran");
      const dayMap: Record<string, DayState> = {};
      for (const d of DAYS) dayMap[d.key] = { ...EMPTY_DAY };
      for (const c of p.business_hours?.business_config || []) {
        const key = (c.day_of_week || "").toLowerCase();
        if (!dayMap[key]) continue;
        dayMap[key] = {
          enabled: true,
          mode: c.mode || "specific_hours",
          open: minutesToHhmm(c.open_time),
          close: minutesToHhmm(c.close_time)
        };
      }
      setHours(dayMap);
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا در دریافت پروفایل", "err");
      onClose();
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, accountId]);

  useEffect(() => {
    void load();
  }, [load]);

  const dirtyAbout = aboutTouched;
  const dirtyHours = hoursTouched;

  async function save() {
    const patch: Record<string, unknown> = {
      description,
      address,
      email: email.trim(),
      websites: websites.map((w) => w.trim()).filter(Boolean)
    };
    if (dirtyAbout) patch.about = about;
    if (dirtyHours) {
      const days: Array<Record<string, unknown>> = [];
      for (const [day, st] of Object.entries(hours)) {
        if (!st.enabled) continue;
        if (st.mode !== "specific_hours") {
          days.push({ day, mode: st.mode });
          continue;
        }
        const o = hhmmToMinutes(st.open);
        const c = hhmmToMinutes(st.close);
        if (o === null || c === null) {
          toast.push(`ساعت کاری «${DAYS.find((d) => d.key === day)?.label || day}» را به فرمت HH:MM وارد کنید`, "err");
          return;
        }
        days.push({ day, mode: st.mode, openTimeInMinutes: o, closeTimeInMinutes: c });
      }
      patch.hours = { timezone: hoursTimezone || "Asia/Tehran", days };
    }
    setSaving(true);
    try {
      await api(`/channels/accounts/${accountId}/business-profile`, {
        method: "PATCH",
        body: JSON.stringify(patch)
      });
      toast.push("پروفایل بیزینس ذخیره شد", "ok");
      onClose();
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا در ذخیره", "err");
    } finally {
      setSaving(false);
    }
  }

  function setDay(key: string, next: Partial<DayState>) {
    setHoursTouched(true);
    setHours((prev) => ({ ...prev, [key]: { ...prev[key], ...next } }));
  }

  return (
    <Modal
      open={open}
      title="پروفایل بیزینس واتساپ"
      onClose={onClose}
      presentation="full"
      footer={
        notBusiness || loading ? null : (
          <>
            <Button variant="ghost" onClick={onClose} disabled={saving}>
              انصراف
            </Button>
            <Button onClick={() => void save()} loading={saving}>
              ذخیره
            </Button>
          </>
        )
      }
    >
      {loading ? (
        <div className="page-loading" style={{ padding: "3rem 0" }}>
          <Spinner dark />
        </div>
      ) : notBusiness ? (
        <div className="ref-note" style={{ padding: "1rem 0" }}>
          این شماره اکانت بیزینس واتساپ نیست و پروفایل بیزینسی ندارد. اکانت بیزینس از داخل
          برنامهٔ واتساپ (تنظیمات → ابزارهای بیزینس) ساخته می‌شود.
        </div>
      ) : (
        <div className="biz-profile-form">
          {category ? (
            <div className="form-field">
              <label>دسته‌بندی</label>
              <div className="biz-profile-category">{category}</div>
            </div>
          ) : null}

          <div className="form-field">
            <label>توضیحات</label>
            <textarea
              dir="auto"
              rows={3}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="معرفی کوتاه کسب‌وکار"
            />
          </div>

          <div className="form-field">
            <label>آدرس</label>
            <textarea
              dir="auto"
              rows={2}
              value={address}
              onChange={(e) => setAddress(e.target.value)}
              placeholder="تهران، خیابان …"
            />
          </div>

          <div className="form-field">
            <label>ایمیل</label>
            <input
              type="email"
              dir="ltr"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="info@example.com"
            />
          </div>

          <div className="form-field">
            <label>وب‌سایت‌ها</label>
            {websites.map((w, i) => (
              <div key={i} className="biz-site-row">
                <input
                  dir="ltr"
                  value={w}
                  onChange={(e) =>
                    setWebsites((prev) => prev.map((x, j) => (j === i ? e.target.value : x)))
                  }
                  placeholder="https://…"
                />
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => setWebsites((prev) => prev.filter((_, j) => j !== i))}
                >
                  حذف
                </Button>
              </div>
            ))}
            <Button
              variant="ghost"
              size="sm"
              onClick={() => setWebsites((prev) => [...prev, ""])}
            >
              + افزودن وب‌سایت
            </Button>
          </div>

          <div className="form-field">
            <label>ساعات کاری</label>
            <div className="biz-hours">
              {DAYS.map((d) => {
                const st = hours[d.key] || EMPTY_DAY;
                return (
                  <div key={d.key} className="biz-hour-row">
                    <label className="biz-hour-day">
                      <input
                        type="checkbox"
                        checked={st.enabled}
                        onChange={(e) => setDay(d.key, { enabled: e.target.checked })}
                      />
                      <span>{d.label}</span>
                    </label>
                    {st.enabled ? (
                      <>
                        <select
                          value={st.mode}
                          onChange={(e) => setDay(d.key, { mode: e.target.value })}
                        >
                          {MODES.map((m) => (
                            <option key={m.key} value={m.key}>
                              {m.label}
                            </option>
                          ))}
                        </select>
                        {st.mode === "specific_hours" ? (
                          <span className="biz-hour-times">
                            <input
                              type="time"
                              value={st.open}
                              onChange={(e) => setDay(d.key, { open: e.target.value })}
                            />
                            <span>تا</span>
                            <input
                              type="time"
                              value={st.close}
                              onChange={(e) => setDay(d.key, { close: e.target.value })}
                            />
                          </span>
                        ) : null}
                      </>
                    ) : (
                      <span className="biz-hour-closed">بسته</span>
                    )}
                  </div>
                );
              })}
            </div>
          </div>

          <div className="form-field">
            <label>
              درباره <span className="biz-about-count">{about.length}/{ABOUT_MAX}</span>
            </label>
            <textarea
              dir="auto"
              rows={2}
              maxLength={ABOUT_MAX}
              value={about}
              onChange={(e) => {
                setAbout(e.target.value);
                setAboutTouched(true);
              }}
              placeholder="متن کوتاه زیر نام پروفایل"
            />
          </div>
        </div>
      )}
    </Modal>
  );
}
