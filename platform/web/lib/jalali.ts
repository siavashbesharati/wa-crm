const PERSIAN_MONTHS = [
  "فروردین",
  "اردیبهشت",
  "خرداد",
  "تیر",
  "مرداد",
  "شهریور",
  "مهر",
  "آبان",
  "آذر",
  "دی",
  "بهمن",
  "اسفند"
] as const;

function div(a: number, b: number) {
  return Math.trunc(a / b);
}

export function gregorianToJalali(gy: number, gm: number, gd: number): [number, number, number] {
  const g_d_m = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334];
  let jy = gy <= 1600 ? 0 : 979;
  gy -= gy <= 1600 ? 621 : 1600;
  const gy2 = gm > 2 ? gy + 1 : gy;
  let days =
    365 * gy +
    div(gy2 + 3, 4) -
    div(gy2 + 99, 100) +
    div(gy2 + 399, 400) -
    80 +
    gd +
    g_d_m[gm - 1];
  jy += 33 * div(days, 12053);
  days %= 12053;
  jy += 4 * div(days, 1461);
  days %= 1461;
  if (days > 365) {
    jy += div(days - 1, 365);
    days = (days - 1) % 365;
  }
  const jm = days < 186 ? 1 + div(days, 31) : 7 + div(days - 186, 30);
  const jd = 1 + (days < 186 ? days % 31 : (days - 186) % 30);
  return [jy, jm, jd];
}

export function jalaliToGregorian(jy: number, jm: number, jd: number): [number, number, number] {
  let gy = jy <= 979 ? 621 : 1600;
  jy -= jy <= 979 ? 0 : 979;
  const days =
    365 * jy +
    div(jy, 33) * 8 +
    div((jy % 33) + 3, 4) +
    78 +
    jd +
    (jm < 7 ? (jm - 1) * 31 : (jm - 7) * 30 + 186);
  gy += 400 * div(days, 146097);
  let d = days % 146097;
  if (d >= 36525) {
    d--;
    gy += 100 * div(d, 36524);
    d %= 36524;
    if (d >= 365) d++;
  }
  gy += 4 * div(d, 1461);
  d %= 1461;
  if (d >= 366) {
    gy += div(d - 1, 365);
    d = (d - 1) % 365;
  }
  const gd = d + 1;
  const sal_a = [
    0,
    31,
    (gy % 4 === 0 && gy % 100 !== 0) || gy % 400 === 0 ? 29 : 28,
    31,
    30,
    31,
    30,
    31,
    31,
    30,
    31,
    30,
    31
  ];
  let gm = 0;
  let day = gd;
  for (gm = 1; gm <= 12 && day > sal_a[gm]; gm += 1) {
    day -= sal_a[gm];
  }
  return [gy, gm, day];
}

export function isJalaliLeap(jy: number) {
  return (((jy + 12) % 33) % 4) === 1;
}

export function jalaliMonthLength(jy: number, jm: number) {
  if (jm <= 6) return 31;
  if (jm <= 11) return 30;
  return isJalaliLeap(jy) ? 30 : 29;
}

function pad(n: number) {
  return String(n).padStart(2, "0");
}

export function isoToJalali(iso: string | null | undefined): [number, number, number] | null {
  if (!iso) return null;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  return gregorianToJalali(d.getFullYear(), d.getMonth() + 1, d.getDate());
}

export function jalaliToIso(jy: number, jm: number, jd: number): string {
  const [gy, gm, gd] = jalaliToGregorian(jy, jm, jd);
  return `${gy}-${pad(gm)}-${pad(gd)}T12:00:00`;
}

/**
 * due_at is written naive-UTC by the API, but `new Date("2026-07-15T04:30:00")` is parsed as
 * browser-local. Appending Z is what makes a reminder for «ساعت ۸» show 08:00 and not 04:30.
 */
export function parseAsUtc(iso: string | null | undefined): Date | null {
  if (!iso) return null;
  const withZone = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(iso) ? iso : `${iso}Z`;
  const d = new Date(withZone);
  return Number.isNaN(d.getTime()) ? null : d;
}

export function formatJalaliDue(iso: string | null | undefined): string {
  const d = parseAsUtc(iso);
  if (!d) return "";
  const [jy, jm, jd] = gregorianToJalali(d.getFullYear(), d.getMonth() + 1, d.getDate());
  return `${jd} ${PERSIAN_MONTHS[jm - 1]} ${jy} · ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function formatJalali(iso: string | null | undefined): string {
  const parts = isoToJalali(iso);
  if (!parts) return "";
  const [jy, jm, jd] = parts;
  return `${jd} ${PERSIAN_MONTHS[jm - 1]} ${jy}`;
}

const WEEKDAYS_FA = [
  "یکشنبه",
  "دوشنبه",
  "سه‌شنبه",
  "چهارشنبه",
  "پنجشنبه",
  "جمعه",
  "شنبه"
] as const;

const JALALI_DAY_ORDINAL: Record<number, string> = {
  1: "یکم",
  2: "دوم",
  3: "سوم",
  4: "چهارم",
  5: "پنجم",
  6: "ششم",
  7: "هفتم",
  8: "هشتم",
  9: "نهم",
  10: "دهم",
  11: "یازدهم",
  12: "دوازدهم",
  13: "سیزدهم",
  14: "چهاردهم",
  15: "پانزدهم",
  16: "شانزدهم",
  17: "هفدهم",
  18: "هجدهم",
  19: "نوزدهم",
  20: "بیستم",
  21: "بیست‌ویکم",
  22: "بیست‌ودوم",
  23: "بیست‌وسوم",
  24: "بیست‌وچهارم",
  25: "بیست‌وپنجم",
  26: "بیست‌وششم",
  27: "بیست‌وهفتم",
  28: "بیست‌وهشتم",
  29: "بیست‌ونهم",
  30: "سی‌ام",
  31: "سی‌ویکم"
};

function jalaliDayOrdinal(day: number) {
  return JALALI_DAY_ORDINAL[day] || `${day}م`;
}

/** e.g. شنبه چهارم مهر ماه 1405 */
export function formatJalaliPublishLong(iso: string | null | undefined): string {
  if (!iso) return "";
  const parts = isoToJalali(iso);
  if (!parts) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const [jy, jm, jd] = parts;
  const weekday = WEEKDAYS_FA[d.getDay()];
  return `${weekday} ${jalaliDayOrdinal(jd)} ${PERSIAN_MONTHS[jm - 1]} ماه ${jy}`;
}

/** ~180 Persian words per minute; includes excerpt for listing-like accuracy. */
export function estimateReadingMinutes(...parts: string[]): number {
  const plain = parts
    .join("\n")
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/[#>*_\[\]()!`~-]/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  if (!plain) return 1;
  const words = plain.split(" ").filter(Boolean).length;
  return Math.max(1, Math.ceil(words / 180));
}

export function isoToJalaliSlash(iso: string | null | undefined): string {
  const parts = isoToJalali(iso);
  if (!parts) return "";
  const [jy, jm, jd] = parts;
  return `${jy}/${pad(jm)}/${pad(jd)}`;
}

function toEnglishDigits(value: string) {
  return value
    .replace(/[۰-۹]/g, (d) => String("۰۱۲۳۴۵۶۷۸۹".indexOf(d)))
    .replace(/[٠-٩]/g, (d) => String("٠١٢٣٤٥٦٧٨٩".indexOf(d)));
}

export function jalaliSlashToIso(value: string): string {
  const m = toEnglishDigits(value.trim()).match(/^(\d{3,4})\/(\d{1,2})\/(\d{1,2})$/);
  if (!m) return "";
  return jalaliToIso(Number(m[1]), Number(m[2]), Number(m[3]));
}

export function todayJalali(): [number, number, number] {
  const n = new Date();
  return gregorianToJalali(n.getFullYear(), n.getMonth() + 1, n.getDate());
}

export { PERSIAN_MONTHS };
