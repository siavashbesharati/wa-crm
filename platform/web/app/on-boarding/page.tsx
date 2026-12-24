"use client";

import { Suspense } from "react";
import OnboardingClient from "./OnboardingClient";

export default function OnboardingPage() {
  return (
    <Suspense
      fallback={
        <div className="onb-shell onb-shell--center" dir="rtl">
          <div className="onb-loading">
            <span className="onb-spinner" aria-hidden />
            <span>در حال آماده‌سازی فضای راه‌اندازی…</span>
          </div>
        </div>
      }
    >
      <OnboardingClient />
    </Suspense>
  );
}
