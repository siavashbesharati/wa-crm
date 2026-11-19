"use client";

import { CHANNEL_LABELS } from "@/components/crm/shared";

const DIVAR_LOGO = "/brands/Divar%20Logo.svg";
const BALE_LOGO = "/brands/bale.svg";

function WhatsAppMark({ px }: { px: number }) {
  return (
    <i
      className="fa-brands fa-whatsapp"
      style={{ fontSize: px }}
      aria-hidden
    />
  );
}

const KNOWN = new Set(["whatsapp", "divar", "bale"]);

export function ChannelBrand({
  channel,
  size = "md",
  className = ""
}: {
  channel?: string;
  size?: "xs" | "sm" | "md" | "lg";
  className?: string;
}) {
  const ch = (channel || "").toLowerCase();
  if (!KNOWN.has(ch)) return null;
  const markPx =
    size === "xs" ? 10 : size === "sm" ? 25 : size === "md" ? 27 : 45;
  return (
    <span className={`channel-brand ${ch} ${size} ${className}`.trim()} aria-hidden>
      {ch === "divar" ? (
        // eslint-disable-next-line @next/next/no-img-element
        <img src={DIVAR_LOGO} alt="" />
      ) : ch === "bale" ? (
        // eslint-disable-next-line @next/next/no-img-element
        <img src={BALE_LOGO} alt="" />
      ) : (
        <WhatsAppMark px={markPx} />
      )}
    </span>
  );
}

export function ChannelBadge({ channel }: { channel?: string }) {
  const ch = (channel || "").toLowerCase();
  if (!KNOWN.has(ch)) return null;
  return (
    <span className={`ch-badge ${ch}`}>
      <ChannelBrand channel={ch} size="xs" />
      {CHANNEL_LABELS[ch]}
    </span>
  );
}
