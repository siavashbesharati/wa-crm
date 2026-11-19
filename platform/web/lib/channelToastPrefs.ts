/**
 * Per-account preference: hide the global "channel disconnected" toast.
 * Persisted in localStorage so it survives reloads, and synced across
 * components (health watcher ↔ channels page) via a custom event.
 */

const STORAGE_KEY = "wa_crm_channel_toast_muted";
const EVENT_NAME = "wa-crm:channel-toast-prefs";

function readMuted(): Set<string> {
  if (typeof window === "undefined") return new Set();
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return new Set();
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return new Set();
    return new Set(parsed.filter((v): v is string => typeof v === "string"));
  } catch {
    return new Set();
  }
}

function writeMuted(ids: Set<string>) {
  if (typeof window === "undefined") return;
  const list = [...ids];
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(list));
  } catch {
    /* storage may be unavailable (private mode / quota) */
  }
  window.dispatchEvent(new CustomEvent(EVENT_NAME, { detail: list }));
}

/** Account ids whose disconnect toast is currently muted. */
export function getMutedChannelIds(): Set<string> {
  return readMuted();
}

export function setChannelToastMuted(accountId: string, muted: boolean) {
  if (!accountId) return;
  const ids = readMuted();
  if (muted) ids.add(accountId);
  else ids.delete(accountId);
  writeMuted(ids);
}

/** Mute several accounts at once (e.g. "دیگر نشان نده" on the toast). */
export function muteChannelToasts(accountIds: string[]) {
  const ids = readMuted();
  let changed = false;
  for (const id of accountIds) {
    if (id && !ids.has(id)) {
      ids.add(id);
      changed = true;
    }
  }
  if (changed) writeMuted(ids);
}

/** Subscribe to preference changes (same tab + other tabs). Returns unsubscribe. */
export function subscribeChannelToastPrefs(
  listener: (ids: Set<string>) => void
): () => void {
  if (typeof window === "undefined") return () => undefined;

  const onCustom = (e: Event) => {
    const detail = (e as CustomEvent).detail;
    listener(Array.isArray(detail) ? new Set(detail) : readMuted());
  };
  const onStorage = (e: StorageEvent) => {
    if (e.key === STORAGE_KEY) listener(readMuted());
  };

  window.addEventListener(EVENT_NAME, onCustom);
  window.addEventListener("storage", onStorage);
  return () => {
    window.removeEventListener(EVENT_NAME, onCustom);
    window.removeEventListener("storage", onStorage);
  };
}
