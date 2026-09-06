from datetime import timedelta
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.test import SimpleTestCase, TestCase
from django.utils import timezone, translation
from post_office.models import Email

from reviews.constants import publication_notice
from reviews.models import (
    Review,
    ReviewSubmissionQuota,
    ReviewSubmissionReceipt,
)
from reviews.validation import TEXT_LIMITS, clean_review_text


def review_data(**overrides):
    notice = publication_notice("nl")
    data = {
        "rating": 5,
        "car_description": "Volkswagen Golf",
        "text": "Zeer tevreden!",
        "submission_language": "nl",
        "publication_notice_version": notice["version"],
        "publication_notice_snapshot": notice["snapshot"],
        "publication_agreed_at": timezone.now(),
    }
    data.update(overrides)
    return data


class ReviewCleaningTests(SimpleTestCase):
    def test_normalization_preserves_internal_wording_and_code_points(self):
        for original, expected in (
            ("\u2003 Café\r\nHeel  goed\rBedankt!\u00a0", "Café\nHeel  goed\nBedankt!"),
            (" e\u0301 👩\u200d🔧 😀 ", "e\u0301 👩\u200d🔧 😀"),
            ("\u001c\u0085 tekst\u202f", "tekst"),
        ):
            with self.subTest(original=original):
                self.assertEqual(
                    clean_review_text(original, max_length=len(expected)), expected
                )
                with self.assertRaises(ValidationError):
                    clean_review_text(original, max_length=len(expected) - 1)

    def test_required_optional_and_null_boundaries(self):
        for value in ("", " \u2003\r\n", None):
            self.assertEqual(
                clean_review_text(value, max_length=80, required=False), ""
            )
            with self.assertRaises(ValidationError):
                clean_review_text(value, max_length=100)
        for value in ("\x00", "ok\x00", "\x00 ok "):
            with self.assertRaises(ValidationError):
                clean_review_text(value, max_length=80, required=False)


class ReviewModelTests(TestCase):
    def test_defaults_and_cleaned_storage(self):
        review = Review.objects.create(
            **review_data(display_name="\u2003", text=" Goed\r\nwerk! ")
        )
        review.refresh_from_db()
        self.assertEqual(review.display_name, "")
        self.assertEqual(review.text, "Goed\nwerk!")
        self.assertEqual(review.status, "pending")
        self.assertEqual(review.notification_status, "pending")
        self.assertTrue(timezone.is_aware(review.submitted_at))
        self.assertTrue(timezone.is_aware(review.updated_at))
        self.assertNotIn(review.text, str(review))
        self.assertEqual(str(review), "Review Volkswagen Golf")

    def test_exact_field_limits_are_applied_after_cleaning_on_save(self):
        for field, limit in TEXT_LIMITS.items():
            with self.subTest(field=field):
                review = Review.objects.create(
                    **review_data(**{field: "\u2003" + "😀" * limit + "\r\n"})
                )
                self.assertEqual(getattr(review, field), "😀" * limit)
                with self.assertRaises(ValidationError):
                    Review.objects.create(**review_data(**{field: "😀" * (limit + 1)}))
                with self.assertRaises(ValidationError):
                    Review.objects.create(**review_data(**{field: "text\x00"}))
        for field in ("car_description", "text"):
            with self.assertRaises(ValidationError):
                Review.objects.create(**review_data(**{field: "\u2003\r\n"}))

    def test_choice_validation(self):
        for field, values in {
            "rating": (None, 0, 6),
            "status": ("", "public"),
            "submission_language": ("", "de", "NL"),
            "notification_status": ("unknown",),
            "notification_error_category": ("Exception: private content",),
        }.items():
            for value in values:
                with (
                    self.subTest(field=field, value=value),
                    self.assertRaises(ValidationError),
                ):
                    Review.objects.create(**review_data(**{field: value}))
        for rating in range(1, 6):
            for language in ("nl", "fr", "en"):
                Review.objects.create(
                    **review_data(rating=rating, submission_language=language)
                )

    def test_database_enforces_rating_and_status_without_model_validation(self):
        review = Review.objects.create(**review_data())
        table = connection.ops.quote_name(Review._meta.db_table)
        for column, value in (("rating", 0), ("rating", 6), ("status", "unknown")):
            with self.subTest(column=column, value=value):
                with self.assertRaises(IntegrityError), transaction.atomic():
                    with connection.cursor() as cursor:
                        cursor.execute(
                            f"UPDATE {table} SET {column} = %s WHERE id = %s",
                            [value, review.pk],
                        )

    def test_original_submission_and_evidence_cannot_be_rewritten(self):
        review = Review.objects.create(**review_data(display_name="Auteur"))
        changes = {
            "public_id": uuid4(),
            "rating": 1,
            "display_name": "Ander",
            "car_description": "Andere auto",
            "text": "Andere tekst",
            "submitted_at": review.submitted_at + timedelta(days=1),
            "submission_language": "fr",
            "publication_notice_version": "2",
            "publication_notice_snapshot": publication_notice("fr")["snapshot"],
            "publication_agreed_at": timezone.now() + timedelta(days=1),
        }
        for field, value in changes.items():
            with self.subTest(field=field):
                setattr(review, field, value)
                with self.assertRaises(ValidationError):
                    review.save()
                with self.assertRaises(ValidationError):
                    Review.objects.filter(pk=review.pk).update(**{field: value})
                with self.assertRaises(ValidationError):
                    Review.objects.bulk_update([review], [field])
                review.refresh_from_db()
        original = Review.objects.values().get(pk=review.pk)
        review.status = "approved"
        review.save(update_fields=["status", "updated_at"])
        Review.objects.filter(pk=review.pk).update(notification_status="queued")
        review.refresh_from_db()
        self.assertEqual(review.status, "approved")
        self.assertEqual(review.notification_status, "queued")
        for field in changes:
            self.assertEqual(getattr(review, field), original[field])

    def test_bulk_insert_validates_and_original_dates_require_timezone(self):
        with self.assertRaises(ValidationError):
            Review.objects.bulk_create([Review(**review_data(text=" "))])
        for field in ("submitted_at", "publication_agreed_at"):
            with self.assertRaises(ValidationError):
                Review.objects.create(
                    **review_data(**{field: timezone.now().replace(tzinfo=None)})
                )

    def test_notice_snapshot_requires_text_and_both_links(self):
        for snapshot in (
            "notice",
            {},
            {"text": "notice"},
            {"text": "notice", "privacy_url": "", "contact_url": "/nl/contact/"},
        ):
            with self.subTest(snapshot=snapshot), self.assertRaises(ValidationError):
                Review.objects.create(
                    **review_data(publication_notice_snapshot=snapshot)
                )
        old_snapshot = {
            "text": "Eerder getoonde melding",
            "privacy_url": "/nl/privacyverklaring/",
            "contact_url": "/nl/contact/",
        }
        review = Review.objects.create(
            **review_data(
                publication_notice_version="old",
                publication_notice_snapshot=old_snapshot,
            )
        )
        review.status = "approved"
        review.save(update_fields=["status"])
        review.refresh_from_db()
        self.assertEqual(review.publication_notice_snapshot, old_snapshot)

    def test_submission_order_has_pk_tie_breaker(self):
        now = timezone.now()
        first = Review.objects.create(**review_data(submitted_at=now))
        second = Review.objects.create(**review_data(submitted_at=now))
        older = Review.objects.create(
            **review_data(submitted_at=now - timedelta(days=1))
        )
        self.assertEqual(list(Review.objects.all()), [second, first, older])

    def test_email_deletion_preserves_review_and_review_deletion_detaches_receipt(self):
        email = Email.objects.create(subject="Test", from_email="owner@example.com")
        review = Review.objects.create(**review_data(notification_email=email))
        expiry = timezone.now() + timedelta(hours=1)
        receipt = ReviewSubmissionReceipt.objects.create(
            nonce_hash="a" * 64, review=review, expires_at=expiry
        )
        with self.assertRaises(ValidationError):
            Review.objects.create(**review_data(notification_email=email))
        email.delete()
        review.refresh_from_db()
        self.assertIsNone(review.notification_email_id)
        review.delete()
        receipt.refresh_from_db()
        self.assertIsNone(receipt.review_id)
        self.assertEqual(receipt.expires_at, expiry)
        self.assertEqual(
            set(ReviewSubmissionReceipt.objects.values().get()),
            {"id", "nonce_hash", "accepted_at", "expires_at", "review_id"},
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            ReviewSubmissionReceipt.objects.create(
                nonce_hash="a" * 64, expires_at=expiry
            )

    def test_quota_unique_hash_and_independent_counts(self):
        now = timezone.now()
        data = {
            "ip_hash": "b" * 64,
            "attempt_window_started_at": now,
            "accepted_window_started_at": now,
            "expires_at": now + timedelta(hours=1),
        }
        quota = ReviewSubmissionQuota.objects.create(
            **data, attempt_count=4, accepted_count=1
        )
        quota.refresh_from_db()
        self.assertEqual((quota.attempt_count, quota.accepted_count), (4, 1))
        self.assertTrue(ReviewSubmissionQuota._meta.get_field("expires_at").db_index)
        with self.assertRaises(IntegrityError), transaction.atomic():
            ReviewSubmissionQuota.objects.create(**data)


class PublicationNoticeTests(SimpleTestCase):
    def test_exact_localized_copy_and_destinations_independent_of_active_language(self):
        expected = {
            "nl": "Door uw review in te dienen, gaat u akkoord met publicatie van uw review, naam (indien ingevuld) en datum na goedkeuring. Uw autogegevens blijven privé. Lees onze privacyverklaring.",
            "fr": "En envoyant votre review, vous acceptez la publication de votre review, de votre nom (s’il est indiqué) et de la date après validation. Les informations sur votre voiture restent privées. Consultez notre déclaration de confidentialité.",
            "en": "By submitting your review, you agree to publication of your review, name (if provided) and date after approval. Your car details remain private. Read our privacy notice.",
        }
        with translation.override("en"):
            for language, text in expected.items():
                with self.subTest(language=language):
                    notice = publication_notice(language)
                    self.assertEqual(notice["language"], language)
                    self.assertEqual(notice["version"], "1")
                    self.assertEqual(
                        notice["snapshot"],
                        {
                            "text": text,
                            "privacy_url": f"/{language}/privacyverklaring/",
                            "contact_url": f"/{language}/contact/",
                        },
                    )
                    self.assertEqual(translation.get_language(), "en")

    def test_unsupported_language_is_rejected(self):
        for language in ("de", "", None):
            with self.assertRaises(ValidationError):
                publication_notice(language)


class ReviewFormTests(SimpleTestCase):
    def form(self, **overrides):
        from reviews.forms import ReviewForm

        return ReviewForm(
            {"rating": "5", "car_description": "Golf", "text": "Goed", **overrides}
        )

    def test_rating_required_unselected_and_typed(self):
        from reviews.forms import ReviewForm

        self.assertIsNone(ReviewForm()["rating"].value())
        for rating in ("", "0", "6", "1.5", "true"):
            self.assertIn("rating", self.form(rating=rating).errors)
        for rating in range(1, 6):
            form = self.form(rating=str(rating))
            self.assertTrue(form.is_valid())
            self.assertEqual(form.content_data["rating"], rating)

    def test_normalization_limits_required_and_nul(self):
        for name, limit in (
            ("display_name", 30),
            ("car_description", 30),
            ("text", 255),
        ):
            with self.subTest(field=name):
                form = self.form(**{name: "\u2003" + "😀" * limit + "\r\n"})
                self.assertTrue(form.is_valid(), form.errors)
                self.assertEqual(form.content_data[name], "😀" * limit)
                form = self.form(**{name: "😀" * (limit + 1)})
                self.assertIn(name, form.errors)
                self.assertEqual(form[name].value(), "😀" * (limit + 1))
                self.assertIn(name, self.form(**{name: "a\x00"}).errors)
        self.assertEqual(
            self.form(display_name=" \u2003 ").content_data["display_name"], ""
        )
        for name in ("car_description", "text"):
            self.assertIn(name, self.form(**{name: "\u2003\r\n"}).errors)
        self.assertEqual(
            self.form(text=" e\u0301\r\n👩\u200d🔧 ").content_data["text"],
            "e\u0301\n👩\u200d🔧",
        )

    def test_only_visible_validated_content_crosses_acceptance_boundary(self):
        form = self.form(
            status="approved",
            owner_reply="fake",
            intent="submit",
            target_language="de",
            publication_notice_snapshot="fake",
            form_token="bad",
        )
        self.assertEqual(
            set(form.content_data),
            {"rating", "display_name", "car_description", "text"},
        )
        self.assertNotIn("maxlength", form.fields["text"].widget.attrs)
        with self.assertRaises(ValueError):
            self.form(text="").content_data

    def test_public_errors_and_labels_are_localized(self):
        for lang, required, label in (
            ("nl", "Dit veld is verplicht.", "Naam (optioneel)"),
            ("fr", "Ce champ est obligatoire.", "Nom (optionnel)"),
            ("en", "This field is required.", "Name (optional)"),
        ):
            with translation.override(lang):
                form = self.form(text="")
                self.assertEqual(form.errors["text"], [required])
                self.assertEqual(str(form.fields["display_name"].label), label)
