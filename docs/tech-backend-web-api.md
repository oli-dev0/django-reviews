# Reviews Backend and Web

`reviews.urls` exposes the list, write, and success views. The views are
host-aware through the host project's routing helpers and preserve the active
language. Public list responses are private-cacheable only where the host page
contract permits; filtered, lookup, and empty-state metadata is handled by the
view and SEO helpers.

`ReviewForm` is an explicit allowlist for rating, optional display name, car
description, and review text. Cleaning normalizes text before applying limits.
The form token signs the submission language and publication-notice snapshot;
the honeypot, signed attempt, arithmetic challenge, CSRF, and IP quotas are
checked before acceptance.

`services.accept_review()` performs idempotent, transactional creation of a
pending review and submission receipt, then starts owner notification after
the database commit. Notification delivery uses the existing Post Office
transactional backend and has durable status plus explicit owner retry for
recoverable failures.

The public selector exposes only approved rows, with global statistics, exact
star filtering, stable newest-first pagination, and a bounded homepage query.
No DRF or other public API is implemented; see [`api.md`](./api.md).
