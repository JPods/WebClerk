"""PORTAL_URL: the one address people open this WebClerk at, https://name.example.com.

It is the only place the address is said. From it settings.py takes the host name the server answers
(ALLOWED_HOSTS), the address a browser may send changes from (CSRF_TRUSTED_ORIGINS, CORS_ALLOWED_ORIGINS),
and invitations and private links take their start. Cookies name no domain, so a browser returns them to
this host alone. No name is built in, and no wildcard is taken: a name nobody meant to serve is refused.

It is required outside DEBUG, where it is https, and wherever a proxy stands in front (TRUSTED_PROXY_HOPS above 0). install.sh asks for it
and checks the answer here:  python3 -I common/portal_address.py <live|demo> <address>
Standard library only, no Django: settings.py and the installer both use it before anything is set up.
"""
import re
import sys
from urllib.parse import urlsplit

#: Where start.sh serves the screens on a person's own computer. Used only under DEBUG with no proxy in front, or
#: in a test run.
ON_THIS_COMPUTER = 'http://localhost:5173'

_HOST = re.compile(r'(?=.{1,253}$)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*')


class UnusableAddress(RuntimeError):
    """PORTAL_URL cannot be used as it is; the message says what to write."""


def _refuse(text: str, why: str):
    raise UnusableAddress(f'PORTAL_URL is {text!r}: {why}. In backend/.env set PORTAL_URL to the address people '
                          'open WebClerk at and nothing more, for example PORTAL_URL=https://name.example.com')


def origin_of(text, *, https_only: bool) -> str:
    """``text`` as a browser writes it: scheme, host and any unusual port, lower case, no ending slash."""
    text = (text or '').strip()
    if not text:
        _refuse(text, 'it is not set, so this server does not know its own address')
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        _refuse(text, 'it is not an address')
    if parts.scheme not in (('https',) if https_only else ('https', 'http')):
        _refuse(text, 'it must begin with https://' + ('' if https_only else ' or http://'))
    if parts.path not in ('', '/') or parts.query or parts.fragment:
        _refuse(text, 'WebClerk is served at the root of its own address, so nothing may follow the name')
    if '@' in parts.netloc or not _HOST.fullmatch(parts.hostname or ''):
        _refuse(text, 'it must name one host: letters, digits, dots and hyphens, no * and no beginning dot '
                      '(a name in another alphabet is written in its xn-- form)')
    usual = {'https': 443, 'http': 80}[parts.scheme]
    return f'{parts.scheme}://{parts.hostname}' + (f':{port}' if port is not None and port != usual else '')


def host_of(origin: str) -> str:
    return urlsplit(origin).hostname


def main(argv: list) -> int:
    if len(argv) != 2 or argv[0] not in ('live', 'demo'):
        print('usage: python3 -I common/portal_address.py <live|demo> <address>', file=sys.stderr)
        return 2
    try:
        print(origin_of(argv[1], https_only=argv[0] == 'live'))
    except UnusableAddress as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
