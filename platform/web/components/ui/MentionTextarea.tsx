"use client";

import { useMemo, useRef, useState, type ReactNode } from "react";

export type MentionPerson = {
  id: string;
  label: string;
  hint?: string;
};

type Props = {
  value: string;
  onChange: (value: string) => void;
  people: MentionPerson[];
  rows?: number;
  placeholder?: string;
  className?: string;
  disabled?: boolean;
  autoFocus?: boolean;
  /** Open the picker above the field (use near the bottom of a panel). */
  menuPlacement?: "top" | "bottom";
};

type MentionToken = {
  /** Index of the "@" character. */
  start: number;
  query: string;
};

/** Matches the "@name" token being typed right before the caret. */
function activeMention(text: string, caret: number): MentionToken | null {
  const before = text.slice(0, caret);
  const match = before.match(/(?:^|\s)@([^\s@]{0,40})$/);
  if (!match) return null;
  return { start: caret - match[1].length - 1, query: match[1] };
}

export function MentionTextarea({
  value,
  onChange,
  people,
  rows = 3,
  placeholder,
  className,
  disabled,
  autoFocus,
  menuPlacement = "bottom"
}: Props) {
  const ref = useRef<HTMLTextAreaElement>(null);
  const [token, setToken] = useState<MentionToken | null>(null);
  const [active, setActive] = useState(0);

  const options = useMemo(() => {
    if (!token) return [];
    const query = token.query.trim().toLowerCase();
    return people
      .filter((p) => !query || p.label.toLowerCase().includes(query))
      .slice(0, 6);
  }, [token, people]);

  const open = !!token && people.length > 0;

  function choose(person: MentionPerson) {
    if (!token) return;
    const before = value.slice(0, token.start);
    const after = value.slice(token.start + token.query.length + 1);
    const suffix = after.startsWith(" ") ? "" : " ";
    const inserted = `@${person.label}${suffix}`;
    onChange(before + inserted + after);
    setToken(null);
    const caret = before.length + inserted.length;
    requestAnimationFrame(() => {
      const el = ref.current;
      if (!el) return;
      el.focus();
      el.setSelectionRange(caret, caret);
    });
  }

  return (
    <div className={`mention-field${className ? ` ${className}` : ""}`}>
      <textarea
        ref={ref}
        rows={rows}
        value={value}
        placeholder={placeholder}
        disabled={disabled}
        autoFocus={autoFocus}
        onChange={(e) => {
          const el = e.target;
          onChange(el.value);
          const found = activeMention(el.value, el.selectionStart ?? el.value.length);
          setToken(found);
          setActive(0);
        }}
        onKeyDown={(e) => {
          if (!open) return;
          if (e.key === "ArrowDown") {
            e.preventDefault();
            setActive((i) => (options.length ? (i + 1) % options.length : 0));
          } else if (e.key === "ArrowUp") {
            e.preventDefault();
            setActive((i) =>
              options.length ? (i - 1 + options.length) % options.length : 0
            );
          } else if (e.key === "Enter" || e.key === "Tab") {
            if (options.length) {
              e.preventDefault();
              choose(options[Math.min(active, options.length - 1)]);
            }
          } else if (e.key === "Escape") {
            e.preventDefault();
            setToken(null);
          }
        }}
        onBlur={() => {
          window.setTimeout(() => setToken(null), 120);
        }}
      />
      {open ? (
        <div
          className={`mention-menu${menuPlacement === "top" ? " above" : ""}`}
          role="listbox"
          aria-label="انتخاب کاربر"
        >
          {options.length ? (
            options.map((p, index) => (
              <button
                key={p.id}
                type="button"
                role="option"
                aria-selected={index === active}
                className={`mention-item${index === active ? " active" : ""}`}
                onMouseDown={(e) => e.preventDefault()}
                onMouseEnter={() => setActive(index)}
                onClick={() => choose(p)}
              >
                <span className="mention-item-avatar" aria-hidden>
                  {(p.label || "?").trim().slice(0, 1)}
                </span>
                <span className="mention-item-copy">
                  <strong>{p.label}</strong>
                  {p.hint ? (
                    <span dir="ltr" className="mention-item-hint">
                      {p.hint}
                    </span>
                  ) : null}
                </span>
              </button>
            ))
          ) : (
            <div className="mention-empty">کاربری با این نام پیدا نشد</div>
          )}
        </div>
      ) : null}
    </div>
  );
}

function escapeRegExp(value: string) {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/** Highlights saved "@Name" mentions inside plain task text. */
export function MentionText({
  text,
  people
}: {
  text: string;
  people: MentionPerson[];
}) {
  const nodes = useMemo(() => {
    const labels = people
      .map((p) => p.label.trim())
      .filter(Boolean)
      .sort((a, b) => b.length - a.length);
    if (!labels.length || !text) return null;
    const pattern = new RegExp(
      `@(${labels.map(escapeRegExp).join("|")})(?=[\\s.,،!؟:;)\\]»]|$)`,
      "g"
    );
    const parts: ReactNode[] = [];
    let last = 0;
    let match: RegExpExecArray | null;
    while ((match = pattern.exec(text))) {
      if (match.index > last) parts.push(text.slice(last, match.index));
      parts.push(
        <span className="mention-chip" key={`${match.index}-${match[1]}`}>
          @{match[1]}
        </span>
      );
      last = match.index + match[0].length;
    }
    if (!parts.length) return null;
    parts.push(text.slice(last));
    return parts;
  }, [text, people]);

  if (!nodes) return <>{text}</>;
  return <>{nodes}</>;
}
