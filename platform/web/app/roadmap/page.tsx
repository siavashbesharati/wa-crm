import type { Metadata } from "next";
import Link from "next/link";
import BidarLogoMark from "@/components/BidarLogoMark";
import { absoluteBlogUrl } from "@/lib/blog";

export const metadata: Metadata = {
  title: "نقشه راه توسعه بیدار | تحویل داده شده و در دستور کار",
  description:
    "نقشه راه توسعه بیدار: گفتار به متن فارسی (تحویل داده شده)، اپلود CSV و اکسل به عنوان پایگاه دانش، چت آنلاین وبسایت، تلگرام و ایتا — هدف، دلیل، مزایا و سناریوهای هر قابلیت.",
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
      "قابلیتهای بیدار به ترتیب اولویت؛ بخشی تحویل داده شده و در دسترس است و بخشی در دستور کار.",
    url: "https://bidar-app.ir/roadmap"
  },
  twitter: {
    card: "summary_large_image",
    title: "نقشه راه توسعه بیدار",
    description: "قابلیتهای بیدار به ترتیب اولویت؛ تحویل داده شده و در دستور کار."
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
  status: "shipped" | "planned";
  priority: string;
  phase: string;
  goal: string;
  reason: string;
  benefits: string[];
  scenarios: string[];
  outcome: string;
};

const FA_DIGITS = ["۰", "۱", "۲", "۳", "۴", "۵", "۶", "۷", "۸", "۹"];

function faNum(value: number) {
  return String(value).replace(/\d/g, (d) => FA_DIGITS[Number(d)]);
}

const roadmapItems: RoadmapItem[] = [
  {
    title: "گفتار به متن فارسی و پاسخ به پیام صوتی",
    status: "shipped",
    priority: "",
    phase: "",
    goal:
      "پیام صوتی مشتری مثل پیام متنی خوانده و پاسخ داده شود، تا تیم برای فهمیدن یک ویس مجبور نباشد گوشی خود را بردارد.",
    reason:
      "بخش بزرگی از گفتگوهای فروش و پشتیبانی در واتساپ با ویس پیش میرود. تا پیش از این، صوت فقط یک برچسب خالی در صندوق ورودی بود و پاسخ خودکار روی آن اجرا نمیشد.",
    benefits: [
      "متن فارسی هر ویس در همان گفتگو و زیر پیام نمایش داده میشود",
      "پاسخ خودکار بر پایه همان متن صادر میشود و مشتری بیپاسخ نمیماند",
      "انتخاب مدل تبدیل و هزینه هر دقیقهٔ صوت از پنل مدیریتی شفاف گزارش میشود"
    ],
    scenarios: ["پرسش قیمت با ویس", "توضیح مشکل محصول با ویس", "پیگیری سفارش با ویس"],
    outcome: "تبدیل صوت به متن روی سرور خودتان، نمایش متن در گفتگو و پاسخ خودکار روی همان خط"
  },
  {
    title: "اپلود فایل CSV و اکسل به عنوان پایگاه دانش",
    status: "planned",
    priority: "۱",
    phase: "فاز ۱",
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
    status: "planned",
    priority: "۲",
    phase: "فاز ۲",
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
    status: "planned",
    priority: "۳",
    phase: "فاز ۳",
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
    status: "planned",
    priority: "۴",
    phase: "فاز ۴",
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
  const updatedAt = "دی ۱۴۰۵";
  const shippedCount = roadmapItems.filter((item) => item.status === "shipped").length;
  const plannedCount = roadmapItems.length - shippedCount;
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
        description: "قابلیتهای بیدار به ترتیب اولویت؛ گفتار به متن فارسی تحویل داده شده است.",
        inLanguage: "fa-IR",
        dateModified: "2026-12-26",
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
          نقشه راه بیدار شامل {faNum(roadmapItems.length)} قابلیت است؛ {faNum(shippedCount)} مورد
          تحویل داده شده و در دسترس است و {faNum(plannedCount)} مورد در دستور کار تیم قرار دارند که
          به ترتیب اولویت طراحی، ساخته و ارائه میشوند. برای هر مورد، هدف، دلیل و مزایای آن را هم
          توضیح دادهایم تا بدانید چرا این ترتیب انتخاب شده و هر قابلیت دقیقاً چه مشکلی را حل میکند.
        </p>
        <div className="roadmap-meta" aria-label="اطلاعات کلی نقشه راه">
          <span>آخرین بهروزرسانی: <strong>{updatedAt}</strong></span>
          <span>تعداد قابلیتها: <strong>{faNum(roadmapItems.length)}</strong></span>
          <span>تحویل داده شده: <strong>{faNum(shippedCount)}</strong></span>
          <span>ترتیب ارائه: <strong>بر اساس اولویت</strong></span>
        </div>
      </section>

      <section className="roadmap-list" aria-label="قابلیتهای نقشه راه">
        {roadmapItems.map((item) => (
          <article className="roadmap-item" key={item.title}>
            <div className="roadmap-item-head">
              {item.priority ? (
                <span className="roadmap-priority">اولویت {item.priority}</span>
              ) : null}
              {item.phase ? <span className="roadmap-phase">{item.phase}</span> : null}
              <span className={`roadmap-status ${item.status}`}>
                {item.status === "shipped" ? "همین حالا در دسترس" : "در دستور کار"}
              </span>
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
