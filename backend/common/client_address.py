"""The visitor's address, for every limit, ban and log line: ``client_address(request)``.

One rule (S1-002, 2026-12-25). The address is the one the trusted proxy in front of WebClerk
reports, never a header the caller can write:

- settings.TRUSTED_PROXY_HOPS (env TRUSTED_PROXY_HOPS, required: common/trusted_proxy.py) says how many proxies of ours
  stand between the visitor and gunicorn. Each one must add the address it saw to the end of
  X-Forwarded-For (the shipped nginx file sets the header to exactly that address).
- The address is read that many entries from the END of X-Forwarded-For. Whatever the caller
  typed sits to the left of it and is never read.
- 0 means nothing stands in front (gunicorn reached directly): the header is ignored and the
  socket address is used.
- CF-Connecting-IP, X-Real-IP and the like are never read here: where Cloudflare is not in
  front, the caller writes them. Behind Cloudflare, nginx turns Cloudflare's header into the
  address it reports (set_real_ip_from and real_ip_header in tools/deploy/nginx/webclerk3.conf).

The counting itself is rest_framework's (BaseThrottle.get_ident with NUM_PROXIES, which settings
sets from TRUSTED_PROXY_HOPS), so the rate limits and this function cannot disagree.
"""
from rest_framework.throttling import BaseThrottle

_ident = BaseThrottle().get_ident


def client_address(request) -> str:
    return (_ident(request) or '').strip()
