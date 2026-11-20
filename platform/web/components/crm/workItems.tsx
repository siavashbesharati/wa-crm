"use client";

import { useState } from "react";
import {
  PRIORITY_LABELS,
  WORK_ITEM_TYPES,
  workItemTypeMeta,
  type CrmTask
} from "./shared";

export function WorkItemTypeChip({ type }: { type?: string }) {
  const meta = workItemTypeMeta(type);
  return (
    <span className={`work-item-type work-item-type--${meta.tone}`}>
      <i className={`fa-solid ${meta.icon}`} aria-hidden />
      {meta.label}
    </span>
  );
}

export function PriorityChip({ priority }: { priority?: number }) {
  const value = priority || 2;
  return (
    <span className={`work-item-priority work-item-priority--p${value}`}>
      <i className="fa-solid fa-flag" aria-hidden />
      {PRIORITY_LABELS[value] || PRIORITY_LABELS[2]}
    </span>
  );
}

export function WorkItemStats({ task }: { task: CrmTask }) {
  const comments = task.comment_count || 0;
  const attachments = task.attachment_count || 0;
  const children = task.child_count || 0;
  if (!comments && !attachments && !children) return null;
  return (
    <span className="work-item-stats">
      {comments ? (
        <span title={`${comments} نظر`}>
          <i className="fa-solid fa-comment-dots" aria-hidden /> {comments}
        </span>
      ) : null}
      {attachments ? (
        <span title={`${attachments} پیوست`}>
          <i className="fa-solid fa-paperclip" aria-hidden /> {attachments}
        </span>
      ) : null}
      {children ? (
        <span title={`${children} زیرکار`}>
          <i className="fa-solid fa-sitemap" aria-hidden /> {children}
        </span>
      ) : null}
    </span>
  );
}

export function WorkItemTypeSelect({
  value,
  onChange
}: {
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <select value={value || "task"} onChange={(e) => onChange(e.target.value)}>
      {WORK_ITEM_TYPES.map((type) => {
        const meta = workItemTypeMeta(type);
        return (
          <option key={type} value={type}>
            {meta.label}
          </option>
        );
      })}
    </select>
  );
}

export const TAG_SUGGESTIONS = [
  "frontend",
  "backend",
  "design",
  "urgent",
  "customer",
  "bugfix",
  "release"
];

export function TagInput({
  value,
  onChange,
  placeholder = "برچسب بزنید و Enter بزنید"
}: {
  value: string[];
  onChange: (tags: string[]) => void;
  placeholder?: string;
}) {
  const [draft, setDraft] = useState("");

  function commit(raw: string) {
    const pieces = raw
      .split(/[,،]/)
      .map((p) => p.trim())
      .filter(Boolean);
    if (pieces.length === 0) return;
    const next = [...value];
    for (const piece of pieces) {
      const exists = next.some((t) => t.toLowerCase() === piece.toLowerCase());
      if (!exists) next.push(piece.slice(0, 40));
    }
    onChange(next.slice(0, 12));
    setDraft("");
  }

  return (
    <div className="tag-input">
      {value.map((tag) => (
        <span key={tag} className="tag-chip">
          {tag}
          <button
            type="button"
            aria-label={`حذف ${tag}`}
            onClick={() => onChange(value.filter((t) => t !== tag))}
          >
            ×
          </button>
        </span>
      ))}
      <input
        value={draft}
        placeholder={value.length ? "" : placeholder}
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === "," || e.key === "،") {
            e.preventDefault();
            commit(draft);
          } else if (e.key === "Backspace" && !draft && value.length) {
            onChange(value.slice(0, -1));
          }
        }}
        onBlur={() => commit(draft)}
      />
    </div>
  );
}

export function formatBytes(size: number | undefined) {
  const value = Number(size || 0);
  if (!value) return "۰ بایت";
  const units = ["بایت", "کیلوبایت", "مگابایت", "گیگابایت"];
  let index = 0;
  let amount = value;
  while (amount >= 1024 && index < units.length - 1) {
    amount /= 1024;
    index += 1;
  }
  const rounded = index === 0 ? Math.round(amount) : Math.round(amount * 10) / 10;
  return `${rounded.toLocaleString("fa-IR")} ${units[index]}`;
}
