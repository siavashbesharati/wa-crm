export const BLOG_SITE_URL = "https://bidar-app.ir";

export type BlogFAQ = {
  question: string;
  answer: string;
};

export type BlogAuthor = {
  name: string;
  job_title: string;
  bio: string;
  website: string;
  email: string;
  same_as: string[];
  avatar_url: string;
};

export type BlogPostSummary = {
  id: string;
  title: string;
  slug: string;
  excerpt: string;
  seo_description: string;
  canonical_url: string;
  is_indexable: boolean;
  updated_at: string;
  published_at: string | null;
};

export type BlogPost = BlogPostSummary & {
  content: string;
  status: "draft" | "published";
  seo_title: string;
  focus_keyword: string;
  cover_image_url: string;
  cover_image_alt: string;
  faq: BlogFAQ[];
  created_at: string;
  author: BlogAuthor;
};

function getBlogApiUrl(path: string) {
  const defaultOrigin = process.env.NODE_ENV === "development"
    ? "http://127.0.0.1:8000"
    : "http://api:8000";
  const origin = (process.env.INTERNAL_API_URL || defaultOrigin)
    .trim()
    .replace(/\/api\/?$/, "")
    .replace(/\/$/, "");
  return `${origin}/api/blog${path}`;
}

export function absoluteBlogUrl(path: string) {
  return new URL(path, BLOG_SITE_URL).toString();
}

export function absoluteBlogMediaUrl(path: string) {
  if (/^https?:\/\//i.test(path)) return path;
  return absoluteBlogUrl(blogMediaPath(path));
}

export function blogMediaPath(path: string) {
  if (/^https?:\/\//i.test(path)) return path;
  if (path.startsWith("/api/")) return path;
  if (path.startsWith("/blog/")) return `/api${path}`;
  return path;
}

export async function getPublicBlogPosts(): Promise<BlogPostSummary[]> {
  const posts: BlogPostSummary[] = [];
  const pageSize = 200;
  for (let offset = 0; ; offset += pageSize) {
    const response = await fetch(
      getBlogApiUrl(`?limit=${pageSize}&offset=${offset}`),
      { cache: "no-store" }
    );
    if (!response.ok) {
      throw new Error(`Blog posts request failed with status ${response.status}`);
    }
    const page = (await response.json()) as BlogPostSummary[];
    posts.push(...page);
    if (page.length < pageSize) return posts;
  }
}

export async function getPublicBlogPost(slug: string): Promise<BlogPost | null> {
  let normalizedSlug = slug;
  try {
    normalizedSlug = decodeURIComponent(slug);
  } catch (error) {
    if (!(error instanceof URIError)) throw error;
  }

  const response = await fetch(getBlogApiUrl(`/${encodeURIComponent(normalizedSlug)}`), {
    cache: "no-store"
  });
  if (response.status === 404) return null;
  if (!response.ok) {
    throw new Error(`Blog article request failed with status ${response.status}`);
  }
  return response.json() as Promise<BlogPost>;
}
