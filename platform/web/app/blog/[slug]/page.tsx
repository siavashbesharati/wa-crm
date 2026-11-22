import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import { cache } from "react";
import ReactMarkdown from "react-markdown";
import BidarLogoMark from "@/components/BidarLogoMark";
import remarkGfm from "remark-gfm";
import {
  absoluteBlogMediaUrl,
  absoluteBlogUrl,
  blogMediaPath,
  getPublicBlogPost
} from "@/lib/blog";
import { formatArticleReadingTime } from "@/lib/blogReading";
import { formatJalaliPublishLong } from "@/lib/jalali";

export const dynamic = "force-dynamic";

type PageProps = { params: Promise<{ slug: string }> };
const loadPost = cache((slug: string) => getPublicBlogPost(slug));

function jsonLd(value: unknown) {
  return JSON.stringify(value)
    .replace(/</g, "\\u003c")
    .replace(/>/g, "\\u003e")
    .replace(/&/g, "\\u0026");
}

function canonicalFor(slug: string, canonicalUrl: string) {
  return canonicalUrl || absoluteBlogUrl(`/blog/${encodeURIComponent(slug)}`);
}

export async function generateMetadata({ params }: PageProps): Promise<Metadata> {
  const { slug } = await params;
  const post = await loadPost(slug);
  if (!post) {
    return { title: "مطلب پیدا نشد | مجله بیدار", robots: { index: false, follow: false } };
  }

  const title = post.seo_title.trim() || post.title;
  const description = post.seo_description.trim() || post.excerpt;
  const canonical = canonicalFor(post.slug, post.canonical_url);
  const image = absoluteBlogMediaUrl(
    post.cover_image_url || "/favicons/android-chrome-512x512.png?v=20261122"
  );
  const robots = {
    index: post.is_indexable,
    follow: true,
    googleBot: {
      index: post.is_indexable,
      follow: true,
      "max-image-preview": "large" as const,
      "max-snippet": -1,
      "max-video-preview": -1
    }
  };

  return {
    title: `${title} | مجله بیدار`,
    description,
    keywords: post.focus_keyword ? [post.focus_keyword] : undefined,
    alternates: { canonical },
    robots,
    openGraph: {
      type: "article",
      locale: "fa_IR",
      siteName: "بیدار",
      title,
      description,
      url: canonical,
      publishedTime: post.published_at || post.created_at,
      modifiedTime: post.updated_at,
      authors: [post.author.website || absoluteBlogUrl("/blog")],
      images: [{ url: image, alt: post.cover_image_alt || title }]
    },
    twitter: {
      card: "summary_large_image",
      title,
      description,
      images: [{ url: image, alt: post.cover_image_alt || title }]
    }
  };
}

export default async function BlogArticlePage({ params }: PageProps) {
  const { slug } = await params;
  const post = await loadPost(slug);
  if (!post) notFound();

  const canonical = canonicalFor(post.slug, post.canonical_url);
  const authorImage = post.author.avatar_url
    ? blogMediaPath(post.author.avatar_url)
    : undefined;
  const coverImage = post.cover_image_url
    ? blogMediaPath(post.cover_image_url)
    : undefined;
  const authorUrl = post.author.website || absoluteBlogUrl("/blog");
  const schemaGraph: Record<string, unknown>[] = [
    {
      "@type": "BlogPosting",
      "@id": `${canonical}#article`,
      headline: post.seo_title.trim() || post.title,
      description: post.seo_description.trim() || post.excerpt,
      inLanguage: "fa-IR",
      mainEntityOfPage: { "@type": "WebPage", "@id": canonical },
      datePublished: post.published_at || post.created_at,
      dateModified: post.updated_at,
      image: coverImage ? [coverImage] : undefined,
      keywords: post.focus_keyword || undefined,
      author: {
        "@type": "Person",
        name: post.author.name,
        jobTitle: post.author.job_title || undefined,
        description: post.author.bio || undefined,
        url: authorUrl,
        image: authorImage,
        sameAs: post.author.same_as.length ? post.author.same_as : undefined,
        email: post.author.email || undefined
      },
      publisher: {
        "@type": "Organization",
        name: "بیدار",
        url: absoluteBlogUrl("/"),
        logo: {
          "@type": "ImageObject",
          url: absoluteBlogUrl("/favicons/android-chrome-512x512.png?v=20261122")
        }
      }
    },
    {
      "@type": "BreadcrumbList",
      itemListElement: [
        { "@type": "ListItem", position: 1, name: "مجله بیدار", item: absoluteBlogUrl("/blog") },
        { "@type": "ListItem", position: 2, name: post.title, item: canonical }
      ]
    }
  ];
  if (post.faq.length) {
    schemaGraph.push({
      "@type": "FAQPage",
      mainEntity: post.faq.map((item) => ({
        "@type": "Question",
        name: item.question,
        acceptedAnswer: { "@type": "Answer", text: item.answer }
      }))
    });
  }
  const schema = { "@context": "https://schema.org", "@graph": schemaGraph };
  const publishedIso = post.published_at || post.created_at;
  const readingTime = formatArticleReadingTime(
    post.excerpt,
    post.content,
    post.faq.map((item) => item.answer)
  );

  return (
    <main className="blog-page blog-article-page" dir="rtl">
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: jsonLd(schema) }}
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

      <article className="blog-article">
        <nav className="blog-breadcrumbs" aria-label="مسیر صفحه">
          <Link href="/blog">مجله بیدار</Link>
          <span aria-hidden="true">/</span>
          <span>{post.title}</span>
        </nav>
        <header className="blog-article-header">
          <div className="blog-article-meta">
            <time className="blog-post-date" dateTime={publishedIso}>
              تاریخ انتشار: {formatJalaliPublishLong(publishedIso)}
            </time>
            <span className="blog-reading-time">{readingTime}</span>
          </div>
          <h1>{post.title}</h1>
          {(post.seo_description || post.excerpt) ? (
            <p className="blog-article-excerpt">{post.seo_description || post.excerpt}</p>
          ) : null}
          <div className="blog-article-byline">
            {authorImage ? (
              <img className="blog-author-photo" src={authorImage} alt={post.author.name} />
            ) : (
              <span className="blog-author-mark" aria-hidden="true">
                {post.author.name.trim().slice(0, 1) || "ب"}
              </span>
            )}
            <span className="blog-author-details">
              <strong>{post.author.name}</strong>
              {post.author.job_title ? <small>{post.author.job_title}</small> : null}
            </span>
          </div>
          {coverImage ? (
            <figure className="blog-cover">
              <img
                src={coverImage}
                alt={post.cover_image_alt || post.title}
                fetchPriority="high"
              />
            </figure>
          ) : null}
        </header>
        <div className="blog-content">
          <ReactMarkdown remarkPlugins={[remarkGfm]}>{post.content}</ReactMarkdown>
        </div>
        {post.faq.length ? (
          <section className="blog-faq" aria-labelledby="blog-faq-heading">
            <h2 id="blog-faq-heading">پرسش‌های متداول</h2>
            {post.faq.map((item, index) => (
              <details key={`${item.question}-${index}`}>
                <summary>{item.question}</summary>
                <p>{item.answer}</p>
              </details>
            ))}
          </section>
        ) : null}
        {post.author.bio ? (
          <aside className="blog-author-bio">
            {authorImage ? (
              <img className="blog-author-photo" src={authorImage} alt="" loading="lazy" />
            ) : null}
            <div>
              <strong>{post.author.name}</strong>
              {post.author.job_title ? <span>{post.author.job_title}</span> : null}
              <p>{post.author.bio}</p>
            </div>
          </aside>
        ) : null}
        <nav className="blog-article-end-nav" aria-label="پایان مقاله">
          <Link href="/blog">مطالب بیشتر در مجله بیدار</Link>
        </nav>
      </article>
      <footer className="blog-footer">
        <Link href="/product">معرفی بیدار</Link>
        <Link href="/blog">مجله بیدار</Link>
        <Link href="/login">ورود به بیدار</Link>
      </footer>
    </main>
  );
}
