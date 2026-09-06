"""Reference public URL patterns for inclusion in the host site namespace."""

from django.urls import path

from reviews import views


urlpatterns = [
    path("reviews/", views.review_list, name="reviews"),
    path("reviews/schrijven/", views.review_create, name="review_create"),
    path("reviews/bedankt/", views.review_success, name="review_success"),
]
