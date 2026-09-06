# Reviews Decisions

- Approval is required before any review appears publicly.
- The original submission fields and publication-notice evidence are
  immutable; moderation changes status and reply fields separately.
- Public rendering has an explicit field allowlist. The car description,
  abuse-prevention values, notification state, and moderation details remain
  private.
- Acceptance is idempotent by signed nonce receipt and commits before email
  delivery. Ambiguous delivery is surfaced for explicit owner recovery rather
  than automatically resent.
- The feature reuses the host project's owner authorization, Django Admin, and
  transactional email configuration so integration follows the host's access
  and delivery policies.
