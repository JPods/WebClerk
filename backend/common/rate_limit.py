"""One rate limit for a plain Django view: ``rate_limited('public_page')(view)``.

A DRF view names its limit (throttle_classes, throttle_scope); a plain view has nothing that counts
(R-015). This counts the same way: the scope's rate is in settings.REST_FRAMEWORK
DEFAULT_THROTTLE_RATES, per visitor address (common/client_address.py), in the shared cache. The view
carries its scope as ``rate_scope``, which the standing security check reads (core/services/doors.py):
a plain view without one fails the check.
"""
import functools

from django.http import JsonResponse
from rest_framework.throttling import SimpleRateThrottle

from common.client_address import client_address


class _PerAddress(SimpleRateThrottle):
    def __init__(self, scope: str):
        self.scope = scope
        super().__init__()          # an unknown scope is refused here, when the URLs are loaded

    def get_cache_key(self, request, view):
        return self.cache_format % {'scope': self.scope, 'ident': client_address(request)}


def rate_limited(scope: str):
    _PerAddress(scope)

    def wrap(view):
        @functools.wraps(view)
        def limited(request, *args, **kwargs):
            throttle = _PerAddress(scope)
            if not throttle.allow_request(request, limited):
                wait = int(throttle.wait() or 60) + 1
                response = JsonResponse({
                    'success': False,
                    'message': f'Too many requests from this address. Try again in {wait} seconds.',
                    'error': {'code': 'throttled'},
                }, status=429)
                response['Retry-After'] = str(wait)
                return response
            return view(request, *args, **kwargs)
        limited.rate_scope = scope
        return limited
    return wrap
