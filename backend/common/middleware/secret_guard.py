"""SecretGuardMiddleware — Alice refuses to store a password typed into a shared record.

Every JSON write (POST/PUT/PATCH) is scanned with apps.core.utils.secret_guard before
any view runs: notes, comments, actions, documents, Alice chat, feedback, bundles.
A hit returns 422 with a message that tells the user what happened and what to do.
Nothing is stored and the value is never logged.

Exempt on purpose — these are the places a password is supposed to go, and they hash it:
  - login/token endpoints and password-change endpoints
  - keys that ARE the password field of a password form (password, new_password, ...)
  - connection~athena_token, exactly: it keeps WC_HQ's token on the Connection, encrypted, where
    no read shows it (sync/services/athena_auth.keep_token)
  - connection~keep_keys, exactly: a company's own keys, kept in the same place
    (sync/services/connection_key_commands.py)
  - cash~pay and cash~charge_preview, exactly, and of the body only the name payment_method_token: the card form's reference to a
    card the gateway holds, which they send on to the gateway (transactions/services/cash/
    cash_commands.py; Bill, 2026-12-27, Q756). The name is not held against it; what it holds is still read
    as any text is, and every other name in that body is scanned as anywhere else
  - the ciphertext of a bundle sent to /wcapi/sync/receive/ (encrypted_payload.encrypted): random
    text, in which a pattern is found by chance. The receive view scans what it decrypts to,
    with the same scanner, before it stores anything (sync/views/bundle_sync.py)

Multipart bodies (file uploads) are not scanned here; Andi's nightly sweep covers stored
text that arrives by any path this gate does not see.
"""
import json
import logging
import re

from django.http import JsonResponse

from apps.core.utils.secret_guard import correction, scan_obj

logger = logging.getLogger("secret_guard")

SCANNED_METHODS = {"POST", "PUT", "PATCH"}
EXEMPT_PATH_PARTS = ("/token", "login", "password", "/logout")
CREDENTIAL_DOOR = re.compile(r"/wcapi/connection/[0-9]+/(?:athena_token|keep_keys)/")      # fullmatch
CARD_PAY_DOOR = re.compile(r"/wcapi/cash/[0-9]+/(?:pay|charge_preview)/")                  # fullmatch
CARD_PAY_KEY = "payment_method_token"
BUNDLE_DOOR = "/wcapi/sync/receive/"
PASSWORD_FORM_KEYS = {
    "password", "password1", "password2", "new_password", "new_password1", "new_password2",
    "old_password", "current_password", "confirm_password", "password_confirm",
}


def _strip_password_form_keys(obj):
    if isinstance(obj, dict):
        return {k: _strip_password_form_keys(v) for k, v in obj.items()
                if str(k).lower() not in PASSWORD_FORM_KEYS}
    if isinstance(obj, list):
        return [_strip_password_form_keys(v) for v in obj]
    return obj


class SecretGuardMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if (request.method in SCANNED_METHODS and not CREDENTIAL_DOOR.fullmatch(request.path)
                and not any(p in request.path.lower() for p in EXEMPT_PATH_PARTS)):
            blocked = self._check(request)
            if blocked is not None:
                return blocked
        return self.get_response(request)

    def _check(self, request):
        ctype = (request.META.get("CONTENT_TYPE") or "").lower()
        if "json" not in ctype:
            return None
        try:
            body = json.loads(request.body or b"{}")
        except (ValueError, UnicodeDecodeError):
            return None  # malformed JSON is the view's problem, not a secret
        if request.path == BUNDLE_DOOR and isinstance(body, dict) and isinstance(body.get("encrypted_payload"), dict):
            envelope = {k: v for k, v in body["encrypted_payload"].items() if k != "encrypted"}
            body = {**body, "encrypted_payload": envelope}
        if (CARD_PAY_DOOR.fullmatch(request.path) and isinstance(body, dict)
                and isinstance(body.get(CARD_PAY_KEY), str)):
            # Under no name: a list's text is scanned for what it holds, as a note's is.
            body = {**body, CARD_PAY_KEY: [body[CARD_PAY_KEY]]}
        return refusal(request, body)


def refusal(request, body):
    """The 422 for a body that carries what looks like a password or key, or None."""
    findings = scan_obj(_strip_password_form_keys(body))
    if not findings:
        return None
    user = getattr(request, "user", None)
    logger.warning(
        "[SecretGuard] blocked path=%s user=%s findings=%s",
        request.path, getattr(user, "pk", None),
        [{"field": p, "kind": f.kind, "label": f.label, "length": f.length} for p, f in findings],
    )
    message = correction([f for _, f in findings], where="WebClerk records")
    return JsonResponse({
        "success": False,
        "status": "fail",
        "code": 422,
        "message": message,
        "error": {
            "code": "secret_detected",
            "details": message,
            "fields": sorted({p for p, _ in findings}),
        },
    }, status=422)
