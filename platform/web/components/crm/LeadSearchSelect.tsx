"use client";

import { useEffect, useRef, useState } from "react";
import { SearchSelect } from "@/components/ui/SearchSelect";
import { api, mediaUrl } from "@/lib/api";
import {
  initials,
  leadDisplayName,
  leadPhone,
  type Lead,
  type LeadChoice
} from "./shared";

const MIN_CHARS = 3;
const DEBOUNCE_MS = 300;
const RESULT_LIMIT = 20;

type Props = {
  value: string;
  onChange: (value: string) => void;
  /** Already-known lead for the current value (avoids a lookup request). */
  selected?: LeadChoice | null;
  /** Fires whenever the picked lead is known/resolved (or cleared). */
  onSelected?: (lead: LeadChoice | null) => void;
  /** Filter menus include «همه مخاطبین» + «بدون مخاطب». */
  mode?: "form" | "filter";
  placeholder?: string;
  ariaLabel?: string;
  disabled?: boolean;
  size?: "default" | "sm";
  className?: string;
};

function toChoice(lead: Lead): LeadChoice {
  return {
    id: lead.id,
    name: lead.name || "",
    phone: lead.phone,
    avatar_url: lead.avatar_url,
    source_channel: lead.source_channel
  };
}

/** Lazy contact picker: searches contacts only after 3 characters. */
export function LeadSearchSelect({
  value,
  onChange,
  selected,
  onSelected,
  mode = "form",
  placeholder = "انتخاب مخاطب",
  ariaLabel = "مخاطب مرتبط",
  disabled = false,
  size = "default",
  className = ""
}: Props) {
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<LeadChoice[]>([]);
  const [loading, setLoading] = useState(false);
  const [picked, setPicked] = useState<LeadChoice | null>(null);
  const emittedRef = useRef("");

  const known =
    (picked && picked.id === value ? picked : null) ||
    (selected && selected.id === value ? selected : null) ||
    results.find((lead) => lead.id === value) ||
    null;

  // Remote search (debounced, ≥3 chars).
  useEffect(() => {
    const q = query.trim();
    if (q.length < MIN_CHARS) {
      setLoading(false);
      return;
    }
    let alive = true;
    setLoading(true);
    const timer = window.setTimeout(async () => {
      try {
        const list = await api<Lead[]>(
          `/leads?q=${encodeURIComponent(q)}&limit=${RESULT_LIMIT}`
        );
        if (alive) setResults(list.map(toChoice));
      } catch {
        if (alive) setResults([]);
      } finally {
        if (alive) setLoading(false);
      }
    }, DEBOUNCE_MS);
    return () => {
      alive = false;
      window.clearTimeout(timer);
    };
  }, [query]);

  // Resolve a stored id that wasn't picked in this session.
  useEffect(() => {
    if (!value || value === "__none__" || known) return;
    let alive = true;
    api<Lead>(`/leads/${value}`)
      .then((lead) => {
        if (alive) setPicked(toChoice(lead));
      })
      .catch(() => {
        /* deleted/inaccessible contact — keep the id as-is */
      });
    return () => {
      alive = false;
    };
  }, [value, known]);

  useEffect(() => {
    if (!value || value === "__none__") setPicked(null);
  }, [value]);

  const resolvedId = known?.id || (value === "__none__" ? "__none__" : "");
  useEffect(() => {
    if (emittedRef.current === resolvedId) return;
    emittedRef.current = resolvedId;
    onSelected?.(known ?? null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [resolvedId]);

  function handleChange(next: string) {
    const nextLead =
      next && next !== "__none__"
        ? results.find((lead) => lead.id === next) ||
          (known && known.id === next ? known : null)
        : null;
    setPicked(nextLead);
    onChange(next);
  }

  function optionMeta(id: string) {
    const lead = known && known.id === id ? known : results.find((item) => item.id === id);
    if (!lead) return undefined;
    return {
      avatar: mediaUrl(lead.avatar_url) || undefined,
      initial: initials(leadDisplayName(lead)),
      hint: leadPhone(lead)
    };
  }

  return (
    <SearchSelect
      value={value}
      onChange={handleChange}
      optionMeta={optionMeta}
      remote
      loading={loading}
      minSearchChars={MIN_CHARS}
      onSearch={setQuery}
      searchPlaceholder="نام یا شماره مخاطب…"
      placeholder={placeholder}
      ariaLabel={ariaLabel}
      disabled={disabled}
      size={size}
      className={className}
    >
      {mode === "filter" ? (
        <>
          <option value="">همه مخاطبین</option>
          <option value="__none__">بدون مخاطب</option>
        </>
      ) : (
        <option value="">بدون مخاطب</option>
      )}
      {known ? <option value={known.id}>{leadDisplayName(known)}</option> : null}
      {results
        .filter((lead) => lead.id !== known?.id)
        .map((lead) => (
          <option key={lead.id} value={lead.id}>
            {leadDisplayName(lead)}
          </option>
        ))}
    </SearchSelect>
  );
}
