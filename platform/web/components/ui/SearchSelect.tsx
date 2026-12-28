"use client";

import {
  Fragment,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactElement,
  type ReactNode
} from "react";
import { createPortal } from "react-dom";
import { squash } from "@/lib/persian";

export type SelectOptionMeta = {
  /** Resolved image URL for a user/contact avatar. */
  avatar?: string;
  /** Secondary line shown next to the label (phone, email…). */
  hint?: string;
  /** Font Awesome icon class used when there is no avatar. */
  icon?: string;
  /** Fallback letter(s) when there is no avatar or icon. */
  initial?: string;
};

type Option = {
  value: string;
  label: string;
  disabled?: boolean;
};

type Props = {
  value: string | number;
  onChange: (value: string) => void;
  children: ReactNode;
  disabled?: boolean;
  className?: string;
  /** Shown on the trigger when the selected option has no label. */
  placeholder?: string;
  searchPlaceholder?: string;
  ariaLabel?: string;
  /** Per-value decoration (avatar, secondary hint, icon). */
  optionMeta?: (value: string) => SelectOptionMeta | undefined;
  /** Remote mode: options come from the parent; typing reports the query. */
  remote?: boolean;
  /** Called with the search text on every keystroke (remote mode). */
  onSearch?: (query: string) => void;
  /** Shows a loading row and blocks the empty state. */
  loading?: boolean;
  /** Remote mode: minimum characters before showing the «type more» hint. */
  minSearchChars?: number;
  emptyText?: string;
  /** Compact trigger for table rows and toolbars. */
  size?: "default" | "sm";
};

function textOf(node: ReactNode): string {
  if (node === null || node === undefined || typeof node === "boolean") return "";
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(textOf).join("");
  if (typeof node === "object" && "props" in (node as ReactElement)) {
    return textOf((node as ReactElement<{ children?: ReactNode }>).props.children);
  }
  return "";
}

function parseOptions(children: ReactNode, out: Option[] = []): Option[] {
  // Children rendered from `{items.map(...)}` arrive as nested arrays; flatten
  // them so dynamically generated options are listed too.
  if (Array.isArray(children)) {
    for (const child of children) parseOptions(child, out);
    return out;
  }
  if (!children || typeof children !== "object") return out;
  const el = children as ReactElement<{
    value?: string | number;
    disabled?: boolean;
    children?: ReactNode;
  }>;
  if (el.type === Fragment) {
    parseOptions(el.props.children, out);
    return out;
  }
  if (el.type === "option") {
    const label = textOf(el.props.children).trim();
    out.push({
      value: el.props.value !== undefined ? String(el.props.value) : label,
      label,
      disabled: el.props.disabled
    });
    return out;
  }
  if (el.type === "optgroup") {
    parseOptions(el.props.children, out);
  }
  return out;
}

/** Flat, theme-matched dropdown with a type-to-filter search field. */
export function SearchSelect({
  value,
  onChange,
  children,
  disabled = false,
  className = "",
  placeholder = "انتخاب کنید",
  searchPlaceholder = "جستجو…",
  ariaLabel,
  optionMeta,
  remote = false,
  onSearch,
  loading = false,
  minSearchChars = 0,
  emptyText = "نتیجه‌ای پیدا نشد",
  size = "default"
}: Props) {
  const options = useMemo(() => parseOptions(children), [children]);
  const selected = options.find((option) => option.value === String(value));
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(-1);
  const [rect, setRect] = useState<DOMRect | null>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);

  const filtered = useMemo(() => {
    const needle = squash(query);
    if (!needle || remote) return options;
    return options.filter((option) => {
      const meta = optionMeta?.(option.value);
      return (
        squash(option.label).includes(needle) ||
        squash(meta?.hint || "").includes(needle)
      );
    });
  }, [options, optionMeta, query, remote]);

  const needsMoreChars =
    remote && minSearchChars > 0 && query.trim().length < minSearchChars;

  const close = useCallback(() => {
    setOpen(false);
    setQuery("");
    setActive(-1);
  }, []);

  function toggle() {
    if (disabled) return;
    if (open) {
      close();
      return;
    }
    const node = triggerRef.current;
    if (!node) return;
    setRect(node.getBoundingClientRect());
    setOpen(true);
    setQuery("");
    onSearch?.("");
    setActive(-1);
  }

  useEffect(() => {
    if (!open) return;
    const timer = window.setTimeout(() => searchRef.current?.focus(), 10);
    const reposition = () => {
      const node = triggerRef.current;
      if (!node) return;
      const next = node.getBoundingClientRect();
      // Dismiss only once the trigger is gone; a popup floating over unrelated content is worse
      // than one that moves.
      if (next.bottom < 0 || next.top > window.innerHeight) {
        close();
        return;
      }
      setRect(next);
    };
    const onPointerDown = (event: PointerEvent) => {
      const target = event.target as Node;
      if (menuRef.current?.contains(target) || triggerRef.current?.contains(target)) return;
      close();
    };
    const onScroll = (event: Event) => {
      // Scrolling the option list is the user reading options, not leaving the control.
      if (menuRef.current?.contains(event.target as Node)) return;
      reposition();
    };
    document.addEventListener("pointerdown", onPointerDown, true);
    window.addEventListener("scroll", onScroll, true);
    // Mobile keyboards resize the viewport; closing here made every dropdown snap shut on focus.
    window.addEventListener("resize", reposition);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener("pointerdown", onPointerDown, true);
      window.removeEventListener("scroll", onScroll, true);
      window.removeEventListener("resize", reposition);
    };
  }, [open, close]);

  function choose(option: Option) {
    if (option.disabled) return;
    onChange(option.value);
    close();
  }

  function onSearchKeyDown(event: ReactKeyboardEvent<HTMLInputElement>) {
    event.stopPropagation();
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setActive((index) => Math.min(filtered.length - 1, index + 1));
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setActive((index) => Math.max(0, index - 1));
    } else if (event.key === "Enter") {
      event.preventDefault();
      const option = filtered[active] || filtered[0];
      if (option) choose(option);
    } else if (event.key === "Escape") {
      event.preventDefault();
      close();
    } else if (event.key === "Tab") {
      close();
    }
  }

  const selectedMeta = selected ? optionMeta?.(selected.value) : undefined;
  const openUp = !!rect && window.innerHeight - rect.bottom < 230 && rect.top > 230;
  const width = rect ? Math.max(rect.width, 210) : 0;
  const menuStyle: CSSProperties | undefined = rect
    ? {
        left: Math.max(8, Math.min(rect.left, window.innerWidth - width - 8)),
        width,
        maxHeight: Math.max(
          160,
          Math.min(320, openUp ? rect.top - 14 : window.innerHeight - rect.bottom - 14)
        ),
        ...(openUp
          ? { bottom: window.innerHeight - rect.top + 6 }
          : { top: rect.bottom + 6 })
      }
    : undefined;

  return (
    <div className={`search-select search-select--${size} ${className}`.trim()}>
      <button
        type="button"
        ref={triggerRef}
        className={`search-select-trigger${open ? " open" : ""}`}
        disabled={disabled}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={ariaLabel}
        onClick={toggle}
        onKeyDown={(event) => {
          if (event.key === "ArrowDown" || event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            toggle();
          }
        }}
      >
        <span className="search-select-value">
          {selectedMeta?.avatar ? (
            <span className="search-select-avatar" aria-hidden>
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src={selectedMeta.avatar} alt="" />
            </span>
          ) : selectedMeta?.icon ? (
            <i className={`fa-solid ${selectedMeta.icon} search-select-icon`} aria-hidden />
          ) : selectedMeta?.initial ? (
            <span className="search-select-avatar" aria-hidden>
              {selectedMeta.initial}
            </span>
          ) : null}
          <span className={`search-select-label${selected ? "" : " placeholder"}`}>
            {selected?.label || placeholder}
          </span>
          {selectedMeta?.hint ? (
            <span className="search-select-hint">{selectedMeta.hint}</span>
          ) : null}
        </span>
        <i className="fa-solid fa-chevron-down search-select-chevron" aria-hidden />
      </button>
      {open && rect
        ? createPortal(
            <div ref={menuRef} className="search-select-menu" style={menuStyle} role="listbox">
              <div className="search-select-search">
                <i className="fa-solid fa-magnifying-glass" aria-hidden />
                <input
                  ref={searchRef}
                  value={query}
                  placeholder={searchPlaceholder}
                  aria-label={searchPlaceholder}
                  onChange={(event) => {
                    setQuery(event.target.value);
                    onSearch?.(event.target.value);
                    setActive(-1);
                  }}
                  onKeyDown={onSearchKeyDown}
                />
              </div>
              <div className="search-select-list">
                {filtered.map((option, index) => {
                  const meta = optionMeta?.(option.value);
                  const isSelected = option.value === String(value);
                  return (
                    <button
                      key={option.value || "__empty"}
                      type="button"
                      role="option"
                      aria-selected={isSelected}
                      disabled={option.disabled}
                      className={`search-select-option${index === active ? " active" : ""}${
                        isSelected ? " selected" : ""
                      }`}
                      onMouseEnter={() => setActive(index)}
                      onClick={() => choose(option)}
                    >
                      {meta?.avatar ? (
                        <span className="search-select-avatar" aria-hidden>
                          {/* eslint-disable-next-line @next/next/no-img-element */}
                          <img src={meta.avatar} alt="" />
                        </span>
                      ) : meta?.icon ? (
                        <i className={`fa-solid ${meta.icon} search-select-icon`} aria-hidden />
                      ) : meta?.initial ? (
                        <span className="search-select-avatar" aria-hidden>
                          {meta.initial}
                        </span>
                      ) : null}
                      <span className="search-select-option-text">
                        <span>{option.label}</span>
                        {meta?.hint ? <small>{meta.hint}</small> : null}
                      </span>
                      {isSelected ? <i className="fa-solid fa-check" aria-hidden /> : null}
                    </button>
                  );
                })}
                {loading ? (
                  <div className="search-select-empty search-select-loading">
                    <i className="fa-solid fa-spinner fa-spin" aria-hidden />
                    در حال جستجو…
                  </div>
                ) : null}
                {!loading && needsMoreChars ? (
                  <div className="search-select-empty">
                    حداقل {minSearchChars} حرف برای جستجو تایپ کنید
                  </div>
                ) : null}
                {!loading && !needsMoreChars && filtered.length === 0 ? (
                  <div className="search-select-empty">{emptyText}</div>
                ) : null}
              </div>
            </div>,
            document.body
          )
        : null}
    </div>
  );
}
