"use client";

import { forwardRef, useImperativeHandle } from "react";
import Link from "next/link";

/**
 * Flat, static auth layout — no mascot, no ambient effects, no animations.
 * Keeps the previous handle API (playMascot is a no-op) so login pages
 * don't need to know the mascot is gone.
 */
export type AuthLayoutHandle = { playMascot: () => void };

export const AuthLayout = forwardRef<
  AuthLayoutHandle,
  {
    variant?: "business" | "platform";
    brand: string;
    tagline?: string;
    children: React.ReactNode;
    footer?: React.ReactNode;
  }
>(function AuthLayout({ variant = "business", brand, tagline, children, footer }, ref) {
  useImperativeHandle(ref, () => ({
    playMascot: () => undefined
  }));

  return (
    <div className={`auth-screen auth-${variant}`}>
      <main className="auth-panel">
        <div className="auth-panel-card">
          <div className="auth-brand-head">
            <p className="auth-eyebrow">bidar</p>
            <h1 className="auth-brand-title">{brand}</h1>
            {tagline ? <p className="auth-brand-copy">{tagline}</p> : null}
          </div>
          {children}
        </div>
        {footer ? <div className="auth-footer">{footer}</div> : null}
        <p className="auth-legal">
          <Link href={variant === "business" ? "/super/login" : "/login"}>
            {variant === "business" ? "" : "ورود کسب‌وکار"}
          </Link>
        </p>
      </main>
    </div>
  );
});

export function AuthStepHeader({
  title,
  sub,
  step,
  total = 2
}: {
  title: string;
  sub: string;
  step: number;
  total?: number;
}) {
  return (
    <div className="auth-step-head">
      <div className="auth-step-meta">
        <span>
          مرحله {step} از {total}
        </span>
        <div className="auth-step-track" aria-hidden>
          {Array.from({ length: total }).map((_, i) => (
            <i key={i} className={i < step ? "on" : ""} />
          ))}
        </div>
      </div>
      <h2>{title}</h2>
      <p>{sub}</p>
    </div>
  );
}

/** Replaces the login form after OTP success while the dashboard route loads. */
export function AuthEntering({
  title = "ورود موفق",
  sub = "در حال باز کردن پنل…"
}: {
  title?: string;
  sub?: string;
}) {
  return (
    <div className="auth-entering" role="status" aria-live="polite" aria-busy="true">
      <h2>{title}</h2>
      <p>{sub}</p>
    </div>
  );
}
