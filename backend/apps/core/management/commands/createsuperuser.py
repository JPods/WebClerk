"""createsuperuser is add_owner (Bill, 2026-12-25, Q654): one way to make a superuser at the shell.

apps.core is listed before django.contrib.auth, so this is the command `manage.py createsuperuser`
runs. Django's own took a password from an environment variable and skipped the name."""
from apps.core.management.commands.add_owner import Command  # noqa: F401
