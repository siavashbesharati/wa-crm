"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { api } from "@/lib/api";
import { formatJalali } from "@/lib/jalali";

type BlogPost = {
  title: string;
  slug: string;
  excerpt: string;
  content: string;
  published_at: string | null;
};

export default function BlogArticlePage() {
  const { slug } = useParams<{ slug: string }>();
  const [post, setPost] = useState<BlogPost | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    api<BlogPost>(`/blog/${encodeURIComponent(slug)}`, { auth: false })
      .then((result) => {
        if (active) setPost(result);
      })
      .catch((cause) => {
        if (active) setError(cause instanceof Error ? cause.message : "مطلب پیدا نشد");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [slug]);

  return (
    <main className="blog-page blog-article-page" dir="rtl">
      <header className="blog-header">
        <Link className="blog-brand" href="/blog">
          <span className="blog-brand-mark">ب</span>
          <span>بیدار</span>
          <span className="blog-brand-divider">/</span>
          <span className="blog-brand-section">مجله</span>
        </Link>
        <Link className="btn secondary sm" href="/login">ورود به بیدار</Link>
      </header>

      <article className="blog-article">
        {loading ? (
          <p className="blog-state">در حال بارگذاری مطلب…</p>
        ) : error || !post ? (
          <div className="blog-state">
            <h1>مطلب پیدا نشد</h1>
            <p>{error}</p>
            <Link href="/blog" className="btn secondary">بازگشت به مجله</Link>
          </div>
        ) : (
          <>
            <Link className="blog-back-link" href="/blog">← همه مطالب</Link>
            <header className="blog-article-header">
              <span className="blog-post-date">
                {post.published_at ? formatJalali(post.published_at) : ""}
              </span>
              <h1>{post.title}</h1>
              {post.excerpt ? <p className="blog-article-excerpt">{post.excerpt}</p> : null}
              <div className="blog-article-byline">
                <span className="blog-author-mark">ب</span>
                <span>تیم بیدار</span>
              </div>
            </header>
            <div className="blog-content">
              <ReactMarkdown remarkPlugins={[remarkGfm]}>{post.content}</ReactMarkdown>
            </div>
          </>
        )}
      </article>
      <footer className="blog-footer">
        <Link href="/blog">مجله بیدار</Link>
        <Link href="/login">ورود به بیدار</Link>
      </footer>
    </main>
  );
}
