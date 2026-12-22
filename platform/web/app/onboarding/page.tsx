"use client";

import { Suspense, useEffect } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { PageLoading } from "@/components/ui/Spinner";

function Redirect() {
  const router = useRouter();
  const params = useSearchParams();

  useEffect(() => {
    const q = params.toString();
    router.replace(q ? `/ai-coach?${q}` : "/ai-coach");
  }, [router, params]);

  return <PageLoading variant="compact" />;
}

/** Onboarding now runs inside the coach chat; old links and payment callbacks land there. */
export default function OnboardingRedirect() {
  return (
    <Suspense fallback={<PageLoading variant="compact" />}>
      <Redirect />
    </Suspense>
  );
}
