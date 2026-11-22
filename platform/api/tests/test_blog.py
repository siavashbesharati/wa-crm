from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import BlogAuthorProfile, BlogPost
from app.routers.blog import (
    BlogAIDraft,
    BlogAIDraftRequest,
    BlogAuthorProfileIn,
    BlogPostCreate,
    BlogPostPublicOut,
    _ArticleHTMLParser,
    generate_blog_ai_draft,
    _parse_blog_ai_draft,
    _validate_public_http_url,
    create_post,
    get_public_cover_image,
    get_public_post,
    list_public_posts,
    update_admin_author,
)


class TestBlogRoutes(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(
            bind=self.engine,
            tables=[BlogPost.__table__, BlogAuthorProfile.__table__],
        )
        self.db = Session(self.engine)
        self.auth = SimpleNamespace(user=SimpleNamespace(id="admin"))

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_public_listing_only_returns_published_posts(self):
        published = BlogPost(
            title="مطلب عمومی",
            slug="public-post",
            content="متن",
            status="published",
        )
        draft = BlogPost(
            title="پیش‌نویس",
            slug="draft-post",
            content="متن",
            status="draft",
        )
        self.db.add_all([published, draft])
        self.db.commit()

        posts = list_public_posts(db=self.db)

        self.assertEqual([post.slug for post in posts], ["public-post"])

    def test_public_detail_hides_drafts(self):
        draft = BlogPost(title="پیش‌نویس", slug="draft-post", status="draft")
        self.db.add(draft)
        self.db.commit()

        with self.assertRaises(HTTPException) as raised:
            get_public_post("draft-post", db=self.db)

        self.assertEqual(raised.exception.status_code, 404)

    def test_create_generates_persian_slug_and_requires_content_to_publish(self):
        post = create_post(
            BlogPostCreate(
                title="راهنمای فروش بهتر",
                content="متن مطلب",
                status="published",
                seo_description="توضیحات جست‌وجو",
                faq=[{"question": "چطور؟", "answer": "این‌طور."}],
            ),
            db=self.db,
            _auth=self.auth,
        )
        self.assertEqual(post.slug, "راهنمای-فروش-بهتر")
        self.assertEqual(post.status, "published")
        self.assertIsNotNone(post.published_at)
        self.assertEqual(post.seo_description, "توضیحات جست‌وجو")
        self.assertEqual(post.faq, [{"question": "چطور؟", "answer": "این‌طور."}])

        with self.assertRaises(HTTPException) as raised:
            create_post(
                BlogPostCreate(title="بدون متن", status="published"),
                db=self.db,
                _auth=self.auth,
            )
        self.assertEqual(raised.exception.status_code, 422)

    def test_public_article_includes_author_and_seo_fields(self):
        profile = BlogAuthorProfile(
            id="main",
            name="نویسنده",
            bio="معرفی نویسنده",
            same_as=["https://example.com/profile"],
        )
        post = BlogPost(
            title="مقاله عمومی",
            slug="public-article",
            content="متن مقاله",
            status="published",
            seo_title="عنوان جست‌وجو",
            seo_description="توضیح جست‌وجو",
            faq=[{"question": "پرسش؟", "answer": "پاسخ."}],
            cover_image_data=b"image-bytes",
            cover_image_mime="image/png",
        )
        self.db.add_all([profile, post])
        self.db.commit()

        result = get_public_post("public-article", db=self.db)
        article = BlogPostPublicOut.model_validate(result)

        self.assertEqual(article.author.name, "نویسنده")
        self.assertEqual(article.seo_title, "عنوان جست‌وجو")
        self.assertEqual(article.faq[0].question, "پرسش؟")
        self.assertIn("/blog/image/public-article?", article.cover_image_url)
        image = get_public_cover_image("public-article", db=self.db)
        self.assertEqual(image.body, b"image-bytes")

    def test_super_admin_can_update_public_author_profile(self):
        result = update_admin_author(
            BlogAuthorProfileIn(
                name="سارا نویسنده",
                job_title="نویسنده",
                bio="درباره نویسنده",
                website="https://example.com",
                same_as=["https://example.com/social"],
            ),
            db=self.db,
            _auth=self.auth,
        )

        self.assertEqual(result["name"], "سارا نویسنده")
        self.assertEqual(result["same_as"], ["https://example.com/social"])

    def test_blog_ai_response_is_parsed_as_a_valid_draft(self):
        result = _parse_blog_ai_draft(
            """Here is the blog draft:
            ```json
            {"title":"راهنمای فروش","excerpt":"خلاصه","content":"متن مقاله",
            "seo_title":"عنوان سئو","seo_description":"توضیحات",
            "focus_keyword":"فروش","cover_image_alt":"تصویر فروش",
            "faq":[{"question":"چطور؟","answer":"با برنامه‌ریزی."}]}
            ```"""
        )

        self.assertIsInstance(result, BlogAIDraft)
        self.assertEqual(result.title, "راهنمای فروش")
        self.assertEqual(result.faq[0].question, "چطور؟")

    def test_blog_ai_response_accepts_json_embedded_in_explanation(self):
        result = _parse_blog_ai_draft(
            'Draft: {"title":"عنوان","content":"متن"} end'
        )

        self.assertEqual(result.title, "عنوان")
        self.assertEqual(result.content, "متن")

    def test_blog_ai_response_rejects_invalid_json(self):
        with self.assertRaises(HTTPException) as raised:
            _parse_blog_ai_draft("not json")

        self.assertEqual(raised.exception.status_code, 502)

    @patch("app.routers.blog.generate_llm_text")
    @patch("app.routers.blog.get_platform_ai_settings", return_value={"provider": "openai_compatible"})
    @patch("app.routers.blog._fetch_article_source", return_value=("Source title", "Description", "Article text"))
    @patch("app.routers.blog.socket.getaddrinfo")
    def test_blog_ai_endpoint_returns_all_generated_form_fields(
        self, getaddrinfo, _fetch_source, _ai_settings, generate_text
    ):
        getaddrinfo.return_value = [(2, 1, 6, "", ("93.184.216.34", 443))]
        generate_text.return_value = {
            "reply": (
                '{"title":"عنوان فارسی","excerpt":"خلاصه","content":"متن مستقل",'
                '"seo_title":"عنوان سئو","seo_description":"توضیحات سئو",'
                '"focus_keyword":"کلیدواژه","cover_image_alt":"توضیح تصویر",'
                '"faq":[{"question":"پرسش؟","answer":"پاسخ."}]}'
            )
        }

        result = generate_blog_ai_draft(
            BlogAIDraftRequest(url="https://article.example/source"),
            db=self.db,
            _auth=self.auth,
        )

        self.assertEqual(result.title, "عنوان فارسی")
        self.assertEqual(result.focus_keyword, "کلیدواژه")
        self.assertEqual(result.faq[0].answer, "پاسخ.")
        generate_text.assert_called_once()
        self.assertGreaterEqual(
            generate_text.call_args.args[0]["max_tokens"],
            6144,
        )

    def test_blog_source_extractor_ignores_scripts_and_navigation(self):
        parser = _ArticleHTMLParser()
        parser.feed(
            "<html><head><title>عنوان مقاله</title></head>"
            "<body><nav>منوی سایت</nav><main><p>متن مقاله</p>"
            "<script>دستور مخرب</script></main></body></html>"
        )

        self.assertEqual(parser.title, "عنوان مقاله")
        self.assertIn("متن مقاله", "".join(parser.parts))
        self.assertNotIn("منوی سایت", "".join(parser.parts))
        self.assertNotIn("دستور مخرب", "".join(parser.parts))

    def test_blog_source_url_rejects_local_and_non_http_destinations(self):
        for url in (
            "http://127.0.0.1/admin",
            "http://localhost/article",
            "file:///etc/passwd",
            "https://example.com:8443/article",
            "https://user:password@example.com/article",
        ):
            with self.subTest(url=url), self.assertRaises(HTTPException) as raised:
                _validate_public_http_url(url)
            self.assertEqual(raised.exception.status_code, 422)

    @patch("app.routers.blog.socket.getaddrinfo")
    def test_blog_source_url_rejects_private_dns_results(self, getaddrinfo):
        getaddrinfo.return_value = [
            (2, 1, 6, "", ("10.0.0.5", 443)),
        ]

        with self.assertRaises(HTTPException) as raised:
            _validate_public_http_url("https://article.example/")

        self.assertEqual(raised.exception.status_code, 422)


if __name__ == "__main__":
    unittest.main()
