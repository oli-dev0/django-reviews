from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.core.signing import loads
from django.db import DatabaseError, connection
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from reviews import abuse
from reviews.models import (
    Review,
    ReviewSubmissionQuota,
    ReviewSubmissionReceipt,
)
from tests.test_selectors import public_review
from tests.test_models_and_forms import review_data


class AtomicRequestSubmissionTests(TransactionTestCase):
    def test_acceptance_commits_before_notification_with_atomic_requests_enabled(self):
        token = abuse.create_form_token(
            "nl", now=(timezone.now() - timedelta(seconds=10)).timestamp()
        )
        protection = abuse.ProtectionDecision(
            abuse.Outcome.ALLOWED, abuse.read_signed_attempt(token)
        )

        delivery_state = []

        def notify(review_id):
            delivery_state.append((
                connection.in_atomic_block,
                Review.objects.filter(pk=review_id).exists(),
                ReviewSubmissionReceipt.objects.filter(review_id=review_id).exists(),
            ))

        with (
            patch.dict(connection.settings_dict, {"ATOMIC_REQUESTS": True}),
            patch.object(abuse, "inspect_submission", return_value=protection),
            patch(
                "reviews.services.notifications.send_owner_notification",
                side_effect=notify,
            ) as send,
        ):
            response = self.client.post(
                "/nl/reviews/schrijven/",
                {"rating": "5", "car_description": "Golf", "text": "Goed", "form_token": token},
                HTTP_HOST="reviews.localhost",
            )
        self.assertRedirects(response, "/nl/reviews/bedankt/", fetch_redirect_response=False)
        send.assert_called_once()
        self.assertEqual(delivery_state, [(False, True, True)])
        self.assertEqual(Review.objects.count(), 1)


class ReviewViewTests(TestCase):
    host = "reviews.localhost"
    path = "/nl/reviews/"
    form_path = "/nl/reviews/schrijven/"
    success_path = "/nl/reviews/bedankt/"

    def setUp(self):
        self.send = patch(
            "reviews.services.notifications.send_owner_notification"
        ).start()
        self.addCleanup(patch.stopall)

    def get(self, path, **kwargs):
        return self.client.get(path, HTTP_HOST=self.host, **kwargs)

    def post(self, data, **kwargs):
        return self.client.post(self.form_path, data, HTTP_HOST=self.host, **kwargs)

    def data(self, **kwargs):
        return {
            "rating": "5",
            "display_name": "Original name",
            "car_description": "Private car",
            "text": "Original 😀\nMerci!",
            "form_token": abuse.create_form_token(
                "nl", now=(timezone.now() - timedelta(seconds=10)).timestamp()
            ),
            **kwargs,
        }

    def assert_private(self, response):
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertEqual(response["Referrer-Policy"], "same-origin")
        self.assertEqual(response["X-Robots-Tag"], "noindex, nofollow, noarchive")

    @override_settings(
        ALLOWED_HOSTS=["reviews.localhost", "other.example.test", "another.example.test"]
    )
    def test_methods_hosts_and_private_headers(self):
        for path in (self.path, self.form_path, self.success_path):
            for method in ("get", "head", "put", "delete", "patch", "options"):
                response = getattr(self.client, method)(path, HTTP_HOST=self.host)
                self.assertEqual(
                    response.status_code, 200 if method in ("get", "head") else 405
                )
                if path != self.path:
                    self.assert_private(response)
            for host in ("other.example.test", "another.example.test"):
                self.assertEqual(self.client.get(path, HTTP_HOST=host).status_code, 404)
            self.assertEqual(self.get(path.replace("/nl/", "/de/")).status_code, 404)
        for path in (self.path, self.success_path):
            self.assertEqual(
                self.client.post(path, HTTP_HOST=self.host).status_code, 405
            )

    def test_csrf_precedes_all_feature_work_including_language_change(self):
        client = Client(enforce_csrf_checks=True)
        for intent in ("submit", "change_language", "stay"):
            response = client.post(
                self.form_path, self.data(intent=intent), HTTP_HOST=self.host
            )
            self.assertEqual(response.status_code, 403)
            self.assert_private(response)
        self.assertFalse(ReviewSubmissionQuota.objects.exists())
        self.assertFalse(Review.objects.exists())
        self.assertFalse(ReviewSubmissionReceipt.objects.exists())
        self.send.assert_not_called()
        response = client.get(self.form_path, HTTP_HOST=self.host)
        response = client.post(
            self.form_path,
            self.data(csrfmiddlewaretoken=client.cookies["csrftoken"].value),
            HTTP_HOST=self.host,
        )
        self.assertEqual(response.status_code, 302)

    def test_initial_rating_and_populated_validation_limits_and_no_native_maxlength(
        self,
    ):
        initial = self.get(self.form_path)
        self.assertIsNone(initial.context["form"]["rating"].value())
        self.assertNotContains(initial, "maxlength=")
        self.assertNotContains(initial, 'type="checkbox"')
        data = self.data(
            rating="", text="😀" * 256, display_name="é" * 81, car_description="x" * 101
        )
        response = self.post(data)
        self.assertEqual(response.status_code, 200)
        for field in ("rating", "text", "display_name", "car_description"):
            self.assertIn(field, response.context["form"].errors)
            self.assertEqual(response.context["form"][field].value(), data[field])
        self.assertContains(response, "😀" * 256)
        self.assertEqual(
            response.context["form"]["form_token"].value(), data["form_token"]
        )
        self.assertFalse(Review.objects.exists())
        response = self.post(self.data(text="nul\x00"))
        self.assertIn("text", response.context["form"].errors)

    def test_accept_replay_and_success_are_private_and_idempotent(self):
        data = self.data(status="approved", owner_reply="forged")
        response = self.post(data)
        self.assertRedirects(response, self.success_path, fetch_redirect_response=False)
        self.assert_private(response)
        review = Review.objects.get()
        self.assertEqual(review.status, "pending")
        self.assertEqual(review.owner_reply, "")
        self.assertEqual(
            review.publication_notice_snapshot,
            abuse.read_signed_attempt(data["form_token"]).snapshot,
        )
        # Replay succeeds before invalid fields, traps and quota consumption.
        response = self.post({**data, "rating": "0", "website": "bot", "text": ""})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(ReviewSubmissionQuota.objects.get().attempt_count, 1)
        self.assertEqual(Review.objects.count(), 1)
        self.send.assert_called_once()
        Review.objects.get().delete()
        self.assertEqual(self.post(data).status_code, 302)
        self.assertFalse(Review.objects.exists())
        with patch(
            "reviews.models.Review.objects.get",
            side_effect=AssertionError,
        ):
            with self.assertNumQueries(0):
                success = self.get(self.success_path)
        self.assert_private(success)
        for value in (
            "Private car",
            "Original name",
            "Original 😀",
            str(review.public_id),
        ):
            self.assertNotContains(success, value)

    def test_challenge_keeps_nonce_notice_and_fields_then_accepts(self):
        data = self.data(form_token=abuse.create_form_token("nl"))
        with patch(
            "reviews.constants.publication_notice",
            side_effect=AssertionError,
        ):
            response = self.post(data)
            challenge = response.context["challenge"]
            self.assertIsNotNone(challenge)
            self.assertEqual(
                response.context["notice"],
                abuse.read_signed_attempt(data["form_token"]).snapshot,
            )
            self.assertEqual(response.context["form"]["text"].value(), data["text"])
            wrong = self.post(
                {
                    **data,
                    "verification_token": challenge.token,
                    "verification_answer": "-1",
                }
            )
            self.assertContains(wrong, "Dat antwoord is niet juist.")
            challenge = wrong.context["challenge"]
            answer = loads(challenge.token, salt=abuse.VERIFICATION_TOKEN_SALT)[
                "answer"
            ]
            accepted = self.post(
                {
                    **data,
                    "verification_token": challenge.token,
                    "verification_answer": answer,
                }
            )
        self.assertEqual(accepted.status_code, 302)
        self.assertEqual(Review.objects.count(), 1)

    def test_missing_tampered_expired_tokens_require_fresh_explicit_post(self):
        for token in ("", "tampered", abuse.create_form_token("nl", now=0)):
            response = self.post(self.data(form_token=token))
            self.assertEqual(response.status_code, 200)
            self.assertIsNotNone(response.context["challenge"])
            self.assertNotEqual(response.context["form"]["form_token"].value(), token)
        self.assertFalse(Review.objects.exists())

    @override_settings(REVIEWS_ATTEMPT_LIMIT=1)
    def test_attempt_limit_and_limiter_failure_keep_entries(self):
        self.post(self.data(rating=""))
        data = self.data()
        response = self.post(data)
        self.assertEqual(response.status_code, 429)
        self.assertContains(response, data["car_description"], status_code=429)
        self.assert_private(response)
        with patch.object(abuse, "consume_attempt", side_effect=DatabaseError):
            response = self.post(data)
        self.assertEqual(response.status_code, 503)
        self.assertContains(response, data["car_description"], status_code=503)
        self.assertFalse(Review.objects.exists())
        self.send.assert_not_called()

    @override_settings(REVIEWS_IP_LIMIT=1)
    def test_accepted_limit_trap_preacceptance_and_delivery_failures(self):
        trapped = self.post(self.data(website="bot"))
        self.assertEqual(trapped.status_code, 200)
        self.assertFalse(Review.objects.exists())
        with patch(
            "reviews.services.Review.objects.create",
            side_effect=DatabaseError,
        ):
            failed = self.post(self.data())
        self.assertEqual(failed.status_code, 503)
        self.assertFalse(ReviewSubmissionReceipt.objects.exists())
        self.send.side_effect = RuntimeError("delivery persistence failed")
        self.assertEqual(self.post(self.data()).status_code, 302)
        limited = self.post(self.data())
        self.assertEqual(limited.status_code, 429)
        self.assertEqual(Review.objects.count(), 1)

    def test_language_confirmation_stay_leave_never_accept_or_consume_quota(self):
        data = self.data(
            text="😀" * 256, intent="change_language", target_language="fr"
        )
        response = self.post(data)
        self.assertTrue(response.context["language_confirmation"])
        self.assertContains(response, 'href="/fr/reviews/schrijven/"')
        self.assertEqual(response.context["form"]["text"].value(), data["text"])
        self.assertFalse(response.context["form"].errors)
        response = self.post({**data, "intent": "stay", "target_language": ""})
        self.assertFalse(response.context["language_confirmation"])
        self.assertContains(response, data["text"])
        self.assertFalse(Review.objects.exists())
        self.assertFalse(ReviewSubmissionQuota.objects.exists())
        self.send.assert_not_called()

    def test_normalization_filters_pages_and_empty_lists(self):
        for query in (
            "stars=",
            "stars=0",
            "stars=6",
            "stars=01",
            "stars=1&stars=2",
            "page=1",
            "page=0",
            "page=-1",
            "page=oops",
            "page=2&page=3",
            "irrelevant=x",
            "page=999",
            "page=" + "9" * 5000,
        ):
            with self.subTest(query=query):
                response = self.get(self.path + "?" + query)
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response["Location"], self.path)
                self.assertEqual(self.get(response["Location"]).status_code, 200)
        for _ in range(31):
            public_review(rating=5)
        self.assertEqual(
            self.get(self.path + "?page=999")["Location"], self.path + "?page=2"
        )
        self.assertEqual(
            self.get(self.path + "?stars=1&page=99")["Location"], self.path + "?stars=1"
        )
        response = self.get(self.path + "?stars=1")
        self.assertEqual(response.context["matching_count"], 0)
        self.assertEqual(response.context["statistics"]["count"], 31)
        self.assertContains(
            response, "Geen gepubliceerde reviews met deze beoordeling."
        )
        Review.objects.first().delete()
        self.assertEqual(self.get(self.path + "?page=2")["Location"], self.path)

    def test_target_lookup_has_generic_unavailability_and_private_headers(self):
        target = public_review()
        for _ in range(30):
            public_review()
        response = self.get(self.path + f"?review={target.public_id}&stars=1&page=99")
        self.assertEqual(
            response["Location"], self.path + f"?page=2#review-{target.public_id}"
        )
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertEqual(response["X-Robots-Tag"], "noindex, follow")
        Review.objects.filter(pk=target.pk).update(status="unpublished")
        for value in (str(target.public_id), str(uuid4()), "bad", ""):
            response = self.get(self.path + "?review=" + value + "&stars=1&page=99")
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.context["unavailable"])
            self.assertEqual(response.context["page_number"], 1)
            self.assertIsNone(response.context["stars"])
            self.assertNotContains(response, str(target.public_id))
            self.assertEqual(response["X-Robots-Tag"], "noindex, follow")

    def test_public_rendering_escapes_content_and_never_leaks_private_fields(self):
        row = public_review(
            display_name="<b>A</b>",
            text="<script>alert(1)</script>\n{{ user }}",
            car_description="SECRET_CAR",
            owner_reply="<img src=x>\n{% tag %}",
            reply_published_at=timezone.now(),
        )
        hidden = Review.objects.create(**review_data(text="SECRET_PENDING"))
        response = self.get(self.path)
        self.assertContains(response, "&lt;script&gt;alert(1)&lt;/script&gt;")
        self.assertContains(response, "&lt;img src=x&gt;")
        for value in (
            "SECRET_CAR",
            "SECRET_PENDING",
            str(hidden.public_id),
            "publication_notice",
            "notification_status",
            "nonce_hash",
        ):
            self.assertNotContains(response, value)
        self.assertIsInstance(response.context["reviews"][0], dict)
        self.assertContains(response, f'id="review-{row.public_id}" tabindex="-1"')
        with patch(
            "reviews.selectors.global_statistics",
            side_effect=DatabaseError,
        ):
            with self.assertRaises(DatabaseError):
                self.get(self.path)

    def test_native_submitter_controls_and_language_draft_do_not_cross_intents(self):
        response = self.post(self.data(intent=["submit", "submit"]))
        self.assertEqual(response.status_code, 302)
        response = self.post(self.data(intent="submit", target_language="fr"))
        self.assertTrue(response.context["language_confirmation"])
        response = self.post(self.data(intent=["submit", "stay"]))
        self.assertFalse(response.context["language_confirmation"])
        self.assertEqual(Review.objects.count(), 1)
        self.assertEqual(ReviewSubmissionQuota.objects.get().attempt_count, 1)

    def test_historical_notice_is_redisplayed_and_recorded_after_catalog_change(self):
        old = abuse.publication_notice("nl")
        old["snapshot"]["text"] = "Previously displayed publication notice."
        with patch.object(abuse, "publication_notice", return_value=old):
            token = abuse.create_form_token("nl")
        data = self.data(form_token=token)
        response = self.post(data)
        self.assertEqual(response.context["notice"], old["snapshot"])
        challenge = response.context["challenge"]
        answer = loads(challenge.token, salt=abuse.VERIFICATION_TOKEN_SALT)["answer"]
        response = self.post(
            {
                **data,
                "verification_token": challenge.token,
                "verification_answer": answer,
            }
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            Review.objects.get().publication_notice_snapshot, old["snapshot"]
        )

    def test_lookup_unsupported_methods_are_also_noncacheable(self):
        response = self.client.post(self.path + "?review=bad", HTTP_HOST=self.host)
        self.assertEqual(response.status_code, 405)
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertEqual(response["X-Robots-Tag"], "noindex, follow")

    def test_arbitrarily_many_leading_zeros_do_not_change_a_positive_page(self):
        for _ in range(31):
            public_review()
        response = self.get(self.path + "?page=" + "0" * 5000 + "2")
        self.assertEqual(response["Location"], self.path + "?page=2")
