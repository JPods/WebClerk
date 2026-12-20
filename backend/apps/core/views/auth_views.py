import secrets

from django.contrib.auth import authenticate, login, logout, get_user_model
from django.views.decorators.csrf import csrf_exempt
from django.utils.decorators import method_decorator
from django.core.exceptions import ValidationError
from django.db import transaction
from django.contrib.auth.password_validation import validate_password
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import permissions, status, serializers
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework.authentication import BaseAuthentication  # NEW
from rest_framework.throttling import ScopedRateThrottle

from common import outbound_mail
from apps.transactions.services.notify_email import automatic_email_on
from common.api_responses import api_response
from apps.core.services.door import Actor, acts
from apps.core.views.token_cookie import REFRESH_COOKIE_NAME, set_refresh_cookie, clear_refresh_cookie
from apps.orgs.models import OrgBase, OrgType

User = get_user_model()

# Request/Response schemas


@method_decorator(csrf_exempt, name="dispatch")  # ensure Django CSRF middleware skips this view
class AuthLoginView(APIView):
    permission_classes = [permissions.AllowAny]
    authentication_classes: tuple[type[BaseAuthentication], ...] = ()  # disable SessionAuthentication (no CSRF)
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'auth'

    def post(self, request):
        body = request.data if isinstance(request.data, dict) else {}
        username = (body.get("username") or body.get("email") or "").strip()
        password = (body.get("password") or "").strip()
        if not username or not password:
            return api_response(data=None, message="username/email and password required", status_code=400)

        user = authenticate(request, username=username, password=password)
        if user is None:
            try:
                u = User.objects.filter(email__iexact=username).first()
                if u:
                    user = authenticate(request, username=getattr(u, "username", None) or getattr(u, "email", None), password=password)
            except Exception:
                pass

        if user is None or not getattr(user, "is_active", True):
            return api_response(
                data=None, message="invalid credentials", status_code=401,
                error={"code": "invalid_credentials", "details": None},
            )

        # Optional: create a session for browser clients; ignore errors in API contexts
        try:
            login(request, user)
        except Exception:
            pass

        # Issue JWT tokens with role + Athena validation key
        import secrets
        refresh = RefreshToken.for_user(user)
        access = refresh.access_token
        # Add role to token claims
        access["role"] = getattr(user, "role", "user")
        refresh["role"] = getattr(user, "role", "user")
        # Athena validation key — frontend uses this to HMAC save payloads
        athena_key = secrets.token_hex(16)
        access["athena_key"] = athena_key
        refresh["athena_key"] = athena_key
        # Look up Contact record for this user's email to get prefs + config + roles
        contact_prefs = {}
        contact_config = {}
        contact_id = user.pk
        roles = []
        is_portal = False
        try:
            from apps.core.models import Contact
            contact = Contact.objects.filter(email__iexact=getattr(user, "email", "")).first()
            if contact:
                contact_prefs = contact.prefs or {}
                contact_config = contact.config or {}
                contact_id = contact.pk
        except Exception:
            pass

        # One role: the login's own (contact.role). access.py owns the vocabulary.
        from apps.core.services.access import PORTAL_ROLES, own_role
        role = own_role(user)
        roles = [role] if role else []
        is_portal = role in PORTAL_ROLES

        data = {
            "user": {
                "id": contact_id,
                "email": getattr(user, "email", None),
                "username": getattr(user, "username", None),
                "role": getattr(user, "role", None),
                "roles": roles,
                "is_portal": is_portal,
                "name_first": getattr(user, "name_first", None),
                "name_last": getattr(user, "name_last", None),
                "is_staff": getattr(user, "is_staff", False),
                "is_superuser": getattr(user, "is_superuser", False),
                "prefs": contact_prefs,
                "config": contact_config,
            },
            "access": str(access),
        }
        resp = api_response(data=data, message="login successful")
        set_refresh_cookie(resp, str(refresh))
        return resp


def revoke_refresh_tokens(raw_token) -> int:
    """Blacklist every outstanding refresh token of the user the given one belongs to. Returns
    how many were revoked; 0 for no token, an invalid one, or nothing left to revoke."""
    if not raw_token:
        return 0
    from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken
    from rest_framework_simplejwt.tokens import UntypedToken
    try:
        user_id = UntypedToken(raw_token, verify=False).payload.get('user_id')
        UntypedToken(raw_token)                       # signature and expiry must hold
    except Exception:
        return 0
    revoked = 0
    for outstanding in OutstandingToken.objects.filter(user_id=user_id).exclude(blacklistedtoken__isnull=False):
        BlacklistedToken.objects.get_or_create(token=outstanding)
        revoked += 1
    return revoked


class AuthLogoutView(APIView):
    # Allow logout even if the client has no valid auth; this keeps the endpoint
    # idempotent for SPA logout flows where tokens may already be cleared client-side.
    permission_classes = [permissions.AllowAny]
    authentication_classes: tuple[type[BaseAuthentication], ...] = ()

    def post(self, request):
        try:
            logout(request)
        except Exception:
            # Ignore backend/session logout errors to keep response deterministic
            pass
        # Revoke: the refresh token presented (cookie, or body for mobile) names the user, and
        # every outstanding refresh token of theirs is blacklisted, so one stolen earlier cannot
        # keep minting access (security audit M11, 2026-11-29). Signing out signs out every
        # device. No token, a bad one, or one already revoked still logs out.
        revoke_refresh_tokens(request.COOKIES.get(REFRESH_COOKIE_NAME) or (request.data or {}).get("refresh"))
        resp = api_response(data=None, message="logged out")
        clear_refresh_cookie(resp)
        return resp


class AuthMeView(APIView):
    permission_classes = [permissions.AllowAny]

    def get(self, request):
        if not request.user.is_authenticated:
            return api_response(data=None, message="unauthenticated", status_code=401)
        
        # Get user data — look up Contact for prefs + config
        user = request.user
        contact_prefs = {}
        contact_config = {}
        contact_id = user.pk
        try:
            from apps.core.models import Contact
            contact = Contact.objects.filter(email__iexact=getattr(user, "email", "")).first()
            if contact:
                contact_prefs = contact.prefs or {}
                contact_config = contact.config or {}
                contact_id = contact.pk
        except Exception:
            pass

        # One role: the login's own (contact.role), as at login. access.py owns the vocabulary.
        from apps.core.services.access import PORTAL_ROLES, own_role
        role = own_role(user)
        roles = [role] if role else []
        is_portal = role in PORTAL_ROLES

        # Extract contact image (tn → display → hires fallback)
        image_url = None
        try:
            from apps.core.models import Contact
            contact = Contact.objects.filter(pk=contact_id).first()
            if contact:
                images = (contact.metadata or {}).get("images", {})
                image_url = images.get("tn") or images.get("md") or images.get("hr") or None
                # Boolean False means no image — normalize to None
                if image_url is False:
                    image_url = None
        except Exception:
            pass

        data = {
            "id": contact_id,
            "email": getattr(user, "email", None),
            "name_first": getattr(user, "name_first", None),
            "name_last": getattr(user, "name_last", None),
            "company": getattr(user, "company", None),
            "title": getattr(user, "title", None),
            "role": getattr(user, "role", None),
            "roles": roles,
            "is_portal": is_portal,
            "is_staff": getattr(user, "is_staff", False),
            "is_superuser": getattr(user, "is_superuser", False),
            "is_active": getattr(user, "is_active", False),
            "date_joined": getattr(user, "date_joined", None),
            "prefs": contact_prefs,
            "config": contact_config,
            "image_url": image_url,
        }
        return api_response(data={"user": data, "demo_email": _demo_email(user),
                                  "automatic_email": automatic_email_on()}, message="authenticated")

    def patch(self, request):
        """{demo_email}: where email this person causes on demo data goes ('' for nowhere)."""
        if not request.user.is_authenticated:
            return api_response(data=None, message="unauthenticated", status_code=401)
        body = request.data if isinstance(request.data, dict) else {}
        if set(body) != {"demo_email"}:
            return api_response(data=None, message="Send demo_email, and nothing else.", status_code=400,
                                error={"code": "unknown_fields", "details": sorted(set(body) - {"demo_email"})})
        try:
            address = outbound_mail.clean_demo_address(body["demo_email"])
        except ValueError as e:
            return api_response(data=None, message=str(e), status_code=400,
                                error={"code": "not_an_address", "details": str(e)})
        _keep_demo_email(Actor.from_request(request), address)
        return api_response(data={"demo_email": _demo_email(request.user)}, message="saved")


def _demo_email(user) -> dict:
    """What the browser needs: mode (real | demo | stopped), their address, and why there is no email."""
    where = outbound_mail.destination(user.pk)
    return {"mode": where.mode, "address": where.address, "why": where.why, "message": where.message}


@acts
def _keep_demo_email(actor, address: str) -> None:
    from apps.core.models import Contact
    with transaction.atomic():
        contact = Contact.objects.select_for_update().get(pk=actor.user_id)
        contact.prefs = {**(contact.prefs or {}), "demo_email": address or None}
        contact.save(update_fields=["prefs", "dt_modified", "version"])


@method_decorator(csrf_exempt, name="dispatch")
class AuthRegisterView(APIView):
    permission_classes = [permissions.AllowAny]
    authentication_classes: tuple[type[BaseAuthentication], ...] = ()

    def post(self, request):
        body = request.data if isinstance(request.data, dict) else {}
        email = (body.get("email") or "").strip().lower()
        password = (body.get("password") or "").strip()
        name_first = (body.get("name_first") or "").strip()
        name_last = (body.get("name_last") or "").strip()
        company = (body.get("company") or "").strip()
        title = (body.get("title") or "").strip()

        # Validate required fields
        if not email or not password:
            return api_response(data=None, message="email and password are required", status_code=400)

        # Check if email already exists
        if User.objects.filter(email__iexact=email).exists():
            return api_response(data=None, message="email already registered", status_code=409)

        # Validate password strength
        try:
            validate_password(password)
        except ValidationError as e:
            return api_response(
                data=None, message="invalid password", status_code=400,
                error={"code": "validation_error", "details": list(e.messages)},
            )

        # Anyone may sign up, as on any e-commerce site: a customer of their own, with a
        # Customer org made for them — never one matched by name. Any more authority is an
        # admin's to grant by changing contact.role (Bill, 2026-10-30).
        try:
            with transaction.atomic():
                user = User.objects.create_user(
                    email=email,
                    password=password,
                    name_first=name_first or "User",
                    name_last=name_last or "Account",
                    company=company,
                    title=title,
                    role='customer',
                )
                org = OrgBase.objects.create(
                    company=company or f"{user.name_first} {user.name_last}",
                    org_type=OrgType.CUSTOMER, email=email)
                user.customer_id = org.pk
                user.save(update_fields=["customer_id"])
        except Exception as e:
            return api_response(
                data=None, message="failed to create user", status_code=400,
                error={"code": "create_failed", "details": str(e)},
            )

        roles = ['customer']
        is_portal = True

        # Auto-login user and issue JWT tokens
        try:
            user = authenticate(request, username=email, password=password)
            if user and getattr(user, "is_active", True):
                refresh = RefreshToken.for_user(user)
                access = refresh.access_token
                access["role"] = getattr(user, "role", "user")
                refresh["role"] = getattr(user, "role", "user")
                athena_key = secrets.token_hex(16)
                access["athena_key"] = athena_key
                refresh["athena_key"] = athena_key
                data = {
                    "user": {
                        "id": user.pk,
                        "email": getattr(user, "email", None),
                        "name_first": getattr(user, "name_first", None),
                        "name_last": getattr(user, "name_last", None),
                        "company": getattr(user, "company", None),
                        "title": getattr(user, "title", None),
                        "role": getattr(user, "role", None),
                        "roles": roles,
                        "is_portal": is_portal,
                    },
                    "access": str(access),
                }
                resp = api_response(data=data, message="registration successful", status_code=201)
                set_refresh_cookie(resp, str(refresh))
                return resp
        except Exception as e:
            return api_response(
                data=None, message="authentication failed after registration", status_code=500,
                error={"code": "post_register_auth_failed", "details": str(e)},
            )

        return api_response(
            data=None, message="registration completed but login failed", status_code=500,
            error={"code": "post_register_login_failed", "details": None},
        )


class AuthAcceptView(APIView):
    """An invited contact chooses a password (apps/core/services/invitation.py).

    POST {c: contact id, t: the token from the emailed link, password}. One answer for every
    refusal: a bad id and a spent or expired token read the same, so the route tells a stranger nothing about who is a contact.
    """
    permission_classes = [permissions.AllowAny]
    authentication_classes: tuple[type[BaseAuthentication], ...] = ()
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'auth'

    def post(self, request):
        from apps.core.services import invitation
        body = request.data if isinstance(request.data, dict) else {}
        password = (body.get("password") or "").strip()
        if not password:
            return api_response(data=None, message="password is required", status_code=400)
        try:
            contact = invitation.accept(body.get("c"), str(body.get("t") or ""), password)
        except ValidationError as e:
            return api_response(
                data=None, message="invalid password", status_code=400,
                error={"code": "validation_error", "details": list(e.messages)},
            )
        if contact is None:
            return api_response(
                data=None, message="This link is not valid any more. Ask for a new one.", status_code=400,
                error={"code": "invitation_not_valid", "details": None},
            )
        return api_response(data={"email": contact.email}, message="password set; sign in")


class AuthResetView(APIView):
    """A person who forgot their password asks for a link (invitation.request_reset).

    POST {email}. The answer is the same whether or not the address is a contact's, so the
    route tells a stranger nothing. The link is the invitation's: it opens /accept. On demo data
    the answer says where a link goes, the same to everyone (common/outbound_mail.py).
    """
    ANSWER = {
        outbound_mail.REAL: 'If that address has an account, a link is on its way.',
        outbound_mail.DEMO: ('This is not live data. If that address has an account with a demo email address '
                             'filled in, a link is on its way there. If it has none, no email is sent: '
                             'ask whoever runs this server to set a password for you.'),
        outbound_mail.STOPPED: 'This server is not sending email now, so no link was sent. Ask whoever runs it.',
    }
    permission_classes = [permissions.AllowAny]
    authentication_classes: tuple[type[BaseAuthentication], ...] = ()
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'auth'

    def post(self, request):
        from apps.core.services import invitation
        body = request.data if isinstance(request.data, dict) else {}
        invitation.request_reset(str(body.get("email") or ""))
        return api_response(data=None, message=self.ANSWER[outbound_mail.mode()])

