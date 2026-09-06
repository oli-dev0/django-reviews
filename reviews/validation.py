from django.core.exceptions import ValidationError
from django.core.validators import MaxLengthValidator, ProhibitNullCharactersValidator


TEXT_LIMITS = {
    "display_name": 30,
    "car_description": 30,
    "text": 255,
    "owner_reply": 1000,
}


def clean_review_text(value, *, max_length, required=True):
    """Share this contract with forms before their length validators run."""
    value = "" if value is None else value
    ProhibitNullCharactersValidator()(value)
    # Python len counts code points; deliberately keep composition and internal spacing.
    value = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    if required and not value:
        raise ValidationError("Dit veld is verplicht.", code="required")
    MaxLengthValidator(max_length)(value)
    return value
