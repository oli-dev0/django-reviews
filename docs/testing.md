# Testing

The Python tests cover validation, immutable submission evidence, abuse
protection, idempotent acceptance, moderation, replies, notification recovery,
public selectors, localized views, and Admin authorization. Regression tests
also cover privacy headers, page-cache exclusion, and submission commits when
the host enables `ATOMIC_REQUESTS`.

This showcase does not include a runnable Django settings module. After
integrating it into a host test project, run the focused suite:

```bash
python manage.py test tests
```

The host-dependent view, homepage, Admin, and SEO tests expect the routes,
templates, middleware, and OTP setup used in their fixtures. Adapt those
expectations to the host; the integration snippets alone do not supply a
complete test project. The concurrency tests in `test_services.py` and
`test_notifications.py` require PostgreSQL and are skipped on SQLite.

Run the JavaScript tests directly from this checkout:

```bash
node --test tests/js/*.test.js
```

These check response classification, carousel motion decisions, and text
normalization and counting. They do not exercise a real browser. Verify form
interaction, keyboard navigation, responsive layout, and carousel behavior
after integrating the frontend into the host.
