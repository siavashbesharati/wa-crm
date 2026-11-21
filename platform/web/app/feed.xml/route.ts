import { absoluteBlogUrl, getPublicBlogPosts } from "@/lib/blog";

export const dynamic = "force-dynamic";

function escapeXml(value: string) {
  return value
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&apos;");
}

export async function GET() {
  const posts = await getPublicBlogPosts();
  const items = posts.map((post) => {
    const url = post.canonical_url || absoluteBlogUrl(`/blog/${encodeURIComponent(post.slug)}`);
    const pubDate = post.published_at ? new Date(post.published_at).toUTCString() : "";
    return `<item><title>${escapeXml(post.title)}</title><link>${escapeXml(url)}</link><guid isPermaLink="true">${escapeXml(url)}</guid><description>${escapeXml(post.seo_description || post.excerpt)}</description>${pubDate ? `<pubDate>${pubDate}</pubDate>` : ""}</item>`;
  });
  const xml = `<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>مجله بیدار</title><link>${absoluteBlogUrl("/blog")}</link><description>مقاله‌ها و راهنماهای کاربردی بیدار درباره فروش، ارتباط با مشتری و CRM.</description><language>fa-IR</language><atom:link href="${absoluteBlogUrl("/feed.xml")}" rel="self" type="application/rss+xml" xmlns:atom="http://www.w3.org/2005/Atom"/>${items.join("")}</channel></rss>`;
  return new Response(xml, {
    headers: {
      "Content-Type": "application/rss+xml; charset=utf-8",
      "Cache-Control": "public, max-age=300, s-maxage=1800"
    }
  });
}
