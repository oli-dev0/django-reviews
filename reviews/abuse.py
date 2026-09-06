"""Review protection contracts. Call inspect_submission only after CSRF validation."""

import secrets
import time
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum

from django.conf import settings
from django.core.signing import BadSignature, dumps, loads, salted_hmac
from django.db import DatabaseError, transaction
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from project.core import form_abuse
from project.core.client_ip import get_trusted_client_ip

from .constants import SUBMISSION_LANGUAGES, publication_notice
from .models import ReviewSubmissionQuota, ReviewSubmissionReceipt

FORM_TOKEN_SALT = "reviews.form-token"
VERIFICATION_TOKEN_SALT = "reviews.verification-token"
SUBMISSION_KEY_SALT = "reviews.submission-key"
CLIENT_IP_SALT = "reviews.client-ip"


class Outcome(StrEnum):
    ALLOWED = "allowed"
    REPLAY = "replay"
    VERIFICATION_REQUIRED = "verification_required"
    HONEYPOT_REJECTED = "honeypot_rejected"
    RATE_LIMITED = "rate_limited"
    UNAVAILABLE = "unavailable"


MESSAGES = {
    Outcome.VERIFICATION_REQUIRED: _(
        "Los de controlesom op en dien uw review opnieuw in."
    ),
    Outcome.HONEYPOT_REJECTED: _("Uw review is niet ingediend. Probeer het opnieuw."),
    Outcome.RATE_LIMITED: _("Te veel pogingen. Probeer het later opnieuw."),
    Outcome.UNAVAILABLE: _(
        "Indienen is tijdelijk niet mogelijk. Uw invoer blijft behouden. Probeer het opnieuw."
    ),
}


@dataclass(frozen=True)
class Attempt:
    token: str
    nonce: str
    issued_at: int
    expires_at: int
    language: str
    version: str
    snapshot: dict
    verification_required: bool


@dataclass(frozen=True)
class ProtectionDecision:
    outcome: Outcome
    attempt: Attempt | None = None
    challenge: form_abuse.VerificationChallenge | None = None

    @property
    def message(self):
        return MESSAGES.get(self.outcome, "")


def create_form_token(language, *, now=None, verification_required=False):
    issued_at = int(time.time() if now is None else now)
    notice = publication_notice(language)
    return dumps(
        {
            "nonce": secrets.token_urlsafe(24),
            "issued_at": issued_at,
            "expires_at": issued_at + settings.REVIEWS_FORM_TOKEN_MAX_AGE_SECONDS,
            "verification_required": verification_required,
            **notice,
        },
        salt=FORM_TOKEN_SALT,
    )


def read_signed_attempt(token):
    """Read historical evidence, including expired attempts for accepted replays."""
    try:
        data = loads(token, salt=FORM_TOKEN_SALT)
    except (BadSignature, TypeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    snapshot = data.get("snapshot")
    if (
        not isinstance(data.get("nonce"), str)
        or not data["nonce"]
        or type(data.get("issued_at")) is not int
        or type(data.get("expires_at")) is not int
        or data["expires_at"] <= data["issued_at"]
        or type(data.get("verification_required")) is not bool
        or data.get("language") not in SUBMISSION_LANGUAGES
        or not isinstance(data.get("version"), str)
        or not data["version"]
        or len(data["version"]) > 32
        or not isinstance(snapshot, dict)
        or set(snapshot) != {"text", "privacy_url", "contact_url"}
        or any(
            not isinstance(v, str) or not v.strip() or "\x00" in v
            for v in snapshot.values()
        )
    ):
        return None
    return Attempt(
        token=token,
        **{
            key: data[key]
            for key in (
                "nonce",
                "issued_at",
                "expires_at",
                "language",
                "version",
                "snapshot",
                "verification_required",
            )
        },
    )


def create_verification_challenge(nonce):
    return form_abuse.create_verification_challenge(nonce, salt=VERIFICATION_TOKEN_SALT)


def validate_verification(*, token, answer, submission_nonce):
    return form_abuse.validate_verification(
        token=token,
        answer=answer,
        submission_nonce=submission_nonce,
        salt=VERIFICATION_TOKEN_SALT,
        max_age=settings.REVIEWS_VERIFICATION_MAX_AGE_SECONDS,
    )


def hash_submission_nonce(nonce):
    return salted_hmac(SUBMISSION_KEY_SALT, nonce, algorithm="sha256").hexdigest()


def get_client_ip_hash(request):
    ip = get_trusted_client_ip(request, settings.REVIEWS_TRUSTED_PROXY_CIDRS)
    return salted_hmac(CLIENT_IP_SALT, ip, algorithm="sha256").hexdigest()


def lock_quota(ip_hash, *, now=None):
    """Caller owns the atomic block, including any eventual acceptance writes."""
    if not transaction.get_connection().in_atomic_block:
        raise transaction.TransactionManagementError(
            "Review quota locking requires an atomic block."
        )
    now = now or timezone.now()
    row, _created = ReviewSubmissionQuota.objects.select_for_update().get_or_create(
        ip_hash=ip_hash,
        defaults={
            "attempt_window_started_at": now,
            "accepted_window_started_at": now,
            "expires_at": now,
        },
    )
    for prefix, seconds in (
        ("attempt", settings.REVIEWS_ATTEMPT_WINDOW_SECONDS),
        ("accepted", settings.REVIEWS_IP_WINDOW_SECONDS),
    ):
        start = getattr(row, f"{prefix}_window_started_at")
        if now >= start + timedelta(seconds=seconds):
            setattr(row, f"{prefix}_window_started_at", now)
            setattr(row, f"{prefix}_count", 0)
    row.expires_at = max(
        row.attempt_window_started_at
        + timedelta(seconds=settings.REVIEWS_ATTEMPT_WINDOW_SECONDS),
        row.accepted_window_started_at
        + timedelta(seconds=settings.REVIEWS_IP_WINDOW_SECONDS),
    )
    row.save()
    return row


def consume_attempt(ip_hash, *, now=None):
    with transaction.atomic():
        row = lock_quota(ip_hash, now=now)
        if row.attempt_count >= settings.REVIEWS_ATTEMPT_LIMIT:
            return False
        row.attempt_count += 1
        row.save(update_fields=["attempt_count"])
        return True


def reserve_acceptance(ip_hash, *, now=None):
    """Ticket 03 must call inside the receipt/review transaction; errors propagate."""
    row = lock_quota(ip_hash, now=now)
    if row.accepted_count >= settings.REVIEWS_IP_LIMIT:
        return False
    row.accepted_count += 1
    row.save(update_fields=["accepted_count"])
    return True


def cleanup_expired(*, now=None, batch_size=100):
    now = now or timezone.now()
    batch_size = min(max(batch_size, 1), 100)
    # Lock before deletion so housekeeping cannot remove a concurrently renewed quota.
    with transaction.atomic():
        quotas = ReviewSubmissionQuota.objects.select_for_update().filter(
            expires_at__lte=now
        )
        ids = list(quotas.order_by("pk").values_list("pk", flat=True)[:batch_size])
        ReviewSubmissionQuota.objects.filter(pk__in=ids, expires_at__lte=now).delete()
        cutoff = now - timedelta(seconds=settings.REVIEWS_VERIFICATION_MAX_AGE_SECONDS)
        receipts = ReviewSubmissionReceipt.objects.select_for_update().filter(
            review__isnull=True,
            expires_at__lte=cutoff,
        )
        ids = list(receipts.order_by("pk").values_list("pk", flat=True)[:batch_size])
        ReviewSubmissionReceipt.objects.filter(
            pk__in=ids,
            review__isnull=True,
            expires_at__lte=cutoff,
        ).delete()


def inspect_submission(request, *, language, now=None):
    """No content writes. Returned evidence/challenge can redisplay the bound form.

    The caller must enforce CSRF first and validate visible fields before acceptance.
    ALLOWED is only a protection decision, never an acceptance reservation.
    """
    current = time.time() if now is None else now.timestamp()
    attempt = read_signed_attempt(request.POST.get("form_token", ""))
    trapped = (
        form_abuse.get_honeypot_outcome(request.POST.get("website", ""))
        == form_abuse.AbuseOutcome.HONEYPOT_REJECTED
    )
    try:
        if (
            attempt
            and ReviewSubmissionReceipt.objects.filter(
                nonce_hash=hash_submission_nonce(attempt.nonce),
            ).exists()
        ):
            return ProtectionDecision(Outcome.REPLAY, attempt)
        if not consume_attempt(get_client_ip_hash(request), now=now):
            return ProtectionDecision(
                Outcome.HONEYPOT_REJECTED if trapped else Outcome.RATE_LIMITED, attempt
            )
        cleanup_expired(now=now)
    except DatabaseError:
        return ProtectionDecision(Outcome.UNAVAILABLE, attempt)
    if trapped:
        return ProtectionDecision(Outcome.HONEYPOT_REJECTED, attempt)
    # Refresh never re-signs an old nonce or extends its absolute acceptance lifetime.
    if attempt is None or not attempt.issued_at <= current < attempt.expires_at:
        attempt = read_signed_attempt(
            create_form_token(language, now=current, verification_required=True)
        )
        return ProtectionDecision(
            Outcome.VERIFICATION_REQUIRED,
            attempt,
            create_verification_challenge(attempt.nonce),
        )
    challenge_token = request.POST.get("verification_token", "")
    if (
        attempt.verification_required
        or challenge_token
        or current - attempt.issued_at < settings.REVIEWS_MIN_FORM_FILL_SECONDS
    ):
        if not validate_verification(
            token=challenge_token,
            answer=request.POST.get("verification_answer", ""),
            submission_nonce=attempt.nonce,
        ):
            return ProtectionDecision(
                Outcome.VERIFICATION_REQUIRED,
                attempt,
                create_verification_challenge(attempt.nonce),
            )
    return ProtectionDecision(Outcome.ALLOWED, attempt)
