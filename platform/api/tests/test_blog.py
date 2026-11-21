from __future__ import annotations

import unittest
from types import SimpleNamespace

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import BlogPost
from app.routers.blog import (
    BlogPostCreate,
    create_post,
    get_public_post,
    list_public_posts,
)


class TestBlogRoutes(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(bind=self.engine, tables=[BlogPost.__table__])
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
            BlogPostCreate(title="راهنمای فروش بهتر", content="متن مطلب", status="published"),
            db=self.db,
            _auth=self.auth,
        )
        self.assertEqual(post.slug, "راهنمای-فروش-بهتر")
        self.assertEqual(post.status, "published")
        self.assertIsNotNone(post.published_at)

        with self.assertRaises(HTTPException) as raised:
            create_post(
                BlogPostCreate(title="بدون متن", status="published"),
                db=self.db,
                _auth=self.auth,
            )
        self.assertEqual(raised.exception.status_code, 422)


if __name__ == "__main__":
    unittest.main()
