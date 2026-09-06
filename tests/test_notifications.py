from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone as datetime_timezone
from threading import Event
from unittest import skipUnless
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError, close_old_connections, connection, connections
from django.http import HttpResponse
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import include, path
from django.utils import timezone, translation
from post_office.models import Email, STATUS

from reviews import notifications
from reviews.models import Review, ReviewSubmissionReceipt
from tests.test_models_and_forms import review_data

# Exercise real reverse() against the host Admin URL contract.
urlpatterns = [
    path(
        "admin/",
        include(
            (
                [
                    path(
                        "reviews/review/<int:object_id>/change/",
                        lambda request, object_id: HttpResponse(),
                        name="reviews_review_change",
                    ),
                ],
                "site_admin",
            ),
            namespace="site_admin",
        ),
    )
]
urlpatterns += [
    path(
        "",
        include(
            (
                [
                    path("privacy/", lambda request: HttpResponse(), name="privacy"),
                    path("contact/", lambda request: HttpResponse(), name="contact"),
                ],
                "site_public",
            ),
            namespace="site_public",
        ),
    )
]

NOTIFICATION_SETTINGS = {
    "ROOT_URLCONF": __name__,
    "REVIEWS_SENDER_EMAIL": "sender@example.com",
    "REVIEWS_OWNER_EMAIL": "owner@example.com",
    "REVIEWS_ADMIN_HOST": "admin.example.test",
}


@override_settings(**NOTIFICATION_SETTINGS)
class NotificationTests(TestCase):
    def setUp(self):
        self.review = Review.objects.create(
            **review_data(
                display_name="Élodie & {{ name }}",
                car_description="Golf {% invalid %} & Co",
                text="Merci {{ value }}\n{% invalid %}\nA & B",
                submitted_at=datetime(2026, 7, 1, 22, 30, tzinfo=datetime_timezone.utc),
            )
        )
        self.owner = get_user_model().objects.create_user(
            username="owner", is_staff=True, is_superuser=True
        )

        self.owner.is_verified = lambda: True

    def retry(self):
        return notifications.retry_owner_notification(self.review.pk, actor=self.owner)

    def test_literal_dutch_message_in_every_request_language(self):
        for language in ("nl", "fr", "en"):
            review = Review.objects.create(
                **review_data(
                    display_name=self.review.display_name,
                    car_description=self.review.car_description,
                    text=self.review.text,
                    submitted_at=self.review.submitted_at,
                )
            )

            def dispatch(email, **kwargs):
                self.assertEqual(kwargs, {"commit": False})
                self.assertEqual(
                    Review.objects.get(pk=review.pk).notification_email_id, email.pk
                )
                self.assertEqual(Email.objects.get(pk=email.pk).message, email.message)
                return STATUS.sent

            with (
                translation.override(language),
                patch.object(Email, "dispatch", autospec=True, side_effect=dispatch),
            ):
                result = notifications.send_owner_notification(review.pk)
                self.assertEqual(translation.get_language(), language)
            self.assertEqual(result.status, "sent")
            review.refresh_from_db()
            email = review.notification_email
            self.assertEqual(email.subject, "Nieuwe review wacht op goedkeuring")
            self.assertEqual(email.to, ["owner@example.com"])
            self.assertEqual(email.from_email, "sender@example.com")
            self.assertEqual(email.backend_alias, "transactional")
            self.assertFalse(email.headers)
            self.assertIn(f"Naam: {review.display_name}", email.message)
            self.assertIn(f"Auto: {review.car_description}", email.message)
            self.assertIn(f"Review:\n{review.text}\n", email.message)
            self.assertIn("Beoordeling: 5/5", email.message)
            self.assertIn("Ingediend op: 02/07/2026 00:30", email.message)
            self.assertIn(
                f"https://admin.example.test/admin/reviews/review/{review.pk}/change/",
                email.message,
            )
            self.assertEqual(review.status, "pending")

    def test_anonymous_and_actual_captured_delivery(self):
        review = Review.objects.create(**review_data())
        captured = []

        class CapturedMessage:
            def send(self):
                captured.append(
                    Email.objects.get(review_notification=review).message
                )

        with patch.object(Email, "email_message", return_value=CapturedMessage()):
            self.assertEqual(
                notifications.send_owner_notification(review.pk).status, "sent"
            )
        self.assertIn("Naam: Anoniem", captured[0])

    def test_preparation_failure_rolls_back_email_and_can_retry(self):
        for target in ("mail.create", "_update"):
            with patch(
                f"reviews.notifications.{target}",
                side_effect=DatabaseError("private payload"),
            ):
                with self.assertLogs(notifications.logger, level="WARNING") as logs:
                    result = notifications.send_owner_notification(self.review.pk)
            self.assertEqual(result.error, "preparation")
            self.assertNotIn("private payload", str(logs.output))
            self.assertFalse(Email.objects.exists())
        with patch.object(Email, "dispatch", return_value=STATUS.sent):
            self.assertEqual(self.retry().status, "sent")
        self.assertEqual(Email.objects.count(), 1)

    def test_retry_after_queued_email_fails_uses_authoritative_email_status(self):
        with patch.object(Email, "dispatch", return_value=STATUS.queued):
            self.assertEqual(
                notifications.send_owner_notification(self.review.pk).status, "queued"
            )
        self.review.refresh_from_db()
        email_id = self.review.notification_email_id
        # A queue worker updates the email without updating the review snapshot.
        Email.objects.filter(pk=email_id).update(status=STATUS.failed)
        with patch.object(Email, "dispatch", return_value=STATUS.sent) as dispatch:
            self.assertEqual(self.retry().status, "sent")
            self.assertEqual(self.retry().status, "sent")
        dispatch.assert_called_once()
        self.review.refresh_from_db()
        self.assertEqual(self.review.notification_email_id, email_id)
        self.assertEqual(self.review.notification_status, "sent")
        self.assertEqual(Email.objects.count(), 1)

    def test_known_failure_retry_reuses_email(self):
        with patch.object(Email, "dispatch", return_value=STATUS.failed):
            self.assertEqual(
                notifications.send_owner_notification(self.review.pk).status, "failed"
            )
        self.review.refresh_from_db()
        email_id = self.review.notification_email_id
        self.assertEqual(
            notifications.effective_notification_status(self.review), "failed"
        )
        with patch.object(Email, "dispatch", return_value=STATUS.sent) as dispatch:
            self.assertEqual(self.retry().status, "sent")
            self.assertEqual(self.retry().status, "sent")
        dispatch.assert_called_once()
        self.review.refresh_from_db()
        self.assertEqual(self.review.notification_email_id, email_id)
        self.assertIsNone(self.review.notification_failed_at)
        self.assertEqual(self.review.notification_error_category, "")

    def test_uncertain_dispatch_needs_expired_claim_and_explicit_owner_retry(self):
        with patch.object(
            Email, "dispatch", side_effect=RuntimeError("private car token IP")
        ):
            with self.assertLogs(notifications.logger, level="WARNING") as logs:
                result = notifications.send_owner_notification(self.review.pk)
        self.assertEqual(result.status, "uncertain")
        self.assertNotIn("private car token IP", str(logs.output))
        with patch.object(Email, "dispatch", return_value=STATUS.sent) as dispatch:
            self.assertEqual(self.retry().status, "in_progress")
            Review.objects.filter(pk=self.review.pk).update(
                notification_claimed_at=timezone.now() - timedelta(minutes=15)
            )
            self.assertEqual(
                notifications.send_owner_notification(self.review.pk).status,
                "uncertain",
            )
            dispatch.assert_not_called()
            self.assertEqual(self.retry().status, "sent")
        self.assertEqual(Email.objects.count(), 1)

    def test_sent_email_reconciles_after_review_status_write_failure(self):
        with (
            patch.object(Email, "dispatch", return_value=STATUS.sent),
            patch.object(
                notifications, "_reconcile", side_effect=DatabaseError("private")
            ),
        ):
            self.assertEqual(
                notifications.send_owner_notification(self.review.pk).error,
                "reconciliation",
            )
        self.review.refresh_from_db()
        self.assertEqual(
            notifications.effective_notification_status(self.review), "sent"
        )
        with patch.object(Email, "dispatch") as dispatch:
            self.assertEqual(self.retry().status, "sent")
        dispatch.assert_not_called()
        self.review.refresh_from_db()
        self.assertIsNone(self.review.notification_claimed_at)
        self.assertIsNotNone(self.review.notification_sent_at)

    def test_email_status_save_failure_is_uncertain_without_automatic_resend(self):
        original = Email.save

        def save(email, *args, **kwargs):
            if kwargs.get("update_fields") == ["status"]:
                raise DatabaseError("private")
            return original(email, *args, **kwargs)

        with (
            patch.object(Email, "dispatch", return_value=STATUS.sent),
            patch.object(Email, "save", autospec=True, side_effect=save),
        ):
            self.assertEqual(
                notifications.send_owner_notification(self.review.pk).status,
                "uncertain",
            )
        self.assertIsNone(Email.objects.get().status)
        Review.objects.filter(pk=self.review.pk).update(
            notification_claimed_at=timezone.now() - timedelta(minutes=16)
        )
        with patch.object(Email, "dispatch") as dispatch:
            self.assertEqual(
                notifications.send_owner_notification(self.review.pk).status,
                "uncertain",
            )
        dispatch.assert_not_called()

    def test_queued_reconciliation_missing_sent_email_and_deleted_review(self):
        for status in (STATUS.queued, STATUS.requeued):
            with patch.object(Email, "dispatch", return_value=status):
                notifications.send_owner_notification(self.review.pk)
            with patch.object(Email, "dispatch") as dispatch:
                self.assertEqual(self.retry().status, "queued")
            dispatch.assert_not_called()
        self.review.refresh_from_db()
        self.review.notification_email.delete()
        Review.objects.filter(pk=self.review.pk).update(notification_status="sent")
        with patch.object(Email, "dispatch") as dispatch:
            self.assertEqual(self.retry().status, "sent")
            self.review.delete()
            self.assertEqual(
                notifications.send_owner_notification(999999).status, "missing"
            )
        dispatch.assert_not_called()
        self.assertFalse(Email.objects.exists())

    def test_stale_preparation_claim_without_email_is_recoverable(self):
        Review.objects.filter(pk=self.review.pk).update(
            notification_claimed_at=timezone.now() - timedelta(minutes=16)
        )
        with patch.object(notifications.mail, "create", side_effect=DatabaseError):
            self.assertEqual(self.retry().status, "failed")
        self.review.refresh_from_db()
        self.assertEqual(self.review.notification_error_category, "preparation")
        self.assertIsNone(self.review.notification_claimed_at)
        with patch.object(Email, "dispatch", return_value=STATUS.sent):
            self.assertEqual(self.retry().status, "sent")

    def test_retry_rechecks_owner_authorization(self):
        from django.contrib.auth.models import AnonymousUser

        for actor in (
            AnonymousUser(),
            get_user_model().objects.create_user(
                username="unrelated", is_active=True, is_staff=True
            ),
            get_user_model()(is_active=False, is_staff=True, is_superuser=True),
        ):
            with self.assertRaises(PermissionDenied):
                notifications.retry_owner_notification(self.review.pk, actor=actor)
        self.assertFalse(Email.objects.exists())

    def test_content_lifecycle_writes_and_replay_never_dispatch(self):
        from tests.test_services import accept, decision

        protection = decision()
        with patch.object(Email, "dispatch", return_value=STATUS.sent) as dispatch:
            self.assertTrue(accept(protection).accepted)
            self.assertTrue(accept(protection).replay)
            Review.objects.filter(pk=self.review.pk).update(
                status="approved", owner_reply="Bedankt!"
            )
            self.review.refresh_from_db()
            self.review.status = "unpublished"
            self.review.save(update_fields=["status"])
        dispatch.assert_called_once()
        self.assertEqual(ReviewSubmissionReceipt.objects.count(), 1)

    def test_notification_status_updates_preserve_moderation_and_reply(self):
        def dispatch(**kwargs):
            Review.objects.filter(pk=self.review.pk).update(
                status="approved", owner_reply="Bedankt!"
            )
            return STATUS.sent

        with patch.object(Email, "dispatch", side_effect=dispatch):
            notifications.send_owner_notification(self.review.pk)
        self.review.refresh_from_db()
        self.assertEqual(self.review.status, "approved")
        self.assertEqual(self.review.owner_reply, "Bedankt!")

    def test_acceptance_stays_successful_if_delivery_and_failure_persistence_fail(self):
        from tests.test_services import accept

        with (
            patch.object(Email, "dispatch", side_effect=RuntimeError("private")),
            patch.object(
                notifications, "_failure", side_effect=DatabaseError("private")
            ),
        ):
            self.assertTrue(accept().accepted)
        self.assertEqual(ReviewSubmissionReceipt.objects.count(), 1)


@skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL row locks")
@override_settings(**NOTIFICATION_SETTINGS)
class RetryConcurrencyTests(TransactionTestCase):
    def test_competing_retries_have_one_email_and_dispatch_outside_transaction(self):
        review = Review.objects.create(**review_data())
        owner = get_user_model().objects.create_user(
            username="owner", is_staff=True, is_superuser=True
        )
        entered, release = Event(), Event()

        def dispatch(email, **kwargs):
            self.assertFalse(connection.in_atomic_block)
            self.assertEqual(
                Review.objects.get(pk=review.pk).notification_email_id, email.pk
            )
            entered.set()
            self.assertTrue(release.wait(timeout=10))
            return STATUS.sent

        def retry():
            close_old_connections()
            try:
                owner.is_verified = lambda: True
                return notifications.retry_owner_notification(review.pk, actor=owner)
            finally:
                connections.close_all()

        with patch.object(
            Email, "dispatch", autospec=True, side_effect=dispatch
        ) as send:
            with ThreadPoolExecutor(max_workers=2) as pool:
                first = pool.submit(retry)
                try:
                    self.assertTrue(entered.wait(timeout=10))
                    second = pool.submit(retry)
                    self.assertEqual(second.result(timeout=10).status, "in_progress")
                finally:
                    release.set()
                self.assertEqual(first.result(timeout=10).status, "sent")
        send.assert_called_once()
        self.assertEqual(Email.objects.count(), 1)
        self.assertEqual(Review.objects.count(), 1)
