"use client";

import { Suspense, useEffect } from "react";
import { useRouter, useSearchParams } from "next/navigation";

function TasksBoardRedirectInner() {
  const router = useRouter();
  const searchParams = useSearchParams();

  useEffect(() => {
    const lead = searchParams.get("lead");
    const tag = searchParams.get("tag");
    const params = new URLSearchParams();
    if (lead) params.set("lead", lead);
    if (tag) params.set("tag", tag);
    // Prefer list on mobile entry via /tasks/board redirect; keep board opt-in
    const mobile = window.matchMedia("(max-width: 960px)").matches;
    if (mobile) {
      const qs = params.toString();
      router.replace(`/tasks/list${qs ? `?${qs}` : ""}`);
      return;
    }
    params.set("layout", "board");
    const qs = params.toString();
    router.replace(`/tasks?${qs}`);
  }, [router, searchParams]);

  return null;
}

/**
 * output: export prerenders this page, and useSearchParams() has no value during a static
 * render, so Next requires the consumer to sit inside a Suspense boundary.
 */
export default function TasksBoardRedirect() {
  return (
    <Suspense fallback={null}>
      <TasksBoardRedirectInner />
    </Suspense>
  );
}
