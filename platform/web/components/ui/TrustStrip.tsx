"use client";

import { useEffect, useState } from "react";

/* نقل‌قول و عکس باید از مشتری واقعی بیاید. عکس را در public/testimonials/
   بگذار و `photo` را پر کن؛ تا وقتی عکسی نباشد حرف اول نام نشان داده می‌شود. */
type Person = { name: string; quote: string; photo?: string };

const PEOPLE: Person[] = [
  { name: "مهدی ر.", quote: "گزارش هفتگی خودش می‌آید، دیگر نمی‌پرسم چه خبر بوده" },
  { name: "سارا ک.", quote: "پیام‌های دیوار و واتساپ سرِ هم نمی‌روند" },
  { name: "رضا م.", quote: "دستیار صوتی برایم پیام را می‌خواند و یادآوری می‌گذارد" },
  { name: "نگار ف.", quote: "پیگیری‌های فراموش‌شده حالا زنگ به صدا درمی‌آورد" },
  { name: "امیر ح.", quote: "تیم کوچک من با همان گوشی کار می‌کند، بدون CRM سنگین" }
];

const FA_DIGITS = ["۰", "۱", "۲", "۳", "۴", "۵", "۶", "۷", "۸", "۹"] as const;

function fa(value: number | string) {
  return String(value).replace(/\d/g, (d) => FA_DIGITS[Number(d)]);
}

const TYPE_MS = 34;
const HOLD_MS = 2_600;

function Avatar({ person, index }: { person: Person; index: number }) {
  const [broken, setBroken] = useState(false);
  if (person.photo && !broken) {
    return (
      <img
        className="trust-avatar is-photo"
        src={person.photo}
        alt=""
        loading="lazy"
        onError={() => setBroken(true)}
      />
    );
  }
  return (
    <span className={`trust-avatar tone-${index % PEOPLE.length}`}>
      {(person.name.trim()[0] || "؟").replace(/\s/g, "")}
    </span>
  );
}

/**
 * Trust strip for the checkout card: the count, then one testimonial typing
 * itself out and handing over to the next.
 */
export function TrustStrip({ count = 300 }: { count?: number }) {
  const [index, setIndex] = useState(0);
  const [shown, setShown] = useState("");
  /* read in an effect: matchMedia during render would make the server markup differ */
  const [reduced, setReduced] = useState(false);
  const person = PEOPLE[index % PEOPLE.length];

  useEffect(() => {
    setReduced(window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  }, []);

  useEffect(() => {
    if (reduced) {
      setShown(person.quote);
      return;
    }
    if (shown.length < person.quote.length) {
      const timer = window.setTimeout(() => setShown(person.quote.slice(0, shown.length + 1)), TYPE_MS);
      return () => window.clearTimeout(timer);
    }
    const timer = window.setTimeout(() => {
      setShown("");
      setIndex((value) => (value + 1) % PEOPLE.length);
    }, HOLD_MS);
    return () => window.clearTimeout(timer);
  }, [shown, person, reduced]);

  return (
    <div className="trust-strip">
      <span className="trust-avatars" aria-hidden="true">
        {PEOPLE.map((p, i) => (
          <Avatar person={p} index={i} key={p.name} />
        ))}
      </span>
      <span className="trust-claim">بیش از {fa(count)} کسب‌وکار به بیدار اعتماد کرده‌اند</span>
      <span className="trust-divider" aria-hidden="true" />
      <span className="trust-quote" dir="rtl">
        <span className="trust-quote-live" aria-hidden="true">
          «
          {shown}
          {reduced ? "" : <i className="trust-caret" />}»
        </span>
        <span className="sr-only">«{person.quote}» — {person.name}</span>
        <span className="trust-author">{person.name}</span>
      </span>
    </div>
  );
}
