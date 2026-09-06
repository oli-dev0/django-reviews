# Implementation Guide

The app keeps the public flow server-rendered and separates request handling,
abuse decisions, persistence, notification delivery, and public presentation.

## Install the app

Copy `reviews/` into the host project and add `post_office` plus
`reviews.apps.ReviewsConfig` to `INSTALLED_APPS`. Run the app migrations and
collect static files. Compile the three locale catalogs when the host uses
compiled gettext files.

Install `reviews.middleware.ReviewPrivacyMiddleware` as shown in the
[settings example](../examples/host_integration/settings_example.py). It runs
inside Django's `UpdateCacheMiddleware`, when present, so privacy headers are
set before a response could be stored in the page cache.

The app imports neutral `project.*` adapters. Either provide modules with
those interfaces or change the imports to the equivalent host modules:

- `project.core.form_abuse` and `project.core.client_ip` provide the
  verification challenge and trusted client-IP helpers;
- `project.routing` provides `is_local_preview_request`,
  `LOCAL_PUBLIC_NAMESPACE`, and `reverse_public`;
- `project.i18n` provides `LANGUAGE_CHOICES`;
- `project.admin_site` provides `OwnerModelAdminMixin`, `admin_site`, and
  `is_authorized_owner`;
- `project.templatetags.site_tags` provides `site_url` and `language_url`;
- `project.templatetags.site_csp` provides `site_csp_nonce_attr`;
- the host provides `site/base.html`, a `site_public` namespace, and a
  `site_admin` namespace.

The required names and safe example values are shown in
[`examples/host_integration/`](../examples/host_integration/).

## Routes

The app's `reviews.urls` module contains canonical list-link helpers. The host
maps the views into its own localized URL namespace so the app can preserve the
site's language and routing rules:

```python
from django.urls import path
from reviews import views

urlpatterns = [
    path("reviews/", views.review_list, name="reviews"),
    path("reviews/schrijven/", views.review_create, name="review_create"),
    path("reviews/bedankt/", views.review_success, name="review_success"),
]
```

Include these patterns as `site_public` inside the host's normal language
patterns. Register the app on the host's `site_admin` instance rather than
Django's default Admin site.

## Request and data flow

1. A `GET` creates a fresh signed form token containing the language and the
   publication-notice snapshot.
2. A `POST` checks CSRF before feature work, evaluates abuse protection, and
   validates the explicit public fields. It presents a verification challenge
   when required and preserves entered content on validation failures.
3. `services.accept_review()` rechecks the signed attempt, consumes the
   bounded quota, creates a pending review, and writes a replay receipt in one
   durable transaction.
4. Notification delivery starts only after the accepted database transaction.
   Post Office state is persisted and uncertain delivery is left for an
   explicit verified-owner retry.
5. `selectors.published_reviews()` filters to approved rows. The homepage and
   paginated selectors project those rows through the public field allowlist
   in `rendering.py`, returning dictionaries rather than model instances.

The submission view opts out of host `ATOMIC_REQUESTS` so the acceptance
service can own its durable commit. Notification delivery is synchronous;
transport latency can delay the response even after the review is saved.
An explicit retry consults the linked email status before using stored review
notification state, so a queued email that later fails can be retried.

## Public listing and response privacy

The listing shows 30 approved reviews per page, ordered by submission time
and primary key, newest first. Rating filters affect the list; statistics
still cover all approved reviews. The homepage selector returns the latest
10 approved reviews. A `review` query parameter locates a public review and
redirects to its current page and fragment; missing targets show a generic
unavailability message.

`ReviewPrivacyMiddleware` marks form and success responses `no-store`, with
a same-origin referrer policy and `noindex, nofollow, noarchive`. Lookup
responses also use `no-store` and the same referrer policy, with
`noindex, follow`. This includes CSRF and method rejections. Filtered and
empty listings receive `noindex, follow` from the list view. Other page
metadata belongs to the host template and routing integration.

## Frontend

The app ships complete review templates and static behavior, but the parent
`site/base.html` belongs to the host. The [frontend example](../examples/frontend/)
provides a small accessible shell with the CSS variables and button styles the
review pages expect. It is intentionally easy to replace.

## Host responsibilities

The host supplies owner authentication and OTP verification, trusted-proxy
configuration, the transactional email backend, and public privacy/contact
routes. Review retention policy and deployment remain host decisions; the
app's cleanup only removes expired quotas and eligible detached receipts.
