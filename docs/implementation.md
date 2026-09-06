# Implementation Guide

The app keeps the public flow server-rendered and separates request handling,
abuse decisions, persistence, notification delivery, and public presentation.

## Install the app

Copy `reviews/` into the host project and add `post_office` plus
`reviews.apps.ReviewsConfig` to `INSTALLED_APPS`. Run the app migrations and
collect static files. Compile the three locale catalogs when the host uses
compiled gettext files.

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
2. A `POST` validates the explicit public fields, checks CSRF and abuse state,
   and presents a verification challenge when required.
3. `services.accept_review()` rechecks the signed attempt, consumes the
   bounded quota, creates a pending review, and writes a replay receipt in one
   durable transaction.
4. Notification delivery starts only after the accepted database transaction.
   Post Office state is persisted and uncertain delivery is left for an
   explicit verified-owner retry.
5. `selectors.published_reviews()` is the public visibility boundary. It
   returns only approved rows and an explicit allowlist of fields.

## Frontend

The app ships complete review templates and static behavior, but the parent
`site/base.html` belongs to the host. The [frontend example](../examples/frontend/)
provides a small accessible shell with the CSS variables and button styles the
review pages expect. It is intentionally easy to replace.

## Known boundaries

- No JSON or DRF API is included.
- No authentication, account system, or mobile client is included.
- No background worker is required, but synchronous notification preparation
  can add request latency.
- No privacy-policy, retention, or deployment implementation is included.
- Admin authorization and trusted-proxy behavior remain host responsibilities.
