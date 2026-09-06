# Reviews Database

`Review` stores the immutable original rating, optional display name, private
car description, review text, submission language, publication-notice
evidence, moderation status, reply fields, and notification state.

`ReviewSubmissionReceipt` provides nonce idempotency. Receipts remain attached
while a review exists; deletion detaches them so a repeated submission cannot
immediately recreate a deleted review. Expired detached receipts are eligible
for cleanup. `ReviewSubmissionQuota` tracks bounded submission attempts by
hashed client identity. Owner deletion also removes the linked notification
email and refuses to run while a dispatch claim remains outstanding.

The model protects original submission fields through its queryset and model
validation paths. Database check constraints enforce the rating range and
moderation status. Model validation checks the publication-notice snapshot's
required keys and values; there is no database check for that JSON structure.
Unique keys protect public review IDs, receipt nonces, and quota IP hashes.
The status/submission-time index supports public listing queries. No seed
reviews are created by migration.
