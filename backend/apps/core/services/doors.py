"""The door list: every path WebClerk answers, named (Bill, 2026-12-02).

"wc should be structured as to has a little exposure as is required to support valid wcapi and
connection behaviors ... Extentions/requirements/... should not open new doors, or we should
flag them and try to remove those tools."

A door is a route. It exists only if it is named here:

  * ``DOORS``           the path prefixes this server answers. A request for any other path is
                        refused by ``DoorListMiddleware`` before anything else runs.
  * ``WIRED_VIEWS``     views from a package that WebClerk's own URL files wire on purpose.
                        Any other route whose view is package code is a door a dependency
                        opened: the standing check fails until it is named or the tool removed.
  * ``FUNCTION_DOORS``  routes served by plain Django views. They carry no permission classes,
                        so nothing can read from the code whether they ask for a login; a
                        person looked at each. A new one fails the check until it is named, and until it is
                        wrapped in ``rate_limited`` (common/rate_limit.py).

``census()`` is the one walk of the URL tree; the standing security check and the tests read it.
"""
from __future__ import annotations

import re

#: What this server answers. '/admin/' is added only when the owner switched the admin on;
#: '/static/' only when Django itself serves static files (DEBUG).
DOORS = (
    '/wcapi/',                       # the API: models, commands, sign-in, Connections' receive
    '/tools/contact_paste.html',
    '/tools/journal_formatter.html',
    '/media/company/logos/',         # the company's own logos, nothing else under media
)

#: Package views WebClerk's own URL files wire, by dotted name.
WIRED_VIEWS = (
    'django.views.static.serve',                  # static files, DEBUG only
)

#: Plain Django views, each looked at on 2026-12-02 (2026-11-29 for the first ten).
FUNCTION_DOORS = (
    'media/company/logos/<str:name>',
    'tools/contact_paste.html',      # a fixed page with no data in it; looked at 2027-01-02
    'tools/journal_formatter.html',
    'wcapi/_settings_health/',
    'wcapi/get/bundle_<str:name>.json',
    'wcapi/hooks/review/',
    'wcapi/hooks/submit/',
    'wcapi/init-bundle/',
    'wcapi/instance/submit/',
)

#: Code that is WebClerk's own.
OWN_MODULES = ('apps.', 'common.', 'webclerk3_api')

#: Paths only a scanner asks for, wherever they appear: a dotfile segment (.env, .git, .aws),
#: a path ending in a file type this server never serves, software this server does not run.
_SCANNER = re.compile(
    r'(?:^|/)\.(?!well-known/)[^/]'
    r'|\.(?:php\d?|phtml|asp|aspx|jsp|cgi|action|sql|bak|old|ini|log|sh|yml|yaml|env|pem|key|swp)$'
    r'|/(?:wp-admin|wp-content|wp-includes|wp-login|xmlrpc|phpmyadmin|cgi-bin|actuator|aws_credentials)',
    re.IGNORECASE)


def doors() -> tuple:
    """The prefixes answered by this instance as it is configured."""
    from django.conf import settings
    extra = []
    if getattr(settings, 'ADMIN_ENABLED', False):
        extra.append('/admin/')
    if settings.DEBUG:
        extra.append(settings.STATIC_URL if settings.STATIC_URL.startswith('/') else '/' + settings.STATIC_URL)
    return DOORS + tuple(extra)


def is_door(path: str) -> bool:
    """True when the path is under a named door and is not a scanner's path."""
    if _SCANNER.search(path):
        return False
    return any(path.startswith(d) for d in doors())


def is_own(module: str) -> bool:
    return module == 'common' or module.startswith(OWN_MODULES)


def census() -> list:
    """Every route: {route, view, module, own, function, limited}. ``function`` is True for a plain
    Django view (no DRF permission classes to read); ``limited`` is True when something counts its
    requests: a DRF view's throttles, or rate_limited on a plain one (common/rate_limit.py)."""
    from django.urls import URLPattern, URLResolver, get_resolver
    rows = []

    def walk(patterns, prefix=''):
        for p in patterns:
            if isinstance(p, URLResolver):
                walk(p.url_patterns, prefix + str(p.pattern))
            elif isinstance(p, URLPattern):
                cb = p.callback
                cls = getattr(cb, 'view_class', None) or getattr(cb, 'cls', None)
                module = cls.__module__ if cls else getattr(cb, '__module__', '') or ''
                name = cls.__name__ if cls else getattr(cb, '__name__', '') or ''
                rows.append({'route': prefix + str(p.pattern), 'view': f'{module}.{name}', 'module': module,
                             'own': is_own(module),
                             'function': getattr(cls, 'permission_classes', None) is None,
                             'limited': bool(getattr(cls, 'throttle_classes', None) or getattr(cb, 'rate_scope', None))})
    walk(get_resolver().url_patterns)
    return rows


def route_door(route: str, door_list: tuple) -> bool:
    """A route pattern sits under a named door. Patterns are written without the leading slash
    and a regex pattern may start with '^'."""
    path = '/' + route.lstrip('^')
    return any(path.startswith(d) for d in door_list)
