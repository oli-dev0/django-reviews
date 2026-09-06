# Reviews Services and Selectors

`selectors.published_reviews()` is the public visibility boundary.
`homepage_reviews()`, `global_statistics()`, `review_page()`, and
`target_page()` build the bounded homepage/list views and target-review
navigation.

`services.accept_review()` owns transactional acceptance and replay handling.
`moderate_review()`, `save_reply()`, `remove_reply()`, and `delete_reviews()`
enforce verified owner authorization and lifecycle rules.

`notifications.send_owner_notification()` claims and persists one Post Office
email per accepted submission, dispatches outside the database lock, reconciles
known delivery state, and exposes explicit retry behavior for the owner.
