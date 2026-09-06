from django.utils.translation import gettext as _


PUBLIC_FIELDS = ("public_id", "display_name", "rating", "text", "submitted_at")
REPLY_FIELDS = ("owner_reply", "reply_published_at", "reply_updated_at")


def render_review(row, *, include_reply=False):
    # Deliberate allowlist: never expose model instances or moderation evidence.
    fields = PUBLIC_FIELDS + (REPLY_FIELDS if include_reply else ())
    result = {field: row[field] for field in fields}
    result["display_name"] = result["display_name"] or _("Anoniem")
    return result
