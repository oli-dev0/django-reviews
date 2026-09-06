"""Safe review settings to adapt in the host project's settings module."""

INSTALLED_APPS += [  # noqa: F821
    "post_office",
    "reviews.apps.ReviewsConfig",
]

# Run inside UpdateCacheMiddleware so private responses are marked before caching.
MIDDLEWARE = [*MIDDLEWARE, "reviews.middleware.ReviewPrivacyMiddleware"]  # noqa: F821

REVIEWS_FORM_TOKEN_MAX_AGE_SECONDS = 1_800
REVIEWS_VERIFICATION_MAX_AGE_SECONDS = 900
REVIEWS_TRUSTED_PROXY_CIDRS = ["127.0.0.1/32", "::1/128"]
REVIEWS_ATTEMPT_WINDOW_SECONDS = 3_600
REVIEWS_IP_WINDOW_SECONDS = 86_400
REVIEWS_ATTEMPT_LIMIT = 5
REVIEWS_IP_LIMIT = 3
REVIEWS_MIN_FORM_FILL_SECONDS = 3
REVIEWS_ADMIN_HOST = "admin.example.test"
REVIEWS_SENDER_EMAIL = "reviews@example.com"
REVIEWS_OWNER_EMAIL = "owner@example.com"
