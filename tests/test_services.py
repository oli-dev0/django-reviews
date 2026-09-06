from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest import skipUnless
from unittest.mock import patch

from django.db import DatabaseError, close_old_connections, connection, connections
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from post_office.models import Email, STATUS

from reviews import abuse, services
from reviews.models import (
    Review,
    ReviewSubmissionQuota,
    ReviewSubmissionReceipt,
)


def decision(language="fr"):
    token = abuse.create_form_token(
        language, now=(timezone.now() - timedelta(seconds=10)).timestamp()
    )
    return abuse.ProtectionDecision(
        abuse.Outcome.ALLOWED, abuse.read_signed_attempt(token)
    )


def accept(protection=None, ip_hash="a" * 64, **content):
    return services.accept_review(
        protection=protection or decision(),
        ip_hash=ip_hash,
        content={
            "rating": 1,
            "display_name": " Marie ",
            "car_description": " Golf ",
            "text": " Bien\r\nMerci! ",
            **content,
        },
    )


class AcceptanceTests(TestCase):
    def setUp(self):
        self.send = patch.object(
            services.notifications, "send_owner_notification"
        ).start()
        self.addCleanup(patch.stopall)

    def test_pending_exact_signed_evidence_and_allowlisted_content(self):
        protection = decision()
        with patch(
            "reviews.constants.publication_notice",
            side_effect=AssertionError,
        ):
            result = accept(protection, status="approved", owner_reply="forged")
        self.assertTrue(result.accepted)
        review = Review.objects.get()
        self.assertEqual(review.status, "pending")
        self.assertEqual(review.owner_reply, "")
        self.assertEqual(review.display_name, "Marie")
        self.assertEqual(review.text, "Bien\nMerci!")
        self.assertEqual(review.submission_language, "fr")
        self.assertEqual(
            review.publication_notice_snapshot, protection.attempt.snapshot
        )
        self.assertEqual(review.publication_notice_version, protection.attempt.version)
        receipt = ReviewSubmissionReceipt.objects.get()
        self.assertEqual(receipt.accepted_at, review.publication_agreed_at)
        self.assertEqual(receipt.expires_at.timestamp(), protection.attempt.expires_at)
        self.send.assert_called_once_with(review.pk)

    def test_replays_after_response_loss_deletion_and_expiry(self):
        protection = decision()
        self.assertTrue(accept(protection).accepted)
        self.assertTrue(accept(protection, rating=0).replay)
        Review.objects.get().delete()
        with patch.object(
            services.timezone, "now", return_value=timezone.now() + timedelta(days=2)
        ):
            result = accept(protection)
        self.assertTrue(result.accepted)
        self.assertTrue(result.replay)
        self.assertEqual(ReviewSubmissionReceipt.objects.get().review_id, None)
        self.assertFalse(Review.objects.exists())
        self.assertEqual(ReviewSubmissionQuota.objects.get().accepted_count, 1)
        self.send.assert_called_once()

    def test_fresh_nonce_identical_content_is_separate(self):
        self.assertTrue(accept().accepted)
        self.assertTrue(accept().accepted)
        self.assertEqual(Review.objects.count(), 2)
        self.assertEqual(self.send.call_count, 2)

    @override_settings(REVIEWS_IP_LIMIT=1)
    def test_limit_and_validation_do_not_create_content_or_send(self):
        self.assertEqual(accept(rating=0).outcome, "invalid")
        self.assertEqual(accept(text="\x00").outcome, "invalid")
        self.assertTrue(accept().accepted)
        self.assertEqual(accept().outcome, "rate_limited")
        self.assertEqual(Review.objects.count(), 1)
        self.assertEqual(ReviewSubmissionReceipt.objects.count(), 1)
        self.assertEqual(ReviewSubmissionQuota.objects.get().accepted_count, 1)
        self.send.assert_called_once()

    def test_only_allowed_unexpired_signed_attempts_can_be_accepted(self):
        allowed = decision()
        for outcome in abuse.Outcome:
            if outcome == abuse.Outcome.ALLOWED:
                continue
            protection = abuse.ProtectionDecision(outcome, allowed.attempt)
            self.assertEqual(accept(protection).outcome, "invalid")
        with patch.object(
            services.timezone, "now", return_value=timezone.now() + timedelta(days=2)
        ):
            self.assertEqual(accept(allowed).outcome, "invalid")
        self.assertFalse(Review.objects.exists())
        self.send.assert_not_called()

    def test_acceptance_failure_rolls_back_every_write(self):
        for target in (
            "Review.objects.create",
            "ReviewSubmissionReceipt.objects.create",
        ):
            with patch(
                f"reviews.services.{target}",
                side_effect=DatabaseError("private payload"),
            ):
                with self.assertLogs(services.logger, level="WARNING") as logs:
                    self.assertEqual(accept().outcome, "unavailable")
            self.assertNotIn("private payload", str(logs.output))
            self.assertFalse(Review.objects.exists())
            self.assertFalse(ReviewSubmissionReceipt.objects.exists())
            self.assertFalse(ReviewSubmissionQuota.objects.exists())
        self.send.assert_not_called()

    def test_post_acceptance_failure_cannot_change_success(self):
        self.send.side_effect = DatabaseError("private payload")
        with self.assertLogs(services.logger, level="WARNING") as logs:
            self.assertTrue(accept().accepted)
        self.assertNotIn("private payload", str(logs.output))
        self.assertEqual(Review.objects.get().status, "pending")
        self.assertEqual(ReviewSubmissionQuota.objects.get().accepted_count, 1)


@skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL row locks")
@override_settings(
    ROOT_URLCONF="tests.test_notifications",
    REVIEWS_SENDER_EMAIL="sender@example.com",
    REVIEWS_OWNER_EMAIL="owner@example.com",
    REVIEWS_ADMIN_HOST="admin.example.test",
)
class AcceptanceConcurrencyTests(TransactionTestCase):
    def race(self, jobs):
        barrier = Barrier(len(jobs))

        def run(job):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                return accept(*job)
            finally:
                connections.close_all()

        def dispatch(email, **kwargs):
            self.assertFalse(connection.in_atomic_block)
            self.assertTrue(
                ReviewSubmissionReceipt.objects.filter(
                    review__notification_email=email
                ).exists()
            )
            return STATUS.sent

        with patch.object(
            Email, "dispatch", autospec=True, side_effect=dispatch
        ) as send:
            with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
                results = list(pool.map(run, jobs))
        return results, send.call_count

    def test_same_nonce_same_and_different_ips_accepts_once(self):
        for different_ips in (False, True):
            with self.subTest(different_ips=different_ips):
                protection = decision()
                results, sends = self.race(
                    [
                        (protection, "a" * 64),
                        (protection, ("b" if different_ips else "a") * 64),
                    ]
                )
                self.assertTrue(all(result.accepted for result in results))
                self.assertEqual(sum(result.replay for result in results), 1)
                self.assertEqual(sends, 1)
        self.assertEqual(Review.objects.count(), 2)
        self.assertEqual(ReviewSubmissionReceipt.objects.count(), 2)
        self.assertEqual(Email.objects.count(), 2)
        self.assertEqual(
            sum(ReviewSubmissionQuota.objects.values_list("accepted_count", flat=True)),
            2,
        )

    @override_settings(REVIEWS_IP_LIMIT=1)
    def test_competing_fresh_nonces_cannot_exceed_accepted_limit(self):
        results, sends = self.race([(decision(), "a" * 64), (decision(), "a" * 64)])
        self.assertEqual(
            sorted(result.outcome for result in results), ["accepted", "rate_limited"]
        )
        self.assertEqual(Review.objects.count(), 1)
        self.assertEqual(ReviewSubmissionReceipt.objects.count(), 1)
        self.assertEqual(ReviewSubmissionQuota.objects.get().accepted_count, 1)
        self.assertEqual(Email.objects.count(), 1)
        self.assertEqual(sends, 1)

    def test_unique_nonce_collision_rolls_back_losing_review_and_reservation(self):
        protection = decision()
        barrier = Barrier(2)
        original_create = Review.objects.create

        def create(**kwargs):
            review = original_create(**kwargs)
            barrier.wait(timeout=10)
            return review

        with patch.object(Review.objects, "create", side_effect=create):
            results, sends = self.race([(protection, "a" * 64), (protection, "b" * 64)])
        self.assertTrue(all(result.accepted for result in results))
        self.assertEqual(sum(result.replay for result in results), 1)
        self.assertEqual(Review.objects.count(), 1)
        self.assertEqual(ReviewSubmissionReceipt.objects.count(), 1)
        self.assertEqual(Email.objects.count(), 1)
        self.assertEqual(
            sum(ReviewSubmissionQuota.objects.values_list("accepted_count", flat=True)),
            1,
        )
        self.assertEqual(sends, 1)


def verified_owner():
    from django.contrib.auth import get_user_model

    owner = get_user_model().objects.create_user(
        username="lifecycle-owner", is_staff=True, is_superuser=True
    )
    owner.is_verified = lambda: True
    return owner


class OwnerLifecycleTests(TestCase):
    def setUp(self):
        from tests.test_models_and_forms import review_data

        self.owner = verified_owner()
        self.review = Review.objects.create(**review_data(rating=1))

    def test_reply_dates_private_public_edit_unchanged_remove_readd(self):
        pk = self.review.pk
        original = {
            key: getattr(self.review, key)
            for key in ("submitted_at", "text", "rating", "publication_notice_snapshot")
        }
        services.save_reply(pk, actor=self.owner, text=" Privé\r\nantwoord ")
        self.review.refresh_from_db()
        self.assertIsNone(self.review.reply_published_at)
        services.moderate_review(pk, actor=self.owner, action="approve")
        self.review.refresh_from_db()
        published = self.review.reply_published_at
        self.assertIsNotNone(published)
        services.save_reply(pk, actor=self.owner, text="Privé\nantwoord")
        self.review.refresh_from_db()
        self.assertIsNone(self.review.reply_updated_at)
        services.moderate_review(pk, actor=self.owner, action="unpublish")
        services.moderate_review(pk, actor=self.owner, action="approve")
        self.review.refresh_from_db()
        self.assertEqual(self.review.reply_published_at, published)
        services.save_reply(pk, actor=self.owner, text="Nieuw antwoord")
        self.review.refresh_from_db()
        self.assertIsNotNone(self.review.reply_updated_at)
        from django.core.exceptions import ValidationError

        with self.assertRaises(ValidationError):
            services.save_reply(pk, actor=self.owner, text=" ")
        services.remove_reply(pk, actor=self.owner)
        self.review.refresh_from_db()
        self.assertEqual(self.review.owner_reply, "")
        self.assertIsNone(self.review.reply_updated_at)
        self.assertIsNone(self.review.reply_published_at)
        services.save_reply(pk, actor=self.owner, text="Weer nieuw")
        self.review.refresh_from_db()
        self.assertGreater(self.review.reply_published_at, published)
        self.assertEqual({key: getattr(self.review, key) for key in original}, original)

    def test_services_require_verified_owner_and_validate_transitions(self):
        from django.core.exceptions import PermissionDenied, ValidationError

        self.owner.is_verified = lambda: False
        for operation in (
            lambda: services.moderate_review(
                self.review.pk, actor=self.owner, action="approve"
            ),
            lambda: services.save_reply(self.review.pk, actor=self.owner, text="text"),
            lambda: services.remove_reply(self.review.pk, actor=self.owner),
            lambda: services.delete_reviews([self.review.pk], actor=self.owner),
            lambda: services.notifications.retry_owner_notification(
                self.review.pk, actor=self.owner
            ),
        ):
            with self.assertRaises(PermissionDenied):
                operation()
        self.owner.is_verified = lambda: True
        for action in ("reconsider", "unpublish", "invalid"):
            with self.assertRaises(ValidationError):
                services.moderate_review(
                    self.review.pk, actor=self.owner, action=action
                )
        for text in ("😀" * 1001, "\x00"):
            with self.assertRaises(ValidationError):
                services.save_reply(self.review.pk, actor=self.owner, text=text)

    def test_bulk_cleanup_and_receipt_lifetime(self):
        from post_office.models import Log
        from tests.test_models_and_forms import review_data

        now = timezone.now()
        ids = []
        for i, expiry in enumerate(
            (now + timedelta(hours=1), now - timedelta(seconds=1))
        ):
            review = self.review if i == 0 else Review.objects.create(**review_data())
            email = Email.objects.create(
                from_email="sender@example.com", message="private", status=STATUS.sent
            )
            Log.objects.create(email=email, status=STATUS.sent, message="private")
            Review.objects.filter(pk=review.pk).update(
                notification_email=email, owner_reply="private"
            )
            ReviewSubmissionReceipt.objects.create(
                review=review, nonce_hash=str(i) * 64, expires_at=expiry
            )
            ids.append(review.pk)
        services.delete_reviews(ids, actor=self.owner)
        self.assertFalse(Review.objects.exists())
        self.assertFalse(Email.objects.exists())
        self.assertFalse(Log.objects.exists())
        receipt = ReviewSubmissionReceipt.objects.get()
        self.assertIsNone(receipt.review_id)
        self.assertEqual(receipt.expires_at, now + timedelta(hours=1))

    def test_stale_claim_blocks_entire_bulk_deletion(self):
        from django.core.exceptions import ValidationError
        from tests.test_models_and_forms import review_data

        other = Review.objects.create(**review_data())
        Review.objects.filter(pk=other.pk).update(
            notification_claimed_at=timezone.now() - timedelta(days=1)
        )
        with self.assertRaises(ValidationError):
            services.delete_reviews([self.review.pk, other.pk], actor=self.owner)
        self.assertEqual(Review.objects.count(), 2)


@skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL row locks")
class OwnerConcurrencyTests(TransactionTestCase):
    def setUp(self):
        from tests.test_models_and_forms import review_data

        self.owner = verified_owner()
        self.review = Review.objects.create(**review_data())

    def run_job(self, job):
        close_old_connections()
        try:
            return job()
        finally:
            connections.close_all()

    def test_competing_reply_approval_and_notification_update_preserve_fields(self):
        barrier = Barrier(3)

        def moderate():
            barrier.wait(timeout=10)
            services.moderate_review(self.review.pk, actor=self.owner, action="approve")

        def reply():
            barrier.wait(timeout=10)
            services.save_reply(self.review.pk, actor=self.owner, text="Antwoord")

        def notify():
            barrier.wait(timeout=10)
            Review.objects.filter(pk=self.review.pk).update(notification_status="sent")

        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(self.run_job, (moderate, reply, notify)))
        self.review.refresh_from_db()
        self.assertEqual(self.review.status, "approved")
        self.assertEqual(self.review.owner_reply, "Antwoord")
        self.assertIsNotNone(self.review.reply_published_at)
        self.assertEqual(self.review.notification_status, "sent")

    @override_settings(
        REVIEWS_SENDER_EMAIL="sender@example.com",
        REVIEWS_OWNER_EMAIL="owner@example.com",
    )
    def test_active_dispatch_blocks_deletion_then_cleanup_cannot_recreate_email(self):
        from threading import Event
        from django.core.exceptions import ValidationError

        entered, release = Event(), Event()

        def dispatch(email, **kwargs):
            entered.set()
            if not release.wait(timeout=10):
                raise RuntimeError("Timed out")
            return STATUS.sent

        with patch.object(Email, "dispatch", autospec=True, side_effect=dispatch):
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(
                    self.run_job,
                    lambda: services.notifications.send_owner_notification(
                        self.review.pk
                    ),
                )
                try:
                    self.assertTrue(entered.wait(timeout=10))
                    with self.assertRaises(ValidationError):
                        services.delete_reviews([self.review.pk], actor=self.owner)
                finally:
                    release.set()
                self.assertEqual(future.result(timeout=10).status, "sent")
        services.delete_reviews([self.review.pk], actor=self.owner)
        self.assertEqual(
            services.notifications.send_owner_notification(self.review.pk).status,
            "missing",
        )
        self.assertFalse(Review.objects.exists())
        self.assertFalse(Email.objects.exists())


class CounterParityTests(TestCase):
    def test_shared_javascript_fixtures_match_python(self):
        import json
        from pathlib import Path
        from reviews.validation import clean_review_text

        fixtures = json.loads(
            (Path(__file__).parent / "js/text-fixtures.json").read_text()
        )
        for fixture in fixtures:
            cleaned = clean_review_text(
                fixture["input"], max_length=1000, required=False
            )
            self.assertEqual(cleaned, fixture["cleaned"])
            self.assertEqual(len(cleaned), fixture["count"])
