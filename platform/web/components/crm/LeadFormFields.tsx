"use client";

import { useEffect, useRef, useState } from "react";
import { Switch } from "@/components/ui/Switch";
import { PersianDateField } from "@/components/ui/PersianDateField";
import { SearchSelect } from "@/components/ui/SearchSelect";
import { useToast } from "@/components/ui/Toast";
import { mediaUrl } from "@/lib/api";
import {
  LEAD_SOURCE_LABELS,
  STAGES,
  initials,
  memberLabel,
  type Member
} from "./shared";
import type { EditForm, LeadAvatarChange } from "./lead-form";

type Props = {
  form: EditForm;
  onChange: (next: EditForm) => void;
  members: Member[];
  /** Edit mode shows the technical channel identifiers (group/contact ids). */
  showChannelIds?: boolean;
  avatarUrl?: string;
  avatarChange?: LeadAvatarChange;
  onAvatarChange?: (change: LeadAvatarChange) => void;
};

const AVATAR_TYPES = ["image/png", "image/jpeg", "image/webp", "image/gif"];
const MAX_AVATAR_BYTES = 2 * 1024 * 1024;

function Section({ children }: { children: string }) {
  return <div className="form-section full">{children}</div>;
}

export function LeadFormFields({
  form,
  onChange,
  members,
  showChannelIds = false,
  avatarUrl = "",
  avatarChange,
  onAvatarChange
}: Props) {
  const toast = useToast();
  const fileRef = useRef<HTMLInputElement>(null);
  const tagInputRef = useRef<HTMLInputElement>(null);
  const [previewUrl, setPreviewUrl] = useState("");
  const [tagDraft, setTagDraft] = useState("");

  useEffect(() => {
    const file = avatarChange?.file;
    if (!file) {
      setPreviewUrl("");
      return;
    }
    const url = URL.createObjectURL(file);
    setPreviewUrl(url);
    return () => URL.revokeObjectURL(url);
  }, [avatarChange?.file]);

  function set<K extends keyof EditForm>(key: K, value: EditForm[K]) {
    onChange({ ...form, [key]: value });
  }

  function memberMeta(value: string) {
    const m = members.find((item) => item.user_id === value);
    if (!m) return undefined;
    return {
      avatar: mediaUrl(m.avatar_url) || undefined,
      initial: initials(memberLabel(m)),
      hint: m.phone
    };
  }

  const tags = form.tags
    .split(/[,،]/)
    .map((t) => t.trim())
    .filter(Boolean);

  function commitTags(raw: string) {
    const parts = raw
      .split(/[,،]/)
      .map((t) => t.trim())
      .filter(Boolean);
    if (!parts.length) {
      setTagDraft("");
      return;
    }
    const merged = Array.from(new Set([...tags, ...parts]));
    set("tags", merged.join(", "));
    setTagDraft("");
  }

  function removeTag(tag: string) {
    set("tags", tags.filter((t) => t !== tag).join(", "));
  }

  const removed = !!avatarChange?.remove;
  const savedUrl = mediaUrl(avatarUrl);
  const picture = previewUrl || (removed ? "" : savedUrl);
  const hasPicture = !!picture;
  const displayName =
    `${form.first_name} ${form.last_name}`.trim() || form.phone || "مخاطب";

  function pickFile(file: File | null) {
    if (!file) return;
    if (!AVATAR_TYPES.includes(file.type)) {
      toast.push("فقط تصویر PNG، JPG، WebP یا GIF مجاز است", "err");
      return;
    }
    if (file.size > MAX_AVATAR_BYTES) {
      toast.push("حجم تصویر بیش از ۲ مگابایت است", "err");
      return;
    }
    onAvatarChange?.({ file, remove: false });
  }

  return (
    <>
      <div className="lead-avatar-edit full">
        <div className={`lead-avatar-edit-pic${hasPicture ? " has-pic" : ""}`}>
          {picture ? (
            // eslint-disable-next-line @next/next/no-img-element
            <img src={picture} alt="" />
          ) : (
            <span>{initials(displayName)}</span>
          )}
        </div>
        <div className="lead-avatar-edit-copy">
          <strong>تصویر مخاطب</strong>
          <span>PNG، JPG یا WebP تا ۲ مگابایت</span>
        </div>
        <div className="lead-avatar-edit-actions">
          <input
            ref={fileRef}
            type="file"
            accept={AVATAR_TYPES.join(",")}
            hidden
            onChange={(e) => {
              pickFile(e.target.files?.[0] || null);
              e.target.value = "";
            }}
          />
          <button
            type="button"
            className="btn secondary sm"
            onClick={() => fileRef.current?.click()}
          >
            {hasPicture ? "تغییر تصویر" : "انتخاب تصویر"}
          </button>
          {hasPicture ? (
            <button
              type="button"
              className="btn ghost sm"
              onClick={() => {
                onAvatarChange?.({ file: null, remove: true });
                if (fileRef.current) fileRef.current.value = "";
              }}
            >
              حذف
            </button>
          ) : null}
        </div>
      </div>

      <Section>اطلاعات تماس</Section>
      <label>
        نام
        <input
          value={form.first_name}
          onChange={(e) => set("first_name", e.target.value)}
          maxLength={80}
          autoComplete="given-name"
          placeholder="مثلاً سیاوش"
        />
      </label>
      <label>
        نام خانوادگی
        <input
          value={form.last_name}
          onChange={(e) => set("last_name", e.target.value)}
          maxLength={80}
          autoComplete="family-name"
          placeholder="مثلاً بشارتی"
        />
      </label>
      <label>
        موبایل
        <input
          className="ltr-text"
          dir="ltr"
          type="tel"
          inputMode="tel"
          autoComplete="tel"
          value={form.phone}
          onChange={(e) => set("phone", e.target.value)}
          maxLength={32}
          placeholder="0912…"
        />
      </label>
      <label>
        ایمیل
        <input
          className="ltr-text"
          dir="ltr"
          type="email"
          inputMode="email"
          autoComplete="email"
          value={form.email}
          onChange={(e) => set("email", e.target.value)}
          maxLength={200}
          placeholder="you@example.com"
        />
      </label>
      <PersianDateField
        label="تاریخ تولد"
        value={form.birthdate}
        onChange={(iso) => set("birthdate", iso)}
      />

      <Section>جزئیات مخاطب</Section>
      <label>
        منبع
        <SearchSelect
          value={form.source_channel}
          onChange={(value) => set("source_channel", value)}
          placeholder="بدون منبع"
          ariaLabel="منبع"
        >
          <option value="">بدون منبع</option>
          {Object.entries(LEAD_SOURCE_LABELS).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </SearchSelect>
      </label>
      <label>
        مرحله
        <SearchSelect
          value={form.stage}
          onChange={(value) => set("stage", value)}
          ariaLabel="مرحله"
        >
          {STAGES.map((s) => (
            <option key={s} value={s}>
              {s}
            </option>
          ))}
        </SearchSelect>
      </label>
      <label>
        شهر
        <input
          value={form.city}
          onChange={(e) => set("city", e.target.value)}
          maxLength={80}
          autoComplete="address-level2"
          placeholder="مثلاً تهران"
        />
      </label>
      <label>
        مسئول
        <SearchSelect
          value={form.assignee_id}
          onChange={(value) => set("assignee_id", value)}
          placeholder="بدون ارجاع"
          ariaLabel="مسئول"
          optionMeta={memberMeta}
        >
          <option value="">بدون ارجاع</option>
          {members.map((m) => (
            <option key={m.user_id} value={m.user_id}>
              {memberLabel(m)}
            </option>
          ))}
        </SearchSelect>
      </label>

      <label className="full">
        آدرس
        <input
          value={form.address}
          onChange={(e) => set("address", e.target.value)}
          maxLength={1000}
          autoComplete="street-address"
          placeholder="آدرس (اختیاری)"
        />
      </label>
      <div className="full tag-field">
        <span className="tag-field-label">برچسب‌ها</span>
        <div className="tag-input" onClick={() => tagInputRef.current?.focus()}>
          {tags.map((t) => (
            <span className="tag-chip" key={t}>
              {t}
              <button
                type="button"
                aria-label={`حذف برچسب ${t}`}
                onClick={(e) => {
                  e.stopPropagation();
                  removeTag(t);
                }}
              >
                ×
              </button>
            </span>
          ))}
          <input
            ref={tagInputRef}
            value={tagDraft}
            onChange={(e) => setTagDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === "," || e.key === "،") {
                e.preventDefault();
                commitTags(tagDraft);
              } else if (e.key === "Backspace" && !tagDraft && tags.length) {
                removeTag(tags[tags.length - 1]);
              }
            }}
            onBlur={() => commitTags(tagDraft)}
            placeholder={tags.length ? "" : "مثلاً فوری، مشتری وفادار"}
          />
        </div>
        <span className="field-hint">
          Enter یا ویرگول بزنید تا برچسب به شکل نشان دربیاید
        </span>
      </div>
      <label className="full">
        یادداشت
        <textarea
          rows={3}
          value={form.notes}
          onChange={(e) => set("notes", e.target.value)}
          placeholder="توضیحات و خواسته‌های مخاطب…"
        />
      </label>

      <Switch
        full
        label="پاسخ خودکار AI برای این مخاطب"
        hint="وقتی خاموش باشد، پاسخ خودکار برای این مخاطب/گروه متوقف می‌شود."
        checked={!form.bot_paused}
        onChange={(active) => set("bot_paused", !active)}
      />

      {showChannelIds ? (
        <details className="form-advanced full">
          <summary>شناسه‌های کانال (پیشرفته)</summary>
          <div className="form-grid">
            <label>
              نوع چت
              <SearchSelect
                value={form.chat_type}
                onChange={(value) => set("chat_type", value)}
                ariaLabel="نوع چت"
              >
                <option value="pv">خصوصی (PV)</option>
                <option value="group">گروه</option>
                <option value="bot">ربات</option>
              </SearchSelect>
            </label>
            {form.chat_type === "group" ? (
              <label>
                شناسه گروه
                <input
                  className="ltr-text"
                  dir="ltr"
                  value={form.group_id}
                  onChange={(e) => set("group_id", e.target.value)}
                  placeholder="…@g.us"
                />
              </label>
            ) : (
              <label>
                شناسه مخاطب
                <input
                  className="ltr-text"
                  dir="ltr"
                  value={form.contact_id}
                  onChange={(e) => set("contact_id", e.target.value)}
                  placeholder="…@lid یا شناسه چت"
                />
              </label>
            )}
          </div>
        </details>
      ) : null}
    </>
  );
}
