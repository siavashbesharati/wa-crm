"use client";

import { useEffect, useState } from "react";

/* جای‌holder. هرچه زودتر با نقل‌قول واقعی مشتری‌ها عوض شوند؛ فعلاً فقط
   قابلیت‌هایی نوشته شده که در محصول واقعاً وجود دارد. */
const QUOTES = [
  "گزارش هفتگی خودش می‌آید، دیگر نمی‌پرسم چه خبر بوده",
  "پیام‌های دیوار و واتساپ سرِ هم نمی‌روند",
  "دستیار صوتی برایم پیام را می‌خواند و یادآوری می‌گذارد",
  "پیگیری‌های فراموش‌شده حالا زنگ به صدا درمی‌آورد",
  "تیم کوچک من با همان گوشی کار می‌کند، بدون CRM سنگین"
];

const AUTHORS = ["مهدی ر.", "سارا ک.", "رضا م.", "نگار ف.", "امیر ح."];

const LETTERS = ["م", "س", "ر", "ن", "ا"];
const FA_DIGITS = ["۰", "۱", "۲", "۳", "۴", "۵", "۶", "۷", "۸", "۹"] as const;

function fa(value: number | string) {
  return String(value).replace(/\d/g, (d) => FA_DIGITS[Number(d)]);
}

const TYPE_MS = 34;
const HOLD_MS = 2_600;

/**
 * Trust strip for the checkout card: the count, then one testimonial typing
 * itself out and handing over to the next.
 */
export function TrustStrip({ count = 300 }: { count?: number }) {
  const [index, setIndex] = useState(0);
  const [shown, setShown] = useState("");
  /* read in an effect: matchMedia during render would make the server markup differ */
  const [reduced, setReduced] = useState(false);
  const quote = QUOTES[index % QUOTES.length];

  useEffect(() => {
    setReduced(window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  }, []);

  useEffect(() => {
    if (reduced) {
      setShown(quote);
      return;
    }
    if (shown.length < quote.length) {
      const timer = window.setTimeout(() => setShown(quote.slice(0, shown.length + 1)), TYPE_MS);
      return () => window.clearTimeout(timer);
    }
    const timer = window.setTimeout(() => {
      setShown("");
      setIndex((value) => (value + 1) % QUOTES.length);
    }, HOLD_MS);
    return () => window.clearTimeout(timer);
  }, [shown, quote, reduced]);

  return (
    <div className="trust-strip">
      <span className="trust-avatars" aria-hidden="true">
        {LETTERS.map((letter, i) => (
          <span className={`trust-avatar tone-${i % LETTERS.length}`} key={letter}>
            {letter}
          </span>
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
        <span className="sr-only">«{quote}» — {AUTHORS[index % AUTHORS.length]}</span>
        <span className="trust-author">{AUTHORS[index % AUTHORS.length]}</span>
      </span>
    </div>
  );
}
