# Django Reviews Showcase

This feature slice lets visitors read approved reviews and submit a review
without an account. It includes a server-rendered list, rating filters,
pagination, a review form, a pending-approval flow, an optional homepage
carousel, and a Django Admin moderation workflow.

Every submission is stored as pending and requires approval before publication.
The public selector exposes only an explicit field allowlist; private vehicle
details, moderation evidence, abuse-prevention values, and notification state
remain internal.

This directory contains the `reviews` Django app only. It is intended to be
copied into a host project and adapted at the integration boundary described
in the [README](../README.md), not run as a complete site on its own.
