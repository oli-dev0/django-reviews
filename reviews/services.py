"""Acceptance entry point; callers enforce CSRF and obtain a protection decision."""

import logging
from dataclasses import dataclass
from datetime import datetime, timezone as datetime_timezone
from enum import StrEnum

from django.core.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError, transaction
from django.utils import timezone

from . import abuse, notifications
from .forms import ReviewForm
from .models import Review, ReviewSubmissionReceipt

logger = logging.getLogger(__name__)


class AcceptanceOutcome(StrEnum):
    ACCEPTED = "accepted"
    RATE_LIMITED = "rate_limited"
    INVALID = "invalid"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class AcceptanceResult:
    outcome: AcceptanceOutcome
    replay: bool = False

    @property
    def accepted(self):
        return self.outcome == AcceptanceOutcome.ACCEPTED


def accept_review(*, protection, content, ip_hash):
    """Accept validated content once, using only reverified signed evidence.

    Invoke outside an enclosing transaction: delivery must follow a real commit.
    No submitted content or identifiers are needed in the public success result.
    """
    attempt = abuse.read_signed_attempt(
        protection.attempt.token if protection.attempt else ""
    )
    if attempt is None:
        return AcceptanceResult(AcceptanceOutcome.INVALID)
    nonce_hash = abuse.hash_submission_nonce(attempt.nonce)
    review_id = None
    try:
        with transaction.atomic(durable=True):
            if ReviewSubmissionReceipt.objects.filter(nonce_hash=nonce_hash).exists():
                return AcceptanceResult(AcceptanceOutcome.ACCEPTED, replay=True)
            now = timezone.now()
            if (
                protection.outcome != abuse.Outcome.ALLOWED
                or not attempt.issued_at <= now.timestamp() < attempt.expires_at
            ):
                return AcceptanceResult(AcceptanceOutcome.INVALID)
            form = ReviewForm(
                {key: content.get(key) for key in ReviewForm.PUBLIC_FIELD_NAMES}
            )
            if not form.is_valid():
                return AcceptanceResult(AcceptanceOutcome.INVALID)
            # Serialize this IP, then recheck replay before consuming its quota.
            abuse.lock_quota(ip_hash, now=now)
            if ReviewSubmissionReceipt.objects.filter(nonce_hash=nonce_hash).exists():
                return AcceptanceResult(AcceptanceOutcome.ACCEPTED, replay=True)
            try:
                # A cross-IP nonce collision rolls back content AND reservation.
                with transaction.atomic():
                    if not abuse.reserve_acceptance(ip_hash, now=now):
                        return AcceptanceResult(AcceptanceOutcome.RATE_LIMITED)
                    review = Review.objects.create(
                        **form.content_data,
                        submitted_at=now,
                        submission_language=attempt.language,
                        publication_notice_version=attempt.version,
                        publication_notice_snapshot=attempt.snapshot,
                        publication_agreed_at=now,
                    )
                    ReviewSubmissionReceipt.objects.create(
                        nonce_hash=nonce_hash,
                        review=review,
                        accepted_at=now,
                        expires_at=datetime.fromtimestamp(
                            attempt.expires_at, tz=datetime_timezone.utc
                        ),
                    )
                    review_id = review.pk
            except IntegrityError:
                if ReviewSubmissionReceipt.objects.filter(
                    nonce_hash=nonce_hash
                ).exists():
                    return AcceptanceResult(AcceptanceOutcome.ACCEPTED, replay=True)
                raise
    except (DatabaseError, ValidationError):
        logger.warning("Review acceptance unavailable")
        return AcceptanceResult(AcceptanceOutcome.UNAVAILABLE)

    # Even failure to persist delivery status must never undo accepted success.
    try:
        notifications.send_owner_notification(review_id)
    except Exception:
        logger.warning("Review notification unavailable after acceptance")
    return AcceptanceResult(AcceptanceOutcome.ACCEPTED)


def require_owner(actor):
    from django.core.exceptions import PermissionDenied
    from project.admin_site import is_authorized_owner

    if (
        not is_authorized_owner(actor)
        or not getattr(actor, "is_verified", lambda: False)()
    ):
        raise PermissionDenied


def moderate_review(review_id, *, actor, action):
    require_owner(actor)
    transitions = {
        "approve": (set(Review.Status.values), Review.Status.APPROVED),
        "reject": (set(Review.Status.values), Review.Status.REJECTED),
        "reconsider": (
            {Review.Status.REJECTED, Review.Status.UNPUBLISHED},
            Review.Status.PENDING,
        ),
        "unpublish": ({Review.Status.APPROVED}, Review.Status.UNPUBLISHED),
    }
    if action not in transitions:
        raise ValidationError("Onbekende actie.")
    allowed, status = transitions[action]
    with transaction.atomic():
        review = Review.objects.select_for_update().get(pk=review_id)
        if review.status not in allowed:
            raise ValidationError(
                "Deze actie is niet beschikbaar voor de huidige status."
            )
        if review.status == status:
            return
        fields = {"status": status, "updated_at": timezone.now()}
        # First public availability, not private drafting or later reapproval.
        if (
            status == Review.Status.APPROVED
            and review.owner_reply
            and not review.reply_published_at
        ):
            fields["reply_published_at"] = fields["updated_at"]
        Review.objects.filter(pk=review.pk).update(**fields)


def save_reply(review_id, *, actor, text):
    from .validation import clean_review_text

    require_owner(actor)
    text = clean_review_text(text, max_length=1000, required=False)
    with transaction.atomic():
        review = Review.objects.select_for_update().get(pk=review_id)
        if not text and review.owner_reply:
            raise ValidationError(
                "Gebruik Antwoord verwijderen om het bestaande antwoord te verwijderen."
            )
        if text == review.owner_reply:
            return
        now = timezone.now()
        fields = {"owner_reply": text, "updated_at": now}
        if review.reply_published_at:
            fields["reply_updated_at"] = now
        elif review.status == Review.Status.APPROVED and text:
            fields["reply_published_at"] = now
        Review.objects.filter(pk=review.pk).update(**fields)


def remove_reply(review_id, *, actor):
    require_owner(actor)
    with transaction.atomic():
        review = Review.objects.select_for_update().get(pk=review_id)
        if review.owner_reply:
            Review.objects.filter(pk=review.pk).update(
                owner_reply="",
                reply_published_at=None,
                reply_updated_at=None,
                updated_at=timezone.now(),
            )


def delete_reviews(review_ids, *, actor):
    from post_office.models import Email

    require_owner(actor)
    with transaction.atomic():
        reviews = list(
            Review.objects.select_for_update().filter(pk__in=review_ids).order_by("pk")
        )
        # Even an expired claim can belong to a slow sender. Explicit retry must
        # reconcile it first; deleting here could race with transport completion.
        if any(review.notification_claimed_at for review in reviews):
            raise ValidationError(
                "Verzending is nog niet afgerond. Controleer de melding via Opnieuw proberen voordat u verwijdert."
            )
        ids = [review.pk for review in reviews]
        email_ids = [
            review.notification_email_id
            for review in reviews
            if review.notification_email_id
        ]
        expired_receipts = list(
            ReviewSubmissionReceipt.objects.filter(
                review_id__in=ids,
                expires_at__lte=timezone.now(),
            ).values_list("pk", flat=True)
        )
        Review.objects.filter(pk__in=ids).delete()
        Email.objects.filter(pk__in=email_ids).delete()
        ReviewSubmissionReceipt.objects.filter(
            pk__in=expired_receipts,
            review__isnull=True,
        ).delete()
