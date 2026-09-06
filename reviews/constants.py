from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils.translation import gettext, gettext_noop, override


SUBMISSION_LANGUAGES = ("nl", "fr", "en")
PUBLICATION_NOTICE_VERSION = "1"
PUBLICATION_NOTICE_BODY = gettext_noop(
    "Door uw review in te dienen, gaat u akkoord met publicatie van uw review, naam (indien ingevuld) en datum na goedkeuring. Uw autogegevens blijven privé."
)
PUBLICATION_NOTICE_PRIVACY_PREFIX = gettext_noop("Lees onze")
PUBLICATION_NOTICE_PRIVACY_LABEL = gettext_noop("privacyverklaring")


def publication_notice_display(language, privacy_url):
    with override(language):
        return {
            "body": gettext(PUBLICATION_NOTICE_BODY),
            "privacy_prefix": gettext(PUBLICATION_NOTICE_PRIVACY_PREFIX),
            "privacy_label": gettext(PUBLICATION_NOTICE_PRIVACY_LABEL),
            "privacy_url": privacy_url,
        }


def publication_notice(language):
    """Return the same plain-text evidence for display and eventual token signing."""
    if language not in SUBMISSION_LANGUAGES:
        raise ValidationError({"submission_language": "Kies een ondersteunde taal."})
    with override(language):
        return {
            "version": PUBLICATION_NOTICE_VERSION,
            "language": language,
            "snapshot": {
                "text": " ".join(
                    (
                        gettext(PUBLICATION_NOTICE_BODY),
                        gettext(PUBLICATION_NOTICE_PRIVACY_PREFIX),
                        f"{gettext(PUBLICATION_NOTICE_PRIVACY_LABEL)}.",
                    )
                ),
                "privacy_url": reverse("site_public:privacy"),
                "contact_url": reverse("site_public:contact"),
            },
        }
