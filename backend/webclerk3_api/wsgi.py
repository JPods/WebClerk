"""
WSGI config for webclerk3_api project.

It exposes the WSGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/5.2/howto/deployment/wsgi/
"""

import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'webclerk3_api.settings')

from django.core.wsgi import get_wsgi_application

application = get_wsgi_application()

from apps.sync.checks import say_at_start  # noqa: E402  (the apps are loaded above)
say_at_start()
