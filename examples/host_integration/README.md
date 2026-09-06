# Host Integration Reference

These snippets are intended for an existing Django project. Adapt the module
paths and URL prefixes to the host's conventions.

1. Copy `reviews/` into the host project.
2. Add `post_office` and `reviews.apps.ReviewsConfig` to `INSTALLED_APPS`.
3. Add the settings in `settings_example.py`, using real addresses only in
   the host environment. Include its `ReviewPrivacyMiddleware` entry after
   `UpdateCacheMiddleware` if the host uses Django's page cache.
4. Include the public view patterns from `urls.py` inside the host's localized
   `site_public` namespace.
5. Register the app on the host's `site_admin` instance and provide the
   `project.*` adapters listed in the
   [implementation guide](../../docs/implementation.md).
6. Run migrations, collect static files, and compile locale catalogs.
7. Copy the example frontend shell if the host does not already provide a
   compatible `site/base.html`.

The app is intentionally not a complete Django project. The Python tests run
after these host contracts are available; the JavaScript tests can run directly
from the showcase folder.
