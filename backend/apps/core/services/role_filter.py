"""
Role-Based Query Filter Service.

Applies role-based access restrictions to database queries.
The rules live in each model's wc:model Setting (config.access.roles) — see
apps/core/services/access.py. This module turns a role's block into Q objects
and field lists. No superuser bypass: superuser has its own full lists.
"""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Optional

from django.contrib.auth import get_user_model
from django.db.models import Exists, OuterRef, Q

from apps.core.services import access

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractUser


# =============================================================================
# Variable Resolution
# =============================================================================

VARIABLE_PATTERN = re.compile(r"\$user\.(\w+)(?:\.(\w+))?")


def resolve_filter_variables(filter_dict: dict, user_context: dict) -> dict:
    """
    Resolve $user.* variables in a filter dictionary.
    
    Variables:
    - $user.id → user_context["user_id"]
    - $user.org_ids.customer → user_context["org_ids"]["customer"]
    - $user.org_ids.vendor → user_context["org_ids"]["vendor"]
    
    Args:
        filter_dict: Dict with potential variable placeholders
        user_context: Dict with user_id, org_ids, contact_id, etc.
    
    Returns:
        New dict with variables resolved
    
    Example:
        resolve_filter_variables(
            {"customer_id__in": "$user.org_ids.customer"},
            {"org_ids": {"customer": [1, 2, 3]}}
        )
        → {"customer_id__in": [1, 2, 3]}
    """
    resolved = {}
    
    for key, value in filter_dict.items():
        if isinstance(value, str) and value.startswith("$user."):
            match = VARIABLE_PATTERN.match(value)
            if match:
                var_name = match.group(1)
                sub_key = match.group(2)
                
                if sub_key:
                    # Nested lookup: $user.org_ids.customer
                    resolved[key] = user_context.get(var_name, {}).get(sub_key, [])
                else:
                    # Direct lookup: $user.id
                    resolved[key] = user_context.get(var_name)
            else:
                resolved[key] = value
        elif isinstance(value, dict):
            # Recurse for nested dicts
            resolved[key] = resolve_filter_variables(value, user_context)
        elif isinstance(value, list):
            # Handle lists (could contain dicts or variables)
            resolved[key] = [
                resolve_filter_variables(v, user_context) if isinstance(v, dict) else v
                for v in value
            ]
        else:
            resolved[key] = value
    
    return resolved


# =============================================================================
# User Context Builder
# =============================================================================

def build_user_context(user: AbstractUser) -> dict:
    """
    Build the user context dict for variable resolution.
    
    Args:
        user: Django User instance
    
    Returns:
        Dict with:
        - user_id: int
        - contact_id: int or None
        - org_ids: {customer: [ids], vendor: [ids], ...}
        - roles: [role strings]
        - is_superuser: bool
    """
    context = {
        "user_id": user.id,
        "contact_id": None,
        "org_ids": {
            "customer": [],
            "vendor": [],
            "manufacturer": [],
            "employee": [],
            "rep": [],
        },
        "roles": [],
        "is_superuser": user.is_superuser,
    }
    
    # The login is the Contact (AUTH_USER_MODEL = core.Contact).
    context["contact_id"] = user.id
    role = access.own_role(user)
    context["roles"] = [role] if role else []
    links = ((getattr(user, 'refs', None) or {}).get('links') or {})
    # 'rep' joined these on 2026-09-20: a rep is staff, and their rows are the customers
    # and documents assigned to their rep org (contacts.rep_id). Without it there was no
    # token a rep's scope could be written against.
    for org_type in ("customer", "vendor", "manufacturer", "employee", "rep"):
        ids = []
        fk_id = getattr(user, f"{org_type}_id", None)
        if fk_id:
            ids.append(fk_id)
        for link in links.get(org_type, []) or []:
            # {"id": n}, or a bare int an older writer left (it still names the org).
            link_id = link.get("id") if isinstance(link, dict) else (link if isinstance(link, int) else None)
            if link_id and link_id not in ids:
                ids.append(link_id)
        context["org_ids"][org_type] = ids
    return context


ORG_TYPES = ("customer", "vendor", "manufacturer", "employee", "rep")


def empty_context() -> dict:
    """A principal with no ids: every $user.* list is empty, so every scoped rule matches
    nothing."""
    return {"user_id": None, "contact_id": None, "org_ids": {t: [] for t in ORG_TYPES},
            "roles": [], "is_superuser": False}


def build_connection_context(connection, role: Optional[str]) -> dict:
    """The ids a Connection speaks for — its validated scope envelope, e.g.
    {"vendor": [12]} — in the same shape a login's context has, so one scope rule serves
    both. No user_id and no contact_id: a sync write is linked to no contact."""
    context = empty_context()
    scope = getattr(connection, "scope", None) or {}
    for org_type in ORG_TYPES:
        ids = scope.get(org_type) or []
        context["org_ids"][org_type] = [i for i in ids if isinstance(i, int)]
    context["roles"] = [role] if role else []
    return context


# =============================================================================
# Filter Configuration Lookup
# =============================================================================

def get_user_filter_config(actor, model_name: str) -> Optional[dict]:
    """The access block for this actor on this model, or None (no access).

    Block keys: view, edit, scope, edit_scope, create, delete (access.py).
    """
    return access.block_for(actor, model_name)


# =============================================================================
# Q Object Builder
# =============================================================================

def build_filter_q(filter_dict: dict) -> Q:
    """
    Build a Django Q object from a filter dictionary.
    
    Handles:
    - Simple filters: {"customer_id": 5}
    - __in lookups: {"customer_id__in": [1, 2, 3]}
    - OR conditions via $or key: {"$or": [{"customer_id": 1}, {"vendor_id": 2}]}
    
    Args:
        filter_dict: Resolved filter dictionary
    
    Returns:
        Django Q object
    """
    if not filter_dict:
        return Q()
    
    # Handle $or / OR at top level
    or_key = "$or" if "$or" in filter_dict else ("OR" if "OR" in filter_dict else None)
    if or_key:
        or_conditions = filter_dict.pop(or_key)
        or_q = Q()
        for condition in or_conditions:
            or_q |= build_filter_q(condition)
        
        # Combine with any remaining AND conditions
        and_q = Q(**filter_dict) if filter_dict else Q()
        return and_q & or_q
    
    # Handle links lookups (refs.links.<model>[*].id)
    # These require JSON containment queries
    links_filters = {}
    standard_filters = {}
    
    for key, value in filter_dict.items():
        if key.startswith("refs__links__"):
            links_filters[key] = value
        else:
            standard_filters[key] = value
    
    q = Q(**standard_filters) if standard_filters else Q()
    
    # Build JSON containment queries for links
    for key, value in links_filters.items():
        q &= _links_contains_q(key, value)

    return q


def _links_contains_q(key: str, value) -> Q:
    """JSON containment for refs.links lookups.

    `[{"id": "$user.org_ids.vendor"}]` resolves to `[{"id": [5530, 5531]}]`, which
    never matches stored `[{"id": 5530}]`. Expand each list-valued key into one
    containment clause per id, OR'd together. An empty id list matches nothing.
    """
    if not isinstance(value, list):
        return Q(**{key: value})
    q = Q()
    matched_any = False
    for entry in value:
        if isinstance(entry, dict):
            list_key = next((k for k, v in entry.items() if isinstance(v, list)), None)
            if list_key is not None:
                for item_id in entry[list_key]:
                    q |= Q(**{key: [{**entry, list_key: item_id}]})
                    matched_any = True
                continue
        q |= Q(**{key: [entry]})
        matched_any = True
    return q if matched_any else Q(pk__in=[])


# =============================================================================
# Main API
# =============================================================================

def inject_role_filters(
    actor,
    model_name: str,
    existing_q: Optional[Q] = None
) -> Q:
    """
    Inject role-based query filters for a user/model.
    
    Main entry point for RBAC query filtering.
    
    Args:
        actor: the Actor asking (door.Actor)
        model_name: Model being queried
        existing_q: Optional existing Q object to combine with
    
    Returns:
        Q object with role filters applied
    
    Example:
        # In view:
        q = inject_role_filters(Actor.from_request(request), "order")
        orders = Order.objects.filter(q)
    """
    existing_q = existing_q or Q()

    from apps.core.services.door import as_actor
    actor = as_actor(actor)
    if access.is_open_read(model_name):
        # Open to the company, not to the portal: a customer read every Setting, the
        # company profile and access lists included (Bill, 2026-09-28). A rep's block names the rows.
        if access.reads_openly(actor, model_name):
            return existing_q
        if access.is_portal(actor):
            return Q(pk__isnull=True)

    config = get_user_filter_config(actor, model_name)
    if not config:
        # No block for this role on this model: no rows.
        return Q(pk__isnull=True)

    if "scope" not in config and actor.role not in access.EMPLOYEE_ROLES:
        # A block that names no scope, for anyone who is not an employee (a portal role, a rep,
        # an agent, a role this code does not know), is a mistake, not a grant of every row:
        # sync_bundle and project_association were read in full this way by customers, and every
        # customer's ledger by a rep (the w3 re-review, change 1). An explicit {} still means
        # every row the level gate allows — the published catalog, an agent's working lists.
        return Q(pk__isnull=True)
    query_filters = dict(config.get("scope") or {})
    if not query_filters:
        # An empty scope is every row (a row rule, not a field wildcard).
        return existing_q
    
    # Resolve variables
    resolved_filters = resolve_filter_variables(query_filters, actor.context())
    
    # Handle empty org_ids (user has role but no orgs assigned)
    # Replace empty lists with impossible condition
    for key, value in list(resolved_filters.items()):
        if isinstance(value, list) and len(value) == 0:
            if "__in" in key:
                # Empty __in list: no results for this path
                # Keep it - Django handles empty __in as no match
                pass
    
    # Build Q object
    role_q = build_filter_q(resolved_filters)
    
    return existing_q & role_q


def get_allowed_fields(
    actor,
    model_name: str,
    mode: str = "view"
) -> list:
    """
    Get list of allowed fields for user/model.

    Args:
        actor: the Actor asking (door.Actor)
        model_name: Model name
        mode: "view" or "edit"

    Returns:
        List of leaf paths. Empty = nothing.
    """
    from apps.core.services.door import as_actor
    actor = as_actor(actor)
    if access.is_open_read(model_name):
        from apps.core.services import field_leaves as fl
        if not actor.role or (mode != "view" and not actor.may_write_open_read):
            return []
        leaves = fl.model_leaves(access.model_key(model_name))['leaves']
        if mode != "view":
            return _superuser_edit_fields(model_name, leaves)
        if not access.reads_openly(actor, model_name):
            return sorted(access.SETTING_NAMES + access.PROFILE_SHOWN)
        return sorted(leaves)
    if mode != "view" and actor.is_superuser_login:
        from apps.core.services import field_leaves as fl
        return _superuser_edit_fields(model_name, fl.model_leaves(access.model_key(model_name))['leaves'])
    config = get_user_filter_config(actor, model_name)
    if not config:
        return []
    return _resolve_field_tokens(config.get("view" if mode == "view" else "edit", []), actor)


def models_to_view(actor) -> list[str]:
    """The registry's names of the models the caller's role may view, A to Z. A role with no view on a
    model is not told the model exists (w1 review, check 6)."""
    from apps.core.constants.model_registry import MODEL_REGISTRY, SETTING_SECTIONS
    return [k for k in sorted(MODEL_REGISTRY)
            if k not in SETTING_SECTIONS and get_allowed_fields(actor, k, mode="view")]


def _superuser_edit_fields(model_name: str, leaves) -> list:
    """Superusers change every field of every record but uuid and id (Bill, 2026-09-29).

    Schema leaves alone are not every field: a Setting's config is untyped, so its leaves
    were config.layout.* and config.is_new and a superuser's company-profile save was
    trimmed to nothing with a 200 (audit A3-H-2). So the list also names each whole field.
    ida and the system dt_ fields stay locked at the door until the superuser names them in
    _unlock; what a record may hold is still checked when it is saved.
    """
    from apps.core.utils import registry
    model_cls = registry.resolve(access.model_key(model_name))
    fields = set(leaves) | {f.name for f in model_cls._meta.concrete_fields}
    return sorted(fields - {'uuid', 'id'})


def user_price_level(user: AbstractUser) -> str:
    """The price level of the org this user belongs to ('' when there is none).

    A customer sees their own price, not every tier — so a role's view_fields can
    say price.$user.price_level (Bill, 2026-09-17).
    """
    from apps.products.services.price_resolver import named_price_level
    try:
        org = getattr(user, 'customer', None) or getattr(user, 'vendor', None)
        return named_price_level(getattr(org, 'price_level', '') or '')
    except Exception:
        return ''


def _resolve_field_tokens(fields, actor) -> list:
    """Replace $user.price_level in field paths. A path whose token cannot be
    resolved is dropped — never widened to every tier."""
    if not isinstance(fields, list) or not any(
            isinstance(f, str) and '$user.' in f for f in fields):
        return fields
    level = actor.price_level
    resolved = []
    for field in fields:
        if isinstance(field, str) and '$user.price_level' in field:
            if not level:
                continue
            field = field.replace('$user.price_level', level)
        resolved.append(field)
    return resolved


def _rep_never(key: str, verb: str) -> Optional[tuple]:
    """(code, message): what a rep does to no record of the model, by a save or this command; None when it goes
    by the record. An invoice (Q624); a checklist but on a quote or order; and of a checklist entry anything but
    its answer (Q744, Bill 2026-12-27: a rep answers and signs off a checklist on a quote or order of theirs)."""
    from apps.docs.services.checklists import COMMANDS
    if key in access.REP_CHANGES_NO:
        return 'edit_not_permitted', f'Your role may not change {key} records.'
    if verb in COMMANDS and key not in access.REP_SELLS:
        return 'edit_not_permitted', f'Your role works a checklist on a quote or an order, not on {key} records.'
    if key == 'question_answer' and verb != 'answer':
        return 'edit_not_permitted', 'Your role answers a checklist question and changes nothing else of it.'
    return None


def edit_scope_q(actor, model_name: str, verb: str = 'save') -> Optional[Q]:
    """The rows this actor may change of those they see; None when it is every one. Wide
    visibility, narrow edit (e.g. a customer sees the project's actions but edits only those
    assigned to them). The one statement of it, for a save, a command and a batch alike.

    The role's edit_scope, read as its scope is (build_filter_q). And a rep changes no invoice (Q624), nor an
    order that has one, of any status (Q743, Bill 2026-12-26: "cut off rep editing once an order has an invoice.
    The issue has changed from booking orders to operations"). ``verb`` is the command asked of the record: a
    checklist (checklists.COMMANDS) is worked after the invoice too, as sales works it, for the work is often
    signed off then; and _rep_never."""
    from apps.core.services.door import as_actor
    from apps.docs.services.checklists import COMMANDS
    actor = as_actor(actor)
    key, rep = access.model_key(model_name), actor.role == 'rep'
    if rep and _rep_never(key, verb):
        return Q(pk__in=[])
    config = get_user_filter_config(actor, model_name)
    q = None
    if config and config.get("edit_scope"):
        q = build_filter_q(resolve_filter_variables(config["edit_scope"], actor.context()))
    if rep and key == 'order' and verb not in COMMANDS:
        q = (Q() if q is None else q) & ~Q(_invoices_of_the_order())
    return q


def _invoices_of_the_order():
    from apps.transactions.services.order_invoices import invoices_of
    return Exists(invoices_of(OuterRef('pk')))


def edit_refusal(actor, model_name: str, obj, verb: str = 'save') -> Optional[tuple]:
    """(code, message): why this record is outside the rows this actor may change; None when it is not."""
    if access.model_key(model_name) == 'contact':
        from apps.core.services.agent_logins import edit_denial
        why = edit_denial(actor, obj.pk)
        if why:
            return 'agent_login', why
    q = edit_scope_q(actor, model_name, verb)
    rows = type(obj).objects.filter(pk=obj.pk)
    if q is None or rows.filter(q).exists():
        return None
    from apps.core.services.door import as_actor
    key, rep = access.model_key(model_name), as_actor(actor).role == 'rep'
    if rep and _rep_never(key, verb):
        return _rep_never(key, verb)
    if (rep and key == 'order'
            and rows.filter(_invoices_of_the_order()).exists()):
        return ('order_has_invoices', 'This order has an invoice, so it is with operations now and a rep no longer '
                'changes it. You can still open it. Ask your sales manager or our staff for the change.')
    return 'edit_filter_denied', f'You can only change {model_name} records assigned to you.'


def can_create(actor, model_name: str) -> bool:
    """May this actor create records of the model?"""
    from apps.core.services.door import as_actor
    actor = as_actor(actor)
    if access.is_open_read(model_name):
        return actor.may_write_open_read
    config = get_user_filter_config(actor, model_name)
    return bool(config and config.get("create"))


def can_delete(actor, model_name: str) -> bool:
    """May this actor delete records of the model?"""
    from apps.core.services.door import as_actor
    actor = as_actor(actor)
    if access.is_open_read(model_name):
        return actor.may_write_open_read
    config = get_user_filter_config(actor, model_name)
    return bool(config and config.get("delete"))
