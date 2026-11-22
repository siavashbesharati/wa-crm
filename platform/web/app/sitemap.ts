import type { MetadataRoute } from "next";
import { absoluteBlogUrl, getPublicBlogPosts } from "@/lib/blog";

export const dynamic = "force-dynamic";

export default async function sitemap(): Promise<MetadataRoute.Sitemap> {
  const posts = await getPublicBlogPosts();
  const siteOrigin = new URL(absoluteBlogUrl("/")).origin;
  const entries: MetadataRoute.Sitemap = [
    {
      url: absoluteBlogUrl("/product"),
      changeFrequency: "monthly",
      priority: 0.9
    },
    {
      url: absoluteBlogUrl("/blog"),
      changeFrequency: "weekly",
      priority: 0.8
    },
    {
      url: absoluteBlogUrl("/roadmap"),
      changeFrequency: "monthly",
      priority: 0.6
    }
  ];

  for (const post of posts) {
    const url = post.canonical_url || absoluteBlogUrl(`/blog/${encodeURIComponent(post.slug)}`);
    if (!post.is_indexable || new URL(url).origin !== siteOrigin) continue;
    entries.push({
      url,
      lastModified: post.updated_at,
      changeFrequency: "monthly",
      priority: 0.7
    });
  }
  return entries;
}
