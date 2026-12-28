"""What Sentry is sent, when an owner sets SENTRY_DSN: the request that failed or was timed, without a key,
a password or a token in it.

Sentry's own scrubber knows a short list of exact names and looks at the top of a request's body only. The
carrier keys are typed one level down ({"keys": {...}}), and a name such as athena_token or
payment_method_token is not on its list. This one walks the whole of what is sent, and takes out everything
held under a name that is, or holds, a secret's: whatever is beneath ``keys`` or ``credentials`` goes, whoever
named it.

A name does not tell what is inside a text (a message, an exception, the address of a call). There it is the
value that is looked for: every key this process has opened (common/known_secrets.py), whatever follows a ``?``
in an address, and the gateway's token in a Spreedly path.
"""
from __future__ import annotations

import json
import re
from urllib.parse import parse_qsl, urlencode, urlsplit

from sentry_sdk.scrubber import DEFAULT_DENYLIST, EventScrubber
from sentry_sdk.utils import AnnotatedValue, capture_internal_exceptions

from common import known_secrets

#: A name holding one of these is a secret's: athena_token, clientSecret, X-Sync-Key, new_password.
HOLDS = re.compile(r'token|passw|secret|credential|encrypt|authoriz|cookie|signature|(?:api|private|signing|sync|access)[_-]?key',
                   re.IGNORECASE)
#: And exactly these: ``t`` is the word in an invitation or a reset link; the last are a card's.
EXACT = frozenset({'keys', 'key', 't', 'client_id', 'account_number', 'verification_value', 'cvv', 'cvc', 'card_number'})


#: What follows ? in an address, whole or not: https://host/path?key=..., /path?key=...
QUERY = re.compile(r"""(https?://[^\s'"<>?\#]*)[?\#][^\s'"<>]*|\?[^\s'"<>?=]+=[^\s'"<>]*""")
GATEWAY = re.compile(r'(/gateways/)[^/\s\'"<>?]+(?=/)')
#: Parts of a report that name programs and not data: 'keys' there is a word, not a secret.
NOT_DATA = frozenset({'sdk', 'modules', '_meta', 'contexts'})


def is_secret(name) -> bool:
    name = str(name).lower()
    return name in EXACT or name in DEFAULT_DENYLIST or bool(HOLDS.search(name))


def _query(text: str) -> str:
    return urlencode([(k, '[Filtered]' if is_secret(k) else v) for k, v in parse_qsl(text, keep_blank_values=True)])


def without_keys(text: str) -> str:
    text = QUERY.sub(lambda m: (m.group(1) or '') + '?[Filtered]', known_secrets.remove(text))
    return GATEWAY.sub(r'\1[Filtered]', text)


def _body(text: str) -> str:
    """A request's body held as text: read, scrubbed by name, and written again; not readable, not sent."""
    try:
        held = json.loads(text)
    except ValueError:
        return _query(text) if re.match(r'[^\s=&]+=', text) else '[Filtered]'
    return json.dumps(_clean(held)) if isinstance(held, (dict, list)) else '[Filtered]'


def _clean(held, names=True):
    if isinstance(held, str):
        return without_keys(held)
    if isinstance(held, dict):
        return {(without_keys(k) if isinstance(k, str) else k): '[Filtered]' if v and (names and is_secret(k) or k in ('http.query', 'url.query'))
                else _clean(v, names) for k, v in held.items()}
    if isinstance(held, (list, tuple)):
        return [_clean(v, names) for v in held]
    return held


def last_look(event, hint=None):
    """The whole report, just before it goes. If this fails, Sentry's client sends nothing."""
    event.update({part: _clean(held, names=part not in NOT_DATA) for part, held in event.items()})
    return event


class Scrubber(EventScrubber):
    def scrub_event(self, event):
        super().scrub_event(event)
        last_look(event)          # before a long text is cut short: half a key would not be known for one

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
            if isinstance(request.get('data'), str):
                request['data'] = _body(request['data'])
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
        # One request in twenty is timed. Nobody is named: no address, cookie or login goes with a report
        # (S1-010; whether reports may go to Sentry at all is Bill's, Q581).
        'traces_sample_rate': 0.05,
        'send_default_pii': False,
        'event_scrubber': Scrubber(send_default_pii=False),
        # In running code a key is held under any name (value, sent, held), so no name tells it.
        'include_local_variables': False,
        'before_send': last_look,                # after everything in it has become text
        'before_send_transaction': last_look,
    }
