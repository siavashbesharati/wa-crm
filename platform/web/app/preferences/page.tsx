"use client";

import { useEffect, useRef, useState, type ChangeEvent, type FormEvent } from "react";
import Shell from "@/components/Shell";
import { Button } from "@/components/ui/Button";
import { PersianDateField } from "@/components/ui/PersianDateField";
import { PageLoading } from "@/components/ui/Spinner";
import { useToast } from "@/components/ui/Toast";
import { IconCamera, IconTrash } from "@/components/ui/Icons";
import { api, mediaUrl } from "@/lib/api";
import {
  clearOrgMeCache,
  loadOrgMe,
  type OrgMe
} from "@/lib/me-cache";

const ROLE_LABEL: Record<string, string> = {
  owner: "مالک",
  admin: "مدیر",
  agent: "اپراتور",
  viewer: "بازدیدکننده"
};

const MAX_AVATAR_BYTES = 2 * 1024 * 1024;
const ALLOWED_TYPES = ["image/png", "image/jpeg", "image/webp", "image/gif"];

type ProfileForm = {
  first_name: string;
  last_name: string;
  display_name: string;
  email: string;
  birthdate: string;
  job_title: string;
  bio: string;
};

const EMPTY_FORM: ProfileForm = {
  first_name: "",
  last_name: "",
  display_name: "",
  email: "",
  birthdate: "",
  job_title: "",
  bio: ""
};

function formFromMe(me: OrgMe): ProfileForm {
  const u = me.user || { display_name: "", phone: "" };
  return {
    first_name: u.first_name || "",
    last_name: u.last_name || "",
    display_name: u.display_name || "",
    email: u.email || "",
    birthdate: u.birthdate || "",
    job_title: u.job_title || "",
    bio: u.bio || ""
  };
}

export default function PreferencesPage() {
  const toast = useToast();
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [removing, setRemoving] = useState(false);
  const [form, setForm] = useState<ProfileForm>(EMPTY_FORM);
  const [baseline, setBaseline] = useState<ProfileForm>(EMPTY_FORM);
  const [phone, setPhone] = useState("");
  const [orgName, setOrgName] = useState("");
  const [role, setRole] = useState("");
  const [avatarUrl, setAvatarUrl] = useState("");
  const fileRef = useRef<HTMLInputElement>(null);

  function applyMe(me: OrgMe) {
    const next = formFromMe(me);
    setForm(next);
    setBaseline(next);
    setPhone(me.user?.phone || "");
    setOrgName(me.org?.name || "");
    setRole(me.role || "");
    setAvatarUrl(mediaUrl(me.user?.avatar_url));
  }

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const me = await loadOrgMe();
        if (cancelled) return;
        applyMe(me);
      } catch (e) {
        if (cancelled) return;
        toast.push(e instanceof Error ? e.message : "خطا در دریافت پروفایل", "err");
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function refreshFromServer() {
    clearOrgMeCache();
    const me = await loadOrgMe(true);
    applyMe(me);
    window.dispatchEvent(new Event("org-profile-updated"));
  }

  function setField<K extends keyof ProfileForm>(key: K, value: ProfileForm[K]) {
    setForm((prev) => ({ ...prev, [key]: value }));
  }

  async function save(e: FormEvent) {
    e.preventDefault();
    if (saving) return;
    if (form.email && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(form.email)) {
      toast.push("ایمیل را درست وارد کنید", "err");
      return;
    }
    setSaving(true);
    try {
      await api("/auth/me", {
        method: "PATCH",
        body: JSON.stringify({
          first_name: form.first_name,
          last_name: form.last_name,
          display_name: form.display_name,
          email: form.email,
          // API stores a bare date — strip the noon time the Jalali picker adds.
          birthdate: form.birthdate ? form.birthdate.slice(0, 10) : null,
          job_title: form.job_title,
          bio: form.bio
        })
      });
      await refreshFromServer();
      toast.push("پروفایل ذخیره شد", "ok");
    } catch (err) {
      toast.push(err instanceof Error ? err.message : "ذخیره پروفایل ناموفق بود", "err");
    } finally {
      setSaving(false);
    }
  }

  async function onPickFile(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    if (!ALLOWED_TYPES.includes(file.type)) {
      toast.push("فقط تصویر PNG، JPG، WebP یا GIF مجاز است", "err");
      return;
    }
    if (file.size > MAX_AVATAR_BYTES) {
      toast.push("حجم تصویر بیش از ۲ مگابایت است", "err");
      return;
    }
    setUploading(true);
    try {
      const fd = new FormData();
      fd.append("file", file);
      await api("/auth/me/avatar", { method: "POST", body: fd });
      await refreshFromServer();
      toast.push("تصویر پروفایل به‌روزرسانی شد", "ok");
    } catch (err) {
      toast.push(err instanceof Error ? err.message : "بارگذاری تصویر ناموفق بود", "err");
    } finally {
      setUploading(false);
    }
  }

  async function removeAvatar() {
    if (removing) return;
    setRemoving(true);
    try {
      await api("/auth/me/avatar", { method: "DELETE" });
      await refreshFromServer();
      toast.push("تصویر پروفایل حذف شد", "ok");
    } catch (err) {
      toast.push(err instanceof Error ? err.message : "حذف تصویر ناموفق بود", "err");
    } finally {
      setRemoving(false);
    }
  }

  const displayName =
    form.display_name.trim() ||
    `${form.first_name} ${form.last_name}`.trim() ||
    "بدون نام";
  const initials = displayName.slice(0, 1);
  const dirty = JSON.stringify(form) !== JSON.stringify(baseline);

  return (
    <Shell title="ترجیحات حساب" sub="اطلاعات شخصی، تصویر پروفایل و مشخصات تماس">
      {loading ? (
        <PageLoading />
      ) : (
        <div className="prefs-page">
          <section className="prefs-card prefs-profile">
            <div className="prefs-avatar-wrap">
              <div className="prefs-avatar">
                {avatarUrl ? <img src={avatarUrl} alt="" /> : initials}
              </div>
              <button
                type="button"
                className="prefs-avatar-cam"
                aria-label="تغییر تصویر پروفایل"
                disabled={uploading}
                onClick={() => fileRef.current?.click()}
              >
                <IconCamera size={14} />
              </button>
            </div>
            <input
              ref={fileRef}
              type="file"
              accept={ALLOWED_TYPES.join(",")}
              hidden
              onChange={(e) => void onPickFile(e)}
            />
            <h2 className="prefs-name">{displayName}</h2>
            <p className="prefs-role">{ROLE_LABEL[role] || role || "عضو تیم"}</p>

            <dl className="prefs-meta">
              <div>
                <dt>شماره موبایل</dt>
                <dd dir="ltr">{phone || "—"}</dd>
              </div>
              <div>
                <dt>سازمان</dt>
                <dd>{orgName || "—"}</dd>
              </div>
            </dl>

            <div className="prefs-avatar-actions">
              <Button
                type="button"
                variant="secondary"
                size="sm"
                loading={uploading}
                onClick={() => fileRef.current?.click()}
              >
                <IconCamera size={13} />
                انتخاب تصویر
              </Button>
              {avatarUrl ? (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  loading={removing}
                  onClick={() => void removeAvatar()}
                >
                  <IconTrash size={13} />
                  حذف
                </Button>
              ) : null}
            </div>
            <p className="prefs-hint">PNG، JPG، WebP یا GIF — حداکثر ۲ مگابایت</p>
          </section>

          <section className="prefs-card prefs-form-card">
            <header className="prefs-card-head">
              <h2>اطلاعات شخصی</h2>
              <p>این اطلاعات در پروفایل شما و کنار پیام‌های ارسالی نمایش داده می‌شود.</p>
            </header>
            <form className="form-grid prefs-form" onSubmit={(e) => void save(e)}>
              <label>
                نام
                <input
                  value={form.first_name}
                  onChange={(e) => setField("first_name", e.target.value)}
                  maxLength={80}
                  autoComplete="given-name"
                  placeholder="مثلاً سیاوش"
                />
              </label>
              <label>
                نام خانوادگی
                <input
                  value={form.last_name}
                  onChange={(e) => setField("last_name", e.target.value)}
                  maxLength={80}
                  autoComplete="family-name"
                  placeholder="مثلاً بشارتی"
                />
              </label>
              <label className="full">
                نام نمایشی
                <input
                  value={form.display_name}
                  onChange={(e) => setField("display_name", e.target.value)}
                  maxLength={120}
                  placeholder="نامی که در تیم نمایش داده می‌شود"
                />
              </label>
              <label>
                ایمیل
                <input
                  type="email"
                  dir="ltr"
                  inputMode="email"
                  autoComplete="email"
                  value={form.email}
                  onChange={(e) => setField("email", e.target.value)}
                  maxLength={200}
                  placeholder="you@example.com"
                />
              </label>
              <label>
                عنوان شغلی
                <input
                  value={form.job_title}
                  onChange={(e) => setField("job_title", e.target.value)}
                  maxLength={120}
                  autoComplete="organization-title"
                  placeholder="مثلاً مشاور فروش"
                />
              </label>
              <PersianDateField
                label="تاریخ تولد"
                value={form.birthdate}
                onChange={(iso) => setField("birthdate", iso)}
              />
              <label>
                شماره موبایل
                <input
                  value={phone}
                  dir="ltr"
                  readOnly
                  className="prefs-readonly"
                  aria-describedby="prefs-phone-hint"
                />
              </label>
              <label className="full">
                درباره من
                <textarea
                  value={form.bio}
                  onChange={(e) => setField("bio", e.target.value)}
                  maxLength={1000}
                  rows={3}
                  placeholder="در چند جمله خودتان را معرفی کنید…"
                />
              </label>
              <p className="prefs-form-note full" id="prefs-phone-hint">
                شماره موبایل شناسهٔ ورود شماست و از این صفحه قابل تغییر نیست.
              </p>
              <div className="prefs-actions full">
                <Button type="submit" loading={saving} disabled={!dirty}>
                  ذخیره تغییرات
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  disabled={!dirty || saving}
                  onClick={() => setForm(baseline)}
                >
                  بازنشانی
                </Button>
              </div>
            </form>
          </section>
        </div>
      )}
    </Shell>
  );
}
