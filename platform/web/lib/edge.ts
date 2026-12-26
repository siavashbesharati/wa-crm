/**
 * The customer's own machines: connectors that run on their laptop and mirror traffic up.
 * Read by LaptopOfflineBanner; the server decides `online` (app/routers/edge.py EDGE_ONLINE_SEC).
 */
export type EdgeInstallRow = {
  id: string;
  hostname: string;
  app_version: string;
  online: boolean;
  seconds_since_seen: number | null;
  backlog: number;
  services: Record<string, string>;
  last_error: string;
  lines: number;
  last_seen_at: string;
};

/** One notch finer than the entitlement poll: while the machine is down, messages are lost. */
export const EDGE_POLL_MS = 30 * 1000;

const FA_DIGITS = "۰۱۲۳۴۵۶۷۸۹";

export function faDigits(value: string | number): string {
  return String(value).replace(/[0-9]/g, (d) => FA_DIGITS[Number(d)] || d);
}

function seenAgo(seconds: number | null): string {
  if (seconds === null) return "هرگز";
  if (seconds < 90) return "همین حالا";
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${faDigits(minutes)} دقیقه پیش`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${faDigits(hours)} ساعت پیش`;
  return `${faDigits(Math.round(hours / 24))} روز پیش`;
}

export type EdgeNotice = {
  label: string;
  text: string;
  detail: string;
};

/**
 * Null for a business with no laptop connector — the hosted panel must look exactly as it did
 * before. Null while every machine is alive. The worst offline one wins.
 */
export function edgeNotice(rows: EdgeInstallRow[] | null): EdgeNotice | null {
  if (!rows || !rows.length) return null;
  const offline = rows.filter((row) => !row.online);
  if (!offline.length) return null;
  const worst = offline.reduce((a, b) =>
    (a.seconds_since_seen ?? 0) <= (b.seconds_since_seen ?? 0) ? a : b
  );
  const lines = faDigits(worst.lines || 0);
  const name = worst.hostname || "رایانه";
  return {
    label: "رایانهٔ متصل خاموش است",
    text:
      `خط‌های این کسب‌وکار روی «${name}» اجرا می‌شود و ${seenAgo(worst.seconds_since_seen)} ` +
      `به سرور وصل نشده؛ پاسخ خودکار روی ${lines} خط متوقف شده است.`,
    detail: [
      worst.backlog > 0 ? `${faDigits(worst.backlog)} پیام در انتظار همگام‌سازی مانده است.` : "",
      worst.last_error ? `آخرین خطای کانکتور: ${worst.last_error}.` : "",
    ]
      .filter(Boolean)
      .join(" "),
  };
}
