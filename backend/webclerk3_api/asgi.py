"""
ASGI config for webclerk3_api project.

It exposes the ASGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/5.2/howto/deployment/asgi/
"""

import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'webclerk3_api.settings')

from django.core.asgi import get_asgi_application

application = get_asgi_application()

from threading import Thread  # noqa: E402

from apps.sync.checks import say_at_start  # noqa: E402  (the apps are loaded above)

_said = Thread(target=say_at_start)      # an ASGI server imports this inside its loop, where Django reads no database
_said.start()
_said.join()
