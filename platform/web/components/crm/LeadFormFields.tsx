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
  initials
} from "./shared";
import type { EditForm, LeadAvatarChange } from "./lead-form";

type Props = {
  form: EditForm;
  onChange: (next: EditForm) => void;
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

const NOTE_BULLET_RE = /^(\s*[-*•]\s*\[)([ xX✓])(\][ \t]*)(.*)$/;
const NOTE_RESOLVE_MARK = "| حل شد:";
const NOTE_RESOLUTION_MAX = 160;

type NoteLine = {
  index: number;
  kind: "open" | "resolved" | "ai" | "free";
  raw: string;
  text: string;
  resolution: string;
};

/** Same grammar as services/lead_notes.py: a bullet without [ ]/[x] is prose. */
function parseNoteLine(raw: string, index: number): NoteLine | null {
  if (!raw.trim()) return null;
  if (raw.trimStart().startsWith("[AI "))
    return { index, kind: "ai", raw, text: raw.trim(), resolution: "" };
  const m = NOTE_BULLET_RE.exec(raw);
  if (!m) return { index, kind: "free", raw, text: raw.trim(), resolution: "" };
  const at = m[4].indexOf(NOTE_RESOLVE_MARK);
  return {
    index,
    kind: m[2] === "x" || m[2] === "X" || m[2] === "✓" ? "resolved" : "open",
    raw,
    text: (at >= 0 ? m[4].slice(0, at) : m[4]).trim(),
    resolution: at >= 0 ? m[4].slice(at + NOTE_RESOLVE_MARK.length).trim() : ""
  };
}

function resolveNoteLine(line: NoteLine, resolution: string) {
  const m = NOTE_BULLET_RE.exec(line.raw);
  if (!m) return line.raw;
  const note = resolution
    .trim()
    .replace(/\s+/g, " ")
    .slice(0, NOTE_RESOLUTION_MAX);
  return `${m[1]}x${m[3]}${m[4]} ${NOTE_RESOLVE_MARK} ${note}`;
}

function replaceNoteLine(notes: string, index: number, nextRaw: string) {
  const rows = notes.split("\n");
  if (index < 0 || index >= rows.length) return notes;
  rows[index] = nextRaw;
  return rows.join("\n");
}

/**
 * Renders the notes column as directives. Without `onChange` it is a plain
 * read-only view of the same text.
 */
export function NoteLines({
  value,
  onChange
}: {
  value: string;
  onChange?: (next: string) => void;
}) {
  const editable = !!onChange;
  const areaRef = useRef<HTMLTextAreaElement>(null);
  const [freeOpen, setFreeOpen] = useState(false);
  const [draftIndex, setDraftIndex] = useState<number | null>(null);
  const [draft, setDraft] = useState("");

  const lines: NoteLine[] = [];
  value.split("\n").forEach((raw, index) => {
    const line = parseNoteLine(raw, index);
    if (line) lines.push(line);
  });

  useEffect(() => {
    if (!freeOpen) return;
    const area = areaRef.current;
    if (!area) return;
    area.focus();
    area.setSelectionRange(area.value.length, area.value.length);
  }, [freeOpen]);

  function cancelDraft() {
    setDraftIndex(null);
    setDraft("");
  }

  function commitDraft(line: NoteLine) {
    const note = draft.trim();
    if (!note) {
      cancelDraft();
      return;
    }
    onChange?.(replaceNoteLine(value, line.index, resolveNoteLine(line, note)));
    cancelDraft();
  }

  function addDirective() {
    const base = value.replace(/\s+$/, "");
    onChange?.(`${base ? `${base}\n` : ""}- [ ] `);
    setFreeOpen(true);
  }

  const list = lines.length ? (
    <div className="note-lines">
      {lines.map((line) => (
        <div className={`note-line note-line--${line.kind}`} key={line.index}>
          <span className="note-line-text">{line.text || line.raw.trim()}</span>
          {line.resolution ? (
            <span className="note-line-resolution">{line.resolution}</span>
          ) : null}
          {editable && line.kind === "open" ? (
            draftIndex === line.index ? (
              <>
                <input
                  value={draft}
                  maxLength={NOTE_RESOLUTION_MAX}
                  placeholder="چه‌کاری انجام شد؟"
                  autoFocus
                  onChange={(e) => setDraft(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault();
                      commitDraft(line);
                    } else if (e.key === "Escape") {
                      e.preventDefault();
                      cancelDraft();
                    }
                  }}
                />
                <button
                  type="button"
                  className="btn secondary sm"
                  onClick={() => commitDraft(line)}
                >
                  ثبت
                </button>
                <button type="button" className="btn ghost sm" onClick={cancelDraft}>
                  انصراف
                </button>
              </>
            ) : (
              <button
                type="button"
                className="note-line-toggle"
                onClick={() => {
                  setDraftIndex(line.index);
                  setDraft("");
                }}
              >
                حل شد
              </button>
            )
          ) : null}
        </div>
      ))}
    </div>
  ) : null;

  if (!editable) return list;

  return (
    <div className="full tag-field">
      <span className="tag-field-label">یادداشت</span>
      {list}
      <div className="lead-modal-actions">
        <button
          type="button"
          className="note-line-toggle"
          aria-pressed={freeOpen}
          onClick={() => setFreeOpen((open) => !open)}
        >
          ویرایش متن آزاد
        </button>
        <button type="button" className="btn ghost sm" onClick={addDirective}>
          افزودن دستور
        </button>
      </div>
      {freeOpen ? (
        <textarea
          ref={areaRef}
          rows={3}
          value={value}
          onChange={(e) => onChange?.(e.target.value)}
          placeholder="توضیحات و خواسته‌های مخاطب…"
        />
      ) : (
        <span className="field-hint">
          هر خط «- [ ]» دستوری برای هوش مصنوعی است؛ خط‌های [AI] یادداشت خودش است.
        </span>
      )}
    </div>
  );
}

export function LeadFormFields({
  form,
  onChange,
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
      <NoteLines value={form.notes} onChange={(next) => set("notes", next)} />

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
