from datetime import datetime, timezone

from django.test import TestCase, override_settings

from reviews.models import Review
from reviews.rendering import PUBLIC_FIELDS
from tests.test_models_and_forms import review_data
from tests.test_selectors import public_review


class HomepageReviewTests(TestCase):
    def get(self, path):
        return self.client.get(path, HTTP_HOST="reviews.localhost")

    def test_empty_section_actions_and_no_controls_in_each_language(self):
        for language, heading, all_label, write_label, empty in [
            ("nl", "Reviews", "Bekijk alle reviews", "Schrijf een review", "Nog geen reviews."),
            ("fr", "Reviews", "Voir toutes les reviews", "Écrire une review", "Pas encore de reviews."),
            ("en", "Reviews", "View all reviews", "Write a review", "No reviews yet."),
        ]:
            with self.subTest(language=language):
                response = self.get(f"/{language}/")
                content = response.content.decode()
                self.assertContains(response, f'id="home-reviews-title">{heading}</h2>')
                self.assertContains(response, f'class="button button--outline" href="/{language}/reviews/">{all_label}</a>')
                self.assertContains(response, f'class="button" href="/{language}/reviews/schrijven/">{write_label}')
                self.assertContains(response, empty)
                self.assertNotContains(response, 'data-rotation')
                self.assertEqual(response.context["homepage_reviews"], [])
                self.assertLess(content.index('id="reviews"'), content.index('id="contact"'))

    def test_original_full_text_allowlist_dates_links_and_unchanged_metadata(self):
        before = self.get('/nl/')
        original = "<script>alert('x')</script>\n" + "Longword" * 25
        review = public_review(
            text=original, display_name="Original <Name>", owner_reply="PRIVATE_REPLY",
            car_description="PRIVATE_CAR",
            submitted_at=datetime(2026, 9, 5, 23, 30, tzinfo=timezone.utc),
        )
        for status in ('pending', 'rejected', 'unpublished'):
            Review.objects.create(**review_data(status=status, text=f'PRIVATE_{status}'))
        for lang, more in [
            ('nl', 'Lees meer'),
            ('fr', 'Lire la suite'),
            ('en', 'Read more'),
        ]:
            with self.subTest(lang=lang):
                response = self.get(f'/{lang}/')
                self.assertEqual(set(response.context['homepage_reviews'][0]), set(PUBLIC_FIELDS))
                self.assertEqual(response.context['homepage_reviews'][0]['text'], original)
                self.assertContains(response, 'Original &lt;Name&gt;')
                self.assertContains(response, 'datetime="2026-09-06"')
                self.assertNotContains(response, 'data-rotation')
                self.assertNotContains(response, 'data-previous')
                self.assertNotContains(response, 'data-next')
                self.assertContains(response, 'tabindex="0" role="region" aria-labelledby="home-reviews-title"')
                self.assertContains(response, f'>{more}<span')
                self.assertContains(response, {
                    'nl': 'Laatste 10 reviews:',
                    'fr': 'Les 10 dernières reviews :',
                    'en': 'Latest 10 reviews:',
                }[lang])
                self.assertContains(response, f'<a hidden href="/{lang}/reviews/?review={review.public_id}#review-{review.public_id}"')
                self.assertContains(response, '&lt;script&gt;')
                self.assertNotContains(response, 'PRIVATE_')
                self.assertNotContains(response, 'data-overflow')
        after = self.get('/nl/')
        for key in ('seo_title', 'seo_description', 'seo_canonical_url', 'seo_structured_data_json'):
            self.assertEqual(before.context[key], after.context[key])

    def test_rendered_limit_and_fresh_moderation(self):
        for count in range(13):
            response = self.get('/en/')
            self.assertContains(response, 'class="home-reviews__card"', count=min(count, 10))
            public_review()
        newest = Review.objects.first()
        Review.objects.filter(pk=newest.pk).update(status='unpublished')
        self.assertNotContains(self.get('/en/'), str(newest.public_id))
        self.assertContains(self.get('/fr/'), 'Anonyme')
        self.assertContains(self.get('/en/'), 'Anonymous')

    @override_settings(DEBUG=True)
    def test_preview_links_preserve_language_and_namespace(self):
        review = public_review()
        response = self.client.get('/preview/?lang=fr', HTTP_HOST='localhost')
        self.assertContains(response, 'href="/preview/reviews/?lang=fr"')
        self.assertContains(response, 'href="/preview/reviews/schrijven/?lang=fr"')
        self.assertContains(response, f'href="/preview/reviews/?lang=fr&amp;review={review.public_id}#review-{review.public_id}"')
