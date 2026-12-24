/**
 * The desktop edition's cached answer about this phone number.
 *
 * Written by app/services/entitlement_keeper.py inside the exe, read by EntitlementBanner.
 * `reason` is machine-readable so the wording stays here instead of parsing a Persian sentence:
 * the four server reasons (active, unknown_number, revoked, expired) plus two local ones
 * (signed_out = no router token here, not_checked = never reached the router).
 */
export type EntitlementState = {
  ok: boolean;
  checked: boolean;
  valid: boolean;
  reason: string;
  detail: string;
  phone: string;
  plan: string;
  perpetual: boolean;
  expires_at: string | null;
  install_id: string;
  checked_at: number;
  unreachable_since: number;
  last_error: string;
  software?: boolean;
  membership_active?: boolean;
  membership_status?: string;
  membership_started_at?: string | null;
  membership_period_start?: string | null;
  membership_period_end?: string | null;
  membership_days_remaining?: number;
  ai_quota_limit?: number;
  ai_quota_used?: number;
  ai_quota_remaining?: number;
  vpn?: boolean;
  support?: boolean;
  updates?: boolean;
  courses?: boolean;
  byok?: boolean;
};

export const BANNED_REASONS = ["unknown_number", "revoked", "expired"];

/** Same cadence as the update banner's check, one notch finer because the banner gates AI. */
export const ENTITLEMENT_POLL_MS = 60 * 1000;

export type EntitlementNotice = {
  reason: string;
  label: string;
  text: string;
};

/**
 * Null while the number is allowed, or while nothing better is known.
 * An unreachable router must not look like a revoked customer: while an earlier answer said the
 * number is fine, the banner stays away.
 */
export function entitlementNotice(state: EntitlementState | null): EntitlementNotice | null {
  if (!state) return null;
  if (BANNED_REASONS.includes(state.reason)) {
    return {
      reason: state.reason,
      label: "دسترسی",
      text: state.detail || "مجوز نرم‌افزار بیدار برای این شماره فعال نیست — با پشتیبانی تماس بگیرید"
    };
  }
  if (state.reason === "signed_out") {
    return {
      reason: state.reason,
      label: "ورود",
      text: "نشست این شماره پیش سرور بیدار تمام شده — برای ادامهٔ کار با هوش مصنوعی دوباره وارد شوید."
    };
  }
  if (!state.checked && state.last_error) {
    return {
      reason: "unverified",
      label: "بدون تأیید",
      text: `وضعیت دسترسی تأیید نشده — ${state.last_error}`
    };
  }
  return null;
}
