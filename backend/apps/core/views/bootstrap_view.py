"""
Bootstrap View — serves company prefs to React at startup.

Builds a candidate tree from the company-profile Setting (currency, inventory,
costing, document_text, company, ...), then sends ONLY the dotted paths that the
requesting user's role is allowed to see. Versioned with a hash so React only
re-downloads when something changes.

Positive allowlist (Bill, 2026-09-16): "There should be a positive list of
fields/branches.leaves that can be sent based on the user and their role."
Nothing leaves the server unless listed for that role.

Allowlist location: company profile Setting config.bootstrap_exposure
    {"staff": ["currency.*", "company.name", ...],
     "user_customer": ["currency.*", "company.name", ...], ...}
Path forms:
    "company.name"   a single leaf (or a whole branch, if the value is a dict)
    "currency.*"     every direct child of currency (all of currency)

Role mapping (request.user is a core.Contact — AUTH_USER_MODEL):
    1. the login's role — the one the door reads (access.own_role) — names the key:
       customer and buyer → "user_customer", vendor → "user_vendor", manufacturer →
       "user_manufacturer", rep → "user_rep" (Bill, 2026-09-29: one role, not a second
       list in contact.refs.roles).
    2. every other staff role          -> role key "staff". The is_staff tick-box names no
       key: what a person may do comes from their role alone (Bill, Q572, 2026-12-25).
    3. a key with no entry in bootstrap_exposure contributes nothing. A user
       whose key has no entry (or who has no role) gets an empty payload
       plus _version — fail closed, never a silent default. A missing or
       malformed bootstrap_exposure section also sends nothing.

What a portal login is published of the company — name, website, phone, email and
the pay_to (where a check is mailed) — is listed under its key (Bill, 2026-09-29).

The version hash is computed over the FILTERED payload, so each role sees its
own version and a 304 never hands one role another role's copy.

Usage:
  GET /wcapi/_bootstrap/              → filtered payload
  GET /wcapi/_bootstrap/?v=<hash>     → 304 if unchanged
"""
import hashlib
import json

from django.http import HttpResponseNotModified
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status

STAFF_ROLE_KEY = 'staff'


#: The exposure key for each role outside the company.
ROLE_EXPOSURE_KEYS = {'customer': 'user_customer', 'buyer': 'user_customer',
                      'vendor': 'user_vendor', 'manufacturer': 'user_manufacturer',
                      'rep': 'user_rep'}


def bootstrap_role_keys(user) -> list:
    """Role keys used to look up config.bootstrap_exposure for this user."""
    if not user or not getattr(user, 'is_authenticated', False):
        return []
    from apps.core.services.access import STAFF_ROLES, own_role
    role = own_role(user) or ''
    key = ROLE_EXPOSURE_KEYS.get(role) or (STAFF_ROLE_KEY if role in STAFF_ROLES else None)
    return [key] if key else []


def allowed_paths(exposure, role_keys) -> list:
    """Union of the dotted paths listed for the given role keys."""
    if not isinstance(exposure, dict):
        return []
    paths = []
    for key in role_keys:
        listed = exposure.get(key)
        if isinstance(listed, list):
            paths.extend(p for p in listed if isinstance(p, str) and p.strip())
    return paths


def filter_tree(tree: dict, paths) -> dict:
    """Copy only the listed dotted paths out of tree. Unlisted keys never appear."""
    out: dict = {}
    for path in paths:
        parts = path.strip().split('.')
        src, dst = tree, out
        for i, part in enumerate(parts):
            if not isinstance(src, dict):
                break
            last = i == len(parts) - 1
            if part == '*':
                if last:
                    for k, v in src.items():
                        dst[k] = json.loads(json.dumps(v))
                break  # wildcard is only supported as the final segment
            if part not in src:
                break
            if last:
                dst[part] = json.loads(json.dumps(src[part]))
            else:
                src = src[part]
                nxt = dst.get(part)
                if not isinstance(nxt, dict):
                    nxt = {}
                    dst[part] = nxt
                dst = nxt
    # Drop branches left empty because their leaves were absent.
    return {k: v for k, v in out.items() if v != {}}


class BootstrapView(APIView):
    http_method_names = ["get", "options", "head"]

    def get(self, request):
        from apps.core.models import Setting

        try:
            setting = Setting.objects.get(ida='company-profile', purpose='wc:company_profile')
        except Setting.DoesNotExist:
            return Response(
                {'status': 'error', 'message': 'Company profile not configured'},
                status=status.HTTP_404_NOT_FOUND,
            )
        except Setting.MultipleObjectsReturned:
            held = ', '.join(str(pk) for pk in Setting.objects.filter(
                ida='company-profile', purpose='wc:company_profile').order_by('pk').values_list('pk', flat=True))
            return Response(
                {'status': 'error', 'message': f'This database holds more than one company profile (Settings {held}). '
                                               'An admin keeps the one that is right and deletes the others.'},
                status=status.HTTP_409_CONFLICT,
            )

        prefs = setting.prefs or {}
        config = setting.config or {}

        # Candidate tree — everything that COULD be sent. The allowlist decides what is.
        candidates = {
            'currency': prefs.get('currency', {}),
            'price_levels': prefs.get('price_levels', {}),
            'inventory': prefs.get('inventory', {}),
            # System costing defaults live in config.inventory, shown in settings. A new
            # line's cost comes from the server (price_lines → resolve_cost), not from here.
            'costing': {
                k: (config.get('inventory') or {}).get(k)
                for k in ('costing_method', 'unit_cost_default', 'unit_cost_precision')
            },
            'commissions': prefs.get('commissions', {}),
            'collections': prefs.get('collections', {}),
            'document_text': prefs.get('document_text', {}),
            'behavior': prefs.get('behavior', {}),
            'fiscal': prefs.get('fiscal', {}),
            'company': config.get('company', {}),
            'logos': config.get('logos', {}),
            'print_defaults': config.get('print_defaults', {}),
        }

        paths = allowed_paths(config.get('bootstrap_exposure'),
                              bootstrap_role_keys(getattr(request, 'user', None)))
        payload = filter_tree(candidates, paths)

        # Version hash over the FILTERED payload — differs by role.
        version = hashlib.md5(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:12]
        payload['_version'] = version

        # If client sends ?v=<hash> and it matches, return 304
        client_version = request.query_params.get('v')
        if client_version and client_version == version:
            # A plain Django 304: a DRF Response here goes through the API renderer,
            # which wraps it in an envelope body a 304 may not carry, and the
            # browser drops the connection (ERR_CONTENT_LENGTH_MISMATCH).
            return HttpResponseNotModified()

        return Response({'status': 'success', 'data': payload})
