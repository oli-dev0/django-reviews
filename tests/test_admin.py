from django.contrib import admin, messages
from django.contrib.admin.models import LogEntry
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import Client, TestCase
from django.urls import reverse
from django_otp import DEVICE_ID_SESSION_KEY
from django_otp.plugins.otp_totp.models import TOTPDevice
from post_office.models import Email, STATUS

from project.admin_site import admin_site
from reviews.models import Review
from tests.test_models_and_forms import review_data


class ReviewAdminTests(TestCase):
    def setUp(self):
        self.review = Review.objects.create(**review_data())
        self.owner = get_user_model().objects.create_user(
            username="review-owner", is_staff=True
        )
        self.owner.groups.add(Group.objects.get_or_create(name="Review moderators")[0])
        self.device = TOTPDevice.objects.create(
            user=self.owner, name="default", confirmed=True
        )
        self.login()
        self.list_url = reverse("site_admin:reviews_review_changelist")
        self.change_url = self.url("change")

    def login(self, verified=True):
        self.client.force_login(self.owner)
        if verified:
            session = self.client.session
            session[DEVICE_ID_SESSION_KEY] = self.device.persistent_id
            session.save()

    def url(self, action):
        return reverse(
            f"site_admin:reviews_review_{action}", args=[self.review.pk]
        )

    def get(self, url, **kwargs):
        return self.client.get(url, HTTP_HOST="admin.localhost", **kwargs)

    def post(self, url, data):
        return self.client.post(url, data, HTTP_HOST="admin.localhost")

    def test_registration_access_and_no_creation(self):
        self.assertIn(Review, admin_site._registry)
        self.assertNotIn(Review, admin.site._registry)
        self.assertEqual(self.get(self.list_url).status_code, 200)
        response = self.get(self.change_url)
        self.assertContains(response, f"Review {self.review.car_description}")
        self.assertContains(response, "Goedkeuren")
        self.assertContains(response, "Afwijzen")
        self.assertNotContains(response, "Modereren via de reviewlijst")
        add = reverse("site_admin:reviews_review_add")
        self.assertEqual(self.get(add).status_code, 403)
        for boundary in ("anonymous", "otp", "group", "inactive"):
            self.client.logout()
            if boundary != "anonymous":
                self.login(verified=boundary != "otp")
            if boundary == "group":
                self.owner.groups.clear()
            if boundary == "inactive":
                self.owner.is_active = False
                self.owner.save()
            for url in (
                self.list_url,
                self.change_url,
                self.url("reply"),
                self.url("delete"),
            ):
                with self.subTest(boundary=boundary, url=url):
                    self.assertNotEqual(self.get(url).status_code, 200)
                    self.assertNotEqual(
                        self.post(
                            url,
                            {
                                "operation": "save",
                                "owner_reply": "forged",
                                "post": "yes",
                            },
                        ).status_code,
                        200,
                    )
        self.review.refresh_from_db()
        self.assertEqual(self.review.owner_reply, "")

    def test_change_page_moderation_buttons_update_review(self):
        response = self.client.post(
            self.url("approve"), {}, HTTP_HOST="admin.localhost", follow=True
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'class="success"')
        self.review.refresh_from_db()
        self.assertEqual(self.review.status, "approved")

        self.assertEqual(self.post(self.url("reject"), {}).status_code, 302)
        self.review.refresh_from_db()
        self.assertEqual(self.review.status, "rejected")

    def test_readonly_forgery_and_get_never_mutates(self):
        snapshot = Review.objects.values().get(pk=self.review.pk)
        self.get(
            self.list_url,
            data={"action": "approve", "_selected_action": self.review.pk},
        )
        self.get(self.url("reply"), data={"operation": "remove"})
        response = self.post(
            self.change_url,
            {"rating": 5, "text": "forged", "status": "approved", "_save": "yes"},
        )
        self.assertEqual(response.status_code, 405)
        self.assertEqual(Review.objects.values().get(pk=self.review.pk), snapshot)

    def test_actions_filters_shortcuts_and_safe_logging(self):
        response = self.get(self.list_url)
        for label in (
            "In afwachting",
            "Mislukte meldingen",
            "Openstaande meldingen",
            "Goedkeuren",
            "Opnieuw beoordelen",
            "Publicatie intrekken",
        ):
            self.assertContains(response, label)
        for action, expected in (
            ("approve", "approved"),
            ("unpublish", "unpublished"),
            ("reconsider", "pending"),
            ("reject", "rejected"),
            ("approve", "approved"),
        ):
            self.assertEqual(
                self.post(
                    self.list_url,
                    {"action": action, "_selected_action": self.review.pk},
                ).status_code,
                302,
            )
            self.review.refresh_from_db()
            self.assertEqual(self.review.status, expected)
        self.assertNotContains(
            self.get(self.list_url, data={"status__exact": "pending"}),
            self.review.car_description,
        )
        email = Email.objects.create(
            from_email="sender@example.com", status=STATUS.sent
        )
        Review.objects.filter(pk=self.review.pk).update(
            notification_status="failed", notification_email=email
        )
        self.assertNotContains(
            self.get(self.list_url, data={"delivery": "failed"}),
            self.review.car_description,
        )
        self.assertContains(
            self.get(self.list_url, data={"delivery": "sent"}),
            self.review.car_description,
        )
        for entry in LogEntry.objects.all():
            self.assertNotIn(self.review.text, entry.change_message)
            self.assertIn(self.review.car_description, entry.object_repr)

    def test_successful_reply_save_and_remove_show_success_messages(self):
        for data in (
            {"operation": "save", "owner_reply": "Bedankt voor uw review!"},
            {"operation": "remove"},
        ):
            with self.subTest(operation=data["operation"]):
                response = self.client.post(
                    self.url("reply"), data, HTTP_HOST="admin.localhost", follow=True
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    [(message.level, str(message)) for message in response.context["messages"]],
                    [(messages.SUCCESS, "Antwoord verwerkt.")],
                )

    def test_reply_editor_excess_remove_and_immutable_fields(self):
        url = self.url("reply")
        response = self.get(url)
        self.assertContains(response, "Antwoord opslaan")
        self.assertNotContains(response, "maxlength=")
        self.assertContains(response, "wijzigingen verwerpen")
        self.assertEqual(
            self.post(
                url,
                {
                    "operation": "save",
                    "owner_reply": "😀" * 1000,
                    "text": "forged",
                    "status": "approved",
                },
            ).status_code,
            302,
        )
        self.review.refresh_from_db()
        self.assertEqual(self.review.owner_reply, "😀" * 1000)
        self.assertEqual(self.review.status, "pending")
        response = self.post(url, {"operation": "save", "owner_reply": "😀" * 1001})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "😀" * 1001)
        self.assertContains(
            self.post(url, {"operation": "save", "owner_reply": ""}),
            "Gebruik Antwoord verwijderen",
        )
        self.assertEqual(self.post(url, {"operation": "remove"}).status_code, 302)
        self.review.refresh_from_db()
        self.assertEqual(self.review.owner_reply, "")

    def test_delete_confirmation_and_claim_refusal(self):
        response = self.get(self.url("delete"))
        self.assertContains(response, "verzendlogs definitief")
        self.assertTrue(Review.objects.filter(pk=self.review.pk).exists())
        from django.utils import timezone

        Review.objects.filter(pk=self.review.pk).update(
            notification_claimed_at=timezone.now()
        )
        self.assertEqual(
            self.post(self.url("delete"), {"post": "yes"}).status_code, 302
        )
        self.assertTrue(Review.objects.filter(pk=self.review.pk).exists())
        Review.objects.filter(pk=self.review.pk).update(notification_claimed_at=None)
        self.assertEqual(
            self.post(self.url("delete"), {"post": "yes"}).status_code, 302
        )
        self.assertFalse(Review.objects.filter(pk=self.review.pk).exists())
        self.assertNotIn("delete_selected", admin_site._registry[Review].actions)

    def test_csrf_enforced_on_reply_and_list_action(self):
        client = Client(enforce_csrf_checks=True)
        client.cookies = self.client.cookies
        for url, data in (
            (self.url("reply"), {"operation": "save", "owner_reply": "Hi"}),
            (self.list_url, {"action": "approve", "_selected_action": self.review.pk}),
        ):
            self.assertEqual(
                client.post(url, data, HTTP_HOST="admin.localhost").status_code, 403
            )

    def test_retry_reconciles_known_sent_without_dispatch(self):
        from unittest.mock import patch

        email = Email.objects.create(
            from_email="sender@example.com", status=STATUS.sent
        )
        Review.objects.filter(pk=self.review.pk).update(
            notification_email=email, notification_status="failed"
        )
        with patch.object(Email, "dispatch") as dispatch:
            response = self.post(
                self.list_url, {"action": "retry", "_selected_action": self.review.pk}
            )
        self.assertEqual(response.status_code, 302)
        dispatch.assert_not_called()
        self.review.refresh_from_db()
        self.assertEqual(self.review.notification_status, "sent")
        self.assertEqual(Email.objects.count(), 1)
