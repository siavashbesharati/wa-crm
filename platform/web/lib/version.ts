/**
 * Build-time constants for the version footer and the desktop updater.
 * build.ps1 injects NEXT_PUBLIC_APP_VERSION / NEXT_PUBLIC_BUILD_STAMP into the exe's
 * UI build; every other build falls back to the VERSION file (see next.config.ts).
 */
export const APP_VERSION = (process.env.NEXT_PUBLIC_APP_VERSION || "").trim() || "dev";
export const BUILD_STAMP = (process.env.NEXT_PUBLIC_BUILD_STAMP || "").trim();

/** The release server the desktop exe checks for newer builds. Offline exe fails closed. */
/** The hosted panel's own identity, e.g. "349-a9f5a5b". Empty when the build knew nothing. */
export const SERVER_IDENTITY = (process.env.NEXT_PUBLIC_SERVER_IDENTITY || "").trim();

/**
 * What a footer may honestly call this build. A `D###` is the label of a desktop artifact a
 * customer downloads; the hosted panel is a deployment, so it says so in its own words instead
 * of borrowing a number from a release that may not exist.
 */
export function versionLabel(isDesktop: boolean): string {
  if (isDesktop) return `نسخه ${APP_VERSION}`;
  return SERVER_IDENTITY ? `نسخهٔ سرور ${SERVER_IDENTITY}` : "نسخهٔ سرور";
}

export const UPDATE_SERVER = (process.env.NEXT_PUBLIC_UPDATE_URL || "https://bidar-app.ir").replace(/\/$/, "");

export type ReleaseInfo = {
  version: string;
  filename: string;
  kind: "exe" | "zip";
  stamp?: string;
  size_bytes: number;
  built_at: number;
  sha256: string;
  download_url: string;
};

export type ReleasesOut = {
  ok: boolean;
  count: number;
  latest: string;
  releases: ReleaseInfo[];
};

function parseVersion(v: string): number[] {
  // Accepts "8.0.0", "v8.0.0" and commit-count versions like "D271".
  return v
    .replace(/^[vD]/i, "")
    .split(".")
    .map((part) => Number.parseInt(part, 10) || 0);
}

/** True when `latest` beats `currentVersion`, or ties on version and beats on build stamp. */
export function isUpdateAvailable(
  release: ReleasesOut,
  currentVersion: string,
  currentStamp: string
): boolean {
  if (!release?.latest) return false;
  const a = parseVersion(release.latest);
  const b = parseVersion(currentVersion);
  for (let i = 0; i < Math.max(a.length, b.length); i++) {
    const diff = (a[i] || 0) - (b[i] || 0);
    if (diff !== 0) return diff > 0;
  }
  const latestStamp = release.releases[0]?.stamp || "";
  return !!latestStamp && !!currentStamp && latestStamp > currentStamp;
}
