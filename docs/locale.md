# Reviews Locale Notes

Dutch is the source language. Public UI strings are catalogued in the feature
catalogs below `reviews/locale/{nl,fr,en}/`; submitted reviews
and owner replies remain in their original language and are never translated.

The publication notice is signed together with its language, version, text,
and links, and the accepted review stores that snapshot. Redisplayed forms
currently render notice wording from the active translation catalog while
retaining the signed snapshot. If wording changes while a form is open, the
redisplayed notice can therefore differ from the evidence eventually stored.
Owner moderation and notification copy remains Dutch. The feature expects the
host project to provide language-aware routes and any local-preview behavior.
