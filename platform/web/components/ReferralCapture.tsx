"use client";

import { usePathname } from "next/navigation";
import { useEffect } from "react";

import { captureReferral } from "@/lib/referral";

export default function ReferralCapture() {
  const pathname = usePathname();

  useEffect(() => {
    captureReferral();
  }, [pathname]);

  return null;
}
