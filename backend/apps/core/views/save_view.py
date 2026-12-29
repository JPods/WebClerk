# path: apps/core/views/save_view.py
from common.api_responses import api_response
from django.conf import settings
import logging
from apps.core.services.save import (Actor, Refused, STAFF_ONLY_MODELS,
                                     TRANSACTION_LINE_MODELS)

console_logger = logging.getLogger('console')  # Console logger for debugging
# This module provides a Django view for saving (creating or updating) records in a database table via a POST request with JSON payload.
# Classes:
#     WcapiView(View): Handles POST requests to save or update records for a specified table/model.
# Functions:
#     find_model_for_table(model_name: str):
#         Searches all installed Django apps to find and return the model class corresponding to the given table name.
#         Returns None if no matching model is found.
# Constants:
#     ALLOWED_NESTED_KEYS: Dict specifying which nested keys are allowed for certain fields (e.g., 'refs', 'prefs', 'metadata').
# View Details:
#     WcapiView.post(request):
#         - Expects a JSON body with 'model_name' (singular) and optionally 'id' (for updates).
#         - Finds the corresponding model for the given table name.
#         - Handles both record creation and update.
#         - Validates field sizes and allowed nested keys.
#         - Calls pre-save and post-save asynchronous tasks.
#         - Returns a JSON response indicating success or failure, including error messages for field size violations or integrity errors.
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import models, transaction, IntegrityError
from rest_framework.views import APIView  # type: ignore
from common.decorators import allow_write
from apps.core.constants.model_registry import get_model, normalize_table_key, to_model_name  # explicit registry lookup
from apps.core.constants.model_registry import get_model_meta
import json
import re
from django.forms.models import model_to_dict
import logging
from rest_framework import serializers
from typing import Type, cast, List, Dict, Any
from common.refs.links import ensure_bidirectional
from apps.core.models import Contact
from django.utils import timezone

ALLOWED_NESTED_KEYS = {
    'refs': {'tags'},
    'prefs': {'theme', 'lang'},
    'metadata': {'notes'},
}

#SPECIAL_CASES = {
#    'some_special_table': custom_save_function,
    # ...
#}
from common.json_path import set_nested_value, delete_nested_value


def coerce_int(value):
    """Attempt to coerce stringified integers into int; return original on failure."""
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.isdigit():
            try:
                return int(stripped)
            except (TypeError, ValueError):  # defensive
                return value
    return value


# These live with the door that enforces them (core/services/save.py).
_STAFF_ONLY_MODELS = STAFF_ONLY_MODELS
_TRANSACTION_LINE_MODELS = TRANSACTION_LINE_MODELS

_CONTACT_AUTHORITY_FIELDS = ('is_superuser', 'is_staff', 'is_active', 'role', 'groups',
                             'user_permissions', 'refs', 'metadata')
# Both the column and the FK alias: assign_fields writes customer_id from key "customer".
_CONTACT_SCOPE_FIELDS = ('customer_id', 'vendor_id', 'rep_id', 'manufacturer_id', 'is_employee',
                         'customer', 'vendor', 'rep', 'manufacturer')


def _key_root(key):
    """Root model field a save key targets: "refs.roles" and "is_superuser[x=y]" -> "refs"/"is_superuser".

    The guard compares against model fields, but the save pipeline accepts dot-paths
    and array selectors. Comparing raw keys let "refs.roles" and selector keys slip
    past every check (adversarial review 2026-09-15).
    """
    if not isinstance(key, str):
        return key
    root = key.split('.', 1)[0]
    return root.split('[', 1)[0]


def _setting_edit_warning(user, model_key: str, obj):
    """Coach a superuser editing a Setting. Returns a message, or None.

    Bill, 2026-09-20: *"let's allow setting records to be edited by superusers. If a
    superuser does harm, there are so many ways possible that we cannot stop."* And:
    *"Alice should warn superusers that they are messing with their core with modifying
    settings and that the record and pydantic must be aligned."*

    So the permission is granted and the warning is not optional. Two things are worth
    saying, and the second is the one that bites later:

    1. Settings are the core. Layouts, access enumerations and model definitions all live
       here, so a bad edit does not fail where it was made.
    2. **The record and its Pydantic schema must stay aligned.** A Setting's ``config`` is
       validated against a schema in code; changing the record without moving the schema
       (or the reverse) is drift that surfaces somewhere else, as something else's bug.
       Behaviours belong in the schema, not the record.

    Alice keeps the observation so repeats reach WC_HQ rather than being read once and
    forgotten — coach, don't drop.
    """
    if model_key != 'setting':
        return None
    if not (user and getattr(user, 'is_authenticated', False) and user.is_superuser):
        return None

    warning = (
        "You are editing core configuration. Settings drive layouts, access and model "
        "definitions, so a mistake here surfaces elsewhere. The record and its Pydantic "
        "schema must stay aligned — change one without the other and they drift."
    )
    try:
        from apps.ai_assistant.services.notes import create_note
        create_note(
            "log",
            role="user_interaction",
            name="superuser edited a Setting",
            parent_model="setting",
            details={
                "setting_id": getattr(obj, 'pk', None),
                "purpose": getattr(obj, 'purpose', None),
                "parent_model": getattr(obj, 'parent_model', None),
                "user_id": getattr(user, 'pk', None),
                "source": "wcapi.save",
                "warning": warning,
            },
        )
    except Exception:
        console_logger.exception("[SAVE_VIEW] Failed to write the alice log for a Setting edit")
    return warning


def _names_demo_email(obj, data) -> bool:
    """The save would put another address in this contact's prefs.demo_email."""
    stored = (getattr(obj, 'prefs', None) or {}).get('demo_email') or ''
    for key, value in data.items():
        if _key_root(key) != 'prefs':
            continue
        if key == 'prefs':
            value = json.loads(value) if isinstance(value, str) and value.strip() else value
            value = value.get('demo_email') if isinstance(value, dict) else None
        elif 'demo_email' not in key:
            continue
        if value and value != stored:
            return True
    return False


#: Written through the door by a superuser only (Bill, 2026-12-25, Q654: "Users need to control
#: their systems as they see fit and setup superusers as they see fit"). An admin grants neither.
_CONTACT_SUPERUSER_FIELDS = ('is_superuser', 'is_staff')
#: What takes over a login. Only a superuser changes these on a superuser's contact. The other
#: two are judged by their own rule: is_active with the tick-boxes, on what the save stores
#: (contact_tick_box_denial), and the login address by login_address_denial.
_CONTACT_LOGIN_FIELDS = ('password', 'role')
#: Every field that grants access or changes what a login may see: who signs in, with what authority, whose
#: person they are, and the level a record is held at. The one list; a merge copies none of them
#: (services/record_dedup.py). An organization has two of them, its level and its rep.
ACCESS_FIELDS = tuple(dict.fromkeys((*_CONTACT_LOGIN_FIELDS, *_CONTACT_AUTHORITY_FIELDS, *_CONTACT_SCOPE_FIELDS,
                                     'security_level', 'email')))


def login_authority(contact) -> str:
    """'superuser', 'admin' or '': the authority this contact's login carries, as the door reads
    it (the tick-box, or the role trimmed and in lower case). The one reader for the login rule."""
    role = (getattr(contact, 'role', '') or '').strip().lower()
    if getattr(contact, 'is_superuser', False) or role == 'superuser':
        return 'superuser'
    return 'admin' if role == 'admin' else ''


def keeps_its_address(contact) -> bool:
    """A login's sign-in address never moves by itself (Q812). When its Email row goes, the login has none until
    one is chosen by someone login_address_denial lets; it does not pass to another row, which anyone on the staff
    may have added. Any other contact's address follows its first row, as staff enter it in the email card."""
    from apps.core.services.agent_logins import is_agents_login
    from apps.core.services.invitation import is_a_login
    return bool(login_authority(contact)) or is_agents_login(contact) or is_a_login(contact)


def _in_own_customers_scope(user, contact) -> bool:
    """The contact is one this login may change because the role data ties its role to customers of
    its own (a rep's: customer__rep_id is theirs). A role whose edit scope is every contact (an
    agent's) has none of its own, and a portal role is the customer's side of the desk."""
    from apps.core.services import access
    from apps.core.services.door import Actor
    from apps.core.services.role_filter import get_user_filter_config
    from apps.core.services.verbs import changeable
    actor = Actor(user=user)
    block = get_user_filter_config(actor, 'contact') or {}
    return (not access.is_portal(actor) and bool(block.get('scope') or block.get('edit_scope'))
            and changeable(actor, 'contact').filter(pk=contact.pk).exists())


def login_address_denial(user, contact, *, a_file: bool = False) -> str:
    """Why this user may not move this contact's login address; '' when this rule lets them.

    The one rule for every path that moves a login address: the contact's own ``email``, and a
    save or delete of the Email record the login follows (communications.signals). Whoever moves
    the address can ask "Forgot password?" for the new one and sign in as that contact, so:
      - a superuser's contact: a superuser only
      - an admin's contact: an admin or a superuser (own role, never act-as, never a Connection)
      - an agent's login (role agent, marked as Alice, Andi or Athena or not; agent_logins): the
        same, and not the agent itself. Whoever signs in as Athena clears held files, which no
        person does (Bill, 2026-11-29).
      - any other login (invitation.is_a_login: the person has chosen a password, or is one of our own
        people and has not yet), a customer's as much as a colleague's: an admin or a superuser, or the person themselves (Bill, 2026-12-28,
        Q812: "yes"; it replaces Q659 and Q668 here). A warehouse login moved a bookkeeper's address,
        asked for a new password there and was the bookkeeper. The person is told at the old address
        and signed out (services/sessions.py). A Connection is no admin, so it moves none either.
    A contact that is nobody's login yet: the company's own staff, any employee role that may edit
    the record (Q659). A signed-in login from outside the company
    (customer, vendor, rep, agent, any portal role) moves nobody's login address but its own;
    it may give a first address to a contact that is nobody's login yet and nobody's person
    yet (no address, no password, a portal role or none, linked to no customer, vendor,
    manufacturer or rep, is_staff not ticked), as an agent does for a contact it has just
    made. A rep may do the same for a person at a customer of their own (Bill, 2026-12-26, Q678:
    "yes they may"; _in_own_customers_scope reads which those are from the role data). The
    address given leads to no login until an employee confirms it: public sign-up and an
    invitation both ask communications.services.login_address, or whoever gave the address
    would hold that person's portal login.
    A Connection is judged by its own role's access, as before.

    ``a_file``: a row of a bundle is asking, not a login (review of fix/w13, M4). A file is judged
    as a login from outside the company, whoever imports it: it moves no address that is a login or
    could become one by sign-up (an invited person with no password yet counts), and may give a
    first address only to a contact that is nobody's login and nobody's person yet."""
    from apps.core.services.access import EMPLOYEE_ROLES, PORTAL_ROLES, own_role
    from apps.core.services.agent_logins import change_denial, is_agents_login
    from apps.core.services.invitation import is_a_login
    role = own_role(user)                 # None for nobody, a visitor or a Connection
    held = login_authority(contact)
    if is_agents_login(contact) and held != 'superuser':
        return change_denial(None if a_file else user, contact)
    if held == 'superuser':
        if role != 'superuser':
            return ("This address is a superuser's login. Only a superuser changes, replaces or "
                    "deletes it; ask one.")
    elif held == 'admin':
        if role not in ('superuser', 'admin'):
            return ("This address is an admin's login. Only an admin or a superuser changes, "
                    "replaces or deletes it; ask one.")
    elif not a_file and is_a_login(contact) and role not in ('superuser', 'admin') and (
            contact.pk != getattr(user, 'pk', None)):
        return ("This address is another person's login. Only an admin or a superuser changes, replaces or "
                "deletes it: ask an admin. The person can also change it themselves when signed in.")
    elif a_file or (user is not None and getattr(user, 'is_authenticated', False)
                    and getattr(contact, 'pk', None) != user.pk and role not in EMPLOYEE_ROLES):
        nobodys_login = (not (getattr(contact, 'email', '') or '').strip()
                         and not (contact.password and contact.has_usable_password())
                         and (getattr(contact, 'role', '') or '').strip().lower() in PORTAL_ROLES + ('user', '')
                         and not getattr(contact, 'is_staff', False))
        person_of = [org for org in ('customer', 'vendor', 'manufacturer', 'rep') if getattr(contact, f'{org}_id', None)]
        no_login_yet = nobodys_login and (not person_of or (
            person_of == ['customer'] and not a_file and _in_own_customers_scope(user, contact)))
        if no_login_yet:
            return ''
        return ("This address is another person's login. The company's own staff change, replace "
                "or delete it; ask them.")
    return ''
#: The tick-boxes that are authority. Through the door each takes JSON true or false under its own
#: name, plain or as the form sends a checkbox ({"mode": "update", "value": true}), and nothing
#: else: no text, no number, no other mode, no dot-path.
CONTACT_TICK_BOXES = ('is_superuser', 'is_staff', 'is_active')


def tick_box_shape_denial(data):
    """(key, why) for the first tick-box key that does not carry plain true or false, else None.

    The guard once read the payload its own way ("t" as false, an envelope as true) while the
    field stored something else, and an admin became a superuser (review of fix/w9, change 1).
    The value is unwrapped by the assignment's own reader, and nothing is guessed: what is not a
    boolean is refused by name."""
    from apps.core.services.save_field_assignment import _normalize_envelope
    for key, sent in (data or {}).items():
        field = _key_root(key)
        if field not in CONTACT_TICK_BOXES:
            continue
        if key != field:
            return key, (f'{key}: {field} is a tick-box. Send it under its own name, '
                         f'"{field}": true or "{field}": false.')
        envelope = _normalize_envelope(sent)
        mode, value = envelope.get('mode') or envelope.get('task') or 'update', envelope.get('value')
        if mode != 'update' or (value is not True and value is not False):
            return key, (f'{field} is a tick-box: send true or false (JSON booleans; not text, not '
                         f'a number, not empty, and no mode but update).')
    return None


def last_superuser_denial(contact) -> str:
    """Why this contact may not be demoted, made inactive or deleted: it is the installation's
    last active superuser. '' when it is not. The one reader, for the save, the delete and the
    merge. It reads the stored rows, never the instance in hand, which a save has already changed."""
    pk = getattr(contact, 'pk', None)
    active = type(contact).objects.filter(is_superuser=True, is_active=True)
    if not pk or not active.filter(pk=pk).exists() or active.exclude(pk=pk).exists():
        return ''
    return ('This is the last superuser of this installation, so it stays one and stays active. '
            'Make another superuser first (a superuser ticks is_superuser on another contact, or '
            'run manage.py add_owner at the server).')


def last_sign_in_denial(contact) -> str:
    """Why this contact's sign-in address may not be removed: nobody else could then sign in as a superuser, or
    nobody as an admin (a superuser is one too). '' when somebody could: active, with an address and a password, and
    a person, not an agent's login. The one reader, for the contact's own email and its Email record (review of
    release/next-20261228, S2). Like last_superuser_denial, it reads the stored rows, whoever is asking."""
    from django.db.models import Q
    from apps.core.services.agent_logins import is_agents_login
    from apps.core.services.invitation import has_login
    people = type(contact).objects.filter(is_active=True)
    stored = people.filter(pk=contact.pk).first()
    held = login_authority(stored) if stored else ''
    if not held or is_agents_login(stored):
        return ''
    others = (people.exclude(pk=contact.pk).exclude(email=None).exclude(email='')
              .filter(Q(is_superuser=True) | Q(role__icontains='superuser') | Q(role__icontains='admin')))
    for other in others:
        if login_authority(other) in ('superuser', held) and has_login(other) and not is_agents_login(other):
            return ''
    which = 'superuser' if held == 'superuser' else 'admin'
    return (f'This is the sign-in address of the only {which} who can sign in to this installation, so it is not '
            f'removed: nobody could sign in as {"a superuser" if held == "superuser" else "an admin"} again. To change '
            f'it, type the new address in its place. To remove it, first make another {which} and have them sign in.')


def contact_tick_box_denial(user, obj, was, is_update):
    """(field, why) for the first tick-box this save would change and this user may not, else None.

    It compares what was stored (``was``, the snapshot taken before the payload was assigned)
    with what the save will store (``obj``, after assignment and the before hooks), so no
    spelling of a value and no payload shape reaches the column unjudged.
      - is_superuser, is_staff: a superuser only, and never one's own is_superuser
      - is_active on a superuser's contact: a superuser only
      - the last active superuser is not demoted or made inactive (last_superuser_denial)
    """
    for field in CONTACT_TICK_BOXES:
        if type(getattr(obj, field, None)) is not bool:
            return field, f'{field} is a tick-box: send true or false.'
    changed = [f for f in CONTACT_TICK_BOXES if getattr(obj, f) != bool(was.get(f))]
    if not changed:
        return None
    signed_in = bool(user and getattr(user, 'is_authenticated', False))
    is_superuser = signed_in and bool(user.is_superuser)
    is_self = bool(is_update and signed_in and obj.pk is not None and obj.pk == user.pk)
    for field in _CONTACT_SUPERUSER_FIELDS:
        if field not in changed:
            continue
        if not is_superuser:
            return field, f'Only a superuser changes {field} on a contact.'
        if is_self and field == 'is_superuser':
            return field, 'Nobody changes their own superuser tick-box. Another superuser does that.'
    if is_update and 'is_active' in changed and not is_superuser and (
            was.get('is_superuser') or was.get('role') == 'superuser'):
        return 'is_active', "Only a superuser changes a superuser's is_active."
    if is_update and (not obj.is_superuser or not obj.is_active):
        why = last_superuser_denial(obj)
        if why:
            return ('is_superuser' if 'is_superuser' in changed else 'is_active'), why
    return None


def _brings_a_customers_person(actor, data, is_update) -> bool:
    """A Connection makes a new contact at a customer inside its own scope (Bill, 2026-12-26, Q708).
    A contact already here is never moved to another customer by one, and a login from outside
    names no customer on a contact at all."""
    if is_update or actor is None or actor.kind != 'sync' or not data.get('customer_id'):
        return False
    from apps.core.services.record_serialize import visible_queryset
    return visible_queryset('customer', actor=actor)[1].filter(pk=data['customer_id']).exists()


def _contact_account_denial(user, obj, data, is_update, actor=None):
    """(field, why) for the first contact field this user may not change, else None. ``why`` is
    '' when the plain sentence says it all.

    The tick-boxes (is_superuser, is_staff, is_active) are not judged here but on what the save
    stores: contact_tick_box_denial, after the payload is assigned.

    Everyone, admins and superusers included:
      - role: only a value in access.LOGIN_ROLES (superuser is the is_superuser tick-box, not a
        role), and never one's own
      - prefs.demo_email is filled in by the person themselves
    Anyone but a superuser: nothing that takes over a superuser's login (password, email, role on
    a superuser's contact).
    Admins (superuser, or own role admin — not is_staff) are otherwise unrestricted. Everyone else:
      - password: own contact only (never set on create — accounts come from an invitation), and
        not an agent's own, which .env gives it
      - security_level: not on another contact that has a login
      - email: may be set on a new contact; changed as login_address_denial allows (Q812)
      - privilege fields: never
      - org scope fields: never on their own contact (prevents self re-homing into another org);
        a Connection may name the customer of a contact it makes (_brings_a_customers_person)
    """
    if not (is_update and obj is not None and obj.pk == getattr(user, 'pk', None)) and _names_demo_email(obj, data or {}):
        return 'prefs.demo_email', ''
    from apps.core.services.access import LOGIN_ROLES, own_role
    data = data or {}
    roots = {_key_root(k): k for k in data.keys()}
    is_self = bool(is_update and user and getattr(obj, 'pk', None) is not None and obj.pk == getattr(user, 'pk', None))
    signed_in = bool(user and getattr(user, 'is_authenticated', False))
    # Admin is superuser or an own role of admin — not is_staff (Bill, 2026-09-23).
    is_admin = signed_in and (user.is_superuser or own_role(user) in ('admin', 'superuser'))
    if is_admin and 'role' in roots:
        key = roots['role']
        role = str(data[key] or '').strip().lower()
        if key != 'role' or role != (getattr(obj, 'role', '') or ''):
            if key != 'role' or role not in LOGIN_ROLES:
                return key, f'A role is one of: {", ".join(LOGIN_ROLES)}. A superuser is not made from a contact record.'
            if is_self:
                return key, 'Nobody changes their own role. Another admin does that.'
        if isinstance(data[key], str):
            data[key] = role        # stored as the door reads it: "ADMIN " stored as typed locked the login out
    if is_update and 'email' in roots and (
            roots['email'] != 'email' or data['email'] != getattr(obj, 'email', None)):
        why = login_address_denial(user, obj)
        if why:
            return roots['email'], why
    # The pointer to the Email record the login follows: another record there is another address.
    if is_update and 'email_id' in roots and (
            roots['email_id'] != 'email_id' or str(data['email_id'] or '') != str(getattr(obj, 'email_id', None) or '')):
        why = login_address_denial(user, obj)
        if why:
            return roots['email_id'], why
    if is_admin and own_role(user) != 'superuser' and not is_self and (
            getattr(obj, 'is_superuser', False) or getattr(obj, 'role', '') == 'superuser'):
        for field in _CONTACT_LOGIN_FIELDS:
            key = roots.get(field)
            if key is not None and (key != field or field == 'password' or data[key] != getattr(obj, field, None)):
                return key, f"Only a superuser changes a superuser's {field}."
    if is_admin:
        return None
    for field in _CONTACT_AUTHORITY_FIELDS:
        if field in roots:
            return roots[field], ''
    # Another person's email is judged above by login_address_denial, the same rule the email
    # card asks: an admin for anyone's login (Q812), any employee role for a contact with none (Q659).
    from apps.core.services.agent_logins import is_agents_login
    if 'password' in roots and (not is_self or is_agents_login(obj)):
        return roots['password'], ("Only an admin or a superuser sets another person's password: ask an admin. The "
                                   'person can choose a new one with "Forgot password?" on the sign-in page.'
                                   if is_update and not is_self else '')
    if is_update and 'security_level' in roots and not is_self:
        from apps.core.services.invitation import has_login
        key = roots['security_level']
        if has_login(obj) and (key != 'security_level' or str(data[key]) != str(obj.security_level)):
            return key, "Only an admin or a superuser changes the security_level of another person's login."
    # Org scope is authority, not a preference: it decides what the account can see.
    # Checked on every path — own record, someone else's, and on create — because
    # re-homing another contact or pre-provisioning one inside an org is the same
    # escalation by a different route.
    for field in _CONTACT_SCOPE_FIELDS:
        if field in roots and data.get(roots[field]) != getattr(obj, field, None):
            if roots[field] == 'customer_id' and _brings_a_customers_person(actor, data, is_update):
                continue
            return roots[field], ''
    return None

# Deprecated: dynamic model discovery replaced by explicit allow-list registry (see model_registry.py)
# def find_model_for_table(model_name: str):
#     QQQ confirm no remaining callers, then fully remove
#     ...

@allow_write
class SaveWcapiView(APIView):
    # Signed in by the Bearer token only; no cookie authenticates a save, so no CSRF applies.

    # NOTE: _perform_save() was removed 2026-02-21 — it was dead code (never
    # called) that duplicated the line-processing + pending-creation logic
    # already present in post().  All save traffic now flows through post().


    #This is documentation and not executed code

    def save(self, request, model_name: str, record_id=None):
        """POST /wcapi/<model>/ creates; PUT or PATCH /wcapi/<model>/<id>/ updates.

        The model and the id are the path's, never the body's (REST, Bill 2026-09-24)."""
        # Demo mode — block all saves at the application layer
        if getattr(settings, 'READ_ONLY_MODE', False):
            return api_response(
                success=False, status_code=405,
                message='This is a read-only demo. Download WebClerk at webclerk.com to modify data.',
                error={'code': 'demo_read_only', 'details': 'Saves are disabled on the demo instance.'})

        # Enhanced logging for debugging
        console_logger.debug(f"[SAVE_VIEW] Starting save operation for request ID: {getattr(request, 'request_id', 'unknown')}")

        # Auth: the sign-in token only (settings.REST_FRAMEWORK; Q563, 2026-12-25).
        if not request.user.is_authenticated:
            console_logger.error(f"[SAVE_VIEW] Authentication failed for user: {getattr(request.user, 'id', 'unknown')}")
            return api_response(success=False, status_code=401, message='Authentication required', error={'code':'not_authenticated','details':'Authentication required'})
        
        console_logger.info(f"[SAVE_VIEW] Authentication passed for user: {getattr(request.user, 'id', 'unknown')}")

        # Parse JSON body - use request.data if available (DRF already parsed), fallback to body
        try:
            console_logger.debug(f"[SAVE_VIEW] Parsing JSON body...")
            if hasattr(request, 'data') and request.data:
                data = dict(request.data)
            else:
                data = json.loads(request.body)
        except json.JSONDecodeError as e:
            console_logger.error(f"[SAVE_VIEW] JSON parse error: {e}")
            return api_response(success=False, status_code=400, message='Invalid JSON', error={'code':'parse_error','details': str(e)})

        # REST only (2026-09-24): the model is the path. A body that names a model is refused
        # with coaching, not silently overridden (2026-09-25: unknown keys are refused).
        sent_model = [k for k in ('model_name', 'model') if k in data]
        if sent_model:
            return api_response(
                success=False, status_code=400,
                message=f"{', '.join(sent_model)}: the model is the path (/wcapi/{model_name}/), "
                        f"never a key in the body",
                error={'code': 'unknown_field', 'details': sent_model})

        # Log all keys for debugging dot-path support
        dot_keys = [k for k in data.keys() if '.' in k or '[' in k]
        if dot_keys:
            console_logger.warning(f"[SAVE_VIEW] DOT-PATH KEYS in payload: {dot_keys}")

        # Convert HTML checkbox values: "on" -> True, "off" -> False
        for key, value in list(data.items()):
            if value == 'on':
                data[key] = True
            elif value == 'off':
                data[key] = False

        # Query parameters are the HTTP layer's business: fold them into the payload
        # before the door sees it.
        data['model_name'] = model_name
        body_id = coerce_int(data.get('id'))
        if record_id is None and body_id is not None:
            return api_response(
                success=False, status_code=400,
                message=f'To change {model_name} {body_id}, PUT /wcapi/{model_name}/{body_id}/.',
                error={'code': 'id_in_body', 'details': {'id': body_id}})
        if record_id is not None and body_id is not None and body_id != record_id:
            return api_response(
                success=False, status_code=400,
                message=f'The path names {model_name} {record_id}; the payload names {body_id}.',
                error={'code': 'id_mismatch', 'details': {'path': record_id, 'payload': body_id}})
        data['id'] = record_id
        if data.get('version') is not None:
            data['version'] = coerce_int(data['version'])
        # If-Match names the version the client edited: it wins over the body's; '*' skips the check.
        if_match = (request.META.get('HTTP_IF_MATCH') or '').strip().removeprefix('W/').strip('"')
        if if_match == '*':
            data.pop('version', None)
        elif if_match:
            data['version'] = coerce_int(if_match)

        # ── The door ──
        # Everything a save does lives in core/services/save.py, so a command, a sync
        # bundle or the admin reaches the same authorization, validation, hooks and
        # version check as this endpoint (Bill, 2026-09-22: one door, no backdoor).
        # POST is `new`, PUT/PATCH `save` (verbs.METHOD_VERBS): the view is a shell over the verb.
        from apps.core.services.verbs import run as run_verb
        try:
            result = run_verb(Actor.from_request(request),
                              'new' if record_id is None else 'save', model_name, data)
        except Refused as refused:
            console_logger.info("[SAVE_VIEW] Refused (%s): %s", refused.code, refused.message)
            return api_response(success=False, status_code=refused.status,
                                message=refused.message, error=refused.as_error())
        except IntegrityError as e:
            console_logger.error(f"[SAVE_VIEW] Integrity error during save: {e}")
            return api_response(success=False, status_code=400, message='Integrity error', error={'code':'integrity_error','details': str(e)})
        except ValueError as e:
            console_logger.error(f"[SAVE_VIEW] Value error during save: {e}")
            return api_response(success=False, status_code=400, message='Invalid field values', error={'code':'invalid_field','details': str(e)})
        except Exception as e:
            console_logger.error(f"[SAVE_VIEW] Exception during save: {e}")
            return api_response(success=False, status_code=500, message='Failed to save', error={'code':'save_failed','details': str(e)})

        return api_response(data=result.payload(), message=result.warning)
