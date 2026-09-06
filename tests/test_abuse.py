import json

from datetime import datetime, timedelta, timezone as dt_timezone
from unittest.mock import patch

from django.core.signing import b64_encode, dumps, loads
from django.db import DatabaseError, transaction
from django.test import RequestFactory, TestCase, override_settings
from post_office.models import Email

from reviews import abuse
from reviews.forms import ReviewForm
from reviews.models import (
    Review,
    ReviewSubmissionQuota,
    ReviewSubmissionReceipt,
)
from tests.test_models_and_forms import review_data


@override_settings(
    REVIEWS_MIN_FORM_FILL_SECONDS=3,
    REVIEWS_FORM_TOKEN_MAX_AGE_SECONDS=3600,
    REVIEWS_VERIFICATION_MAX_AGE_SECONDS=600,
    REVIEWS_IP_LIMIT=2,
    REVIEWS_IP_WINDOW_SECONDS=3600,
    REVIEWS_ATTEMPT_LIMIT=20,
    REVIEWS_ATTEMPT_WINDOW_SECONDS=600,
)
class ReviewAbuseTests(TestCase):
    def setUp(self):
        self.now = datetime(2026, 9, 6, tzinfo=dt_timezone.utc)
        self.clock = patch("time.time", return_value=self.now.timestamp())
        self.clock.start()
        self.addCleanup(self.clock.stop)
        self.factory = RequestFactory()
        self.token = abuse.create_form_token("fr")

    def request(self, **data):
        return self.factory.post(
            "/fr/reviews/schrijven/",
            {
                "form_token": self.token,
                "rating": "4",
                "car_description": "Golf",
                "text": "Très bien",
                **data,
            },
            REMOTE_ADDR="198.51.100.4",
        )

    def inspect(self, seconds=4, **data):
        return abuse.inspect_submission(
            self.request(**data),
            language="fr",
            now=self.now + timedelta(seconds=seconds),
        )

    def answer(self, challenge):
        return loads(challenge.token, salt=abuse.VERIFICATION_TOKEN_SALT)["answer"]

    def test_valid_and_exact_minimum_age_keep_signed_evidence(self):
        original = abuse.read_signed_attempt(self.token)
        for seconds in (3, 4, 3599):
            with self.subTest(seconds=seconds):
                result = self.inspect(seconds)
                self.assertEqual(result.outcome, abuse.Outcome.ALLOWED)
                self.assertEqual(result.attempt, original)
        self.assertFalse(Review.objects.exists())
        self.assertFalse(ReviewSubmissionReceipt.objects.exists())
        self.assertFalse(Email.objects.exists())

    def test_fast_wrong_correct_other_nonce_and_expired_challenges(self):
        decision = self.inspect(0)
        self.assertEqual(decision.outcome, abuse.Outcome.VERIFICATION_REQUIRED)
        challenge = decision.challenge
        for token, answer in (
            (challenge.token, "wrong"),
            (challenge.token, 999),
            (
                abuse.create_verification_challenge("another").token,
                self.answer(challenge),
            ),
        ):
            result = self.inspect(
                1, verification_token=token, verification_answer=answer
            )
            self.assertEqual(result.outcome, abuse.Outcome.VERIFICATION_REQUIRED)
            self.assertEqual(result.attempt.nonce, decision.attempt.nonce)
        self.assertEqual(
            self.inspect(
                1,
                verification_token=challenge.token,
                verification_answer=self.answer(challenge),
            ).outcome,
            abuse.Outcome.ALLOWED,
        )
        with patch("time.time", return_value=self.now.timestamp() + 601):
            result = self.inspect(
                601,
                verification_token=challenge.token,
                verification_answer=self.answer(challenge),
            )
            self.assertEqual(result.outcome, abuse.Outcome.VERIFICATION_REQUIRED)

    def test_missing_tampered_expired_attempts_require_fresh_explicit_post(self):
        original = abuse.read_signed_attempt(self.token)
        for token, seconds in (("", 4), (self.token + "bad", 4), (self.token, 3600)):
            result = self.inspect(seconds, form_token=token)
            self.assertEqual(result.outcome, abuse.Outcome.VERIFICATION_REQUIRED)
            self.assertNotEqual(result.attempt.nonce, original.nonce)
            self.assertEqual(
                result.attempt.expires_at, int(self.now.timestamp()) + seconds + 3600
            )
            missing_challenge = self.inspect(
                seconds + 4, form_token=result.attempt.token
            )
            self.assertEqual(
                missing_challenge.outcome, abuse.Outcome.VERIFICATION_REQUIRED
            )
            accepted = self.inspect(
                seconds + 4,
                form_token=result.attempt.token,
                verification_token=result.challenge.token,
                verification_answer=self.answer(result.challenge),
            )
            self.assertEqual(accepted.outcome, abuse.Outcome.ALLOWED)
        result = self.inspect(
            3600,
            verification_token=abuse.create_verification_challenge(
                original.nonce
            ).token,
            verification_answer="2",
        )
        self.assertNotEqual(result.attempt.nonce, original.nonce)

    def test_challenge_cannot_extend_original_nonce_lifetime(self):
        attempt = abuse.read_signed_attempt(self.token)
        with patch("time.time", return_value=self.now.timestamp() + 3599):
            challenge = abuse.create_verification_challenge(attempt.nonce)
        result = self.inspect(
            3600,
            verification_token=challenge.token,
            verification_answer=self.answer(challenge),
        )
        self.assertEqual(result.outcome, abuse.Outcome.VERIFICATION_REQUIRED)
        self.assertNotEqual(result.attempt.nonce, attempt.nonce)

    def test_challenge_expiry_boundary(self):
        challenge = abuse.create_verification_challenge("nonce")
        for seconds, expected in ((600, True), (601, False)):
            with patch("time.time", return_value=self.now.timestamp() + seconds):
                self.assertEqual(
                    abuse.validate_verification(
                        token=challenge.token,
                        answer=self.answer(challenge),
                        submission_nonce="nonce",
                    ),
                    expected,
                )

    def test_signature_and_schema_cover_all_notice_evidence(self):
        payload = loads(self.token, salt=abuse.FORM_TOKEN_SALT)
        for field, value in (
            ("language", "en"),
            ("version", "2"),
            ("snapshot", {"text": "forged"}),
        ):
            forged = dict(payload, **{field: value})
            encoded = b64_encode(json.dumps(forged).encode()).decode()
            tampered = encoded + ":" + self.token.split(":", 1)[1]
            self.assertIsNone(abuse.read_signed_attempt(tampered))
        for payload in (
            [],
            {},
            {"nonce": "x"},
            dict(payload, language="de"),
            dict(payload, expires_at=payload["issued_at"]),
            dict(payload, snapshot={}),
        ):
            self.assertIsNone(
                abuse.read_signed_attempt(dumps(payload, salt=abuse.FORM_TOKEN_SALT))
            )
        with patch(
            "reviews.abuse.publication_notice",
            side_effect=AssertionError("catalog changed"),
        ):
            decision = self.inspect(0)
            self.assertEqual(
                decision.attempt.snapshot,
                abuse.read_signed_attempt(self.token).snapshot,
            )
            self.assertEqual(decision.attempt.language, "fr")

    def test_traps_invalid_fields_and_retries_consume_attempts_only(self):
        request = self.request(website="bot", text="")
        original = request.POST.copy()
        self.assertFalse(ReviewForm(request.POST).is_valid())
        result = abuse.inspect_submission(request, language="fr", now=self.now)
        self.assertEqual(result.outcome, abuse.Outcome.HONEYPOT_REJECTED)
        self.assertEqual(request.POST, original)
        self.inspect(0)
        row = ReviewSubmissionQuota.objects.get()
        self.assertEqual((row.attempt_count, row.accepted_count), (2, 0))
        self.assertFalse(Review.objects.exists())
        self.assertFalse(ReviewSubmissionReceipt.objects.exists())
        self.assertFalse(Email.objects.exists())

    def test_accepted_replay_skips_quotas_even_after_expiry_or_review_deletion(self):
        attempt = abuse.read_signed_attempt(self.token)
        ReviewSubmissionReceipt.objects.create(
            nonce_hash=abuse.hash_submission_nonce(attempt.nonce),
            expires_at=self.now + timedelta(hours=1),
        )
        with patch.object(
            abuse, "consume_attempt", side_effect=AssertionError("must skip")
        ):
            self.assertEqual(self.inspect(4000).outcome, abuse.Outcome.REPLAY)
        self.assertFalse(ReviewSubmissionQuota.objects.exists())

    @override_settings(REVIEWS_ATTEMPT_LIMIT=2)
    def test_independent_windows_reset_at_exact_boundaries(self):
        key = abuse.get_client_ip_hash(self.request())
        self.assertTrue(abuse.consume_attempt(key, now=self.now))
        self.assertTrue(abuse.consume_attempt(key, now=self.now))
        self.assertFalse(
            abuse.consume_attempt(key, now=self.now + timedelta(seconds=599))
        )
        with transaction.atomic():
            self.assertTrue(abuse.reserve_acceptance(key, now=self.now))
            self.assertTrue(abuse.reserve_acceptance(key, now=self.now))
            self.assertFalse(
                abuse.reserve_acceptance(key, now=self.now + timedelta(seconds=3599))
            )
        self.assertTrue(
            abuse.consume_attempt(key, now=self.now + timedelta(seconds=3600))
        )
        with transaction.atomic():
            self.assertTrue(
                abuse.reserve_acceptance(key, now=self.now + timedelta(seconds=3600))
            )
        row = ReviewSubmissionQuota.objects.get()
        self.assertEqual((row.attempt_count, row.accepted_count), (1, 1))
        key2 = "c" * 64
        abuse.consume_attempt(key2, now=self.now)
        abuse.consume_attempt(key2, now=self.now)
        self.assertTrue(
            abuse.consume_attempt(key2, now=self.now + timedelta(seconds=600))
        )
        self.assertEqual(
            ReviewSubmissionQuota.objects.get(ip_hash=key2).attempt_count, 1
        )

    def test_acceptance_reservation_rolls_back_with_callers_transaction(self):
        key = abuse.get_client_ip_hash(self.request())
        abuse.consume_attempt(key, now=self.now)
        with self.assertRaises(RuntimeError), transaction.atomic():
            abuse.reserve_acceptance(key, now=self.now)
            raise RuntimeError("acceptance failed")
        self.assertEqual(ReviewSubmissionQuota.objects.get().accepted_count, 0)

    @override_settings(REVIEWS_ATTEMPT_LIMIT=1)
    def test_limits_and_database_failures_preserve_input_and_fail_closed(self):
        self.inspect()
        self.assertEqual(self.inspect().outcome, abuse.Outcome.RATE_LIMITED)
        self.assertEqual(
            self.inspect(website="bot").outcome, abuse.Outcome.HONEYPOT_REJECTED
        )
        for target in ("consume_attempt", "cleanup_expired"):
            with patch.object(
                abuse, target, side_effect=DatabaseError("private detail")
            ):
                with override_settings(REVIEWS_ATTEMPT_LIMIT=20):
                    request = self.request()
                    result = abuse.inspect_submission(
                        request, language="fr", now=self.now
                    )
                self.assertEqual(result.outcome, abuse.Outcome.UNAVAILABLE)
                self.assertEqual(request.POST["text"], "Très bien")
                self.assertNotIn("private detail", str(result.message))
        self.assertFalse(Review.objects.exists())
        self.assertFalse(ReviewSubmissionReceipt.objects.exists())

    @override_settings(REVIEWS_TRUSTED_PROXY_CIDRS=["10.0.0.0/8"])
    def test_forwarded_ip_only_trusted_from_configured_proxy(self):
        direct = self.factory.post("/", REMOTE_ADDR="198.51.100.4")
        trusted = self.factory.post(
            "/",
            REMOTE_ADDR="10.0.0.2",
            HTTP_X_FORWARDED_FOR="203.0.113.8, 198.51.100.4",
        )
        forged = self.factory.post(
            "/", REMOTE_ADDR="198.51.100.4", HTTP_X_FORWARDED_FOR="203.0.113.99"
        )
        self.assertEqual(
            abuse.get_client_ip_hash(direct), abuse.get_client_ip_hash(trusted)
        )
        self.assertEqual(
            abuse.get_client_ip_hash(direct), abuse.get_client_ip_hash(forged)
        )

    def test_housekeeping_is_bounded_and_keeps_evidence_and_live_replay_guards(self):
        old = self.now - timedelta(seconds=601)
        review = Review.objects.create(**review_data())
        attached = ReviewSubmissionReceipt.objects.create(
            nonce_hash="a" * 64, review=review, expires_at=old
        )
        guard = ReviewSubmissionReceipt.objects.create(
            nonce_hash="b" * 64, expires_at=self.now - timedelta(seconds=599)
        )
        for n in range(3):
            ReviewSubmissionReceipt.objects.create(
                nonce_hash=str(n) * 64, expires_at=old
            )
            ReviewSubmissionQuota.objects.create(
                ip_hash=str(n) * 64,
                attempt_window_started_at=old,
                accepted_window_started_at=old,
                expires_at=self.now,
            )
        abuse.cleanup_expired(now=self.now, batch_size=2)
        self.assertEqual(ReviewSubmissionQuota.objects.count(), 1)
        self.assertEqual(ReviewSubmissionReceipt.objects.count(), 3)
        self.assertTrue(ReviewSubmissionReceipt.objects.filter(pk=attached.pk).exists())
        self.assertTrue(ReviewSubmissionReceipt.objects.filter(pk=guard.pk).exists())
        review.refresh_from_db()
        self.assertEqual(
            review.publication_notice_snapshot,
            review_data()["publication_notice_snapshot"],
        )
        abuse.cleanup_expired(now=self.now + timedelta(seconds=1))
        self.assertEqual(
            list(ReviewSubmissionReceipt.objects.values_list("pk", flat=True)),
            [attached.pk],
        )

