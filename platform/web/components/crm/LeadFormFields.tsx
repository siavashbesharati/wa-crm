"use client";

import { Switch } from "@/components/ui/Switch";
import {
  LEAD_SOURCE_LABELS,
  LEAD_TYPE_LABELS,
  PROPERTY_TYPE_LABELS,
  STAGES,
  memberLabel,
  type Member
} from "./shared";
import type { EditForm } from "./lead-form";

type Props = {
  form: EditForm;
  onChange: (next: EditForm) => void;
  members: Member[];
  /** Edit mode shows the technical channel identifiers (group/contact ids). */
  showChannelIds?: boolean;
};

function Section({ children }: { children: string }) {
  return <div className="form-section full">{children}</div>;
}

export function LeadFormFields({ form, onChange, members, showChannelIds = false }: Props) {
  function set<K extends keyof EditForm>(key: K, value: EditForm[K]) {
    onChange({ ...form, [key]: value });
  }

  return (
    <>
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

      <Section>مشخصات سرنخ</Section>
      <label>
        نوع سرنخ
        <select value={form.lead_type} onChange={(e) => set("lead_type", e.target.value)}>
          <option value="">انتخاب نشده</option>
          {Object.entries(LEAD_TYPE_LABELS).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      </label>
      <label>
        نوع ملک
        <select
          value={form.property_type}
          onChange={(e) => set("property_type", e.target.value)}
        >
          <option value="">انتخاب نشده</option>
          {Object.entries(PROPERTY_TYPE_LABELS).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      </label>
      <label>
        منبع
        <select
          value={form.source_channel}
          onChange={(e) => set("source_channel", e.target.value)}
        >
          <option value="">بدون منبع</option>
          {Object.entries(LEAD_SOURCE_LABELS).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      </label>
      <label>
        مرحله
        <select value={form.stage} onChange={(e) => set("stage", e.target.value)}>
          {STAGES.map((s) => (
            <option key={s} value={s}>
              {s}
            </option>
          ))}
        </select>
      </label>

      <Section>موقعیت و بودجه</Section>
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
        منطقه / محله
        <input
          value={form.region}
          onChange={(e) => set("region", e.target.value)}
          maxLength={120}
          placeholder="مثلاً زعفرانیه"
        />
      </label>
      <label>
        بودجه (تومان)
        <input
          className="ltr-text"
          dir="ltr"
          inputMode="numeric"
          value={form.budget}
          onChange={(e) => set("budget", e.target.value.replace(/[^\d]/g, ""))}
          placeholder="1500000000"
        />
        <span className="field-hint">
          {form.budget
            ? `${Number(form.budget).toLocaleString("fa-IR")} تومان`
            : "فقط رقم، بدون جداکننده"}
        </span>
      </label>
      <label>
        مسئول
        <select
          value={form.assignee_id}
          onChange={(e) => set("assignee_id", e.target.value)}
        >
          <option value="">بدون ارجاع</option>
          {members.map((m) => (
            <option key={m.user_id} value={m.user_id}>
              {memberLabel(m)}
            </option>
          ))}
        </select>
      </label>

      <label className="full">
        آدرس
        <input
          value={form.address}
          onChange={(e) => set("address", e.target.value)}
          maxLength={1000}
          autoComplete="street-address"
          placeholder="آدرس ملک یا دفتر (اختیاری)"
        />
      </label>
      <label className="full">
        برچسب‌ها (با ویرگول)
        <input
          value={form.tags}
          onChange={(e) => set("tags", e.target.value)}
          placeholder="مثلاً فوری، لوکس"
        />
      </label>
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
              <select
                value={form.chat_type}
                onChange={(e) => set("chat_type", e.target.value)}
              >
                <option value="pv">خصوصی (PV)</option>
                <option value="group">گروه</option>
                <option value="bot">ربات</option>
              </select>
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
