"""Protect review responses, including rejections before the view runs."""

from . import views


class ReviewPrivacyMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        match = getattr(request, "resolver_match", None)
        view = getattr(match, "func", None)
        if view in {views.review_create, views.review_success}:
            response["Cache-Control"] = "no-store"
            response["Referrer-Policy"] = "same-origin"
            response["X-Robots-Tag"] = "noindex, nofollow, noarchive"
        elif view == views.review_list and "review" in request.GET:
            response["Cache-Control"] = "no-store"
            response["Referrer-Policy"] = "same-origin"
            response["X-Robots-Tag"] = "noindex, follow"
        return response
