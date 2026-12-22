from __future__ import annotations

import unittest
from types import SimpleNamespace

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import BlogAuthorProfile, BlogPost
from app.routers.blog import (
    BlogAuthorProfileIn,
    BlogPostCreate,
    BlogPostPublicOut,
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

        # Called directly, so FastAPI never resolves the Query() defaults to ints.
        posts = list_public_posts(db=self.db, limit=100, offset=0)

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
        # create_post answers through response_model=BlogPostOut, so it hands back the
        # serialized payload — what the admin editor reads — not the ORM row.
        self.assertEqual(post["slug"], "راهنمای-فروش-بهتر")
        self.assertEqual(post["status"], "published")
        self.assertIsNotNone(post["published_at"])
        self.assertEqual(post["seo_description"], "توضیحات جست‌وجو")
        self.assertEqual(post["faq"], [{"question": "چطور؟", "answer": "این‌طور."}])
        self.assertEqual(self.db.query(BlogPost).count(), 1)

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


if __name__ == "__main__":
    unittest.main()