"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { formatJalali } from "@/lib/jalali";

type BlogPost = {
  id: string;
  title: string;
  slug: string;
  excerpt: string;
  published_at: string | null;
};

export default function BlogIndexPage() {
  const [posts, setPosts] = useState<BlogPost[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    api<BlogPost[]>("/blog", { auth: false })
      .then(setPosts)
      .catch((cause) => setError(cause instanceof Error ? cause.message : "بارگذاری مطالب ناموفق بود"))
      .finally(() => setLoading(false));
  }, []);

  return (
    <main className="blog-page" dir="rtl">
      <header className="blog-header">
        <Link className="blog-brand" href="/blog">
          <span className="blog-brand-mark">ب</span>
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
        {loading ? (
          <p className="blog-state">در حال بارگذاری مطالب…</p>
        ) : error ? (
          <p className="blog-state error" role="alert">{error}</p>
        ) : posts.length ? (
          posts.map((post) => (
            <article className="blog-post-preview" key={post.id}>
              <Link href={`/blog/${encodeURIComponent(post.slug)}`} className="blog-post-link">
                <span className="blog-post-date">
                  {post.published_at ? formatJalali(post.published_at) : ""}
                </span>
                <h2>{post.title}</h2>
                {post.excerpt ? <p>{post.excerpt}</p> : null}
                <span className="blog-read-more">ادامه مطلب ←</span>
              </Link>
            </article>
          ))
        ) : (
          <p className="blog-state">هنوز مطلبی منتشر نشده است.</p>
        )}
      </section>

      <footer className="blog-footer">
        <Link href="/login">ورود به بیدار</Link>
        <span>© بیدار</span>
      </footer>
    </main>
  );
}
