"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import SuperShell from "@/components/SuperShell";
import { Button } from "@/components/ui/Button";
import { PageLoading } from "@/components/ui/Spinner";
import { api } from "@/lib/api";
import { formatJalali } from "@/lib/jalali";
import { useToast } from "@/components/ui/Toast";

type BlogPost = {
  id: string;
  title: string;
  slug: string;
  excerpt: string;
  content: string;
  status: "draft" | "published";
  created_at: string;
  updated_at: string;
  published_at: string | null;
};

type BlogDraft = {
  title: string;
  slug: string;
  excerpt: string;
  content: string;
};

const emptyDraft = (): BlogDraft => ({ title: "", slug: "", excerpt: "", content: "" });

function slugify(value: string) {
  return value
    .normalize("NFKC")
    .trim()
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, "-")
    .replace(/^-|-$/g, "");
}

export default function SuperBlogPage() {
  const toast = useToast();
  const editorRef = useRef<HTMLTextAreaElement>(null);
  const [posts, setPosts] = useState<BlogPost[]>([]);
  const [draft, setDraft] = useState<BlogDraft>(emptyDraft());
  const [editingId, setEditingId] = useState<string | null>(null);
  const [slugTouched, setSlugTouched] = useState(false);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [preview, setPreview] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setPosts(await api<BlogPost[]>("/blog/admin/posts", { platform: true }));
    } catch (error) {
      toast.push(error instanceof Error ? error.message : "بارگذاری مطالب ناموفق بود", "err");
    } finally {
      setLoading(false);
    }
  }, [toast]);

  useEffect(() => {
    void load();
  }, [load]);

  function startNew() {
    setEditingId(null);
    setDraft(emptyDraft());
    setSlugTouched(false);
    setPreview(false);
  }

  function editPost(post: BlogPost) {
    setEditingId(post.id);
    setDraft({
      title: post.title,
      slug: post.slug,
      excerpt: post.excerpt,
      content: post.content
    });
    setSlugTouched(true);
    setPreview(false);
  }

  function updateTitle(title: string) {
    setDraft((current) => ({
      ...current,
      title,
      slug: slugTouched ? current.slug : slugify(title)
    }));
  }

  function insertMarkdown(before: string, after = "") {
    const textarea = editorRef.current;
    if (!textarea) return;
    const start = textarea.selectionStart;
    const end = textarea.selectionEnd;
    const selected = draft.content.slice(start, end) || "متن";
    const next = `${draft.content.slice(0, start)}${before}${selected}${after}${draft.content.slice(end)}`;
    setDraft((current) => ({ ...current, content: next }));
    requestAnimationFrame(() => {
      textarea.focus();
      const caret = start + before.length + selected.length + after.length;
      textarea.setSelectionRange(caret, caret);
    });
  }

  async function save(status: BlogPost["status"]) {
    if (!draft.title.trim()) {
      toast.push("عنوان مطلب را وارد کنید", "err");
      return;
    }
    if (status === "published" && !draft.content.trim()) {
      toast.push("برای انتشار، متن مطلب را وارد کنید", "err");
      return;
    }
    setSaving(true);
    try {
      const body = JSON.stringify({ ...draft, title: draft.title.trim(), status });
      if (editingId) {
        await api(`/blog/admin/posts/${editingId}`, {
          method: "PATCH",
          platform: true,
          body
        });
      } else {
        const created = await api<BlogPost>("/blog/admin/posts", {
          method: "POST",
          platform: true,
          body
        });
        setEditingId(created.id);
      }
      toast.push(status === "published" ? "مطلب منتشر شد" : "پیش‌نویس ذخیره شد", "ok");
      await load();
    } catch (error) {
      toast.push(error instanceof Error ? error.message : "ذخیره مطلب ناموفق بود", "err");
    } finally {
      setSaving(false);
    }
  }

  async function removePost(post: BlogPost) {
    if (!window.confirm(`مطلب «${post.title}» حذف شود؟`)) return;
    try {
      await api(`/blog/admin/posts/${post.id}`, { method: "DELETE", platform: true });
      if (editingId === post.id) startNew();
      toast.push("مطلب حذف شد", "ok");
      await load();
    } catch (error) {
      toast.push(error instanceof Error ? error.message : "حذف مطلب ناموفق بود", "err");
    }
  }

  return (
    <SuperShell
      title="مدیریت وبلاگ"
      sub="نوشتن و انتشار مطالب بیدار"
      actions={
        <Link href="/blog" className="btn secondary sm" target="_blank">
          مشاهده وبلاگ
        </Link>
      }
    >
      <div className="super-blog-layout">
        <aside className="super-blog-posts" aria-label="مطالب وبلاگ">
          <div className="super-blog-posts-head">
            <h2>مطالب</h2>
            <Button size="sm" onClick={startNew}>مطلب جدید</Button>
          </div>
          {loading ? (
            <PageLoading />
          ) : posts.length ? (
            <div className="super-blog-post-list">
              {posts.map((post) => (
                <article
                  key={post.id}
                  className={`super-blog-post-row${editingId === post.id ? " active" : ""}`}
                >
                  <button type="button" onClick={() => editPost(post)}>
                    <span className={`super-blog-status ${post.status}`}>
                      {post.status === "published" ? "منتشرشده" : "پیش‌نویس"}
                    </span>
                    <strong>{post.title}</strong>
                    <small>آخرین ویرایش: {formatJalali(post.updated_at)}</small>
                  </button>
                  <button
                    type="button"
                    className="super-blog-delete"
                    aria-label={`حذف ${post.title}`}
                    onClick={() => void removePost(post)}
                  >
                    حذف
                  </button>
                </article>
              ))}
            </div>
          ) : (
            <p className="blog-state">هنوز مطلبی ندارید.</p>
          )}
        </aside>

        <section className="super-blog-editor">
          <div className="super-blog-editor-head">
            <span>{editingId ? "ویرایش مطلب" : "مطلب جدید"}</span>
            <button type="button" className="blog-preview-toggle" onClick={() => setPreview(!preview)}>
              {preview ? "بازگشت به ویرایش" : "پیش‌نمایش"}
            </button>
          </div>

          <label className="super-blog-field">
            عنوان
            <input
              value={draft.title}
              onChange={(event) => updateTitle(event.target.value)}
              placeholder="عنوان مطلب"
              maxLength={240}
            />
          </label>
          <label className="super-blog-field">
            نشانی مطلب
            <input
              dir="ltr"
              value={draft.slug}
              onChange={(event) => {
                setSlugTouched(true);
                setDraft((current) => ({ ...current, slug: slugify(event.target.value) }));
              }}
              placeholder="نشانی-مطلب"
            />
          </label>
          <label className="super-blog-field">
            خلاصه
            <textarea
              rows={2}
              value={draft.excerpt}
              onChange={(event) => setDraft((current) => ({ ...current, excerpt: event.target.value }))}
              placeholder="یک معرفی کوتاه برای فهرست وبلاگ"
              maxLength={1200}
            />
          </label>

          {!preview ? (
            <>
              <div className="blog-editor-tools" aria-label="قالب‌بندی متن">
                <button type="button" onClick={() => insertMarkdown("**", "**")} aria-label="پررنگ">B</button>
                <button type="button" onClick={() => insertMarkdown("*", "*")} aria-label="کج">I</button>
                <button type="button" onClick={() => insertMarkdown("## ")} aria-label="عنوان">H</button>
                <button type="button" onClick={() => insertMarkdown("> ")} aria-label="نقل قول">❞</button>
                <button type="button" onClick={() => insertMarkdown("- ")} aria-label="فهرست">•</button>
                <button type="button" onClick={() => insertMarkdown("[", "](https://)")} aria-label="پیوند">↗</button>
              </div>
              <textarea
                ref={editorRef}
                className="blog-editor-textarea"
                value={draft.content}
                onChange={(event) => setDraft((current) => ({ ...current, content: event.target.value }))}
                placeholder="شروع به نوشتن کنید…"
                aria-label="متن مطلب"
                dir="auto"
              />
            </>
          ) : (
            <div className="blog-content blog-editor-preview">
              <h1>{draft.title || "عنوان مطلب"}</h1>
              <p className="blog-article-excerpt">{draft.excerpt}</p>
              <ReactMarkdown remarkPlugins={[remarkGfm]}>{draft.content || "پیش‌نمایش متن شما اینجا نمایش داده می‌شود."}</ReactMarkdown>
            </div>
          )}

          <div className="super-blog-save-actions">
            {editingId && posts.find((post) => post.id === editingId)?.status === "published" ? (
              <Link href={`/blog/${encodeURIComponent(draft.slug)}`} target="_blank" className="btn secondary">
                مشاهده مطلب
              </Link>
            ) : null}
            <Button variant="secondary" loading={saving} onClick={() => void save("draft")}>
              ذخیره پیش‌نویس
            </Button>
            <Button loading={saving} onClick={() => void save("published")}>
              انتشار
            </Button>
          </div>
        </section>
      </div>
    </SuperShell>
  );
}
