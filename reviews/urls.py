"""Canonical list links shared by views, language switching and metadata."""

from urllib.parse import urlencode

from django.urls import reverse
from django.utils.translation import override

from project.routing import is_local_preview_request, LOCAL_PUBLIC_NAMESPACE


def list_state(query):
    stars = query.getlist("stars")
    stars = (
        int(stars[0])
        if len(stars) == 1 and stars[0] in ("1", "2", "3", "4", "5")
        else None
    )
    pages = query.getlist("page")
    page = 1
    if len(pages) == 1 and pages[0].isascii() and pages[0].isdigit():
        # Cap huge integers without Python's string-to-int input limit.
        page = int((pages[0].lstrip("0") or "0")[:12]) or 1
    return stars, page


def list_url(request=None, *, language=None, stars=None, page=1, fragment=None):
    preview = request is not None and is_local_preview_request(request)
    namespace = LOCAL_PUBLIC_NAMESPACE if preview else "site_public"
    language = language or getattr(request, "LANGUAGE_CODE", "nl")
    with override(language):
        path = reverse(f"{namespace}:reviews")
    params = {}
    if preview and language != "nl":
        params["lang"] = language
    if stars is not None:
        params["stars"] = stars
    if page > 1:
        params["page"] = page
    if params:
        path += "?" + urlencode(params)
    if fragment:
        path += f"#review-{fragment}"
    return path
