"use client";

import { Suspense, useEffect } from "react";
import { useRouter, useSearchParams } from "next/navigation";

function PipelineRedirectInner() {
  const router = useRouter();
  const searchParams = useSearchParams();

  useEffect(() => {
    const lead = searchParams.get("lead");
    router.replace(lead ? `/leads?lead=${encodeURIComponent(lead)}` : "/leads");
  }, [router, searchParams]);

  return null;
}

/**
 * output: export prerenders this page, and useSearchParams() has no value during a static
 * render, so Next requires the consumer to sit inside a Suspense boundary.
 */
export default function PipelineRedirect() {
  return (
    <Suspense fallback={null}>
      <PipelineRedirectInner />
    </Suspense>
  );
}
