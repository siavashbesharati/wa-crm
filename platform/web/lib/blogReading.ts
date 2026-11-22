import { estimateReadingMinutes } from "@/lib/jalali";

export function formatArticleReadingTime(excerpt: string, content: string, faqAnswers: string[]) {
  const minutes = estimateReadingMinutes(excerpt, content, ...faqAnswers);
  const label = minutes.toLocaleString("fa-IR");
  return `زمان مطالعه: حدود ${label} دقیقه`;
}