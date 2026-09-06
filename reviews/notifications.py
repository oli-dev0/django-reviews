"""Durable owner email with short claims and explicit recovery of uncertain sends."""

import logging
from dataclasses import dataclass
from datetime import timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone, translation
from post_office import mail
from post_office.models import STATUS


from .models import Review

logger = logging.getLogger(__name__)
CLAIM_LIFETIME = timedelta(minutes=15)


@dataclass(frozen=True)
class NotificationResult:
    status: str
    retryable: bool = False
    error: str = ""


def effective_notification_status(review):
    if review.notification_email_id:
        status = review.notification_email.status
        if status == STATUS.sent:
            return Review.NotificationStatus.SENT
        if status in {STATUS.queued, STATUS.requeued}:
            return Review.NotificationStatus.QUEUED
        if status == STATUS.failed:
            return Review.NotificationStatus.FAILED
    return review.notification_status


def _body(review):
    submitted = timezone.localtime(review.submitted_at, ZoneInfo("Europe/Brussels"))
    path = reverse("site_admin:reviews_review_change", args=[review.pk])
    url = f"https://{settings.REVIEWS_ADMIN_HOST}{path}"
    return "\n".join(
        [
            f"Naam: {review.display_name or 'Anoniem'}",
            f"Beoordeling: {review.rating}/5",
            f"Auto: {review.car_description}",
            f"Ingediend op: {submitted:%d/%m/%Y %H:%M}",
            "",
            "Review:",
            review.text,
            "",
            f"Review bekijken: {url}",
        ]
    )


def _update(review_id, **fields):
    Review.objects.filter(pk=review_id).update(**fields)


def _reconcile(review, email):
    status = effective_notification_status(review)
    fields = {
        "notification_status": status,
        "notification_claimed_at": None,
        "notification_error_category": "",
        "notification_failed_at": None,
    }
    if email.status == STATUS.sent:
        fields["notification_sent_at"] = review.notification_sent_at or timezone.now()
    _update(review.pk, **fields)
    return NotificationResult(status)


def _prepare(review_id, *, retry):
    now = timezone.now()
    # Deletion locks this same row and refuses outstanding dispatch claims.
    with transaction.atomic(durable=True):
        review = Review.objects.select_for_update().filter(pk=review_id).first()
        if review is None:
            return None, None, NotificationResult("missing")
        email = review.notification_email
        if email and email.status in {STATUS.sent, STATUS.queued, STATUS.requeued}:
            return None, None, _reconcile(review, email)
        # Only fall back to stored state when the durable email is gone.
        if email is None and review.notification_status in {
            Review.NotificationStatus.SENT,
            Review.NotificationStatus.QUEUED,
        }:
            return None, None, NotificationResult(review.notification_status)
        if (
            review.notification_claimed_at
            and review.notification_claimed_at > now - CLAIM_LIFETIME
        ):
            return None, None, NotificationResult("in_progress")
        # An existing null-status email might already have reached SMTP. Only an
        # explicit owner retry may resend it after the claim has expired.
        if email and email.status is None and not retry:
            return None, None, NotificationResult("uncertain", True, "dispatch")
        if email is None:
            validate_email(settings.REVIEWS_SENDER_EMAIL)
            validate_email(settings.REVIEWS_OWNER_EMAIL)
            with translation.override("nl"):
                body = _body(review)
                email = mail.create(
                    sender=settings.REVIEWS_SENDER_EMAIL,
                    recipients=[settings.REVIEWS_OWNER_EMAIL],
                    subject="Nieuwe review wacht op goedkeuring",
                    message="",
                    backend="transactional",
                    priority="now",
                )
            # mail.create parses Django templates; assign author content literally.
            email.message = body
            email.save(update_fields=["message"])
        else:
            email.status = None
            email.save(update_fields=["status"])
        _update(
            review.pk,
            notification_email_id=email.pk,
            notification_claimed_at=now,
            notification_status=Review.NotificationStatus.PENDING,
            notification_error_category="",
            notification_failed_at=None,
        )
        return email, now, None


def _failure(review_id, category, *, claim=None, uncertain=False):
    # A status-write failure is recoverable from the linked email and stale claim.
    try:
        rows = Review.objects.filter(pk=review_id)
        if claim is not None:
            rows = rows.filter(notification_claimed_at=claim)
        else:
            rows = rows.filter(
                Q(notification_claimed_at__isnull=True)
                | Q(notification_claimed_at__lte=timezone.now() - CLAIM_LIFETIME)
            ).exclude(notification_status__in={"sent", "queued"})
        fields = {
            "notification_status": Review.NotificationStatus.FAILED,
            "notification_error_category": category,
            "notification_failed_at": timezone.now(),
        }
        if not uncertain:
            fields["notification_claimed_at"] = None
        rows.update(**fields)
    except Exception:
        pass
    logger.warning("Review notification failure: %s", category)
    return NotificationResult("uncertain" if uncertain else "failed", True, category)


def _send(review_id, *, retry=False):
    try:
        email, claim, result = _prepare(review_id, retry=retry)
    except Exception:
        return _failure(review_id, "preparation")
    if result is not None:
        return result
    try:
        # commit=False avoids Post Office logging raw transport exception bodies.
        # Persist status ourselves; a raised send has an uncertain delivery outcome.
        status = email.dispatch(commit=False)
    except Exception:
        return _failure(review_id, "dispatch", claim=claim, uncertain=True)
    try:
        email.status = status
        email.save(update_fields=["status"])
        with transaction.atomic():
            review = (
                Review.objects.select_for_update()
                .filter(pk=review_id, notification_claimed_at=claim)
                .first()
            )
            if review is None:
                return NotificationResult("missing")
            if status in {STATUS.sent, STATUS.queued, STATUS.requeued}:
                return _reconcile(review, email)
        return _failure(review_id, "dispatch", claim=claim)
    except Exception:
        return _failure(review_id, "reconciliation", claim=claim, uncertain=True)


def send_owner_notification(review_id):
    """Called once after acceptance; no signals or automatic uncertain retries."""
    return _send(review_id)


def retry_owner_notification(review_id, *, actor):
    """Explicit verified-owner retry; the Admin adapter also enforces POST."""
    from .services import require_owner

    require_owner(actor)
    return _send(review_id, retry=True)
