from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from .validation import clean_review_text


class ReviewTextField(forms.CharField):
    def __init__(self, *, limit, **kwargs):
        self.limit = limit
        super().__init__(strip=False, **kwargs)

    def to_python(self, value):
        try:
            return clean_review_text(
                super().to_python(value), max_length=self.limit, required=self.required
            )
        except ValidationError as error:
            messages = {
                "required": _("Dit veld is verplicht."),
                "max_length": _("Gebruik maximaal %(limit_value)d tekens."),
                "null_characters_not_allowed": _("Dit veld bevat een ongeldig teken."),
            }
            raise ValidationError(
                messages.get(error.code, _("Dit veld bevat een ongeldig teken.")),
                code=error.code,
                params=error.params,
            ) from error


class ReviewForm(forms.Form):
    PUBLIC_FIELD_NAMES = ("rating", "display_name", "car_description", "text")

    rating = forms.TypedChoiceField(
        label=_("Uw beoordeling"),
        coerce=int,
        choices=[(n, str(n)) for n in range(1, 6)],
        widget=forms.RadioSelect,
        error_messages={
            "required": _("Kies een beoordeling."),
            "invalid_choice": _("Kies een beoordeling van 1 tot 5."),
        },
    )
    display_name = ReviewTextField(
        label=_("Naam (optioneel)"),
        limit=30,
        required=False,
        help_text=_("Laat leeg om als Anoniem te verschijnen."),
    )
    car_description = ReviewTextField(
        label=_("Welke auto werd gereinigd?"),
        limit=30,
        help_text=_(
            "Vermeld alleen het merk en model, bijvoorbeeld Volkswagen Golf. Deze informatie helpt ons uw ervaring na te kijken en wordt niet gepubliceerd."
        ),
    )
    text = ReviewTextField(
        label=_("Uw review"),
        limit=255,
        widget=forms.Textarea,
        help_text=_("Uw review verschijnt in de oorspronkelijke taal."),
    )
    website = forms.CharField(required=False, widget=forms.HiddenInput)
    form_token = forms.CharField(required=False, widget=forms.HiddenInput)
    verification_token = forms.CharField(required=False, widget=forms.HiddenInput)
    verification_answer = forms.CharField(
        label=_("Antwoord op de controlesom"),
        required=False,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "off"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("display_name", "car_description", "text"):
            self.fields[name].widget.attrs["aria-describedby"] = (
                f"id_{name}_helptext id_{name}_error id_{name}_count id_{name}_length_error"
            )
            self.fields[name].widget.attrs["data-review-limit"] = self.fields[
                name
            ].limit

        self.fields["verification_answer"].widget.attrs["aria-describedby"] = (
            "id_verification_answer_helptext"
        )

    @property
    def content_data(self):
        """Only validated visible content may cross the later acceptance boundary."""
        if not self.is_valid():
            raise ValueError("Review form is invalid.")
        return {name: self.cleaned_data[name] for name in self.PUBLIC_FIELD_NAMES}
