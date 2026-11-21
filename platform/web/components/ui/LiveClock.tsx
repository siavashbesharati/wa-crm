"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { gregorianToJalali, PERSIAN_MONTHS } from "@/lib/jalali";

const WEEKDAYS = [
  "شنبه",
  "یکشنبه",
  "دوشنبه",
  "سه‌شنبه",
  "چهارشنبه",
  "پنجشنبه",
  "جمعه"
] as const;

const FA_DIGITS = ["۰", "۱", "۲", "۳", "۴", "۵", "۶", "۷", "۸", "۹"] as const;

function fa(value: number | string) {
  return String(value).replace(/\d/g, (d) => FA_DIGITS[Number(d)]);
}

function pad2(n: number) {
  return n < 10 ? `0${n}` : String(n);
}

/**
 * Live Jalali date + clock for the top navbar center.
 * Renders empty until mounted so server and client markup always match.
 */
export function LiveClock({ calendarHref }: { calendarHref?: string }) {
  const [now, setNow] = useState<Date | null>(null);

  useEffect(() => {
    let interval: number | undefined;
    let align: number | undefined;

    const tick = () => setNow(new Date());

    tick();
    align = window.setTimeout(() => {
      tick();
      interval = window.setInterval(tick, 1000);
    }, 1000 - (Date.now() % 1000));

    const onVisibility = () => {
      if (document.visibilityState === "visible") tick();
    };
    document.addEventListener("visibilitychange", onVisibility);

    return () => {
      window.clearTimeout(align);
      if (interval !== undefined) window.clearInterval(interval);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, []);

  let clock = <time className="topbar-clock" aria-hidden="true" />;
  if (now) {
    const [jy, jm, jd] = gregorianToJalali(
      now.getFullYear(),
      now.getMonth() + 1,
      now.getDate()
    );
    const weekday = WEEKDAYS[(now.getDay() + 1) % 7];
    const hh = pad2(now.getHours());
    const mm = pad2(now.getMinutes());
    const ss = pad2(now.getSeconds());
    const dateIso = `${now.getFullYear()}-${pad2(now.getMonth() + 1)}-${pad2(now.getDate())}`;
    clock = (
      <time className="topbar-clock" dateTime={`${dateIso}T${hh}:${mm}:${ss}`}>
        <span className="topbar-clock-date">
          <span className="topbar-clock-today">امروز</span>
          <span className="topbar-clock-weekday">{weekday}</span>
          <span className="topbar-clock-day">{fa(jd)}</span>
          <span className="topbar-clock-month">{PERSIAN_MONTHS[jm - 1]}</span>
          <span className="topbar-clock-year">{fa(jy)}</span>
        </span>
        <span className="topbar-clock-dot" aria-hidden="true">
          ·
        </span>
        <span className="topbar-clock-time">
          <span className="topbar-clock-time-label">ساعت</span>
          <bdi className="topbar-clock-digits" dir="ltr">
            {fa(`${hh}:${mm}:${ss}`)}
          </bdi>
        </span>
      </time>
    );
  }

  return calendarHref ? (
    <Link
      className="topbar-clock-link"
      href={calendarHref}
      aria-label="باز کردن تقویم وظایف"
      title="تقویم وظایف"
    >
      {clock}
    </Link>
  ) : (
    clock
  );
}
