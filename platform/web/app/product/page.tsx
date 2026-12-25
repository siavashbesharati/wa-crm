import type { Metadata } from "next";
import Link from "next/link";
import BidarLogoMark from "@/components/BidarLogoMark";
import { absoluteBlogUrl } from "@/lib/blog";

export const metadata: Metadata = {
  title: "بیدار | سامانه مدیریت ارتباطات مشتریان چندکاناله",
  description:
    "CRM چندکاناله با صندوق ورودی واحد برای واتساپ، دیوار و چت وبسایت؛ گفتار به متن فارسی و پاسخ خودکار، با استقرار درون سازمانی روی سرور خودتان.",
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
    canonical: "/product"
  },
  openGraph: {
    type: "website",
    locale: "fa_IR",
    siteName: "بیدار",
    title: "بیدار | سامانه مدیریت ارتباطات مشتریان چندکاناله",
    description:
      "صندوق ورودی واحد برای گفتگوهای متنی و صوتی مشتریان، استقرار امن روی سرور خودتان و تحویل به شکل ایمیج داکر.",
    url: "https://bidar-app.ir/product"
  },
  twitter: {
    card: "summary_large_image",
    title: "بیدار | CRM چندکاناله",
    description: "گفتگوهای متنی و صوتی مشتریان از تمام کانالها در یک صندوق ورودی واحد."
  }
};

function jsonLd(value: unknown) {
  return JSON.stringify(value)
    .replace(/</g, "\\u003c")
    .replace(/>/g, "\\u003e")
    .replace(/&/g, "\\u0026");
}

const capabilities = [
  {
    title: "صندوق ورودی یکپارچه",
    text: "پیامهای واتساپ، دیوار و چت وبسایت در یک لیست واحد دیده میشوند؛ بدون جابه جایی بین ابزارها."
  },
  {
    title: "مدیریت لید و وظایف",
    text: "هر گفتگو قابل تبدیل به لید با برچسب، مالک و مرحله مشخص است تا هیچ فرصتی از دست نرود."
  },
  {
    title: "پایگاه دانش و پاسخ هوشمند",
    text: "محتوای دانشی سازمان در یک جای متمرکز نگهداری میشود؛ پاسخ خودکار به پیام متنی و صوتی مشتری بر پایه همان محتوا داده میشود."
  },
  {
    title: "اتوماسیون و Assign خودکار",
    text: "توزیع پیامها بین اپراتورها، یادآوریها و قواعد پاسخ، کارهای تکراری را خودکار میکند."
  },
  {
    title: "گزارش و تحلیل",
    text: "حجم گفتگو، زمان پاسخ، عملکرد تیم و منبع لید را به صورت لحظهای مشاهده میکنید."
  },
  {
    title: "نقشها و سطوح دسترسی",
    text: "هر عضو تیم تنها به آنچه مربوط به وظیفهاش است دسترسی دارد و تمام تغییرات قابل پیگیری است."
  }
];

const deploymentSteps = [
  {
    title: "تعیین سرور مشتری",
    text: "سامانه روی سرور اختصاصی خودتان نصب میشود؛ روی سرور ما یا سرویس ابری مشترک میزبانی نمیشود."
  },
  {
    title: "تحویل ایمیج داکر",
    text: "فایل docker-compose، نمونه متغیرهای محیطی و ایمیجها تحویل میشود. منبع کدی به مشتری داده نمیشود."
  },
  {
    title: "راهاندازی و آموزش",
    text: "نصب با Docker Engine 24 و Compose v2 انجام میشود و مستندات فارسی و آموزش تیم در اختیارتان قرار میگیرد."
  }
];

const faqs = [
  {
    q: "بیدار SAAS است یا روی سرور ما نصب میشود؟",
    a: "بیدار به صورت درون سازمانی (On-Premise) استقرار مییابد. یعنی نرم افزار و تمام دادهها روی سرور اختصاصی خودتان قرار میگیرد و ما میزبانی آنرا برعهده نداریم."
  },
  {
    q: "چه چیزی تحویل داده میشود؟",
    a: "ایمیجهای داکر، فایل docker-compose و نمونه متغیرهای محیطی تحویل میشود. کد منبع بخشی از تحویل نیست و نصب روی Docker Engine 24 و بالاتر با Compose v2 انجام میشود."
  },
  {
    q: "کدام کانالها پشتیبانی میشوند؟",
    a: "واتساپ، دیوار و چت آنلاین وبسایت در مسیر ارائه قرار دارند. تلگرام و ایتا طبق نقشه راه بیدار به همان صندوق ورودی اضافه میشوند."
  },
  {
    q: "آیا بیدار به پیام صوتی (ویس) هم پاسخ میدهد؟",
    a: "بله. پیام صوتی مشتری در بیدار به متن فارسی تبدیل میشود، همان متن در گفتگو نمایش داده میشود و پاسخ خودکار بر پایه همان متن ارسال میگردد. انتخاب مدل تبدیل و گزارش هزینه هر دقیقهٔ صوت در پنل مدیریتی هست."
  },
  {
    q: "قابلیتهای جدید رودمپ هزینه جداگانه دارد؟",
    a: "خیر. قابلیتها و کانالهای جدیدی که به نقشه راه بیدار اضافه میشوند، به صورت نسخههای تازه و تحت همان قرارداد و تعهدات قبلی ارائه میشوند."
  },
  {
    q: "مدل مالی چگونه است؟",
    a: "مجوز سالانه ۵۰٬۰۰۰٬۰۰۰ تومان است (دو ماه تخفیف در پرداخت سالانه) و هزینه استقرار ۵٬۰۰۰٬۰۰۰ تومان به صورت یکباره دریافت میشود. امکان پرداخت ماهانه ۵٬۰۰۰٬۰۰۰ تومان در ابتدای هر ماه همراه با هزینه استقرار نیز وجود دارد."
  }
];

export default function ProductPage() {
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
        "@type": "SoftwareApplication",
        "@id": `${absoluteBlogUrl("/product")}#software`,
        name: "بیدار",
        applicationCategory: "BusinessApplication",
        operatingSystem: "Docker",
        url: absoluteBlogUrl("/product"),
        description:
          "سامانه مدیریت ارتباطات مشتریان چندکاناله با گفتار به متن فارسی، پاسخ خودکار و استقرار درون سازمانی به شکل ایمیج داکر.",
        inLanguage: "fa-IR",
        publisher: { "@id": `${absoluteBlogUrl("/")}#organization` }
      },
      {
        "@type": "FAQPage",
        "@id": `${absoluteBlogUrl("/product")}#faq`,
        mainEntity: faqs.map((item) => ({
          "@type": "Question",
          name: item.q,
          acceptedAnswer: { "@type": "Answer", text: item.a }
        }))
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
          <span className="blog-brand-section">معرفی محصول</span>
        </Link>
        <Link className="btn secondary sm" href="/login">ورود به بیدار</Link>
      </header>

      <section className="blog-index-intro product-intro">
        <span className="blog-eyebrow">سامانه مدیریت ارتباطات مشتریان</span>
        <h1>همه گفتگوهای مشتریانتان، در یک صندوق ورودی</h1>
        <p>
          بیدار پیامهای مشتریان را از کانالهای مختلف جمع میکند، آنها را به لید و وظیفه تبدیل
          میکند و روی سرور اختصاصی خودتان نگهداری میشود — نه روی یک سرویس ابری مشترک.
        </p>
        <div className="product-highlights" aria-label="ویژگیهای کلیدی">
          <span>استقرار درون سازمانی</span>
          <span>گفتار به متن فارسی</span>
          <span>تحویل به شکل ایمیج داکر</span>
          <span>رابط و مستندات فارسی</span>
        </div>
        <div className="product-actions">
          <Link className="btn primary sm" href="/roadmap">مشاهده نقشه راه</Link>
          <Link className="btn secondary sm" href="/login">ورود به بیدار</Link>
        </div>
      </section>

      <section className="product-section" aria-labelledby="product-why">
        <h2 id="product-why">چرا بیدار؟</h2>
        <div className="product-cards">
          <article className="product-card">
            <h3>داده هایتان پیش خودتان میماند</h3>
            <p>
              برخلاف سرویسهای ابری، بیدار روی سرور مشتری نصب میشود. به همین دلیل نگرانی
              مربوط به محرمانگی دادهها از اساس حل میشود.
            </p>
          </article>
          <article className="product-card">
            <h3>یک تیم، یک لیست پیام</h3>
            <p>
              اپراتورها بهجای جابه جایی بین چند اپ، تمام گفتگوها را در یک صندوق ورودی
              میبینند و با همان قواعد پاسخ میدهند.
            </p>
          </article>
          <article className="product-card">
            <h3>رشد بدون قرارداد جدید</h3>
            <p>
              قابلیتها و کانالهایی که به نقشه راه اضافه میشوند، به صورت نسخه تازه و تحت همان
              قرارداد قبلی در اختیارتان قرار میگیرند.
            </p>
          </article>
        </div>
      </section>

      <section className="product-section" aria-labelledby="product-features">
        <h2 id="product-features">قابلیتهای اصلی</h2>
        <div className="product-feature-grid">
          {capabilities.map((item) => (
            <article className="product-feature" key={item.title}>
              <h3>{item.title}</h3>
              <p>{item.text}</p>
            </article>
          ))}
        </div>
      </section>

      <section className="product-section" aria-labelledby="product-deploy">
        <h2 id="product-deploy">نحوه استقرار</h2>
        <div className="product-steps">
          {deploymentSteps.map((step, index) => (
            <article className="product-step" key={step.title}>
              <span className="product-step-num">{index + 1}</span>
              <div>
                <h3>{step.title}</h3>
                <p>{step.text}</p>
              </div>
            </article>
          ))}
        </div>
      </section>

      <section className="product-section product-pricing" aria-labelledby="product-pricing-title">
        <h2 id="product-pricing-title">مدل همکاری</h2>
        <div className="product-price-grid">
          <div className="product-price-card">
            <span>مجوز سالانه</span>
            <strong>۵۰٬۰۰۰٬۰۰۰ تومان</strong>
            <p>معادل دو ماه تخفیف در پرداخت یکجای سالانه.</p>
          </div>
          <div className="product-price-card">
            <span>پرداخت ماهانه</span>
            <strong>۵٬۰۰۰٬۰۰۰ تومان</strong>
            <p>در ابتدای هر ماه، همراه با هزینه استقرار.</p>
          </div>
          <div className="product-price-card">
            <span>هزینه استقرار</span>
            <strong>۵٬۰۰۰٬۰۰۰ تومان</strong>
            <p>یکباره و شامل نصب، راهاندازی و آموزش تیم.</p>
          </div>
        </div>
      </section>

      <section className="blog-faq product-faq" aria-labelledby="product-faq-title">
        <h2 id="product-faq-title">سوالات متداول</h2>
        {faqs.map((item) => (
          <details key={item.q}>
            <summary>{item.q}</summary>
            <p>{item.a}</p>
          </details>
        ))}
      </section>

      <aside className="roadmap-note product-note">
        <strong>همه قابلیتهای آینده تحت همان قرارداد است.</strong>
        <p>
          برای دیدن ترتیب و جزئیات قابلیتهای در دستور کار، صفحه نقشه راه بیدار را ببینید.
        </p>
      </aside>

      <footer className="blog-footer">
        <div className="blog-footer-links">
          <Link href="/roadmap">نقشه راه</Link>
          <Link href="/blog">مجله بیدار</Link>
          <Link href="/login">ورود به بیدار</Link>
        </div>
        <span>© بیدار</span>
      </footer>
    </main>
  );
}
