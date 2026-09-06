from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

from django.test import TestCase
from django.utils import timezone, translation

from reviews import selectors
from reviews.models import Review
from reviews.rendering import PUBLIC_FIELDS, REPLY_FIELDS
from tests.test_models_and_forms import review_data


def public_review(**kwargs):
    return Review.objects.create(**review_data(status="approved", **kwargs))


class PublicSelectorsTests(TestCase):
    def test_homepage_latest_ten_public_only_with_one_bounded_query(self):
        now = timezone.now()
        rows = []
        for count in range(13):
            with self.assertNumQueries(1):
                result = selectors.homepage_reviews()
            self.assertEqual(
                [row["public_id"] for row in result],
                [row.public_id for row in reversed(rows[-10:])],
            )
            for row in result:
                self.assertEqual(set(row), set(PUBLIC_FIELDS))
            rows.append(public_review(submitted_at=now, owner_reply="PRIVATE REPLY"))
        for status in ("pending", "rejected", "unpublished"):
            Review.objects.create(**review_data(status=status))
        older = public_review(submitted_at=now - timedelta(days=1))
        with self.assertNumQueries(1):
            result = selectors.homepage_reviews()
        self.assertEqual(len(result), 10)
        self.assertEqual(result[0]["public_id"], rows[-1].public_id)
        self.assertNotIn(older.public_id, [row["public_id"] for row in result])

    def test_public_allowlist_global_rounding_and_filter_independence(self):
        now = timezone.now()
        public_review(
            rating=4,
            text="Original <script> & 😀",
            owner_reply="Merci!",
            reply_published_at=now,
        )
        public_review(rating=5)
        for status in ("pending", "rejected", "unpublished"):
            Review.objects.create(
                **review_data(status=status, rating=1, owner_reply="PRIVATE")
            )
        with self.assertNumQueries(3):
            statistics = selectors.global_statistics()
            page = selectors.review_page(stars=4)
        self.assertEqual(
            statistics,
            {
                "count": 2,
                "average": Decimal("4.5"),
                "stars": [True, True, True, True, True],
                "rating_breakdown": [
                    {"rating": 5, "count": 1, "percentage": 100},
                    {"rating": 4, "count": 1, "percentage": 100},
                    {"rating": 3, "count": 0, "percentage": 0},
                    {"rating": 2, "count": 0, "percentage": 0},
                    {"rating": 1, "count": 0, "percentage": 0},
                ],
            },
        )
        self.assertEqual(page.paginator.count, 1)
        self.assertEqual(set(page[0]), set(PUBLIC_FIELDS + REPLY_FIELDS))
        self.assertEqual(page[0]["owner_reply"], "Merci!")
        self.assertEqual(selectors.global_statistics(), statistics)
        for lang, anonymous in [
            ("nl", "Anoniem"),
            ("fr", "Anonyme"),
            ("en", "Anonymous"),
        ]:
            with translation.override(lang):
                self.assertEqual(
                    selectors.review_page(stars=4)[0]["display_name"], anonymous
                )
                self.assertEqual(
                    selectors.review_page(stars=4)[0]["text"], "Original <script> & 😀"
                )

    def test_half_up_and_empty_states(self):
        for rating in [4] * 19 + [5]:
            public_review(rating=rating)
        self.assertEqual(selectors.global_statistics()["average"], Decimal("4.1"))
        page = selectors.review_page(stars=1, page=999)
        self.assertEqual((page.number, page.paginator.count, list(page)), (1, 0, []))
        Review.objects.all().delete()
        self.assertEqual(
            selectors.global_statistics(),
            {
                "count": 0,
                "average": None,
                "stars": [False, False, False, False, False],
                "rating_breakdown": [
                    {"rating": 5, "count": 0, "percentage": 0},
                    {"rating": 4, "count": 0, "percentage": 0},
                    {"rating": 3, "count": 0, "percentage": 0},
                    {"rating": 2, "count": 0, "percentage": 0},
                    {"rating": 1, "count": 0, "percentage": 0},
                ],
            },
        )

    def test_page_boundaries_and_tied_submission_order_with_bounded_queries(self):
        now = timezone.now()
        rows = []
        for count in range(1, 62):
            rows.append(public_review(submitted_at=now))
            if count in (30, 31, 60, 61):
                with self.assertNumQueries(2):
                    first = selectors.review_page()
                last = selectors.review_page(page=1000)
                self.assertEqual(len(first), 30)
                self.assertEqual(first[0]["public_id"], rows[-1].public_id)
                self.assertEqual(last.number, (count + 29) // 30)
                self.assertEqual(len(last), count % 30 or 30)
                self.assertEqual(last[-1]["public_id"], rows[0].public_id)

    def test_target_tracks_newer_rows_ties_deletions_and_visibility(self):
        now = timezone.now()
        target = public_review(submitted_at=now)
        for _ in range(30):
            public_review(submitted_at=now)
        self.assertEqual(
            selectors.target_page(str(target.public_id)), (target.public_id, 2)
        )
        Review.objects.exclude(pk=target.pk).first().delete()
        self.assertEqual(
            selectors.target_page(str(target.public_id)), (target.public_id, 1)
        )
        public_review(submitted_at=now + timedelta(seconds=1))
        self.assertEqual(selectors.target_page(str(target.public_id))[1], 2)
        Review.objects.filter(pk=target.pk).update(status="unpublished")
        for value in (str(target.public_id), str(uuid4()), "bad", None):
            self.assertIsNone(selectors.target_page(value))

    def test_target_rechecks_disappearance(self):
        target = public_review()
        # Recheck uses approved scope as well as the initial lookup.
        with patch("django.db.models.query.QuerySet.exists", return_value=False):
            self.assertIsNone(selectors.target_page(str(target.public_id)))
