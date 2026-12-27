"""What Sentry is sent, when an owner sets SENTRY_DSN: the request that failed or was timed, without a key,
a password or a token in it.

Sentry's own scrubber knows a short list of exact names and looks at the top of a request's body only. The
carrier keys are typed one level down ({"keys": {...}}), and a name such as athena_token or
payment_method_token is not on its list. This one walks the whole of what is sent, and takes out everything
held under a name that is, or holds, a secret's: whatever is beneath ``keys`` or ``credentials`` goes, whoever
named it.
"""
from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlsplit

from sentry_sdk.scrubber import DEFAULT_DENYLIST, EventScrubber
from sentry_sdk.utils import AnnotatedValue, capture_internal_exceptions

#: A name holding one of these is a secret's: athena_token, clientSecret, X-Sync-Key, new_password.
HOLDS = re.compile(r'token|passw|secret|credential|encrypt|authoriz|cookie|signature|(?:api|private|signing|sync|access)[_-]?key',
                   re.IGNORECASE)
#: And exactly these: ``t`` is the word in an invitation or a reset link; the last are a card's.
EXACT = frozenset({'keys', 'key', 't', 'client_id', 'account_number', 'verification_value', 'cvv', 'cvc', 'card_number'})


def is_secret(name) -> bool:
    name = str(name).lower()
    return name in EXACT or name in DEFAULT_DENYLIST or bool(HOLDS.search(name))


def _query(text: str) -> str:
    return urlencode([(k, '[Filtered]' if is_secret(k) else v) for k, v in parse_qsl(text, keep_blank_values=True)])


class Scrubber(EventScrubber):
    def scrub_dict(self, d):
        if not isinstance(d, dict):
            return
        for k, v in d.items():
            if is_secret(k):
                d[k] = AnnotatedValue.substituted_because_contains_sensitive_data()
            else:
                self.scrub_dict(v)
                self.scrub_list(v)

    def scrub_request(self, event):
        super().scrub_request(event)
        with capture_internal_exceptions():
            request = event.get('request') or {}
            self.scrub_list(request.get('data'))
            if request.get('cookies'):
                request['cookies'] = AnnotatedValue.substituted_because_contains_sensitive_data()
            if isinstance(request.get('query_string'), str):
                request['query_string'] = _query(request['query_string'])
            headers = request.get('headers')
            for name, value in (headers.items() if isinstance(headers, dict) else ()):
                if name.lower() == 'referer' and isinstance(value, str):
                    page = urlsplit(value)
                    headers[name] = page._replace(query=_query(page.query)).geturl()


def options() -> dict:
    return {
        'traces_sample_rate': 1.0,
        'send_default_pii': True,
        'event_scrubber': Scrubber(send_default_pii=True),
        # In running code a key is held under any name (value, sent, held), so no name tells it.
        'include_local_variables': False,
    }
