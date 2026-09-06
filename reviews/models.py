from uuid import uuid4

from django.core.exceptions import ValidationError
from django.core.validators import MaxLengthValidator, ProhibitNullCharactersValidator
from django.db import models, router
from django.utils import timezone

from .constants import SUBMISSION_LANGUAGES
from .validation import TEXT_LIMITS, clean_review_text


IMMUTABLE_FIELDS = frozenset(
    {
        "id",
        "public_id",
        "rating",
        "display_name",
        "car_description",
        "text",
        "submitted_at",
        "submission_language",
        "publication_notice_version",
        "publication_notice_snapshot",
        "publication_agreed_at",
    }
)


class ReviewQuerySet(models.QuerySet):
    def update(self, **kwargs):
        if IMMUTABLE_FIELDS.intersection(kwargs):
            raise ValidationError(
                "Oorspronkelijke inzendgegevens kunnen niet worden gewijzigd."
            )
        return super().update(**kwargs)

    def bulk_update(self, objs, fields, batch_size=None):
        if IMMUTABLE_FIELDS.intersection(fields):
            raise ValidationError(
                "Oorspronkelijke inzendgegevens kunnen niet worden gewijzigd."
            )
        return super().bulk_update(objs, fields, batch_size=batch_size)

    def bulk_create(self, objs, **kwargs):
        objs = list(objs)
        if kwargs.get("update_conflicts"):
            raise ValidationError("Bestaande reviews kunnen niet worden overschreven.")
        for obj in objs:
            obj.full_clean()
        return super().bulk_create(objs, **kwargs)


class Review(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "In afwachting"
        APPROVED = "approved", "Goedgekeurd"
        REJECTED = "rejected", "Afgewezen"
        UNPUBLISHED = "unpublished", "Niet gepubliceerd"

    class NotificationStatus(models.TextChoices):
        PENDING = "pending", "In afwachting"
        QUEUED = "queued", "In wachtrij"
        SENT = "sent", "Verzonden"
        FAILED = "failed", "Mislukt"

    class NotificationErrorCategory(models.TextChoices):
        PREPARATION = "preparation", "Voorbereiding mislukt"
        DISPATCH = "dispatch", "Verzending mislukt"
        RECONCILIATION = "reconciliation", "Statuscontrole mislukt"

    public_id = models.UUIDField(default=uuid4, unique=True, editable=False)
    rating = models.PositiveSmallIntegerField(
        "Beoordeling", choices=[(n, str(n)) for n in range(1, 6)]
    )
    display_name = models.CharField("Naam", max_length=30, blank=True, default="")
    car_description = models.CharField("Auto", max_length=30)
    text = models.TextField(
        "Review",
        validators=[MaxLengthValidator(255), ProhibitNullCharactersValidator()],
    )
    status = models.CharField(
        "Status", max_length=16, choices=Status.choices, default=Status.PENDING
    )
    submitted_at = models.DateTimeField(default=timezone.now, editable=False)
    updated_at = models.DateTimeField(auto_now=True)
    submission_language = models.CharField(
        max_length=2, choices=[(code, code) for code in SUBMISSION_LANGUAGES]
    )
    publication_notice_version = models.CharField(max_length=32, editable=False)
    publication_notice_snapshot = models.JSONField(editable=False)
    publication_agreed_at = models.DateTimeField(editable=False)
    owner_reply = models.TextField(
        "Antwoord",
        blank=True,
        default="",
        validators=[MaxLengthValidator(1000), ProhibitNullCharactersValidator()],
    )
    reply_published_at = models.DateTimeField(null=True, blank=True)
    reply_updated_at = models.DateTimeField(null=True, blank=True)
    notification_email = models.OneToOneField(
        "post_office.Email",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="review_notification",
    )
    notification_status = models.CharField(
        max_length=16,
        choices=NotificationStatus.choices,
        default=NotificationStatus.PENDING,
    )
    notification_claimed_at = models.DateTimeField(null=True, blank=True)
    notification_sent_at = models.DateTimeField(null=True, blank=True)
    notification_failed_at = models.DateTimeField(null=True, blank=True)
    notification_error_category = models.CharField(
        max_length=32, blank=True, default="", choices=NotificationErrorCategory.choices
    )

    objects = ReviewQuerySet.as_manager()

    class Meta:
        ordering = ("-submitted_at", "-pk")
        verbose_name = "review"
        verbose_name_plural = "reviews"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(rating__gte=1, rating__lte=5),
                name="reviews_rating_range",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    status__in=("pending", "approved", "rejected", "unpublished")
                ),
                name="reviews_status_valid",
            ),
        ]
        indexes = [
            models.Index(
                fields=["status", "-submitted_at", "-id"],
                name="reviews_status_submitted",
            )
        ]

    def __str__(self):
        return f"Review {self.car_description}"

    def clean_fields(self, exclude=None):
        errors = {}
        for field, limit in TEXT_LIMITS.items():
            if field in (exclude or ()):
                continue
            try:
                setattr(
                    self,
                    field,
                    clean_review_text(
                        getattr(self, field),
                        max_length=limit,
                        required=field in {"car_description", "text"},
                    ),
                )
            except ValidationError as error:
                errors[field] = error.messages
        try:
            super().clean_fields(exclude=exclude)
        except ValidationError as error:
            errors.update(error.message_dict)
        if errors:
            raise ValidationError(errors)

    def clean(self):
        super().clean()
        errors = {}
        snapshot = self.publication_notice_snapshot
        # Keep historical wording, not a reconstruction from today's catalogs.
        if (
            not isinstance(snapshot, dict)
            or set(snapshot) != {"text", "privacy_url", "contact_url"}
            or any(
                not isinstance(value, str) or not value.strip() or "\x00" in value
                for value in snapshot.values()
            )
        ):
            errors["publication_notice_snapshot"] = (
                "Bewaar de volledige publicatiemelding en links."
            )
        for field in ("submitted_at", "publication_agreed_at"):
            value = getattr(self, field)
            if value is not None and timezone.is_naive(value):
                errors[field] = "Gebruik een datum met tijdzone."
        if not self._state.adding:
            using = self._state.db or router.db_for_read(type(self), instance=self)
            original = (
                type(self)
                .objects.using(using)
                .filter(pk=self.pk)
                .values(*IMMUTABLE_FIELDS)
                .first()
            )
            if original is None:
                errors["id"] = "Deze review bestaat niet meer."
            else:
                for field in IMMUTABLE_FIELDS:
                    if getattr(self, field) != original[field]:
                        errors[field] = (
                            "Oorspronkelijke inzendgegevens kunnen niet worden gewijzigd."
                        )
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        # Exclude original evidence even on ordinary saves; lifecycle services use
        # targeted update_fields/QuerySet.update to avoid overwriting other state.
        if not self._state.adding:
            fields = kwargs.get("update_fields")
            if fields is not None and IMMUTABLE_FIELDS.intersection(fields):
                raise ValidationError(
                    "Oorspronkelijke inzendgegevens kunnen niet worden gewijzigd."
                )
            if fields is None:
                kwargs["update_fields"] = [
                    f.name
                    for f in self._meta.concrete_fields
                    if f.name not in IMMUTABLE_FIELDS
                ]
        return super().save(*args, **kwargs)


class ReviewSubmissionReceipt(models.Model):
    nonce_hash = models.CharField(max_length=64, unique=True)
    accepted_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()
    review = models.OneToOneField(
        Review,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="submission_receipt",
    )

    class Meta:
        verbose_name = "reviewontvangstbewijs"
        verbose_name_plural = "reviewontvangstbewijzen"


class ReviewSubmissionQuota(models.Model):
    ip_hash = models.CharField(max_length=64, unique=True)
    attempt_window_started_at = models.DateTimeField()
    attempt_count = models.PositiveIntegerField(default=0)
    accepted_window_started_at = models.DateTimeField()
    accepted_count = models.PositiveIntegerField(default=0)
    expires_at = models.DateTimeField(db_index=True)

    class Meta:
        verbose_name = "interne reviewlimiet"
        verbose_name_plural = "interne reviewlimieten"
