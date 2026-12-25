/** Persian labels for the reason slugs the API stores in `stt_events.error`. */
const LABELS: Record<string, string> = {
  empty_provider_reply: "ارائه‌دهنده متن خالی برگرداند",
  non_persian_script: "خروجی به زبانی غیر از فارسی بود و کنار گذاشته شد",
  filtered_hallucination: "خروجی تکراری یا بی‌ربط فیلتر شد",
  empty_transcript: "متنی ثبت نشد",
};

export function sttErrorLabel(error: string): string {
  const key = (error || "").trim();
  return LABELS[key] || key || "خطا";
}
