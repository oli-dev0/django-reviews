from unittest.mock import patch

from django.http import HttpResponse
from django.test import Client, SimpleTestCase, override_settings
from django.urls import path

from reviews import views

urlpatterns = [
    path("write/", views.review_create),
    path("thanks/", views.review_success),
    path("reviews/", views.review_list),
]


@override_settings(
    ROOT_URLCONF=__name__,
    ALLOWED_HOSTS=["testserver"],
    MIDDLEWARE=[
        "django.middleware.csrf.CsrfViewMiddleware",
        "reviews.middleware.ReviewPrivacyMiddleware",
    ],
)
class ReviewPrivacyMiddlewareTests(SimpleTestCase):
    def assert_private(self, response, robots="noindex, nofollow, noarchive"):
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertEqual(response["Referrer-Policy"], "same-origin")
        self.assertEqual(response["X-Robots-Tag"], robots)

    def test_form_responses_keep_headers_for_success_and_failure_statuses(self):
        for status in (200, 302, 429, 503):
            with self.subTest(status=status), patch.object(
                views, "_form_response", return_value=HttpResponse(status=status)
            ):
                self.assert_private(self.client.get("/write/"))
        with patch.object(views, "render", return_value=HttpResponse()):
            self.assert_private(self.client.get("/thanks/"))

    @override_settings(
        MIDDLEWARE=[
            "django.middleware.cache.UpdateCacheMiddleware",
            "django.middleware.csrf.CsrfViewMiddleware",
            "django.middleware.cache.FetchFromCacheMiddleware",
            "reviews.middleware.ReviewPrivacyMiddleware",
        ],
        CACHES={"default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "review-privacy-regression",
        }},
    )
    def test_page_cache_does_not_store_private_form_responses(self):
        from django.core.cache import cache

        cache.clear()
        with patch.object(views, "_form_response", side_effect=[
            HttpResponse("First draft"), HttpResponse("Fresh form"),
        ]) as render:
            self.assert_private(self.client.get("/write/"))
            response = self.client.get("/write/")
        self.assert_private(response)
        self.assertEqual(response.content, b"Fresh form")
        self.assertEqual(render.call_count, 2)

    def test_csrf_and_method_rejections_are_protected(self):
        response = Client(enforce_csrf_checks=True).post("/write/", {"text": "Private"})
        self.assertEqual(response.status_code, 403)
        self.assert_private(response)
        for url in ("/write/", "/thanks/"):
            response = self.client.put(url)
            self.assertEqual(response.status_code, 405)
            self.assert_private(response)

    def test_lookup_redirects_and_rejections_are_protected_without_affecting_listing(self):
        with (
            patch.object(views.selectors, "target_page", return_value=("public-id", 1)),
            patch.object(views, "list_url", return_value="/reviews/#review-public-id"),
        ):
            response = self.client.get("/reviews/?review=public-id")
        self.assertEqual(response.status_code, 302)
        self.assert_private(response, "noindex, follow")
        response = self.client.post("/reviews/?review=bad")
        self.assertEqual(response.status_code, 405)
        self.assert_private(response, "noindex, follow")
        self.assertNotIn("Cache-Control", self.client.post("/reviews/"))
