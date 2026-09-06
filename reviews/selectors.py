from decimal import Decimal, ROUND_HALF_UP
from uuid import UUID

from django.core.paginator import Paginator
from django.db.models import Count, Q, Sum

from .models import Review
from .rendering import PUBLIC_FIELDS, REPLY_FIELDS, render_review


PAGE_SIZE = 30


def published_reviews():
    return Review.objects.filter(status=Review.Status.APPROVED).order_by(
        "-submitted_at", "-pk"
    )


def homepage_reviews():
    return [
        render_review(row)
        for row in published_reviews().values(*PUBLIC_FIELDS)[:10]
    ]


def global_statistics():
    totals = published_reviews().aggregate(
        count=Count("pk"),
        rating_sum=Sum("rating"),
        **{
            f"rating_{rating}": Count("pk", filter=Q(rating=rating))
            for rating in range(1, 6)
        },
    )
    count = totals["count"]
    average = (
        (Decimal(totals["rating_sum"]) / Decimal(count)).quantize(
            Decimal("0.1"), rounding=ROUND_HALF_UP
        )
        if count
        else None
    )
    breakdown = [
        {"rating": rating, "count": totals[f"rating_{rating}"]}
        for rating in range(5, 0, -1)
    ]
    largest_bucket = max((row["count"] for row in breakdown), default=0)
    for row in breakdown:
        row["percentage"] = (
            round(row["count"] * 100 / largest_bucket) if largest_bucket else 0
        )
    rounded_stars = (
        int(average.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        if average is not None
        else 0
    )
    return {
        "count": count,
        "average": average,
        "stars": [
            position <= rounded_stars
            for position in range(1, 6)
        ],
        "rating_breakdown": breakdown,
    }


def review_page(*, stars=None, page=1):
    rows = published_reviews()
    if stars is not None:
        rows = rows.filter(rating=stars)
    paginator = Paginator(
        rows.values(*PUBLIC_FIELDS, *REPLY_FIELDS), PAGE_SIZE, orphans=0
    )
    result = paginator.get_page(min(page, paginator.num_pages))
    result.object_list = [
        render_review(row, include_reply=True) for row in result.object_list
    ]
    return result


def target_page(value):
    try:
        public_id = UUID(value)
    except (ValueError, TypeError, AttributeError):
        return None
    rows = published_reviews()
    target = rows.filter(public_id=public_id).values("pk", "submitted_at").first()
    if target is None:
        return None
    preceding = rows.filter(
        Q(submitted_at__gt=target["submitted_at"])
        | Q(submitted_at=target["submitted_at"], pk__gt=target["pk"])
    ).count()
    # Submission time and PK tie-break define the target's current public page.
    page = preceding // PAGE_SIZE + 1
    if not rows.filter(public_id=public_id).exists():
        return None
    return public_id, page
