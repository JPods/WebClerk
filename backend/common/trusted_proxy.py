"""TRUSTED_PROXY_HOPS, read at start: how many proxies of ours stand in front of gunicorn.

It has no default (review of fix/w8, change 5). A default of 1 trusts X-Forwarded-For; where
gunicorn or runserver is reached directly nobody of ours sets that header, so every caller could
write its own address and no rate limit would hold. A server therefore does not start until the
installation says which layout it is. Imports nothing, so settings.py can use it.
"""

MISSING = (
    'TRUSTED_PROXY_HOPS is not set, so WebClerk will not start. Add one line to backend/.env:\n'
    '  TRUSTED_PROXY_HOPS=0   gunicorn or runserver is reached directly (a development machine, '
    'the installer, Docker)\n'
    '  TRUSTED_PROXY_HOPS=1   the shipped nginx file is in front (tools/deploy/nginx/webclerk3.conf), '
    'which sets X-Forwarded-For to the address it saw\n'
    'It decides whose address the rate limits count; see backend/common/client_address.py.'
)


def hops_from(text) -> int:
    """The number in the environment's text; raises RuntimeError, saying what to do, when it is
    missing or is not a whole number of 0 or more."""
    text = '' if text is None else str(text).strip()
    if not text:
        raise RuntimeError(MISSING)
    try:
        hops = int(text)
    except ValueError:
        hops = -1
    if hops < 0:
        raise RuntimeError(f'TRUSTED_PROXY_HOPS is the number of trusted proxies in front, 0 or more; it is {text!r}.')
    return hops
