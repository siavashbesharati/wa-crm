import type { MetadataRoute } from "next";
import { absoluteBlogUrl } from "@/lib/blog";

export default function robots(): MetadataRoute.Robots {
  return {
    rules: {
      userAgent: "*",
      allow: ["/blog", "/blog/", "/_next/static/", "/favicons/", "/sitemap.xml", "/feed.xml"],
      disallow: ["/"]
    },
    sitemap: absoluteBlogUrl("/sitemap.xml")
  };
}
