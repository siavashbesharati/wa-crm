"use client";

const KEY = "wa_referral";
const TTL_MS = 30 * 24 * 60 * 60 * 1000;

export type StoredReferral = { code: string; ts: number };

export function captureReferral(): void {
  try {
    const params = new URLSearchParams(window.location.search);
    const code = (params.get("ref") || "").trim().toUpperCase().slice(0, 12);
    if (!code) return;
    const value: StoredReferral = { code, ts: Date.now() };
    window.localStorage.setItem(KEY, JSON.stringify(value));
    params.delete("ref");
    const rest = params.toString();
    const clean = window.location.pathname + (rest ? `?${rest}` : "") + window.location.hash;
    window.history.replaceState({}, "", clean);
  } catch {
    /* ignore */
  }
}

export function readReferral(): StoredReferral | null {
  try {
    const raw = window.localStorage.getItem(KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as StoredReferral;
    if (!parsed?.code || !parsed?.ts) return null;
    if (Date.now() - parsed.ts > TTL_MS) {
      window.localStorage.removeItem(KEY);
      return null;
    }
    return parsed;
  } catch {
    return null;
  }
}

export function clearReferral(): void {
  try {
    window.localStorage.removeItem(KEY);
  } catch {
    /* ignore */
  }
}
