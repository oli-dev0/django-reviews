# Django Reviews Showcase

A copyable Django feature slice for moderated, multilingual customer reviews.
It also includes focused tests, host-integration snippets, and a small
frontend shell you can adapt.

## Demonstrates

- public listings for approved reviews, with rating filters and pagination;
- a server-rendered submission form with CSRF, signed form evidence, a
  honeypot, verification challenges, rate limits, and idempotent acceptance;
- immutable submission evidence and an explicit public-field allowlist;
- owner moderation, replies, deletion, durable notification state, and a clear
  recovery path when email delivery is uncertain;
- progressive enhancement for the form, text counters, review targeting, and
  a homepage carousel;
- Dutch, French, and English UI catalogs.

## Public boundary

This repository contains the `reviews` Django app and its focused tests. It is
a showcase and copyable implementation example, rather than a complete
website. It intentionally leaves out project settings, authentication, a
database, deployment files, and production data.

To integrate the app, your host project needs to provide these neutral
integration points:

- `project.core.form_abuse` and `project.core.client_ip` for challenge and
  trusted-client-IP helpers;
- `project.routing` with `is_local_preview_request`,
  `LOCAL_PUBLIC_NAMESPACE`, and `reverse_public`;
- `project.i18n.LANGUAGE_CHOICES`;
- `project.templatetags.site_tags` with `site_url` and `language_url` template
  tags;
- `project.admin_site` with `OwnerModelAdminMixin`, `admin_site`, and
  `is_authorized_owner`;
- `project.templatetags.site_csp` with `site_csp_nonce_attr`;
- a `site/base.html` template and the host project's public/admin URL
  namespaces (`site_public` and `site_admin`).

When you integrate the app, rename these imports or provide compatible
adapters. The review app also uses `django-post-office` for durable email
records, so the host project must include its migrations and configure a
transactional backend.

## Integration

1. Copy `reviews/` into your host project's import path.
2. Add `reviews.apps.ReviewsConfig` to `INSTALLED_APPS`.
3. Wire the three public views into the host's localized `site_public` URL
   namespace. The [host integration reference](./examples/host_integration/)
   includes a route snippet.
4. Provide the integration points above and the settings in
   [the settings example](./examples/host_integration/settings_example.py),
   including `ReviewPrivacyMiddleware`. Use [`.env.example`](./.env.example)
   for host-specific environment values.
5. Run migrations, collect the app's static files, and compile the locale
   catalogs from the host project.
6. Add the app's public and Admin templates to the host template contract.
7. Start with the [example frontend](./examples/frontend/README.md), then
   adapt `site/base.html` and its CSS to your host website.

The app reads `REVIEWS_*` settings for token lifetimes, rate limits, trusted
proxy ranges, the Admin host, and notification sender/recipient addresses.
It does not include default credentials or production hosts.

## Documentation

- [Implementation guide](./docs/implementation.md)
- [Services and selectors](./docs/services-selectors.md)
- [Database model](./docs/database.md)
- [Design decisions](./docs/decisions.md)
- [Localization](./docs/locale.md)
- [Testing](./docs/testing.md)

## Tests

This folder does not include a settings module, so the Python tests need a host
test project that installs the app and its documented adapters. After you
integrate the app, run:

```bash
python manage.py test tests
node --test tests/js/*.test.js
python manage.py makemigrations --check --dry-run
python manage.py check
```

The JavaScript tests only require Node.js. The Python tests are integration
oriented and are not expected to run from this folder alone.

## Security and privacy

Keep your Django `SECRET_KEY` private and use a strong value; signed form
tokens depend on it. Configure trusted proxy ranges conservatively, keep CSRF
protection enabled, and use a real transactional email backend. The app hashes
client IPs rather than storing them directly, keeps subject details out of
public rendering, and requires approval before publication. Check review
retention, privacy-notice links, email access, and Admin authorization against
your host project's legal and operational requirements.

See [`LICENSE`](./LICENSE) for the MIT license.
