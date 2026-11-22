"use client";

import { usePathname } from "next/navigation";
import { useEffect } from "react";

const PUBLIC_PATHS = ["/product", "/roadmap", "/blog"];

function isPublicPath(path: string) {
  return PUBLIC_PATHS.some((base) => path === base || path.startsWith(`${base}/`));
}

type DataLayerWindow = typeof window & {
  dataLayer?: Record<string, unknown>[];
  gtag?: (...args: unknown[]) => void;
};

function pushAiReferral(payload: Record<string, unknown>) {
  const w = window as DataLayerWindow;
  if (typeof w.gtag === "function") {
    w.gtag("event", "ai_referral", payload);
    return;
  }
  w.dataLayer = w.dataLayer || [];
  w.dataLayer.push({ event: "ai_referral", ...payload });
}

function detectAiSource(): { source: string; detection: "utm" | "referrer" } | null {
  const utmSource = new URLSearchParams(window.location.search)
    .get("utm_source")
    ?.trim()
    .toLowerCase();
  if (utmSource) return { source: utmSource, detection: "utm" };

  if (!document.referrer) return null;
  try {
    const host = new URL(document.referrer).hostname.toLowerCase();
    if (host.includes("chatgpt.com")) return { source: "chatgpt.com", detection: "referrer" };
    if (host.includes("perplexity.ai")) return { source: "perplexity.ai", detection: "referrer" };
    if (host.includes("claude.ai")) return { source: "claude.ai", detection: "referrer" };
    if (host.includes("gemini.google")) return { source: "gemini.google.com", detection: "referrer" };
    if (host.includes("copilot.microsoft")) return { source: "copilot.microsoft.com", detection: "referrer" };
    if (host.includes("bing.com")) return { source: "bing.com", detection: "referrer" };
  } catch {
    // Ignore malformed referrer values.
  }
  return null;
}

export default function Analytics() {
  const pathname = usePathname();
  const isPublic = isPublicPath(pathname);

  useEffect(() => {
    if (!isPublic) return;
    const sessionKey = "bidar-ai-referral-sent";
    try {
      if (window.sessionStorage.getItem(sessionKey)) return;
    } catch {
      // Storage can be blocked; continue without deduplication.
    }

    const hit = detectAiSource();
    if (!hit) return;

    try {
      window.sessionStorage.setItem(sessionKey, "1");
    } catch {
      // Ignore storage failures.
    }

    pushAiReferral({
      source: hit.source,
      detection: hit.detection,
      page_path: pathname
    });
  }, [pathname, isPublic]);

  return null;
}
