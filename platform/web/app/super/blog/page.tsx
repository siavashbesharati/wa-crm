"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState, type Dispatch, type SetStateAction } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import SuperShell from "@/components/SuperShell";
import { Button } from "@/components/ui/Button";
import { PageLoading } from "@/components/ui/Spinner";
import { api, downloadFile, mediaUrl } from "@/lib/api";
import { formatJalali } from "@/lib/jalali";
import { useToast } from "@/components/ui/Toast";

type BlogFAQ = { question: string; answer: string };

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
  seo_title: string;
  seo_description: string;
  focus_keyword: string;
  cover_image_url: string;
  cover_image_alt: string;
  canonical_url: string;
  is_indexable: boolean;
  faq: BlogFAQ[];
};

type BlogAuthor = {
  name: string;
  job_title: string;
  bio: string;
  website: string;
  email: string;
  same_as: string[];
  avatar_url: string;
};

type BlogDraft = {
  title: string;
  slug: string;
  excerpt: string;
  content: string;
  seo_title: string;
  seo_description: string;
  focus_keyword: string;
  cover_image_url: string;
  cover_image_alt: string;
  canonical_url: string;
  is_indexable: boolean;
  faq: BlogFAQ[];
};

type BlogAIDraft = Pick<
  BlogDraft,
  | "title"
  | "excerpt"
  | "content"
  | "seo_title"
  | "seo_description"
  | "focus_keyword"
  | "cover_image_alt"
  | "faq"
>;

const emptyDraft = (): BlogDraft => ({
  title: "",
  slug: "",
  excerpt: "",
  content: "",
  seo_title: "",
  seo_description: "",
  focus_keyword: "",
  cover_image_url: "",
  cover_image_alt: "",
  canonical_url: "",
  is_indexable: true,
  faq: []
});

const emptyAuthor = (): BlogAuthor => ({
  name: "تیم بیدار",
  job_title: "",
  bio: "",
  website: "",
  email: "",
  same_as: [],
  avatar_url: ""
});

function slugify(value: string) {
  return value
    .normalize("NFKC")
    .trim()
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, "-")
    .replace(/^-|-$/g, "");
}

function looksLikeAiTemplateDraft(generated: BlogAIDraft) {
  const title = generated.title.trim().toLowerCase();
  const excerpt = generated.excerpt.trim().toLowerCase();
  const contentLen = generated.content.trim().length;
  if (contentLen < 100) return true;
  if (title === "persian title" && excerpt === "persian summary") return true;
  if (generated.seo_title.trim().toLowerCase() === "seo title") return true;
  return false;
}

function parseBlogDraftJson(raw: string): BlogAIDraft {
  let cleaned = raw.trim();
  const fence = cleaned.match(/```(?:json)?\s*([\s\S]*?)```/i);
  if (fence) {
    cleaned = fence[1].trim();
  }
  const start = cleaned.indexOf("{");
  const end = cleaned.lastIndexOf("}");
  if (start < 0 || end <= start) {
    throw new Error("در متن چسبانده‌شده شیء JSON پیدا نشد");
  }
  const data = JSON.parse(cleaned.slice(start, end + 1)) as Record<string, unknown>;
  const faqRaw = Array.isArray(data.faq) ? data.faq : [];
  const faq = faqRaw
    .map((item) => {
      if (!item || typeof item !== "object") return null;
      const row = item as Record<string, unknown>;
      const question = String(row.question ?? "").trim();
      const answer = String(row.answer ?? "").trim();
      if (!question || !answer) return null;
      return { question, answer };
    })
    .filter((item): item is BlogFAQ => item !== null)
    .slice(0, 6);

  const title = String(data.title ?? "").trim();
  const content = String(data.content ?? "").trim();
  if (!title || !content) {
    throw new Error("فیلدهای title و content در JSON الزامی‌اند");
  }

  return {
    title,
    excerpt: String(data.excerpt ?? "").trim(),
    content,
    seo_title: String(data.seo_title ?? "").trim(),
    seo_description: String(data.seo_description ?? "").trim(),
    focus_keyword: String(data.focus_keyword ?? "").trim(),
    cover_image_alt: String(data.cover_image_alt ?? "").trim(),
    faq
  };
}

function applyBlogDraftToForm(
  generated: BlogAIDraft,
  current: BlogDraft,
  setDraft: Dispatch<SetStateAction<BlogDraft>>,
  setSlugTouched: Dispatch<SetStateAction<boolean>>,
  setPreview: Dispatch<SetStateAction<boolean>>
) {
  setDraft({
    ...current,
    ...generated,
    slug: slugify(generated.title),
    canonical_url: current.canonical_url,
    cover_image_url: current.cover_image_url,
    is_indexable: current.is_indexable
  });
  setSlugTouched(false);
  setPreview(false);
}

export default function SuperBlogPage() {
  const toast = useToast();
  const editorRef = useRef<HTMLTextAreaElement>(null);
  const coverPreviewRequest = useRef(0);
  const coverPreviewBlob = useRef<string | null>(null);
  const [posts, setPosts] = useState<BlogPost[]>([]);
  const [draft, setDraft] = useState<BlogDraft>(emptyDraft());
  const [authorDraft, setAuthorDraft] = useState<BlogAuthor>(emptyAuthor());
  const [editingId, setEditingId] = useState<string | null>(null);
  const [slugTouched, setSlugTouched] = useState(false);
  const [loading, setLoading] = useState(true);
  const [authorLoading, setAuthorLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [authorSaving, setAuthorSaving] = useState(false);
  const [avatarUploading, setAvatarUploading] = useState(false);
  const [coverUploading, setCoverUploading] = useState(false);
  const [coverPreviewUrl, setCoverPreviewUrl] = useState("");
  const [preview, setPreview] = useState(false);
  const [jsonImportText, setJsonImportText] = useState("");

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

  const loadAuthor = useCallback(async () => {
    setAuthorLoading(true);
    try {
      setAuthorDraft(await api<BlogAuthor>("/blog/admin/author", { platform: true }));
    } catch (error) {
      toast.push(error instanceof Error ? error.message : "بارگذاری پروفایل نویسنده ناموفق بود", "err");
    } finally {
      setAuthorLoading(false);
    }
  }, [toast]);

  useEffect(() => {
    void load();
    void loadAuthor();
  }, [load, loadAuthor]);

  useEffect(
    () => () => {
      if (coverPreviewBlob.current) URL.revokeObjectURL(coverPreviewBlob.current);
    },
    []
  );

  function setCoverPreview(url: string) {
    if (coverPreviewBlob.current) URL.revokeObjectURL(coverPreviewBlob.current);
    coverPreviewBlob.current = url.startsWith("blob:") ? url : null;
    setCoverPreviewUrl(url);
  }

  async function loadCoverPreview(post: BlogPost) {
    const request = ++coverPreviewRequest.current;
    if (!post.cover_image_url) {
      setCoverPreview("");
      return;
    }
    if (post.status !== "draft" || !post.cover_image_url.startsWith("/blog/image/")) {
      setCoverPreview(mediaUrl(post.cover_image_url));
      return;
    }
    try {
      const blob = await downloadFile(`/blog/admin/posts/${post.id}/cover`, { platform: true });
      if (request === coverPreviewRequest.current) {
        setCoverPreview(URL.createObjectURL(blob));
      }
    } catch (error) {
      if (request === coverPreviewRequest.current) {
        setCoverPreview("");
        toast.push(error instanceof Error ? error.message : "بارگذاری پیش‌نمایش تصویر ناموفق بود", "err");
      }
    }
  }

  function startNew() {
    coverPreviewRequest.current += 1;
    setCoverPreview("");
    setEditingId(null);
    setDraft(emptyDraft());
    setSlugTouched(false);
    setPreview(false);
  }

  function editPost(post: BlogPost) {
    setEditingId(post.id);
    void loadCoverPreview(post);
    setDraft({
      title: post.title,
      slug: post.slug,
      excerpt: post.excerpt,
      content: post.content,
      seo_title: post.seo_title || "",
      seo_description: post.seo_description || "",
      focus_keyword: post.focus_keyword || "",
      cover_image_url: post.cover_image_url || "",
      cover_image_alt: post.cover_image_alt || "",
      canonical_url: post.canonical_url || "",
      is_indexable: post.is_indexable,
      faq: post.faq || []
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

  function importJsonDraft() {
    const raw = jsonImportText.trim();
    if (!raw) {
      toast.push("خروجی JSON را در کادر پایین بچسبانید", "err");
      return;
    }
    const hasExistingContent = [
      draft.title,
      draft.excerpt,
      draft.content,
      draft.seo_title,
      draft.seo_description,
      draft.focus_keyword
    ].some((value) => value.trim());
    if (
      hasExistingContent &&
      !window.confirm("متن‌های فعلی مقاله با دادهٔ JSON جایگزین شوند؟")
    ) {
      return;
    }
    try {
      const generated = parseBlogDraftJson(raw);
      if (looksLikeAiTemplateDraft(generated)) {
        toast.push(
          "این JSON شبیه قالب نمونه است، نه مقاله واقعی؛ دوباره از ChatGPT بخواهید",
          "err"
        );
        return;
      }
      applyBlogDraftToForm(generated, draft, setDraft, setSlugTouched, setPreview);
      setJsonImportText("");
      toast.push("فیلدهای مقاله از JSON پر شدند؛ متن را بازبینی کنید", "ok");
    } catch (error) {
      toast.push(error instanceof Error ? error.message : "JSON نامعتبر است", "err");
    }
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

  async function saveAuthor() {
    if (!authorDraft.name.trim()) {
      toast.push("نام نویسنده را وارد کنید", "err");
      return;
    }
    setAuthorSaving(true);
    try {
      const saved = await api<BlogAuthor>("/blog/admin/author", {
        method: "PUT",
        platform: true,
        body: JSON.stringify({
          ...authorDraft,
          name: authorDraft.name.trim(),
          same_as: authorDraft.same_as.map((url) => url.trim()).filter(Boolean)
        })
      });
      setAuthorDraft(saved);
      toast.push("پروفایل نویسنده ذخیره شد", "ok");
    } catch (error) {
      toast.push(error instanceof Error ? error.message : "ذخیره پروفایل ناموفق بود", "err");
    } finally {
      setAuthorSaving(false);
    }
  }

  async function uploadAuthorAvatar(file?: File) {
    if (!file) return;
    if (!["image/png", "image/jpeg", "image/webp", "image/gif"].includes(file.type)) {
      toast.push("فقط تصویر PNG، JPG، WebP یا GIF مجاز است", "err");
      return;
    }
    if (file.size > 2 * 1024 * 1024) {
      toast.push("حجم تصویر بیش از ۲ مگابایت است", "err");
      return;
    }
    setAvatarUploading(true);
    try {
      const form = new FormData();
      form.append("file", file);
      const result = await api<{ avatar_url: string }>("/blog/admin/author/avatar", {
        method: "POST",
        platform: true,
        body: form
      });
      const next = { ...authorDraft, avatar_url: result.avatar_url };
      setAuthorDraft(next);
      toast.push("تصویر نویسنده به‌روزرسانی شد", "ok");
    } catch (error) {
      toast.push(error instanceof Error ? error.message : "بارگذاری تصویر ناموفق بود", "err");
    } finally {
      setAvatarUploading(false);
    }
  }

  async function removeAuthorAvatar() {
    setAvatarUploading(true);
    try {
      await api("/blog/admin/author/avatar", { method: "DELETE", platform: true });
      setAuthorDraft((current) => ({ ...current, avatar_url: "" }));
      toast.push("تصویر نویسنده حذف شد", "ok");
    } catch (error) {
      toast.push(error instanceof Error ? error.message : "حذف تصویر ناموفق بود", "err");
    } finally {
      setAvatarUploading(false);
    }
  }

  async function uploadCoverImage(file?: File) {
    if (!file) return;
    if (!editingId && !draft.title.trim()) {
      toast.push("برای بارگذاری تصویر، ابتدا عنوان مطلب را وارد کنید", "err");
      return;
    }
    if (!["image/png", "image/jpeg", "image/webp", "image/gif"].includes(file.type)) {
      toast.push("فقط تصویر PNG، JPG، WebP یا GIF مجاز است", "err");
      return;
    }
    if (file.size > 5 * 1024 * 1024) {
      toast.push("حجم تصویر بیش از ۵ مگابایت است", "err");
      return;
    }
    setCoverUploading(true);
    try {
      let postId = editingId;
      if (!postId) {
        const created = await api<BlogPost>("/blog/admin/posts", {
          method: "POST",
          platform: true,
          body: JSON.stringify({
            ...draft,
            cover_image_url: "",
            title: draft.title.trim(),
            status: "draft"
          })
        });
        postId = created.id;
        setEditingId(postId);
        toast.push("پیش‌نویس برای افزودن تصویر ذخیره شد", "ok");
        await load();
      }
      const form = new FormData();
      form.append("file", file);
      form.append("cover_image_alt", draft.cover_image_alt);
      const result = await api<{ cover_image_url: string }>(
        `/blog/admin/posts/${postId}/cover`,
        { method: "POST", platform: true, body: form }
      );
      setDraft((current) => ({ ...current, cover_image_url: result.cover_image_url }));
      if (posts.find((post) => post.id === postId)?.status === "published") {
        setCoverPreview(mediaUrl(result.cover_image_url));
      } else {
        const blob = await downloadFile(`/blog/admin/posts/${postId}/cover`, { platform: true });
        setCoverPreview(URL.createObjectURL(blob));
      }
      toast.push("تصویر شاخص بارگذاری شد", "ok");
    } catch (error) {
      toast.push(error instanceof Error ? error.message : "بارگذاری تصویر ناموفق بود", "err");
    } finally {
      setCoverUploading(false);
    }
  }

  async function removeCoverImage() {
    if (!editingId) {
      setDraft((current) => ({ ...current, cover_image_url: "" }));
      setCoverPreview("");
      return;
    }
    setCoverUploading(true);
    try {
      await api(`/blog/admin/posts/${editingId}/cover`, {
        method: "DELETE",
        platform: true
      });
      setDraft((current) => ({ ...current, cover_image_url: "" }));
      setCoverPreview("");
      toast.push("تصویر شاخص حذف شد", "ok");
    } catch (error) {
      toast.push(error instanceof Error ? error.message : "حذف تصویر ناموفق بود", "err");
    } finally {
      setCoverUploading(false);
    }
  }

  async function save(status: BlogPost["status"]) {
    if (!draft.title.trim()) {
      toast.push("عنوان مطلب را وارد کنید", "err");
      return;
    }
    if (draft.faq.some((item) => !item.question.trim() || !item.answer.trim())) {
      toast.push("برای هر پرسش متداول، پرسش و پاسخ را کامل کنید یا آن را حذف کنید", "err");
      return;
    }
    if (status === "published" && !draft.content.trim()) {
      toast.push("برای انتشار، متن مطلب را وارد کنید", "err");
      return;
    }
    setSaving(true);
    try {
      const { cover_image_url, ...draftWithoutCover } = draft;
      const body = JSON.stringify({
        ...draftWithoutCover,
        ...(cover_image_url.startsWith("/blog/image/") ? {} : { cover_image_url }),
        title: draft.title.trim(),
        status
      });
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
        <div className="super-blog-header-actions">
          <Link href="/blog" className="btn secondary sm" target="_blank">
            مشاهده وبلاگ
          </Link>
          <Link href="/sitemap.xml" className="btn secondary sm" target="_blank">
            نقشه سایت
          </Link>
        </div>
      }
    >
      <section className="super-blog-profile" aria-labelledby="blog-author-heading">
        <div className="super-blog-profile-head">
          <div>
            <h2 id="blog-author-heading">پروفایل نویسنده</h2>
            <p>این مشخصات در صفحه مقاله و داده‌های ساختاریافته گوگل نمایش داده می‌شود.</p>
          </div>
          <Button
            loading={authorSaving}
            disabled={authorLoading}
            onClick={() => void saveAuthor()}
          >
            ذخیره پروفایل
          </Button>
        </div>
        <div className="super-blog-profile-grid">
          <div className="super-blog-author-picture">
            {authorDraft.avatar_url ? (
              <img src={mediaUrl(authorDraft.avatar_url)} alt={authorDraft.name} />
            ) : (
              <span>{authorDraft.name.trim().slice(0, 1) || "ب"}</span>
            )}
            <label className="btn secondary sm">
              {avatarUploading ? "در حال بارگذاری…" : "انتخاب تصویر"}
              <input
                type="file"
                accept="image/png,image/jpeg,image/webp,image/gif"
                disabled={avatarUploading}
                onChange={(event) => {
                  const file = event.target.files?.[0];
                  event.target.value = "";
                  void uploadAuthorAvatar(file);
                }}
              />
            </label>
            {authorDraft.avatar_url ? (
              <button
                type="button"
                className="super-blog-delete"
                disabled={avatarUploading}
                onClick={() => void removeAuthorAvatar()}
              >
                حذف تصویر
              </button>
            ) : null}
            <small>PNG، JPG، WebP یا GIF — حداکثر ۲ مگابایت</small>
          </div>
          <div className="super-blog-profile-fields">
            <label className="super-blog-field">
              نام نویسنده
              <input
                value={authorDraft.name}
                maxLength={120}
                onChange={(event) => setAuthorDraft((current) => ({ ...current, name: event.target.value }))}
                placeholder="نام و نام خانوادگی"
              />
            </label>
            <label className="super-blog-field">
              عنوان یا تخصص
              <input
                value={authorDraft.job_title}
                maxLength={160}
                onChange={(event) => setAuthorDraft((current) => ({ ...current, job_title: event.target.value }))}
                placeholder="برای مثال: نویسنده حوزه فروش و CRM"
              />
            </label>
            <label className="super-blog-field">
              معرفی کوتاه
              <textarea
                rows={3}
                maxLength={2000}
                value={authorDraft.bio}
                onChange={(event) => setAuthorDraft((current) => ({ ...current, bio: event.target.value }))}
                placeholder="درباره نویسنده و تجربه او"
              />
            </label>
            <div className="super-blog-author-links">
              <label className="super-blog-field">
                وب‌سایت
                <input
                  type="url"
                  dir="ltr"
                  value={authorDraft.website}
                  onChange={(event) => setAuthorDraft((current) => ({ ...current, website: event.target.value }))}
                  placeholder="https://example.com"
                />
              </label>
              <label className="super-blog-field">
                ایمیل عمومی
                <input
                  type="email"
                  dir="ltr"
                  value={authorDraft.email}
                  onChange={(event) => setAuthorDraft((current) => ({ ...current, email: event.target.value }))}
                  placeholder="editor@example.com"
                />
              </label>
            </div>
            <label className="super-blog-field">
              شبکه‌های اجتماعی (هر نشانی در یک خط)
              <textarea
                rows={2}
                dir="ltr"
                value={authorDraft.same_as.join("\n")}
                onChange={(event) =>
                  setAuthorDraft((current) => ({ ...current, same_as: event.target.value.split("\n") }))
                }
                placeholder={"https://www.linkedin.com/in/...\nhttps://x.com/..."}
              />
            </label>
          </div>
        </div>
      </section>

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

          <div className="super-blog-json-import">
            <div>
              <strong>چسباندن JSON از ChatGPT یا Cursor</strong>
              <p>
                کل خروجی JSON را یک‌جا اینجا بچسبانید و «اعمال JSON» را بزنید؛ عنوان، خلاصه، متن، SEO و
                پرسش‌های متداول خودکار پر می‌شود. نیازی نیست تک‌تک فیلدها را کپی کنید.
              </p>
            </div>
            <div className="super-blog-ai-draft-input">
              <textarea
                dir="ltr"
                value={jsonImportText}
                onChange={(event) => setJsonImportText(event.target.value)}
                placeholder='{"title":"...", "content":"...", "faq":[...]}'
                aria-label="خروجی JSON پیش‌نویس وبلاگ"
                rows={5}
                spellCheck={false}
              />
              <Button variant="secondary" onClick={() => importJsonDraft()}>
                اعمال JSON
              </Button>
            </div>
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

          <details className="super-blog-seo" open>
            <summary>تنظیمات SEO و نمایش در شبکه‌های اجتماعی</summary>
            <div className="super-blog-seo-fields">
              <label className="super-blog-field">
                عنوان موتور جست‌وجو
                <input
                  value={draft.seo_title}
                  maxLength={240}
                  onChange={(event) => setDraft((current) => ({ ...current, seo_title: event.target.value }))}
                  placeholder={draft.title || "عنوانی که گوگل و شبکه‌های اجتماعی نمایش می‌دهند"}
                />
                <small>{draft.seo_title.length || draft.title.length}/۶۰ کاراکتر پیشنهادی</small>
              </label>
              <label className="super-blog-field">
                توضیحات موتور جست‌وجو
                <textarea
                  rows={2}
                  value={draft.seo_description}
                  maxLength={320}
                  onChange={(event) =>
                    setDraft((current) => ({ ...current, seo_description: event.target.value }))
                  }
                  placeholder={draft.excerpt || "خلاصه دقیق و مفید مقاله برای نتایج جست‌وجو"}
                />
                <small>{draft.seo_description.length || draft.excerpt.length}/۱۶۰ کاراکتر پیشنهادی</small>
              </label>
              <label className="super-blog-field">
                عبارت کلیدی اصلی
                <input
                  value={draft.focus_keyword}
                  maxLength={120}
                  onChange={(event) =>
                    setDraft((current) => ({ ...current, focus_keyword: event.target.value }))
                  }
                  placeholder="عبارتی که مقاله برای آن نوشته شده"
                />
              </label>
              <label className="super-blog-field">
                تصویر شاخص (نشانی عمومی)
                <input
                  type="url"
                  dir="ltr"
                  value={draft.cover_image_url.startsWith("/blog/image/") ? "" : draft.cover_image_url}
                  onChange={(event) => {
                    setDraft((current) => ({ ...current, cover_image_url: event.target.value }));
                    setCoverPreview(event.target.value ? mediaUrl(event.target.value) : "");
                  }}
                  placeholder={
                    draft.cover_image_url.startsWith("/blog/image/")
                      ? "تصویر شاخص بارگذاری شده است"
                      : "https://..."
                  }
                />
              </label>
              <div className="super-blog-cover-actions">
                {coverPreviewUrl ? (
                  <img
                    className="super-blog-cover-preview"
                    src={coverPreviewUrl}
                    alt={draft.cover_image_alt || "پیش‌نمایش تصویر شاخص"}
                  />
                ) : null}
                <label className="btn secondary sm">
                  {coverUploading ? "در حال بارگذاری…" : "بارگذاری تصویر از دستگاه"}
                  <input
                    type="file"
                    accept="image/png,image/jpeg,image/webp,image/gif"
                    disabled={coverUploading}
                    onChange={(event) => {
                      const file = event.target.files?.[0];
                      event.target.value = "";
                      void uploadCoverImage(file);
                    }}
                  />
                </label>
                {draft.cover_image_url ? (
                  <button
                    type="button"
                    className="super-blog-delete"
                    disabled={coverUploading}
                    onClick={() => void removeCoverImage()}
                  >
                    حذف تصویر شاخص
                  </button>
                ) : null}
                {!editingId ? <small>برای بارگذاری تصویر، ابتدا پیش‌نویس را ذخیره کنید.</small> : null}
                <small>PNG، JPG، WebP یا GIF — حداکثر ۵ مگابایت</small>
              </div>
              <label className="super-blog-field">
                متن جایگزین تصویر
                <input
                  value={draft.cover_image_alt}
                  maxLength={240}
                  onChange={(event) =>
                    setDraft((current) => ({ ...current, cover_image_alt: event.target.value }))
                  }
                  placeholder="توضیح روشن تصویر برای دسترس‌پذیری و جست‌وجو"
                />
              </label>
              <label className="super-blog-field">
                نشانی canonical (اختیاری)
                <input
                  type="url"
                  dir="ltr"
                  value={draft.canonical_url}
                  onChange={(event) =>
                    setDraft((current) => ({ ...current, canonical_url: event.target.value }))
                  }
                  placeholder="خالی بگذارید تا نشانی همین مقاله استفاده شود"
                />
              </label>
              <label className="super-blog-indexable">
                <input
                  type="checkbox"
                  checked={draft.is_indexable}
                  onChange={(event) =>
                    setDraft((current) => ({ ...current, is_indexable: event.target.checked }))
                  }
                />
                اجازه نمایش این مقاله در نتایج جست‌وجو و sitemap
              </label>
            </div>
            <div className="super-blog-faq">
              <div className="super-blog-faq-head">
                <div>
                  <strong>پرسش و پاسخ مقاله</strong>
                  <small>پاسخ‌های کوتاه و دقیق برای خواننده و موتورهای پاسخ‌گو (AEO).</small>
                </div>
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() =>
                    setDraft((current) => ({ ...current, faq: [...current.faq, { question: "", answer: "" }] }))
                  }
                >
                  افزودن پرسش
                </Button>
              </div>
              {draft.faq.map((item, index) => (
                <div className="super-blog-faq-item" key={index}>
                  <label className="super-blog-field">
                    پرسش
                    <input
                      value={item.question}
                      maxLength={240}
                      onChange={(event) =>
                        setDraft((current) => ({
                          ...current,
                          faq: current.faq.map((faq, i) =>
                            i === index ? { ...faq, question: event.target.value } : faq
                          )
                        }))
                      }
                    />
                  </label>
                  <label className="super-blog-field">
                    پاسخ
                    <textarea
                      rows={2}
                      maxLength={2000}
                      value={item.answer}
                      onChange={(event) =>
                        setDraft((current) => ({
                          ...current,
                          faq: current.faq.map((faq, i) =>
                            i === index ? { ...faq, answer: event.target.value } : faq
                          )
                        }))
                      }
                    />
                  </label>
                  <button
                    type="button"
                    className="super-blog-delete"
                    onClick={() =>
                      setDraft((current) => ({
                        ...current,
                        faq: current.faq.filter((_, i) => i !== index)
                      }))
                    }
                  >
                    حذف پرسش
                  </button>
                </div>
              ))}
            </div>
          </details>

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
