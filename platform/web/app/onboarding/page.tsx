"use client";

import { Suspense, useEffect } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { PageLoading } from "@/components/ui/Spinner";

function Redirect() {
  const router = useRouter();
  const params = useSearchParams();

  useEffect(() => {
    const q = params.toString();
    router.replace(q ? `/on-boarding?${q}` : "/on-boarding");
  }, [router, params]);

  return <PageLoading variant="compact" />;
}

/** Legacy onboarding URL redirect; keeps old links and payment callbacks working. */
export default function OnboardingRedirect() {
  return (
    <Suspense fallback={<PageLoading variant="compact" />}>
      <Redirect />
    </Suspense>
  );
}
