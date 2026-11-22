import type { MetadataRoute } from "next";
import { absoluteBlogUrl } from "@/lib/blog";

export default function robots(): MetadataRoute.Robots {
  return {
    rules: {
      userAgent: "*",
      allow: [
        "/product",
        "/blog",
        "/blog/",
        "/roadmap",
        "/api/blog/author/avatar",
        "/api/blog/image/",
        "/_next/static/",
        "/favicons/",
        "/sitemap.xml",
        "/feed.xml"
      ],
      disallow: ["/"]
    },
    sitemap: absoluteBlogUrl("/sitemap.xml")
  };
}
