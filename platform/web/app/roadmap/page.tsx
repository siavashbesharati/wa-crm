import type { Metadata } from "next";
import Link from "next/link";
import BidarLogoMark from "@/components/BidarLogoMark";
import { absoluteBlogUrl } from "@/lib/blog";

export const metadata: Metadata = {
  title: "نقشه راه توسعه بیدار | قابلیتهای در دستور کار",
  description:
    "نقشه راه توسعه بیدار: اپلود CSV و اکسل به عنوان پایگاه دانش، چت آنلاین وبسایت، تلگرام و ایتا — هدف، دلیل، مزایا و سناریوهای کاربردی هر قابلیت.",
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
      "قابلیتهای در دستور کار بیدار به ترتیب اولویت، همراه با هدف، دلیل، مزایا و سناریوهای کاربردی.",
    url: "https://bidar-app.ir/roadmap"
  },
  twitter: {
    card: "summary_large_image",
    title: "نقشه راه توسعه بیدار",
    description: "قابلیتهای در دستور کار بیدار به ترتیب اولویت."
  }
};

function jsonLd(value: unknown) {
  return JSON.stringify(value)
    .replace(/</g, "\\u003c")
    .replace(/>/g, "\\u003e")
    .replace(/&/g, "\\u0026");
}

type RoadmapItem = {
  title: string;
  goal: string;
  reason: string;
  benefits: string[];
  scenarios: string[];
  outcome: string;
};

const priorityLabels = ["۱", "۲", "۳", "۴"];
const phaseLabels = ["فاز ۱", "فاز ۲", "فاز ۳", "فاز ۴"];

const roadmapItems: RoadmapItem[] = [
  {
    title: "اپلود فایل CSV و اکسل به عنوان پایگاه دانش",
    goal:
      "تبدیل جداول و فایلهایی که مشتری از قبل دارد به منبع دانش قابل جستجو، تا پاسخگوی هوشمند بدون تایپ دستی و بدون کپی کردن محتوا کار کند.",
    reason:
      "بیشتر دانش کسبوکار — فهرست قیمت، موجودی، مشخصات کالا و راهنماها — همین حالا داخل فایلهای اکسل و CSV است. تا زمانی که این فایلها به سامانه متصل نشوند، تیم پشتیبانی ناچار است همان اطلاعات را بارها به صورت دستی وارد کند و عملاً یک منبع واحد وجود ندارد.",
    benefits: [
      "کاهش زمان پاسخ با استناد مستقیم به ردیف منبع در فایل",
      "یکسان شدن پاسخها بین اپراتورهای مختلف",
      "بهروزرسانی دانش تنها با جایگزینی فایل، بدون تغییر تنظیمات"
    ],
    scenarios: ["فهرست قیمت و موجودی", "جدول مشخصات محصول", "سوالات متداول و راهنمای نصب"],
    outcome: "بارگذاری فایل، نمایهسازی محتوا و نمایش منبع پاسخ در گفتگو"
  },
  {
    title: "پیاده سازی چت آنلاین در وبسایت",
    goal:
      "تبدیل بازدیدکننده وبسایت به گفتگوی ثبتشده در بیدار، بدون اینکه تیم مجبور باشد بین ابزار چت سایت و CRM جابهجا شود.",
    reason:
      "پیامهای چت وبسایت معمولاً در ایمیل یا ابزاری جدا باقی میماند و زمینه مشتری از دست میرود. نتیجهاش تأخیر در پاسخ و از دست رفتن لیدی است که دقیقاً در لحظه علاقه وارد سایت شده است.",
    benefits: [
      "پاسخ سریعتر در همان لحظهای که مشتری در سایت است",
      "ثبت خودکار لید و منبع «وبسایت» در پرونده مشتری",
      "پیوستن سابقه گفتگو به سایر کانالهای همان مشتری"
    ],
    scenarios: ["پرسش قبل از خرید", "پیگیری وضعیت سفارش", "درخواست مشاوره یا نماینده"],
    outcome: "ویجت قابل نصب روی سایت، هدایت پیامها به صندوق بیدار و ثبت منبع ورودی"
  },
  {
    title: "پیاده سازی تلگرام",
    goal:
      "مدیریت پیامهای تلگرام در کنار سایر کانالها، داخل یک صندوق ورودی واحد با همان قواعد پاسخگویی و گزارشگیری.",
    reason:
      "تلگرام یکی از پراستفادهترین مسیرهای ارتباط با مشتری است. وقتی این کانال جدا از بیدار اداره شود، پیامها دیر دیده میشوند، پاسخها تکراری میشوند و تصویر کاملی از گفتگوهای مشتری وجود ندارد.",
    benefits: [
      "دید واحد نسبت به تمام پیامها بدون جابه جایی بین اپها",
      "کاهش زمان اولین پاسخ و جلوگیری از پیامهای تکراری",
      "گزارشگیری یکپارچه در کنار سایر کانالها"
    ],
    scenarios: ["کانال رسمی اطلاعرسانی", "گروه پشتیبانی مشتریان", "کمپینهای تبلیغاتی با لینک تلگرام"],
    outcome: "اتصال حساب یا ربات، دریافت و ارسال پیام و ثبت لیدهای ورودی"
  },
  {
    title: "پیاده سازی ایتا",
    goal:
      "پوشش کانال ایتا در همان صندوق ورودی بیدار تا پیامهای این شبکه هم با همان سرعت و همان فرایند سایر کانالها پاسخ داده شوند.",
    reason:
      "بخش قابلتوجهی از مخاطبان داخلی در ایتا فعالاند. نبود اتصال به این کانال یعنی از دست دادن بخشی از پیامها یا پاسخگویی دیرهنگام از طریق اپ جداگانه.",
    benefits: [
      "پاسخگویی از داخل بیدار بدون نیاز به اپ جداگانه",
      "حفظ کامل سابقه گفتگو در پرونده مشتری",
      "تجربه یکسان برای اپراتورها در تمام کانالها"
    ],
    scenarios: ["کانال اطلاعرسانی برند", "پیامهای خصوصی به صفحه یا ربات", "ثبت لید از کمپینهای ایتا"],
    outcome: "اتصال صفحه یا ربات، همگامسازی پیامها و ثبت عضویتها در CRM"
  }
];

export default function RoadmapPage() {
  const updatedAt = "آذر ۱۴۰۵";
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
        dateModified: "2026-11-22",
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
        <Link className="blog-brand" href="/product">
          <BidarLogoMark />
          <span>بیدار</span>
          <span className="blog-brand-divider">/</span>
          <span className="blog-brand-section">نقشه راه</span>
        </Link>
        <Link className="btn secondary sm" href="/login">ورود به بیدار</Link>
      </header>

      <section className="blog-index-intro roadmap-intro">
        <span className="blog-eyebrow">نقشه راه محصول</span>
        <h1>نقشه راه توسعه بیدار</h1>
        <p>
          چهار قابلیت در دستور کار تیم بیدار قرار دارند که به ترتیب اولویت طراحی، ساخته و
          ارائه میشوند. برای هر مورد، هدف، دلیل و مزایای آن را هم توضیح دادهایم تا بدانید
          چرا این ترتیب انتخاب شده و هر قابلیت دقیقاً چه مشکلی را حل میکند.
        </p>
        <div className="roadmap-meta" aria-label="اطلاعات کلی نقشه راه">
          <span>آخرین بهروزرسانی: <strong>{updatedAt}</strong></span>
          <span>تعداد قابلیتها: <strong>۴</strong></span>
          <span>ترتیب ارائه: <strong>بر اساس اولویت</strong></span>
        </div>
      </section>

      <section className="roadmap-list" aria-label="قابلیتهای در دستور کار">
        {roadmapItems.map((item, index) => (
          <article className="roadmap-item" key={item.title}>
            <div className="roadmap-item-head">
              <span className="roadmap-priority">اولویت {priorityLabels[index]}</span>
              <span className="roadmap-phase">{phaseLabels[index]}</span>
              <span className="roadmap-status">در دستور کار</span>
            </div>

            <h2>{item.title}</h2>

            <div className="roadmap-details">
              <div className="roadmap-detail">
                <h3>هدف</h3>
                <p>{item.goal}</p>
              </div>
              <div className="roadmap-detail">
                <h3>چرا مهم است؟</h3>
                <p>{item.reason}</p>
              </div>
            </div>

            <div className="roadmap-detail roadmap-benefits">
              <h3>مزایا</h3>
              <ul>
                {item.benefits.map((benefit) => (
                  <li key={benefit}>{benefit}</li>
                ))}
              </ul>
            </div>

            <div className="roadmap-detail roadmap-scenarios">
              <h3>سناریوهای کاربردی</h3>
              <div className="roadmap-chips">
                {item.scenarios.map((scenario) => (
                  <span key={scenario}>{scenario}</span>
                ))}
              </div>
            </div>

            <p className="roadmap-outcome">
              <strong>خروجی تحویلی:</strong> {item.outcome}
            </p>
          </article>
        ))}
      </section>

      <aside className="roadmap-note">
        <strong>همه این قابلیتها تحت همان قرارداد است.</strong>
        <p>
          قابلیتها و کانالهای جدید طبق نقشه راه، به صورت نسخههای تازه و تحت همان قرارداد و
          تعهدات قبلی ارائه میشوند و نیازی به توافق جداگانه ندارند.
        </p>
      </aside>

      <footer className="blog-footer">
        <div className="blog-footer-links">
          <Link href="/product">معرفی بیدار</Link>
          <Link href="/blog">مجله بیدار</Link>
          <Link href="/login">ورود به بیدار</Link>
        </div>
        <span>© بیدار</span>
      </footer>
    </main>
  );
}
