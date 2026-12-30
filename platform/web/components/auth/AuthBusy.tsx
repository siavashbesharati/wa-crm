"use client";

import { useEffect, useState } from "react";

const QUIPS = [
  "بیدار را بیدار می‌کنیم؛ هنوز خواب است",
  "یک کوئری ساده فرستادیم — قول می‌دهیم ایندکس داشته باشد",
  "رمزنگاری سشن، دو لایه، وسواسی ولی لازم",
  "شماره‌ی شما را بررسی می‌کنیم؛ نه قضاوت، فقط lookup",
  "بسته‌ی دوم رسید، منتظر تأیید تحویل هستیم",
  "پایگاه داده چای می‌نوشد؛ یک لحظه",
  "اگر این جمله عوض شد، یعنی هنوز زنده‌ایم",
  "توکن شما در جیبِ ضدآب است، نگران نباشید"
];

const ROTATE_MS = 2600;

/** Covers the form while a network call is running, so a disabled input never reads as a hang. */
export function AuthBusy({ title }: { title: string }) {
  const [index, setIndex] = useState(0);
  const [seconds, setSeconds] = useState(0);

  useEffect(() => {
    const rotate = window.setInterval(
      () => setIndex((v) => (v + 1) % QUIPS.length),
      ROTATE_MS
    );
    const tick = window.setInterval(() => setSeconds((v) => v + 1), 1000);
    return () => {
      window.clearInterval(rotate);
      window.clearInterval(tick);
    };
  }, []);

  return (
    <div className="auth-busy" role="status" aria-busy="true">
      <div className="auth-busy-card">
        <span className="auth-busy-ring" aria-hidden />
        <strong className="auth-busy-title" aria-live="polite">
          {title}
        </strong>
        <p className="auth-busy-quip" key={index} aria-hidden>
          {QUIPS[index]}
        </p>
        <em className="auth-busy-clock">
          {seconds >= 6 ? `${seconds} ثانیه — تقصیر ما، نه اینترنت شما` : " "}
        </em>
      </div>
    </div>
  );
}
