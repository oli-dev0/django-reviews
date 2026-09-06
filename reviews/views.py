from django.db import transaction
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods, require_safe

from project.i18n import LANGUAGE_CHOICES
from project.routing import is_local_preview_request, reverse_public

from . import abuse, selectors, services
from .constants import publication_notice_display
from .forms import ReviewForm
from .urls import list_state, list_url


@require_safe
def review_list(request):
    lookup = "review" in request.GET
    unavailable = False
    if lookup:
        values = request.GET.getlist("review")
        target = selectors.target_page(values[0]) if len(values) == 1 else None
        if target:
            public_id, page_number = target
            return redirect(list_url(request, page=page_number, fragment=public_id))
        unavailable = True
        stars, page_number = None, 1
    else:
        stars, page_number = list_state(request.GET)
    statistics = selectors.global_statistics()
    for row in statistics["rating_breakdown"]:
        row["selected"] = stars == row["rating"]
        row["url"] = list_url(
            request,
            stars=None if row["selected"] else row["rating"],
        )
    page = selectors.review_page(stars=stars, page=page_number)
    normalized = list_url(request, stars=stars, page=page.number)
    if not lookup and request.get_full_path() != normalized:
        return redirect(normalized)
    request.review_state = {
        "stars": stars,
        "page": page.number,
        "count": statistics["count"],
        "lookup": lookup,
    }
    links = [
        {
            "label": number,
            "url": list_url(request, stars=stars, page=number),
            "current": number == page.number,
        }
        if isinstance(number, int)
        else {"label": number}
        for number in page.paginator.get_elided_page_range(page.number)
    ]
    response = render(
        request,
        "reviews/overview.html",
        {
            "reviews": page.object_list,
            "statistics": statistics,
            "matching_count": page.paginator.count,
            "page_number": page.number,
            "page_count": page.paginator.num_pages,
            "page_links": links if page.paginator.num_pages > 1 else [],
            "previous_url": list_url(
                request, stars=stars, page=page.previous_page_number()
            )
            if page.has_previous()
            else "",
            "next_url": list_url(request, stars=stars, page=page.next_page_number())
            if page.has_next()
            else "",
            "stars": stars,
            "ratings": range(5, 0, -1),
            "clear_url": list_url(request),
            "unavailable": unavailable,
            "suppress_review_analytics": lookup,
            "review_preview": is_local_preview_request(request),
        },
    )
    if stars is not None or not statistics["count"]:
        response["X-Robots-Tag"] = "noindex, follow"
    return response


def _form_response(
    request,
    *,
    data=None,
    attempt=None,
    challenge=None,
    message="",
    status=200,
    validate=False,
    target_language=None,
):
    language = request.LANGUAGE_CODE
    if attempt is None:
        attempt = abuse.read_signed_attempt(abuse.create_form_token(language))
    if data is not None:
        data = data.copy()
        data["form_token"] = attempt.token
        data["verification_token"] = challenge.token if challenge else ""
        form = ReviewForm(data) if validate else ReviewForm(initial=data)
    else:
        form = ReviewForm(initial={"form_token": attempt.token})
    if validate:
        form.is_valid()
    leave_url = ""
    if target_language:
        from project.templatetags.site_tags import language_url

        leave_url = language_url({"request": request}, target_language)
    return render(
        request,
        "reviews/form.html",
        {
            "form": form,
            "notice": attempt.snapshot,
            "notice_display": publication_notice_display(
                language, attempt.snapshot["privacy_url"]
            ),
            "challenge": challenge,
            "protection_message": message,
            "language_confirmation": bool(target_language),
            "leave_url": leave_url,
            "review_language_form": True,
            "review_languages": LANGUAGE_CHOICES,
        },
        status=status,
    )


@transaction.non_atomic_requests
@require_http_methods(["GET", "HEAD", "POST"])
@csrf_protect
def review_create(request):
    if request.method != "POST":
        return _form_response(request)
    # A native language button supplies the target; Submit/Stay supply intent.
    intent = (
        "change_language"
        if "target_language" in request.POST
        else request.POST.get("intent")
    )
    if intent in {"change_language", "stay"}:
        target = (
            request.POST.get("target_language") if intent == "change_language" else None
        )
        if target not in dict(LANGUAGE_CHOICES):
            target = None
        attempt = abuse.read_signed_attempt(request.POST.get("form_token", ""))
        if (
            attempt
            and not attempt.issued_at <= timezone.now().timestamp() < attempt.expires_at
        ):
            attempt = None
        challenge = None
        if attempt and request.POST.get("verification_token"):
            challenge = abuse.create_verification_challenge(attempt.nonce)
        return _form_response(
            request,
            data=request.POST,
            attempt=attempt,
            challenge=challenge,
            target_language=target,
        )
    decision = abuse.inspect_submission(request, language=request.LANGUAGE_CODE)
    if decision.outcome == abuse.Outcome.REPLAY:
        return redirect(reverse_public(request, "review_success"))
    form = ReviewForm(request.POST)
    valid = form.is_valid()
    message = decision.message
    status = {abuse.Outcome.RATE_LIMITED: 429, abuse.Outcome.UNAVAILABLE: 503}.get(
        decision.outcome, 200
    )
    if valid and decision.outcome == abuse.Outcome.ALLOWED:
        result = services.accept_review(
            protection=decision,
            content=form.content_data,
            ip_hash=abuse.get_client_ip_hash(request),
        )
        if result.accepted:
            return redirect(reverse_public(request, "review_success"))
        outcome = {
            services.AcceptanceOutcome.RATE_LIMITED: abuse.Outcome.RATE_LIMITED,
            services.AcceptanceOutcome.UNAVAILABLE: abuse.Outcome.UNAVAILABLE,
        }.get(result.outcome, abuse.Outcome.HONEYPOT_REJECTED)
        message = abuse.MESSAGES[outcome]
        status = {abuse.Outcome.RATE_LIMITED: 429, abuse.Outcome.UNAVAILABLE: 503}.get(
            outcome, 200
        )
    if (
        decision.challenge
        and decision.attempt.token == request.POST.get("form_token")
        and request.POST.get("verification_answer")
    ):
        message = _("Dat antwoord is niet juist. Probeer het opnieuw.")
    return _form_response(
        request,
        data=request.POST,
        attempt=decision.attempt,
        challenge=decision.challenge,
        message=message,
        status=status,
        validate=True,
    )


@require_safe
def review_success(request):
    return render(request, "reviews/success.html")
