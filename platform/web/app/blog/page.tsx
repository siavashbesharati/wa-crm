import type { Metadata } from "next";
import Link from "next/link";
import BidarLogoMark from "@/components/BidarLogoMark";
import { absoluteBlogUrl, getPublicBlogPosts } from "@/lib/blog";
import { formatJalali } from "@/lib/jalali";

export const dynamic = "force-dynamic";

export const metadata: Metadata = {
  title: "مجله بیدار | راهنمای فروش و ارتباط با مشتری",
  description:
    "مقاله‌ها و راهنماهای کاربردی بیدار درباره فروش، ارتباط با مشتری، CRM و رشد کسب‌وکار.",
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
    canonical: "/blog",
    types: { "application/rss+xml": "/feed.xml" }
  },
  openGraph: {
    type: "website",
    locale: "fa_IR",
    siteName: "بیدار",
    title: "مجله بیدار | راهنمای فروش و ارتباط با مشتری",
    description:
      "مقاله‌ها و راهنماهای کاربردی بیدار درباره فروش، ارتباط با مشتری، CRM و رشد کسب‌وکار.",
    url: "https://bidar-app.ir/blog"
  },
  twitter: {
    card: "summary_large_image",
    title: "مجله بیدار | راهنمای فروش و ارتباط با مشتری",
    description:
      "مقاله‌ها و راهنماهای کاربردی بیدار درباره فروش، ارتباط با مشتری، CRM و رشد کسب‌وکار."
  }
};

function jsonLd(value: unknown) {
  return JSON.stringify(value)
    .replace(/</g, "\\u003c")
    .replace(/>/g, "\\u003e")
    .replace(/&/g, "\\u0026");
}

export default async function BlogIndexPage() {
  const posts = await getPublicBlogPosts();
  const websiteSchema = {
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
        "@type": "Blog",
        "@id": `${absoluteBlogUrl("/blog")}#blog`,
        name: "مجله بیدار",
        url: absoluteBlogUrl("/blog"),
        description:
          "مقاله‌ها و راهنماهای کاربردی درباره فروش، ارتباط با مشتری و CRM.",
        inLanguage: "fa-IR",
        publisher: { "@id": `${absoluteBlogUrl("/")}#organization` }
      }
    ]
  };

  return (
    <main className="blog-page" dir="rtl">
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: jsonLd(websiteSchema) }}
      />
      <header className="blog-header">
        <Link className="blog-brand" href="/blog">
          <BidarLogoMark />
          <span>بیدار</span>
          <span className="blog-brand-divider">/</span>
          <span className="blog-brand-section">مجله</span>
        </Link>
        <Link className="btn secondary sm" href="/login">ورود به بیدار</Link>
      </header>

      <section className="blog-index-intro">
        <span className="blog-eyebrow">مجله بیدار</span>
        <h1>ایده‌هایی برای ارتباط بهتر با مشتری</h1>
        <p>یادداشت‌ها و راهنماهایی درباره فروش، ارتباط با مشتری و کار هوشمندانه‌تر.</p>
      </section>

      <section className="blog-post-list" aria-label="مطالب وبلاگ">
        {posts.length ? (
          posts.map((post) => (
            <article className="blog-post-preview" key={post.id}>
              <Link href={`/blog/${encodeURIComponent(post.slug)}`} className="blog-post-link">
                <time className="blog-post-date" dateTime={post.published_at || undefined}>
                  {post.published_at ? formatJalali(post.published_at) : ""}
                </time>
                <h2>{post.title}</h2>
                {post.excerpt || post.seo_description ? (
                  <p>{post.excerpt || post.seo_description}</p>
                ) : null}
                <span className="blog-read-more">ادامه مطلب ←</span>
              </Link>
            </article>
          ))
        ) : (
          <p className="blog-state">هنوز مطلبی منتشر نشده است.</p>
        )}
      </section>

      <footer className="blog-footer">
        <div className="blog-footer-links">
          <Link href="/product">معرفی بیدار</Link>
          <Link href="/feed.xml">خوراک RSS</Link>
          <Link href="/login">ورود به بیدار</Link>
        </div>
        <span>© بیدار</span>
      </footer>
    </main>
  );
}
