"""AthenaValidationMiddleware — notice a save whose payload changed after the page checked it.

The frontend computes HMAC-SHA256(athena_key, canonical_payload) after envelope
validation passes. The athena_key lives in the JWT claims (issued at login).
This middleware verifies the HMAC.

It is not an access control. The key rides in the access token the caller already holds, so whoever
can save can also sign, and a save with no signature is allowed. What it catches is an accident: a
payload altered between the page's check and the send. Who may save what is the save door's
(core/services/save.py).

Three outcomes:
  1. Token present + valid   → request proceeds (normal)
  2. Token present + invalid → 400 reject (payload changed after the page checked it)
  3. Token absent            → request proceeds but flagged in audit trail
                               (API clients, curl, devtools — legitimate but unvalidated)

Athena does NOT block absent tokens — that would break API integrations.
She flags them so Alice can watch for patterns.

Header: X-Athena-Validated: <hex HMAC>

Established: 2026-09-02
"""
import hashlib
import hmac
import json
import logging

logger = logging.getLogger('console')

# Paths that require Athena validation (write endpoints)
# Saves that require Athena validation: POST /wcapi/<model>/, PUT|PATCH /wcapi/<model>/<id>/
SAVE_METHODS = ('POST', 'PUT', 'PATCH')
SAVE_ROUTES = ('wcapi-model', 'wcapi-record')


def is_save(request) -> bool:
    """A save through the REST channel — named by its route, not guessed from the path."""
    if request.method not in SAVE_METHODS:
        return False
    from django.urls import Resolver404, resolve
    try:
        return resolve(request.path).url_name in SAVE_ROUTES
    except Resolver404:
        return False


class AthenaValidationMiddleware:
    """Refuse a save whose signature does not match its payload. Not an access control."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not is_save(request):
            return self.get_response(request)

        athena_header = request.META.get('HTTP_X_ATHENA_VALIDATED', '')

        if not athena_header:
            # No token — flag but allow (API clients don't send tokens)
            request._athena_validated = False
            return self.get_response(request)

        # Extract athena_key from JWT claims
        athena_key = self._get_athena_key(request)
        if not athena_key:
            # No key in JWT — can't verify, proceed unvalidated
            request._athena_validated = False
            return self.get_response(request)

        # Verify HMAC against request body
        try:
            body = request.body
            expected = hmac.new(
                athena_key.encode('utf-8'),
                body,
                hashlib.sha256,
            ).hexdigest()

            if hmac.compare_digest(athena_header, expected):
                request._athena_validated = True
            else:
                # Token present but wrong — payload was tampered after validation
                logger.warning(
                    "[ATHENA] Validation token mismatch for user %s on %s — "
                    "payload may have been modified after frontend validation",
                    getattr(request.user, 'id', 'anon'),
                    request.path,
                )
                from django.http import JsonResponse
                return JsonResponse({
                    'success': False,
                    'message': 'Athena: payload integrity check failed — '
                               'data was modified after validation',
                    'error': {
                        'code': 'athena_tamper',
                        'details': 'X-Athena-Validated token does not match payload',
                    },
                }, status=400)
        except Exception as e:
            logger.warning("[ATHENA] Verification error: %s", e)
            request._athena_validated = False

        return self.get_response(request)

    def _get_athena_key(self, request) -> str | None:
        """Extract athena_key from the JWT access token claims."""
        try:
            # DRF auth has already parsed the token by this point if
            # the middleware runs after AuthenticationMiddleware.
            # But we run before DRF, so parse the token ourselves.
            auth_header = request.META.get('HTTP_AUTHORIZATION', '')
            if not auth_header.startswith('Bearer '):
                return None

            token_str = auth_header[7:]
            from rest_framework_simplejwt.tokens import AccessToken
            token = AccessToken(token_str)
            return token.get('athena_key')
        except Exception:
            return None
