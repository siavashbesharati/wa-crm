import type { Metadata } from "next";
import Link from "next/link";
import BidarLogoMark from "@/components/BidarLogoMark";
import { absoluteBlogUrl } from "@/lib/blog";

export const metadata: Metadata = {
  title: "نقشه راه توسعه بیدار",
  description:
    "قابلیتهای در دستور کار بیدار به ترتیب اولویت: اپلود فایل CSV و اکسل به عنوان پایگاه دانش، چت آنلاین وبسایت، تلگرام و ایتا.",
  robots: {
    index: true,
    follow: true,
    googleBot: {
      index: true,
      follow: true,
      "max-image-preview": "large",
      "max-snippet": -1,
      "max-video-preview": -1
    }
  },
  alternates: {
    canonical: "/roadmap"
  },
  openGraph: {
    type: "website",
    locale: "fa_IR",
    siteName: "بیدار",
    title: "نقشه راه توسعه بیدار",
    description:
      "قابلیتهای در دستور کار بیدار به ترتیب اولویت: اپلود فایل CSV و اکسل به عنوان پایگاه دانش، چت آنلاین وبسایت، تلگرام و ایتا.",
    url: "https://bidar-app.ir/roadmap"
  },
  twitter: {
    card: "summary_large_image",
    title: "نقشه راه توسعه بیدار",
    description: "قابلیتهای در دستور کار بیدار به ترتیب اولویت.",
  }
};

function jsonLd(value: unknown) {
  return JSON.stringify(value)
    .replace(/</g, "\\u003c")
    .replace(/>/g, "\\u003e")
    .replace(/&/g, "\\u0026");
}

const priorityLabels = ["۱", "۲", "۳", "۴"];

const roadmapItems = [
  {
    title: "اپلود فایل CSV و اکسل به عنوان پایگاه دانش",
    description:
      "امکان بارگذاری فایلهای CSV و اکسل و استفاده از آنها به عنوان منبع دانش برای پاسخگویی هوشمند."
  },
  {
    title: "پیاده سازی چت آنلاین در وبسایت",
    description:
      "اتصال چت آنلاین وبسایت به بیدار تا گفتگوهای بازدیدکنندگان وارد صندوق ورودی تیم شود."
  },
  {
    title: "پیاده سازی تلگرام",
    description: "اتصال کانال تلگرام به بیدار برای دریافت و پاسخگویی به پیامها از داخل CRM."
  },
  {
    title: "پیاده سازی ایتا",
    description: "اتصال کانال ایتا به بیدار برای دریافت و پاسخگویی به پیامها از داخل CRM."
  }
];

export default function RoadmapPage() {
  const pageSchema = {
    "@context": "https://schema.org",
    "@graph": [
      {
        "@type": "Organization",
        "@id": `${absoluteBlogUrl("/")}#organization`,
        name: "بیدار",
        url: absoluteBlogUrl("/"),
        logo: absoluteBlogUrl("/favicons/android-chrome-512x512.png?v=20261122")
      },
      {
        "@type": "WebPage",
        "@id": `${absoluteBlogUrl("/roadmap")}#webpage`,
        name: "نقشه راه توسعه بیدار",
        url: absoluteBlogUrl("/roadmap"),
        description: "قابلیتهای در دستور کار بیدار به ترتیب اولویت.",
        inLanguage: "fa-IR",
        publisher: { "@id": `${absoluteBlogUrl("/")}#organization` }
      }
    ]
  };

  return (
    <main className="blog-page" dir="rtl">
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: jsonLd(pageSchema) }}
      />
      <header className="blog-header">
        <Link className="blog-brand" href="/blog">
          <BidarLogoMark />
          <span>بیدار</span>
          <span className="blog-brand-divider">/</span>
          <span className="blog-brand-section">نقشه راه</span>
        </Link>
        <Link className="btn secondary sm" href="/login">ورود به بیدار</Link>
      </header>

      <section className="blog-index-intro">
        <span className="blog-eyebrow">نقشه راه توسعه</span>
        <h1>نقشه راه توسعه بیدار</h1>
        <p>
          قابلیتهای زیر در دستور کار تیم بیدار هستند و به ترتیب اولویت معرفی و ارائه میشوند.
        </p>
      </section>

      <section className="roadmap-list" aria-label="قابلیتهای در دستور کار">
        {roadmapItems.map((item, index) => (
          <article className="roadmap-item" key={item.title}>
            <span className="roadmap-priority">اولویت {priorityLabels[index]}</span>
            <h2>{item.title}</h2>
            <p>{item.description}</p>
          </article>
        ))}
      </section>

      <p className="roadmap-note">
        قابلیتها و کانالهای جدید طبق نقشه راه، به صورت نسخههای تازه و تحت همان قرارداد و تعهدات قبلی ارائه میشوند.
      </p>

      <footer className="blog-footer">
        <div className="blog-footer-links">
          <Link href="/blog">مجله بیدار</Link>
          <Link href="/login">ورود به بیدار</Link>
        </div>
        <span>© بیدار</span>
      </footer>
    </main>
  );
}
