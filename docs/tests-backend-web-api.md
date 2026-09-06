# Reviews Backend and Web Tests

The included tests cover model constraints and immutable evidence, form
cleaning, abuse protection, transactional and idempotent acceptance,
moderation and reply lifecycle, notification retry behavior, selectors and
views, localization, Admin authorization, and Python/JavaScript text-counter
parity.

This showcase does not include a runnable Django settings module. After
integrating it into a host test project, run the focused suite:

```bash
python manage.py test tests
```
