"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";

export type ActionSheetItem = {
  id: string;
  label: string;
  tone?: "default" | "danger" | "accent";
  disabled?: boolean;
  href?: string;
  onSelect?: () => void;
};

type Props = {
  open: boolean;
  title?: string;
  onClose: () => void;
  items: ActionSheetItem[];
  cancelLabel?: string;
  /**
   * Trigger element. On desktop (≥ 769px) the menu is rendered as a popover
   * anchored to this element; on mobile it stays a bottom sheet.
   */
  anchor?: HTMLElement | null;
};

const POPOVER_BREAKPOINT = 768;

export function ActionSheet({
  open,
  title,
  onClose,
  items,
  cancelLabel = "انصراف",
  anchor = null
}: Props) {
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  const menuRef = useRef<HTMLDivElement>(null);
  const [portalReady, setPortalReady] = useState(false);
  const [narrow, setNarrow] = useState(() =>
    typeof window !== "undefined"
      ? window.matchMedia(`(max-width: ${POPOVER_BREAKPOINT}px)`).matches
      : false
  );
  const [pos, setPos] = useState({ top: 0, left: 0 });
  const [placed, setPlaced] = useState(false);

  const asPopover = open && !!anchor && !narrow && portalReady;

  useEffect(() => setPortalReady(true), []);

  useEffect(() => {
    const mq = window.matchMedia(`(max-width: ${POPOVER_BREAKPOINT}px)`);
    const apply = () => setNarrow(mq.matches);
    apply();
    mq.addEventListener("change", apply);
    return () => mq.removeEventListener("change", apply);
  }, []);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onCloseRef.current();
    };
    document.addEventListener("keydown", onKey);
    if (!asPopover) {
      const prev = document.body.style.overflow;
      document.body.style.overflow = "hidden";
      return () => {
        document.removeEventListener("keydown", onKey);
        document.body.style.overflow = prev;
      };
    }
    return () => {
      document.removeEventListener("keydown", onKey);
    };
  }, [open, asPopover]);

  useEffect(() => {
    if (!asPopover || !anchor) return;
    setPlaced(false);
    const place = () => {
      const rect = anchor.getBoundingClientRect();
      const el = menuRef.current;
      const w = el?.offsetWidth ?? 210;
      const h = el?.offsetHeight ?? 240;
      let left = rect.left;
      if (left + w > window.innerWidth - 8) left = window.innerWidth - w - 8;
      left = Math.max(8, left);
      let top = rect.bottom + 6;
      if (top + h > window.innerHeight - 8) {
        top = Math.max(8, rect.top - h - 6);
      }
      setPos({ top, left });
      setPlaced(true);
    };
    place();
    const first = menuRef.current?.querySelector<HTMLElement>(
      ".action-sheet-item:not([disabled])"
    );
    first?.focus({ preventScroll: true });
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => {
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place, true);
    };
  }, [asPopover, anchor, items.length]);

  if (!open) return null;

  function renderItems() {
    return items.map((item) => {
      const cls = `action-sheet-item${item.tone === "danger" ? " danger" : ""}${item.tone === "accent" ? " accent" : ""}`;
      if (item.href) {
        return (
          <Link
            key={item.id}
            href={item.href}
            role="menuitem"
            className={cls}
            aria-disabled={item.disabled || undefined}
            onClick={(e) => {
              if (item.disabled) {
                e.preventDefault();
                return;
              }
              item.onSelect?.();
              onCloseRef.current();
            }}
          >
            {item.label}
          </Link>
        );
      }
      return (
        <button
          key={item.id}
          type="button"
          role="menuitem"
          className={cls}
          disabled={item.disabled}
          onClick={() => {
            item.onSelect?.();
            onCloseRef.current();
          }}
        >
          {item.label}
        </button>
      );
    });
  }

  if (asPopover) {
    return createPortal(
      <div
        className="row-menu-backdrop"
        role="presentation"
        onClick={() => onCloseRef.current()}
      >
        <div
          ref={menuRef}
          className="row-menu"
          role="menu"
          aria-label={title || "عملیات"}
          style={{
            top: pos.top,
            left: pos.left,
            visibility: placed ? "visible" : "hidden"
          }}
          onClick={(e) => e.stopPropagation()}
        >
          {title ? <div className="row-menu-title">{title}</div> : null}
          {renderItems()}
        </div>
      </div>,
      document.body
    );
  }

  return (
    <div
      className="action-sheet-backdrop"
      role="presentation"
      onClick={() => onCloseRef.current()}
    >
      <div
        className="action-sheet"
        role="menu"
        aria-label={title || "عملیات"}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="sheet-handle" aria-hidden />
        {title ? <div className="action-sheet-title">{title}</div> : null}
        <div className="action-sheet-group">{renderItems()}</div>
        <button
          type="button"
          className="action-sheet-item action-sheet-cancel"
          onClick={() => onCloseRef.current()}
        >
          {cancelLabel}
        </button>
      </div>
    </div>
  );
}

export function ActionSheetSlot({ children }: { children?: ReactNode }) {
  return <>{children}</>;
}
