from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.http import HttpResponseNotAllowed, HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.template.response import TemplateResponse
from django.urls import path, reverse
from post_office.models import STATUS

from project.admin_site import OwnerModelAdminMixin, admin_site
from . import notifications, services
from .models import Review
from .validation import clean_review_text


class ReplyForm(forms.Form):
    owner_reply = forms.CharField(
        label="Antwoord",
        required=False,
        strip=False,
        widget=forms.Textarea(
            attrs={"rows": 10, "aria-describedby": "reply-count reply-warning"}
        ),
    )

    def clean_owner_reply(self):
        try:
            return clean_review_text(
                self.cleaned_data["owner_reply"], max_length=1000, required=False
            )
        except ValidationError:
            raise ValidationError(
                "Gebruik maximaal 1.000 tekens en geen ongeldige tekens."
            ) from None


class DeliveryFilter(admin.SimpleListFilter):
    title = "Bezorging"
    parameter_name = "delivery"

    def lookups(self, request, model_admin):
        return Review.NotificationStatus.choices

    def queryset(self, request, queryset):
        value = self.value()
        statuses = {
            "sent": [STATUS.sent],
            "queued": [STATUS.queued, STATUS.requeued],
            "failed": [STATUS.failed],
        }
        if value not in Review.NotificationStatus.values:
            return queryset
        authoritative = Q(
            notification_email__status__in=[
                STATUS.sent,
                STATUS.queued,
                STATUS.requeued,
                STATUS.failed,
            ]
        )
        return queryset.filter(
            Q(notification_email__status__in=statuses.get(value, []))
            | (~authoritative & Q(notification_status=value))
        )


@admin.register(Review, site=admin_site)
class ReviewAdmin(OwnerModelAdminMixin, admin.ModelAdmin):
    admin_icon = "admin-icon-heart"
    list_display = (
        "__str__",
        "status",
        "rating",
        "display_name",
        "submission_date",
        "delivery",
    )
    list_filter = ("status", "rating", DeliveryFilter)
    actions = ("approve", "reject", "reconsider", "unpublish", "retry")
    change_form_template = "reviews/admin/change_form.html"
    change_list_template = "reviews/admin/change_list.html"
    delete_confirmation_template = "reviews/admin/delete_confirmation.html"
    readonly_fields = tuple(field.name for field in Review._meta.fields)

    class Media:
        js = ("reviews/text-counter.js", "reviews/admin-reply.js")
        css = {"all": ("reviews/admin.css",)}

    def has_add_permission(self, request):
        return False

    def get_actions(
        self, request, action_location=admin.ActionLocation.CHANGE_LIST
    ):
        actions = super().get_actions(request, action_location)
        # Single deletion keeps the confirmation and coordinated cleanup explicit.
        actions.pop("delete_selected", None)
        return actions

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("notification_email")

    @admin.display(description="Ingediend op", ordering="submitted_at")
    def submission_date(self, obj):
        return obj.submitted_at

    @admin.display(description="Bezorging")
    def delivery(self, obj):
        return dict(Review.NotificationStatus.choices)[
            notifications.effective_notification_status(obj)
        ]

    def get_urls(self):
        return [
            path(
                "<int:object_id>/approve/",
                self.admin_site.admin_view(self.approve_view),
                name="reviews_review_approve",
            ),
            path(
                "<int:object_id>/reject/",
                self.admin_site.admin_view(self.reject_view),
                name="reviews_review_reject",
            ),
            path(
                "<int:object_id>/reply/",
                self.admin_site.admin_view(self.reply_view),
                name="reviews_review_reply",
            )
        ] + super().get_urls()

    def _moderate_view(self, request, object_id, action):
        if not self._authorized(request):
            raise PermissionDenied
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        review = get_object_or_404(self.get_queryset(request), pk=object_id)
        try:
            services.moderate_review(review.pk, actor=request.user, action=action)
        except ValidationError as error:
            self.message_user(request, " ".join(error.messages), messages.ERROR)
        else:
            self.log_change(request, review, "Moderatiestatus gewijzigd.")
            self.message_user(request, "Moderatie verwerkt.", messages.SUCCESS)
        return HttpResponseRedirect(
            reverse("site_admin:reviews_review_change", args=[review.pk])
        )

    def approve_view(self, request, object_id):
        return self._moderate_view(request, object_id, "approve")

    def reject_view(self, request, object_id):
        return self._moderate_view(request, object_id, "reject")

    def _moderate(self, request, queryset, action):
        for review in queryset:
            try:
                services.moderate_review(review.pk, actor=request.user, action=action)
            except ValidationError as error:
                self.message_user(request, " ".join(error.messages), messages.ERROR)
            else:
                self.log_change(request, review, "Moderatiestatus gewijzigd.")
        self.message_user(request, "Moderatie verwerkt.", messages.SUCCESS)

    @admin.action(description="Goedkeuren")
    def approve(self, request, queryset):
        self._moderate(request, queryset, "approve")

    @admin.action(description="Afwijzen")
    def reject(self, request, queryset):
        self._moderate(request, queryset, "reject")

    @admin.action(description="Opnieuw beoordelen")
    def reconsider(self, request, queryset):
        self._moderate(request, queryset, "reconsider")

    @admin.action(description="Publicatie intrekken")
    def unpublish(self, request, queryset):
        self._moderate(request, queryset, "unpublish")

    @admin.action(description="Melding opnieuw proberen / status controleren")
    def retry(self, request, queryset):
        for review in queryset:
            result = notifications.retry_owner_notification(
                review.pk, actor=request.user
            )
            self.log_change(
                request, review, "Melding gecontroleerd / opnieuw geprobeerd."
            )
            label = dict(Review.NotificationStatus.choices).get(
                result.status,
                {
                    "in_progress": "Verzending is bezig.",
                    "uncertain": "Bezorging is onzeker. Probeer later opnieuw.",
                    "missing": "Review bestaat niet meer.",
                }.get(result.status, "Melding kon niet worden verwerkt."),
            )
            self.message_user(
                request, label, messages.WARNING if result.retryable else messages.INFO
            )

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        if request.method == "POST":
            if not self._authorized(request):
                raise PermissionDenied
            return HttpResponseNotAllowed(["GET", "HEAD"])
        context = {
            "show_save": False,
            "show_save_and_continue": False,
            "show_save_and_add_another": False,
        }
        return super().changeform_view(
            request, object_id, form_url, {**context, **(extra_context or {})}
        )

    def reply_view(self, request, object_id):
        if not self._authorized(request):
            raise PermissionDenied
        if request.method not in {"GET", "HEAD", "POST"}:
            return HttpResponseNotAllowed(["GET", "HEAD", "POST"])
        review = get_object_or_404(self.get_queryset(request), pk=object_id)
        form = ReplyForm(
            request.POST if request.method == "POST" else None,
            initial={"owner_reply": review.owner_reply},
        )
        if request.method == "POST" and form.is_valid():
            try:
                if request.POST.get("operation") == "remove":
                    services.remove_reply(review.pk, actor=request.user)
                elif request.POST.get("operation") == "save":
                    services.save_reply(
                        review.pk,
                        actor=request.user,
                        text=form.cleaned_data["owner_reply"],
                    )
                else:
                    raise ValidationError("Kies een geldige actie.")
            except ValidationError as error:
                form.add_error(None, error)
            else:
                self.log_change(
                    request,
                    review,
                    "Antwoord verwijderd."
                    if request.POST["operation"] == "remove"
                    else "Antwoord opgeslagen.",
                )
                self.message_user(request, "Antwoord verwerkt.", messages.SUCCESS)
                return HttpResponseRedirect(
                    reverse(
                        "site_admin:reviews_review_change", args=[review.pk]
                    )
                )
        return TemplateResponse(
            request,
            "reviews/admin/reply.html",
            {
                **self.admin_site.each_context(request),
                "opts": self.opts,
                "original": review,
                "title": "Antwoord beheren",
                "form": form,
                "media": self.media,
            },
        )

    def delete_model(self, request, obj):
        services.delete_reviews([obj.pk], actor=request.user)

    def delete_queryset(self, request, queryset):
        services.delete_reviews(
            list(queryset.values_list("pk", flat=True)), actor=request.user
        )

    def delete_view(self, request, object_id, extra_context=None):
        try:
            return super().delete_view(request, object_id, extra_context)
        except ValidationError as error:
            self.message_user(request, " ".join(error.messages), messages.ERROR)
            return HttpResponseRedirect(
                reverse("site_admin:reviews_review_change", args=[object_id])
            )


# Read-only metadata uses Dutch labels without changing stored field contracts.
_METADATA_LABELS = {
    "id": "Intern nummer",
    "public_id": "Publieke identificatie",
    "submitted_at": "Ingediend op",
    "updated_at": "Gewijzigd op",
    "submission_language": "Taal bij inzending",
    "publication_notice_version": "Versie publicatiemelding",
    "publication_notice_snapshot": "Getoonde publicatiemelding en links",
    "publication_agreed_at": "Akkoord gegeven op",
    "reply_published_at": "Antwoord voor het eerst gepubliceerd op",
    "reply_updated_at": "Antwoord gewijzigd op",
    "notification_email": "Gekoppelde meldingsmail",
    "notification_status": "Opgeslagen bezorgstatus",
    "notification_claimed_at": "Verzending gereserveerd op",
    "notification_sent_at": "Melding verzonden op",
    "notification_failed_at": "Melding mislukt op",
    "notification_error_category": "Bezorgfout",
}


def _metadata_display(field, label):
    @admin.display(description=label)
    def display(self, obj):
        if field in {"notification_status", "notification_error_category"}:
            return getattr(obj, f"get_{field}_display")()
        return getattr(obj, field)

    return display


for _field, _label in _METADATA_LABELS.items():
    setattr(ReviewAdmin, f"original_{_field}", _metadata_display(_field, _label))
ReviewAdmin.fields = tuple(
    f"original_{field.name}" if field.name in _METADATA_LABELS else field.name
    for field in Review._meta.fields
)
ReviewAdmin.readonly_fields = ReviewAdmin.fields
