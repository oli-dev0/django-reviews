# Reviews Database

`Review` stores the immutable original rating, optional display name, private
car description, review text, submission language, publication-notice
evidence, moderation status, reply fields, and notification state.

`ReviewSubmissionReceipt` provides nonce idempotency and retains the replay
guard for its configured lifetime. `ReviewSubmissionQuota` tracks bounded
submission attempts by hashed client identity. Review deletion also coordinates
linked notification email and expired receipt cleanup.

The model protects original submission fields through its queryset and model
validation paths and uses database constraints for rating, status, and required
submission evidence. No seed reviews are created by migration.
