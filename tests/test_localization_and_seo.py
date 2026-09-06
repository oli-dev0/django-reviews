from datetime import datetime, timezone as dt_timezone
import time
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.templatetags.static import static
from django.utils import translation

from reviews import abuse
from reviews.constants import publication_notice
from reviews.models import Review
from tests.test_selectors import public_review


class ReviewLocalizationSeoTests(TestCase):
    host = "reviews.localhost"

    def get(self, path):
        return self.client.get(path, HTTP_HOST=self.host)

    def test_form_enhancement_labels_hooks_and_language_destinations(self):
        for language, count, progress, stay, leave in (
            (
                "nl",
                "tekens",
                "Uw review wordt ingediend…",
                "Blijven",
                "Doorgaan zonder opslaan",
            ),
            (
                "fr",
                "caractères",
                "Envoi de votre review…",
                "Rester",
                "Continuer sans enregistrer",
            ),
            (
                "en",
                "characters",
                "Submitting your review…",
                "Stay",
                "Continue without saving",
            ),
        ):
            with self.subTest(language=language):
                response = self.get(f"/{language}/reviews/schrijven/")
                self.assertContains(
                    response, f'data-count-label="{{count}}/{{limit}} {count}"'
                )
                self.assertContains(response, f'data-progress="{progress}"')
                self.assertContains(response, f">{stay}</button>")
                self.assertContains(response, f">{leave}</button>")
                self.assertContains(
                    response, f'data-success-url="/{language}/reviews/bedankt/"'
                )
                self.assertContains(
                    response, 'id="review-form-region" data-review-form-region', count=1
                )
                self.assertContains(response, 'id="review-language-dialog"', count=1)
                self.assertContains(
                    response, static("reviews/form.js"), count=1
                )
                self.assertContains(
                    response, static("reviews/text-counter.js"), count=1
                )
                self.assertNotContains(response, "maxlength=")
                for name, limit in (
                    ("display_name", 30),
                    ("car_description", 30),
                    ("text", 255),
                ):
                    widget = response.context["form"].fields[name].widget
                    self.assertEqual(widget.attrs["data-review-limit"], limit)
                    for suffix in ("helptext", "error", "count", "length_error"):
                        identifier = f"id_{name}_{suffix}"
                        self.assertIn(identifier, widget.attrs["aria-describedby"])
                        self.assertContains(response, f'id="{identifier}"')
                for code in ("nl", "fr", "en"):
                    self.assertContains(
                        response,
                        f'data-review-language-url="/{code}/reviews/schrijven/"',
                    )

    def test_enhancement_data_is_escaped_without_copying_private_values(self):
        from django.template.loader import render_to_string
        from reviews.forms import ReviewForm

        payload = '"><script>alert("private")</script>'
        form = ReviewForm(initial={"text": payload, "car_description": payload})
        request = self.get("/en/reviews/schrijven/").wsgi_request
        html = render_to_string(
            "reviews/form.html",
            {"form": form, "notice": {"text": payload}},
            request=request,
        )
        self.assertNotIn(payload, html)
        self.assertIn("&lt;script&gt;", html)
        gettext = translation._trans.gettext
        with patch.object(
            translation._trans,
            "gettext",
            side_effect=lambda message: (
                payload if message == "Uw review wordt ingediend…" else gettext(message)
            ),
        ):
            response = self.get("/en/reviews/schrijven/")
        self.assertContains(
            response,
            'data-progress="&quot;&gt;&lt;script&gt;alert(&quot;private&quot;)&lt;/script&gt;"',
        )
        self.assertNotContains(response, payload)

    def canonical(self, response, language, query=""):
        self.assertContains(
            response,
            f'<link rel="canonical" href="https://example.test/{language}/reviews/{query}">',
            html=True,
        )

    def test_indexable_pages_have_same_page_canonicals_alternates_and_factual_sharing(
        self,
    ):
        for _ in range(31):
            public_review(text="NOT_IN_METADATA")
        for language in ("nl", "fr", "en"):
            for query in ("", "?page=2"):
                with self.subTest(language=language, query=query):
                    response = self.get(f"/{language}/reviews/{query}")
                    self.canonical(response, language, query)
                    self.assertTrue(response.context["seo_indexable"])
                    for code in ("nl", "fr", "en"):
                        self.assertContains(
                            response,
                            f'<link rel="alternate" hreflang="{code}" href="https://example.test/{code}/reviews/{query}">',
                            html=True,
                        )
                    self.assertContains(response, "application/ld+json")
                    self.assertContains(response, "LocalBusiness")
                    self.assertNotContains(response, "aggregateRating")
                    head = response.content.decode().split("</head>")[0]
                    self.assertNotIn("NOT_IN_METADATA", head)
                    if query:
                        self.assertIn("2", str(response.context["seo_title"]))

    def test_filtered_empty_unavailable_and_private_metadata_matrix(self):
        for state in ("empty", "filter", "no_matches", "unavailable"):
            if state == "filter":
                public_review(rating=5)
            query = {
                "empty": "",
                "filter": "?stars=5",
                "no_matches": "?stars=1",
                "unavailable": "?review=bad",
            }[state]
            response = self.get("/en/reviews/" + query)
            self.canonical(response, "en")
            self.assertContains(
                response, '<meta name="robots" content="noindex, follow">', html=True
            )
            self.assertNotContains(response, "hreflang=")
            self.assertNotContains(response, "application/ld+json")
            self.assertContains(response, 'property="og:title"')
            self.assertNotIn("review=bad", response.content.decode())
        for route in ("schrijven/", "bedankt/"):
            for language in ("nl", "fr", "en"):
                response = self.get(f"/{language}/reviews/{route}")
                self.assertContains(
                    response,
                    '<meta name="robots" content="noindex, nofollow, noarchive">',
                    html=True,
                )
                for marker in (
                    'rel="canonical"',
                    "hreflang=",
                    'property="og:',
                    'name="twitter:',
                    "application/ld+json",
                ):
                    self.assertNotContains(response, marker)

    def test_copy_original_strings_dates_decimals_and_signed_notices_in_three_languages(
        self,
    ):
        public_review(
            rating=4,
            text="Oorspronkelijke tekst 😀",
            owner_reply="Réponse originale",
            reply_published_at=datetime(2026, 9, 5, 23, 30, tzinfo=dt_timezone.utc),
            submitted_at=datetime(2026, 9, 5, 23, 30, tzinfo=dt_timezone.utc),
        )
        public_review(rating=5)
        for language, expected in {
            "nl": (
                "Anoniem",
                "4,5",
                "Uw beoordeling",
                "Welke auto werd gereinigd?",
                "Bedankt voor uw review",
            ),
            "fr": (
                "Anonyme",
                "4,5",
                "Votre note",
                "Quelle voiture a été nettoyée ?",
                "Merci pour votre review",
            ),
            "en": (
                "Anonymous",
                "4.5",
                "Your rating",
                "Which car was washed?",
                "Thank you for your review",
            ),
        }.items():
            response = self.get(f"/{language}/reviews/")
            for value in (
                expected[0],
                expected[1],
                "Oorspronkelijke tekst 😀",
                "Réponse originale",
                'datetime="2026-09-06"',
            ):
                self.assertContains(response, value)
            form = self.get(f"/{language}/reviews/schrijven/")
            for value in expected[2:4]:
                self.assertContains(form, value)
            self.assertNotContains(form, "(verplicht)")
            self.assertContains(form, f"{expected[2]} *</legend>")
            self.assertContains(form, 'class="review-rating__star"', count=5)
            self.assertContains(form, 'class="review-back-link"')
            self.assertContains(form, 'aria-hidden="true">←</span>')
            notice = publication_notice(language)["snapshot"]
            self.assertEqual(form.context["notice"], notice)
            self.assertEqual(
                abuse.read_signed_attempt(
                    form.context["form"]["form_token"].value()
                ).snapshot,
                notice,
            )
            self.assertContains(form, notice["privacy_url"])
            self.assertNotContains(form, "Contactgegevens")
            self.assertNotContains(form, "Contact details")
            self.assertNotContains(form, "Coordonnées")
            self.assertContains(self.get(f"/{language}/reviews/bedankt/"), expected[4])
        # Explicit identity entries prevent generic English fallback on Dutch pages.
        with translation.override("nl"):
            self.assertEqual(
                translation.gettext("Schrijf een review"), "Schrijf een review"
            )

    def test_language_links_preserve_normalized_list_state_only(self):
        for _ in range(31):
            public_review(rating=5)
        response = self.get("/fr/reviews/?stars=5&page=2")
        for language in ("nl", "en"):
            self.assertContains(
                response, f'href="/{language}/reviews/?stars=5&amp;page=2"'
            )
        home = self.get("/fr/?stars=5&page=2")
        self.assertContains(home, 'href="/en/"')
        self.assertNotContains(home, "/en/?stars=")

    @override_settings(DEBUG=True)
    def test_preview_routes_state_language_confirmation_and_metadata(self):
        for _ in range(31):
            public_review(rating=5)
        response = self.client.get(
            "/preview/reviews/?lang=fr&stars=5&page=2", HTTP_HOST="localhost"
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response, 'href="/preview/reviews/?lang=en&amp;stars=5&amp;page=2"'
        )
        self.assertContains(response, 'href="/preview/reviews/?stars=5&amp;page=2"')
        self.assertNotContains(response, 'rel="canonical"')
        self.assertNotContains(response, "hreflang=")
        self.assertNotContains(response, 'property="og:')
        self.assertEqual(response["X-Robots-Tag"], "noindex, nofollow, noarchive")
        response = self.client.post(
            "/preview/reviews/schrijven/?lang=fr",
            {"intent": "change_language", "target_language": "en", "text": "Keep me"},
            HTTP_HOST="localhost",
        )
        self.assertContains(response, 'href="/preview/reviews/schrijven/?lang=en"')
        self.assertContains(response, "Keep me")
        self.assertFalse(Review.objects.filter(status="pending").exists())

    def test_success_acceptance_preserves_language(self):
        with patch(
            "reviews.services.notifications.send_owner_notification"
        ):
            for language in ("nl", "fr", "en"):
                token = abuse.create_form_token(language, now=time.time() - 10)
                response = self.client.post(
                    f"/{language}/reviews/schrijven/",
                    {
                        "rating": 5,
                        "car_description": "car",
                        "text": "review",
                        "form_token": token,
                    },
                    HTTP_HOST=self.host,
                )
                self.assertEqual(response["Location"], f"/{language}/reviews/bedankt/")

    def test_privacy_content_required_sentence_and_existing_channels(self):
        copies = {
            "nl": (
                "12. Reviews",
                "Bij het indienen van een review verwerken we uw beoordeling",
                "Voeg geen gevoelige of privégegevens toe.",
                "U kunt uw toestemming intrekken",
                "Uw autogegevens blijven privé.",
            ),
            "fr": (
                "12. Reviews",
                "Lorsque vous envoyez une review, nous traitons votre évaluation",
                "N’ajoutez pas de données sensibles ou privées.",
                "Vous pouvez retirer votre consentement",
                "Les informations sur votre voiture restent privées.",
            ),
            "en": (
                "12. Reviews",
                "When submitting a review, we process your rating",
                "Do not include sensitive or private information.",
                "You can withdraw your consent",
                "Your car details remain private.",
            ),
        }
        for language, phrases in copies.items():
            response = self.get(f"/{language}/privacyverklaring/")
            for phrase in (
                *phrases,
                "EXAMPLE-REGISTRATION",
                "mailto:privacy@example.com",
                "tel:+10000000000",
            ):
                self.assertContains(response, phrase)
