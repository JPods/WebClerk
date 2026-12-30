"""Access — who may see and change what. One source: the wc:model Setting.

Each model's Setting(purpose='wc:model').config.access.roles holds, per role:

    {
      "view":   ["id", "status", "totals.total", …],   # leaves only
      "edit":   ["status", …],                          # leaves only, ⊆ view
      "scope":  {"customer_id__in": "$user.org_ids.customer"},   # rows
      "edit_scope": {"assigned_to__contains": …},       # rows this role may change
      "create": false,
      "delete": false
    }

Long lists are stored once as named sets and referenced as "@name":

    "sets":  {"all": ["id", "ida", …every leaf, listed…]},
    "roles": {"admin": {"view": ["@all"], "edit": ["@all"], …}}

A set is a stored enumeration, not a wildcard: a leaf added to the schema
later is in no set until someone adds it.

A positive list (Bill, 2026-09-18): nothing leaves the server unless it is
named here. No wildcard, no parent path — every path is a leaf from
apps/core/services/field_leaves. A role with no block for a model, or a model
with no Setting, gets nothing. Superuser is a role with its own full lists,
not a bypass. An empty scope ({}) means every row; that is a row rule, not a
field wildcard.

The role is the login's role. The login is the Contact (AUTH_USER_MODEL =
core.Contact), so there is one field: contact.role. 'user' is not a role: a
contact whose role is 'user' has no access until given one. One of the installation's own
agents (Alice, Andi, Athena; agent_logins) may act as another role for a read
(header X-WC-Act-As) so agents can test what that role sees; it may
never act as admin (Q818) or superuser, and every act-as is logged.
"""
from __future__ import annotations

import logging
from typing import Optional

from django.db.models import Q

logger = logging.getLogger(__name__)

# The role vocabulary (Bill, 2026-09-18). Portal roles are people outside the
# company; their writes are rewritten server-side where the model requires it.
# 'support' is the staff role for an employee who is none of the others (Bill, 2026-11-26: "remove
# 'employee' from STAFF_ROLES ... I added support as the catchall employee role"). Being an
# employee is a fact about a person, not a role: every employee holds one of superuser, admin,
# accounting, sales, production, warehouse or support. Agent and rep stay staff roles: "they have
# deeper access to end customers but limited relative to employees". The vocabulary is fixed here,
# in code, not in a Setting: "It simplified our ability to support users if we limit them in the
# code itself."
STAFF_ROLES = ('superuser', 'admin', 'accounting', 'sales', 'production',
               'warehouse', 'support', 'agent', 'rep')
#: The staff who send the books out: the GL for a period, as a file for the accountant (the lead,
#: 2026-11-27). Every staff role reached GET /wcapi/reports/gl-export/ before.
ACCOUNTING_ROLES = ('superuser', 'admin', 'accounting')
#: The staff who charge a card (Bill, 2026-12-28, Q813: "accounting and admin both; sales may charge but not refund";
#: then "support cards also": support charges as sales does).
#: A refund, and what a person records of a charge or refund with no clear answer, are ACCOUNTING_ROLES'.
CARD_CHARGE_ROLES = (*ACCOUNTING_ROLES, 'sales', 'support')
#: The company's own people (Bill, 2026-11-29: "accounts read everyone, edit only accounting,
#: admin+" — "everyone" is the employees). Not rep or agent: a rep sells for us from outside, and
#: an agent works through the roles it is given.
EMPLOYEE_ROLES = ('superuser', 'admin', 'accounting', 'sales', 'production', 'warehouse', 'support')
#: Operations — inventory, fulfillment, production, serials, BOM (the lead's ruling 3, 2026-11-29):
#: the employees plus agent (Alice works operations). Not rep, never a portal role.
OPERATIONS_ROLES = EMPLOYEE_ROLES + ('agent',)
#: Who deletes a record (Bill, 2026-11-28: "delete: admin and superuser only, anyone may set status `delete` to
#: flag"). The one statement of the rule for what ships: a new install's blocks are made from it (default_access,
#: package_blocks) and core migration 0080 gave no other role the right. To widen it, add the role here and give
#: the stored definitions the right in a migration, as 0080 took it; the refusal (who_deletes) reads the
#: stored definitions, so it names whoever may in fact.
DELETE_ROLES = ('superuser', 'admin')
#: The status any role that may change a record sets to flag it for those who delete (core 0080: it is on every
#: status list).
DELETE_FLAG = 'delete'
#: The Connection Console (Bill, 2026-11-29): "readable by all employees to see both outbound and
#: inbound pending and actioned". Bundles are read there; Connections themselves stay admin's.
CONNECTION_CONSOLE_ROLES = EMPLOYEE_ROLES
#: Who sends over a Connection and acts in the Console (Bill, 2026-11-29: "admin only for now ...
#: Once people are used to our connection process, we may expand access"). Widen it here.
CONNECTION_SEND_ROLES = ('superuser', 'admin')
#: Who enters a company's own keys on a Connection, or sees which are set. Not agent, whose shipped
#: access edits Connections: a key is the company's account with someone outside, and spends its money.
CONNECTION_KEY_ROLES = ('superuser', 'admin')
#: People outside the company. A rep is not one of them (Bill, 2026-09-20: "Reps need to
#: behave like staff"): a rep sells on the company's behalf, and being counted as portal
#: meant the order-creation path rewrote their payload against org_ids.customer — which a
#: rep's org does not have, so a rep could not raise an order at all.
#: 'assignee' (Bill, 2026-12-01): the person a customer placed a serialized unit with. They see
#: their units and the Actions on them, and nothing else (PORTAL_ASSIGNEE_ACCESS).
PORTAL_ROLES = ('customer', 'buyer', 'vendor', 'manufacturer', 'assignee')
ROLES = STAFF_ROLES + PORTAL_ROLES
# Values contact.role may hold. 'user' means a contact with no login access.
LOGIN_ROLES = tuple(r for r in ROLES if r != 'superuser') + ('user',)

ACT_AS_HEADER = 'HTTP_X_WC_ACT_AS'
#: Where the authentication class leaves a validated act-as role for Actor.from_request.
ACT_AS_REQUEST_ATTR = 'wc_act_as'

BLOCK_KEYS = {'view', 'edit', 'scope', 'edit_scope', 'create', 'delete'}



# ── Role ────────────────────────────────────────────────────────────────

def own_role(user) -> Optional[str]:
    """The user's own role: superuser, or contact.role when it is a known role."""
    if user is None or not getattr(user, 'is_authenticated', False):
        return None
    if user.is_superuser:
        return 'superuser'
    role = (getattr(user, 'role', '') or '').strip().lower()
    return role if role in ROLES else None




def is_portal(actor) -> bool:
    from apps.core.services.door import as_actor
    return as_actor(actor).role in PORTAL_ROLES


#: Roles a Connection may hold (Bill, 2026-09-23): the portal roles, rep, and the
#: employee-level roles. Never admin or superuser — a Connection holding either would make
#: sync privileged again by the side door. 'agent' is a login role, not applicable here.
CONNECTION_ROLES = tuple(r for r in PORTAL_ROLES if r != 'assignee') + ('rep', 'support', 'accounting', 'sales', 'production',
                                   'warehouse')


def connection_role(connection) -> Optional[str]:
    """The role a Connection holds, or None. An inactive Connection holds none — disabling
    it revokes it, with no second field for anyone to remember to clear."""
    if connection is None:
        return None
    if not getattr(connection, 'is_active', False) or getattr(connection, 'status', '') != 'active':
        return None
    role = (getattr(connection, 'role', '') or '').strip().lower()
    return role if role in CONNECTION_ROLES else None


def act_as_role(user, meta: dict) -> Optional[str]:
    """Validate X-WC-Act-As for an agent login. Returns the role to act as, or None.

    Only this installation's own Alice, Andi or Athena may ask: the login that carries the mark
    (agent_logins.agent_login). The role alone is not enough: a login with role agent and no mark
    read all an admin reads by naming the role in a header (review of fix/gates, must-fix 1).

    Raises PermissionDenied when anyone else asks, or the role is unknown,
    admin or superuser (Q818) — a refused act-as fails the request, it never falls back. The role is
    carried by the request's Actor (Actor.acting_as), never written onto the user
    object (Bill, 2026-09-23: the identity is per call, the login is a record).
    """
    from rest_framework.exceptions import PermissionDenied
    wanted = (meta.get(ACT_AS_HEADER) or '').strip().lower()
    if not wanted:
        return None
    mine = own_role(user)
    if mine != 'agent':
        raise PermissionDenied(f'act-as is for agents; this login is {mine!r}')
    from apps.core.services.agent_logins import AGENTS, is_agent_login
    if not any(is_agent_login(user, key) for key in AGENTS):
        raise PermissionDenied("act-as is for this installation's own agents (Alice, Andi, Athena); this login "
                               'has the role agent and is none of them. Send the request without X-WC-Act-As.')
    # Q818 (Bill, 2026-12-28): below admin only, for now; "They may want more if agents prove consistent".
    # To lift it, take 'admin' out of this line.
    if wanted not in ROLES or wanted in ('superuser', 'admin'):
        raise PermissionDenied(f'cannot act as {wanted!r}')
    # Reads only (security audit M7, Bill 2026-11-29): act-as shows an agent what a role sees.
    # It applied to writes, so an agent wrote as admin with only a console line to show for it.
    if (meta.get('REQUEST_METHOD') or 'GET').upper() not in ('GET', 'HEAD', 'OPTIONS'):
        raise PermissionDenied(f'act-as is for reading; send this {meta.get("REQUEST_METHOD")} '
                               f'without X-WC-Act-As, and it is made as you ({mine}).')
    logger.info('[ACCESS] agent user=%s acting as %s: %s %s', user.id, wanted,
                meta.get('REQUEST_METHOD', ''), meta.get('PATH_INFO', ''))
    return wanted


# ── Open-read models ────────────────────────────────────────────────────
# Settings are the React app's interface: the company's own people, and Alice, read the
# whole record, only a superuser writes (Bill, 2026-09-18). Treat a Setting as seen by
# every one of them — nothing private goes in one; credentials live on Connection
# records. Not per-leaf: Setting config varies by purpose and is untyped.
#
# Anyone else reads the rows their role's own block names, by its scope, and of those only what
# REP_* below leaves (company figures stay inside, 2026-12-26). A portal role reads none, block or no.
OPEN_READ_MODELS = frozenset({'setting'})

#: The Settings a rep's forms, lists and prints fetch. Not the console, admin, security, GL or cash ones.
REP_SETTINGS = ('wc:model', 'wc:company_profile', 'wc:ui', 'wc:dd_card', 'wc:system', 'wc:page_help',
                'wc:db_defaults', 'wc:model_related')
#: What names a Setting: read, and chosen by, whatever its purpose.
SETTING_NAMES = ('id', 'uuid', 'ida', 'name', 'purpose', 'parent_model', 'scope', 'status', 'is_active',
                 'dt_created', 'dt_modified', 'version')
#: All that a reader from outside is shown of the company profile: what a document prints, and how.
PROFILE_SHOWN = ('config.defaults.formatting', 'config.company', 'config.logos', 'config.print_defaults')


def is_open_read(name: str) -> bool:
    return model_key(name) in OPEN_READ_MODELS


def reads_openly(actor, name: str) -> bool:
    """This actor reads every row of the model, whole: an open-read model, for the company's own people
    and Alice ("she is like staff", Bill, Q670)."""
    return is_open_read(name) and actor.role in EMPLOYEE_ROLES + ('agent',)


# ── Security level: the first of three read gates ───────────────────────
# Bill, 2026-09-23. Every read passes three gates, each answering one question:
#   1. security_level  — how sensitive is this record        (per record, here)
#   2. role blocks     — what may this role do with the model (view/edit, below)
#   3. id injection    — whose record is it                  (scope: customer_id, vendor_id, rep_id)
# 0 is hidden: an admin's and a superuser's only. It is the column default, so a row is given a level by
# whoever makes it: the save door (new_record_level), or the model, for rows the server writes itself
# (common.models.ServerWritten). Everyone else sees a record when 0 < security_level <= their ceiling.
# One kind of record is made at 0 on purpose: a published model's (an item), which is unpublished there and
# read by UNPUBLISHED_READERS as well (level_q).
# Roles live in code (Bill: they rarely change).
STAFF_LEVEL = 9
PUBLIC_LEVEL = 1          # the anonymous visitor's ceiling
from common.levels import EMPLOYEE_LEVEL  # noqa: E402  (add_owner and sync_agent_logins read it too)
STAFF_FLAG_LEVEL = EMPLOYEE_LEVEL      # a login flagged is_staff (Bill, 2026-09-23)
LEVEL_CEILING = {
    'superuser': STAFF_LEVEL, 'admin': STAFF_LEVEL,
    **dict.fromkeys(('support', 'accounting', 'sales', 'production', 'warehouse', 'agent'), EMPLOYEE_LEVEL),
    'rep': 3, 'vendor': 3, 'manufacturer': 3,
    'customer': 2, 'buyer': 2,
    # The same ceiling as the customer that placed the unit: what the customer reads of a unit
    # or its Action, the assignee reads too. Their scope is what keeps them to their own.
    'assignee': 2,
}

#: Models whose new records start unpublished, at UNPUBLISHED_LEVEL (0), and stay so until someone publishes
#: them by raising the level: a deliberate act. Every other record a person makes is stamped NEW_RECORD_LEVEL,
#: so the customer, vendor or rep it belongs to sees it too (Bill, 2026-09-23).
PUBLISHED_MODELS = frozenset({'item'})
from common.levels import NEW_RECORD_LEVEL, UNPUBLISHED_LEVEL  # noqa: E402  (the models read them too)
#: Who reads an unpublished record of a published model, with the admin and the superuser, who read every
#: level (Bill, 2026-12-30, Q889: "Should be viewable by production and admin").
UNPUBLISHED_READERS = ('production',)
#: Who publishes one (item~publish; Workflow, Publish): those who read it while it is unpublished. Nobody else
#: sees it until then (Bill, 2026-12-30: "They cannot be seen by others until published ... the purpose of
#: unpublished items is so they can be properly organized before being released to general view"), its maker
#: included.
PUBLISH_ROLES = ('superuser', 'admin', *UNPUBLISHED_READERS)


def level_ceiling(actor) -> Optional[int]:
    """The highest security_level this actor may see; None = no role, sees nothing."""
    from apps.core.services.door import as_actor
    actor = as_actor(actor)
    if actor.kind == 'public':
        return PUBLIC_LEVEL
    if not actor.is_guarded:
        return STAFF_LEVEL
    role = actor.role
    ceiling = LEVEL_CEILING.get(role) if role else None
    # One level per contact, the higher (Bill, 2026-09-23): is_staff sets 4, a role with a
    # higher ceiling takes over. is_staff grants no model access — that is the role's.
    user = actor.user if actor.kind in ('user', 'staff') else None
    if user is not None and getattr(user, 'is_staff', False):
        ceiling = max(STAFF_FLAG_LEVEL, ceiling or 0)
    return ceiling


def level_q(actor, name: Optional[str] = None) -> Q:
    """Gate 1 as a filter, for the rows of model ``name``: an admin and a superuser see 0..9, everyone else
    0 < level <= ceiling, and of a published model the unpublished rows unpublished_q gives them."""
    ceiling = level_ceiling(actor)
    if ceiling is None:
        return Q(pk__isnull=True)
    if ceiling >= STAFF_LEVEL:
        return Q(security_level__lte=ceiling)
    seen = Q(security_level__gt=0, security_level__lte=ceiling)
    unpublished = unpublished_q(actor, name)
    return seen | unpublished if unpublished is not None else seen


def unpublished_q(actor, name: Optional[str]) -> Optional[Q]:
    """The unpublished rows of model ``name`` this actor reads though they are at 0, as a filter; None = none.
    The one statement of "production and admin read an unpublished item" (the admin by its ceiling)."""
    from apps.core.services.door import as_actor
    if not name or model_key(name) not in PUBLISHED_MODELS:
        return None
    actor = as_actor(actor)
    if not actor.is_guarded or actor.kind == 'public':
        return None
    if actor.role in UNPUBLISHED_READERS:
        return Q(security_level=UNPUBLISHED_LEVEL)
    return None


def who_publishes() -> str:
    """"production or an admin": the roles that read an unpublished record, as a refusal says them."""
    return ' or '.join(UNPUBLISHED_READERS + ('an admin',))


def not_published_yet(actor, name: str, record, made: bool = False) -> Optional[str]:
    """What a person of the company is told of a record that exists and that they are not shown only because
    nobody has published it; None when that is not why (it is then, to them, a record that does not exist).
    Said to the company's own people and the agent only: nobody outside learns that an unpublished item is there.
    The caller has found that the actor is not shown the record. ``made``: they have just added it."""
    from apps.core.services.door import as_actor
    actor = as_actor(actor)
    key = model_key(name)
    if key not in PUBLISHED_MODELS or record is None or record.security_level != UNPUBLISHED_LEVEL:
        return None
    if not actor.is_guarded or actor.kind == 'public' or actor.role not in OPERATIONS_ROLES:
        return None
    label = getattr(record, 'ida', None) or f'#{record.pk}'
    how = f'they open the {key} and choose Workflow, Publish'
    if made:
        return (f'{key.capitalize()} {label} was added and is waiting to be published. Your role is shown an {key} '
                f'once it is published, so it is not opened here. {who_publishes().capitalize()} fills it in and '
                f'publishes it: {how}.')
    return (f'{key.capitalize()} {label} is not published yet, so your role is not shown it. '
            f'{who_publishes().capitalize()} publishes it: {how}.')


def new_record_level(name: str) -> int:
    """The level the save door gives a record a person makes: one that person can then see, except a published
    model's, which starts unpublished (UNPUBLISHED_READERS see it)."""
    return UNPUBLISHED_LEVEL if model_key(name) in PUBLISHED_MODELS else NEW_RECORD_LEVEL


# ── Guest: the visitor who has not signed in ────────────────────────────
# The guest's role is defined here and nowhere else (Bill, 2026-12-25, Q564: "guest needs a
# defined role", and Q625: a guest has no login row). It is the anonymous actor
# (door.Actor.anonymous): it reads the leaves below of a published record, and writes nothing.
# No login carries it: 'guest' is not in ROLES, so a contact cannot be given it, and the only
# way to a login is an emailed link (services/invitation.py).
# A record is public only when its model is listed here AND it passes gate 1 at the
# anonymous ceiling (level 1). Anything more requires a login. Items only (Bill).
PUBLIC_READ = {
    'item': ('id', 'ida', 'sku', 'name', 'description', 'kind', 'uom',
             'price.retail', 'price.currency',
             'refs.categories', 'refs.tags', 'refs.keywords', 'refs.variants'),
}


#: What a person may write on their own contact, role or none (Bill, 2026-09-23: a person
#: always reaches their own record). Authority fields are never here — the contact guard
#: refuses them regardless.
SELF_CONTACT_EDIT = ('email', 'name_first', 'name_last', 'name_middle', 'name_prefix',
                     'name_suffix', 'title')


def public_fields(name: str) -> tuple:
    """The leaves an anonymous visitor may see on a published record; () = not public."""
    return PUBLIC_READ.get(model_key(name) or '', ())


def is_admin(actor) -> bool:
    """Admin authority: a login that is superuser or whose OWN role is admin — never an
    act-as role, never a Connection, and not is_staff (Bill, 2026-09-23: is_staff sets a
    security level, it is not admin). One definition; it replaced three copies."""
    from apps.core.services.door import as_actor
    actor = as_actor(actor)
    user = actor.user if actor.kind in ('user', 'staff') else None
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    return bool(getattr(user, 'is_superuser', False) or own_role(user) == 'admin')


def open_read_can_write(user) -> bool:
    """Writes to an open-read model: the login's own superuser role (never act-as)."""
    return own_role(user) == 'superuser'


# ── Blocks ──────────────────────────────────────────────────────────────

def model_key(name: str) -> Optional[str]:
    """The key a model's wc:model Setting uses (ModelMeta.key), or None.

    Accepts any name the API accepts ('bundle' → 'sync_bundle',
    'workorderline' → 'workorder_line').
    """
    from apps.core.services.field_leaves import canonical_key
    return canonical_key(name)


def expand_sets(paths: list, sets: dict) -> list:
    """Replace "@name" with the named set's leaves. An unknown set expands to nothing."""
    out: list = []
    for p in paths or []:
        if isinstance(p, str) and p.startswith('@'):
            out.extend(sets.get(p[1:], []))
        else:
            out.append(p)
    return out


def resolve_roles(acc: dict) -> dict:
    """access dict → {role: block} with sets expanded."""
    sets = acc.get('sets') or {}
    roles = {}
    for role, block in (acc.get('roles') or {}).items():
        b = dict(block)
        b['view'] = expand_sets(block.get('view', []), sets)
        b['edit'] = expand_sets(block.get('edit', []), sets)
        roles[role] = b
    return roles


def model_access(name: str) -> dict:
    """{role: block} for a model, sets expanded. Empty when the model has no Setting."""
    key = model_key(name)
    if key is None:
        return {}
    # Cached per process, re-checked within a second of a change anywhere (definition.py).
    from apps.core.services import definition
    return definition.part(key, ('access',), lambda acc: _held_to_the_rulings(key, resolve_roles(acc or {})))


def who_deletes(name: str) -> tuple:
    """The roles that may delete a record of this model on this installation, as its definition has them:
    what a refused delete tells the person (services/delete.py)."""
    return tuple(role for role, block in model_access(name).items() if isinstance(block, dict) and block.get('delete'))


def block_for(actor, name: str) -> Optional[dict]:
    """The access block for this actor's role on this model, or None (no access)."""
    from apps.core.services.door import as_actor
    role = as_actor(actor).role
    if role is None:
        return None
    return model_access(name).get(role)


def clear_cache(name: Optional[str] = None) -> None:
    from apps.core.services import definition
    definition.clear(None if name is None else (model_key(name) or name))


# ── Defaults ────────────────────────────────────────────────────────────

ACCOUNTING_MODELS = frozenset({'cash', 'ledger', 'gl_account', 'gl_journal', 'journal_batch',
                               'currency', 'term', 'tax_jurisdiction'})

#: Documents a portal customer may raise for themselves, and the fields they may fill.
#: Not every portal role: 'rep' carries a broader grant of its own, and vendor and
#: manufacturer do not raise customer orders.
PORTAL_ORDER_ROLES = ('customer', 'buyer')
PORTAL_ORDER_MODELS = frozenset({'order', 'quote'})
#: 'notes' and 'comments' were in the tuple this replaced. Neither belongs: notes is not
#: a field of any model (Bill, 2026-09-20: "There should be no notes field or object.
#: Only comments"), and comments is a parent path whose leaves are comments.<channel>.*,
#: which a positive list may not name.
PORTAL_ORDER_FIELDS = ('attention', 'dt_needed', 'ship_via', 'purpose',
                       'lines.item.item_id', 'lines.quantity.active')

#: What a customer or buyer reads of the amounts on their own order, quote and invoice: what they
#: are charged, what they paid and what they owe. Withheld: cost, margin and margin_pc (Q562, Q571,
#: Q628), custom (no schema, so it may hold anything), and a receipt's landed costs (freight, duty,
#: handling, vat, unallocated), which are what we pay. Named leaf by leaf: 'totals' whole is never given.
PORTAL_TOTALS = tuple(f'totals.{leaf}' for leaf in (
    'amount', 'discount', 'taxable', 'tax', 'shipping', 'other', 'finance_charge', 'total',
    'received', 'paid', 'adjusted', 'balance', 'cash_state'))

#: What a customer or buyer may do (Bill, 2026-09-28): "customers should only be able to
#: place new orders, pay for them, and add a limited number of action records to request
#: support" — plus their own contact (which they may edit), their own customer record, their
#: quotes and invoices, and the published catalog with images. Every other model has no
#: block for them: no block, no rows. The door stamps their customer on what they create.
_OWN_CUSTOMER = {'OR': [{'customer_id__in': '$user.org_ids.customer'},
                        {'refs__links__customer__contains': [{'id': '$user.org_ids.customer'}]}]}
PORTAL_CUSTOMER_ACCESS = {
    'contact': {'view': ['@customer_view'],
                'edit': ['company', 'department', 'name_first', 'name_last', 'title'],
                'scope': {'id': '$user.contact_id'}, 'create': False, 'delete': False},
    'customer': {'view': ['id', 'ida', 'company', 'attention', 'email', 'status', 'terms',
                          'price_level', 'tax_exempt_code'],
                 'edit': [], 'scope': {'id__in': '$user.org_ids.customer'},
                 'create': False, 'delete': False},
    'order': {'view': ['@customer_view', *PORTAL_TOTALS], 'edit': list(PORTAL_ORDER_FIELDS),
              'scope': _OWN_CUSTOMER, 'create': True, 'delete': False},
    'quote': {'view': ['@customer_view', *PORTAL_TOTALS], 'edit': [], 'scope': _OWN_CUSTOMER,
              'create': False, 'delete': False},
    'invoice': {'view': ['@customer_view', *PORTAL_TOTALS], 'edit': [], 'scope': _OWN_CUSTOMER,
                'create': False, 'delete': False},
    # Paying: a new Cash (purpose payservice only — the door refuses any other) and the pay
    # command on it. The card form saves purpose, invoice_id and method before pay; pay
    # itself refuses an invoice the customer cannot see.
    'cash': {'view': ['id', 'ida', 'amount', 'method', 'status', 'purpose', 'invoice_id',
                      'dt_cash', 'dt_created'],
             'edit': ['purpose', 'invoice_id', 'method'],
             'scope': {'customer_id__in': '$user.org_ids.customer'},
             'create': True, 'delete': False},
    'action': {'view': ['id', 'ida', 'status', 'priority', 'action_type', 'dt_created',
                        'dt_completed', 'description.en', 'description.es',
                        # comments.public is what a customer reads (Bill, 2026-12-01). It is added to
                        # with action~comment and never edited: it is in no edit list.
                        'comments.public.mgs', 'comments.public.time', 'comments.public.user'],
               'edit': ['description.en', 'description.es', 'priority'],
               'scope': {'refs__links__customer__contains': [{'id': '$user.org_ids.customer'}]},
               'edit_scope': {'contact_id': '$user.contact_id'},
               'create': True, 'delete': False},
    # Their own documents, published to them (Bill, 2026-11-29: "view and download their own
    # documents published at their security_level"): confidential 'public' and the level gate
    # (0 < level <= ceiling). Theirs = refs.links.customer, stamped from the parent record
    # (apps/docs/services/document_owner.py). Uploading is the upload route's, not create here.
    'document': {'view': ['id', 'name', 'description', 'mime_type', 'size_bytes', 'target_model',
                          'record_id', 'status', 'dt_created', 'confidential', 'security_level'],
                 'edit': [], 'scope': {'confidential': 'public',
                                       'refs__links__customer__contains': [{'id': '$user.org_ids.customer'}]},
                 'create': False, 'delete': False},
    # The units they hold (Bill, 2026-12-01: "Riverside in the portal" places a unit with its own
    # customer). Read only; the one thing they do is the command serial~assign, which checks the
    # unit is theirs.
    'serial': {'view': ['id', 'serial_ida', 'item_ida', 'model_ida', 'description', 'status',
                        'warranty.dt_start', 'warranty.dt_end', 'site.contact'],
               'edit': [], 'scope': {'refs__links__customer__contains': [{'id': '$user.org_ids.customer'}]},
               'create': False, 'delete': False},
    # Where their goods are (Bill, 2026-12-26): the packages on their invoices, never what a package cost
    # or what it is insured for. One still open, or void, is on no invoice and is not theirs to see.
    'package': {'view': ['id', 'ida', 'kind', 'carrier', 'service', 'tracking', 'dt_packed', 'dt_shipped', 'dt_delivered',
                         'events.dt', 'events.status', 'events.location', 'events.message'],
                # Whose they are is their invoice's to say (PackageBehaviour.rows_visible_to).
                'edit': [], 'scope': {'invoice_id__gt': 0},
                'create': False, 'delete': False},
    # An unpublished item is at 0, below every portal reader: the catalog is what is published.
    'item': {'view': ['catalog.categories', 'catalog.web.short', 'catalog.web.slug',
                      'catalog.web.title', 'description', 'id', 'ida', 'kind', 'name',
                      'price.$user.price_level', 'sku', 'uom', 'metadata.images.tn',
                      'metadata.images.md', 'metadata.images.hr'],
             'edit': [], 'scope': {}, 'create': False, 'delete': False},
}
#: What an assignee may do (Bill, 2026-12-01): "that contact can signin to see the status of their
#: serial number(s) and any associated actions". Theirs = refs.links.contact names them. Of an
#: Action they read the status and comments.public, "but not .process or .refs.links". They change
#: nothing by a save: a claim is the command serial~claim, a comment is action~comment.
_PLACED_WITH_ME = {'refs__links__contact__contains': [{'id': '$user.contact_id'}]}
PORTAL_ASSIGNEE_ACCESS = {
    'contact': {'view': ['id', 'name_first', 'name_last', 'email'], 'edit': [],
                'scope': {'id': '$user.contact_id'}, 'create': False, 'delete': False},
    'serial': {'view': list(PORTAL_CUSTOMER_ACCESS['serial']['view']), 'edit': [],
               'scope': _PLACED_WITH_ME, 'create': False, 'delete': False},
    'action': {'view': ['id', 'ida', 'status', 'dt_created', 'dt_completed', 'action.en', 'action.es',
                        'comments.public.mgs', 'comments.public.time', 'comments.public.user'],
               'edit': [], 'scope': _PLACED_WITH_ME, 'create': False, 'delete': False},
}
#: Each portal table and the roles it is for.
PORTAL_TABLES = ((PORTAL_ORDER_ROLES, PORTAL_CUSTOMER_ACCESS), (('assignee',), PORTAL_ASSIGNEE_ACCESS))

#: Staff below admin and the Log (Bill, 2026-10-28): they read everyone's rows of the purposes
#: their scope names and write or change only their own (LogBehaviour makes the writer the
#: responsible person). The purposes are the log wc:model Setting's to change, not the code's.
#: Admin, agent and superuser keep the whole Log.
LOG_STAFF_ROLES = tuple(r for r in STAFF_ROLES if r not in ('superuser', 'admin', 'agent'))
STAFF_LOG_ACCESS = {
    'view': ['id', 'ida', 'dt_created', 'purpose', 'action', 'model_name', 'record_id',
             'config.name', 'config.details', 'user_id'],
    'edit': ['purpose', 'action', 'model_name', 'record_id', 'config.name', 'config.details'],
    'scope': {'purpose__in': ['alice', 'quiz']},
    'edit_scope': {'user_id': '$user.contact_id'},
    'create': True, 'delete': False,
}

#: The Help dialog (Bill, 2026-12-18, Q315): every employee sends a training note, feedback or a help
#: lookup to Alice, and reads back only their own. AiMessageBehaviour makes the login the sender.
#: Clearance and classification are not theirs: those decide what may leave the company.
MESSAGE_STAFF_ROLES = tuple(r for r in EMPLOYEE_ROLES if r not in ('superuser', 'admin'))
STAFF_MESSAGE_ACCESS = {
    # purpose is a column of the shipped list: a filter typed under it was refused (S2-003).
    'view': ['id', 'ida', 'dt_created', 'purpose', 'kind', 'status', 'sender', 'sender_contact_id', 'receiver',
             'subject', 'body', 'context'],
    'edit': ['kind', 'status', 'receiver', 'subject', 'body', 'context'],
    'scope': {'sender_contact_id': '$user.contact_id'},
    'edit_scope': {'sender_contact_id': '$user.contact_id'},
    'create': True, 'delete': False,
}

#: Commands a portal person may run; every other command is staff's.
#: Each one checks for itself whose record it is.
PORTAL_COMMANDS = frozenset({('cash', 'pay'), ('cash', 'charge_preview'), ('serial', 'assign'), ('serial', 'claim'),
                             ('action', 'comment')})
#: Open support actions one portal contact may hold at a time (Bill, 2026-09-28).
PORTAL_OPEN_ACTIONS = 3
PORTAL_CLOSED_ACTION_STATUSES = ('complete', 'canceled')


def cash_blocks() -> dict:
    """What each employee role does with payment records (Bill, 2026-12-28, Q822: "production and warehouse, read
    only"; "accounting, sales and support read and write payment records"). Charging and refunding a card are the
    commands' own roles (CARD_CHARGE_ROLES, ACCOUNTING_ROLES)."""
    def block(writes: bool) -> dict:
        return {'view': ['@all'], 'edit': ['@all'] if writes else [], 'scope': {}, 'create': writes, 'delete': False,
                'edit_scope': {}}
    return {**{role: block(True) for role in ('accounting', 'sales', 'support')},
            **{role: block(False) for role in ('production', 'warehouse')}}


def package_blocks() -> dict:
    """A package's record is its commands' to write (fulfillment/packages.py; save.SERVER_KEPT_LEAVES), so no
    role makes one by typing. Every employee and the agent may edit, which is what opens the commands to
    them; a rep reads the packages of the orders they read (PackageBehaviour.rows_visible_to), costs and insurance too (Q741, Bill: "reps can see cost and margins")."""
    block = {'view': ['@all'], 'edit': ['@all'], 'scope': {}, 'create': False, 'delete': False}
    return {**{role: dict(block, delete=role in DELETE_ROLES) for role in (*EMPLOYEE_ROLES, 'agent')},
            'rep': dict(block, edit=[], edit_scope={})}


def portal_block(table: dict, key: str) -> Optional[dict]:
    """One portal table's block for one model, copied; None = that role has none."""
    block = table.get(key)
    return {k: (list(v) if isinstance(v, list) else v) for k, v in block.items()} if block else None


def portal_customer_block(key: str) -> Optional[dict]:
    """A customer's or buyer's block for one model; None = they have none."""
    return portal_block(PORTAL_CUSTOMER_ACCESS, key)


def default_access(key: str) -> dict:
    """The access a new install starts with for one model.

    superuser and admin see and edit every leaf; agent sees every leaf and edits
    every leaf except on accounting models, never deletes. 'all' is the model's
    leaves enumerated now — a leaf added later is in no list until someone adds
    it. Every other role starts with nothing and is granted by an admin.
    """
    from apps.core.services import field_leaves as fl
    if key == 'campaign':
        # Bill, 2026-11-28: "campaigns view everyone, edit sales, admin+".
        from apps.support.services.campaigns import access as campaign_access
        return as_ruled(key, campaign_access())[0]
    leaves = sorted(fl.model_leaves(key)['leaves'])
    full = {'view': ['@all'], 'edit': ['@all'], 'scope': {}, 'create': True, 'delete': True}
    agent = dict(full, delete=False)
    if key in ACCOUNTING_MODELS:
        agent.update(edit=[], create=False)
    roles = {**{role: dict(full) for role in DELETE_ROLES}, 'agent': agent}
    if key == 'package':
        roles = package_blocks()
    if key == 'cash':
        roles.update(cash_blocks())
    for own_rows, staff_roles, block in (('log', LOG_STAFF_ROLES, STAFF_LOG_ACCESS),
                                         ('ai_message', MESSAGE_STAFF_ROLES, STAFF_MESSAGE_ACCESS)):
        if key == own_rows:
            roles.update({r: {k: (list(v) if isinstance(v, list) else dict(v) if isinstance(v, dict) else v)
                              for k, v in block.items()} for r in staff_roles})
    for portal_roles, table in PORTAL_TABLES:
        portal = portal_block(table, key)
        if not portal:
            continue
        # Not '@all': that expands to every leaf including the opaque (untyped) ones,
        # which never go outside the company. A '@customer_view' set is not seeded here, so
        # on a new install it stands for the record's identity plus what they may fill.
        leaf_set = set(leaves)
        if '@customer_view' in portal['view']:
            portal['view'] = (['id', 'ida', 'status', 'dt_created'] + portal['edit']
                              + [p for p in portal['view'] if p != '@customer_view'])
        for list_key in ('view', 'edit'):
            portal[list_key] = [p for p in portal[list_key]
                                if p in leaf_set or p.startswith('price.$user')]
        for role in portal_roles:
            roles[role] = dict(portal)
    return as_ruled(key, {'sets': {'all': leaves}, 'roles': roles})[0]


# ── The company's own figures stay inside (Q562, Q571, Q670, Q741; finding S2-001) ──────────────

#: Buying documents: the cost on these is the vendor's own price to us, which the vendor (and
#: whoever buys for us) reads. Margin and commission on them are still the company's.
VENDOR_PRICE_MODELS = frozenset({'purchase', 'purchase_line', 'receipt', 'receipt_line',
                                 'requisition', 'requisition_line'})
#: What stays inside the company: three kinds of figure, and the staff's internal process comments.
#: A narrowed set is named for these.
FIGURE_KINDS = ('cost', 'margin', 'commission', 'process')
#: Two more, held from everyone outside the company, never from a rep's view (Q741): what a carrier charges us,
#: and the landed costs (LANDED_COSTS). A set's name does not say them: set_lacks
#: reads them from the kinds it does say.
OUTSIDE_KINDS = ('freight', 'landed')
DERIVED_SET = '_less_'
#: Operations, where each cost an agent sets is logged on the record for the users to clear
#: (Q656, Bill 2026-12-25: "yes Alice can set costs, but should alert the user when she must.
#: Users need to fix their data"; services/cost_log.py): stock, what is built and what it is built
#: from. A Pending explains their stock moves and carries the same unit cost. An agent views cost
#: everywhere staff does (Q670); these are the models where setting it is an anomaly to be checked.
AGENT_COST_MODELS = frozenset({'item', 'inventory_layer', 'workorder', 'workorder_line',
                               'bill_of_material', 'serial', 'pending'})
#: Untyped leaves shown whole that carry a cost inside, where no leaf name can say so: a stock
#: move's Pending holds unit_cost in `changes` (int1 review 4).
OPAQUE_COST = {'pending': frozenset({'changes'})}
#: What we pay on top of a vendor's price to have goods in stock, kept on a receipt and spread over
#: its lines (receipt.py). Every document's totals and allocations have the same leaves, so an order
#: or an invoice names them too. What a customer is charged is totals.shipping, tax and other.
#: A kind of their own: held from everyone outside the company; a rep, who answers for a viable
#: margin, reads them (Q741).
LANDED_COSTS = frozenset({'freight', 'duty', 'handling', 'vat', 'unallocated'})
#: What else is the company's own, by model (S2-001): a login's authority flags and the company's backup of
#: a contact, and a project's budget and notes. A branch is named by its first part. A kind of its own,
#: 'internal', held from everyone outside the company as the landed costs are.
INTERNAL_LEAVES = {
    'contact': ('role', 'is_staff', 'is_superuser', 'security_level', 'last_login', 'password', 'config.backup'),
    'project': ('logistics.budget', 'logistics.notes'),
}
#: What a rep edits as sales does, leaf for leaf (Q742, Bill 2026-12-26: "Reps have to act like staff relative to
#: taking orders ... They can just not process them into invoices"; Q743: "they need to do what is necessary to
#: close the order, even changing their commission"). The edit list is the sales role's own (rep_edits_as_sales).
#: Which rows: REP_SCOPES, and no order that has an invoice (role_filter.edit_scope_q).
REP_SELLS = frozenset({'quote', 'order'})


def figure_kind(path: str, key: str = '') -> Optional[str]:
    """'cost', 'margin' or 'commission' when a leaf path names one of the company's own figures
    or lies under one (cost.unit, lines.totals.margin, stats.values.avg_margin_pct,
    events.unit_cost, commission.reps); profit is margin by another name (project.profit,
    profit_velocity). 'process' for the internal process comments at any depth
    (comments.process.mgs, lines.comments.process.user), and for a comments branch named whole,
    which holds them. 'freight' is what a carrier charges us: every leaf of a package's costs and
    of a document's shipping.costs but `customer`, what the customer is charged; `costs` anywhere
    else is not our cost. 'landed' for the landed costs under totals or allocations (LANDED_COSTS).
    None otherwise. ``key``, the model, adds the leaves OPAQUE_COST names
    for it, and 'internal' for those INTERNAL_LEAVES does."""
    if path in OPAQUE_COST.get(key, ()):
        return 'cost'
    if any(path == leaf or path.startswith(f'{leaf}.') for leaf in INTERNAL_LEAVES.get(key, ())):
        return 'internal'
    parts = str(path).split('.')
    for i, part in enumerate(parts):
        if 'margin' in part or 'profit' in part:
            return 'margin'
        if 'commission' in part:
            return 'commission'
        if part == 'cost' or part.startswith('cost_') or part.endswith('_cost'):
            return 'cost'
        if part == 'costs' and (i == 0 or 'shipping' in parts[:i]) and parts[i + 1:] != ['customer']:
            return 'freight'
        if part == 'landed' or (part in LANDED_COSTS and {'totals', 'allocations'} & set(parts[:i])):
            return 'landed'
        if part == 'comments' and parts[i + 1:i + 2] in ([], ['process']):
            return 'process'
    return None


def figures_held_from(role: str, key: str, doing: str = 'view') -> frozenset:
    """The kinds (FIGURE_KINDS, OUTSIDE_KINDS) a role may not view, or may not edit, on a model. Employees: none
    (as shipped). An agent: none either, on documents as in operations (Q670, Bill 2026-12-25: "Q656 Alice needs
    price and cost, she is like staff"; this widens Q656 and overrides Q628 for the agent alone).
    A rep views every kind too (Q741, Bill 2026-12-26: "reps can see cost and margins. They are
    responsible for selling with viable margins", which replaces Q571 and Q628 for these two), their
    own commission alone (Q571; field_projection). On a quote or order they edit every kind, as sales
    does (REP_SELLS: Q742, Q743); on any other record none of cost, margin, commission and the landed
    costs. Anyone else is outside the company (customer, buyer, vendor, manufacturer,
    assignee, a guest, a role this code does not know): cost, margin, commission, freight, landed costs,
    the internal process comments (Q562) and what INTERNAL_LEAVES names (S2-001). On a buying document the cost is the vendor's price, so
    it, the freight and the landed costs are held from no one."""
    if role in EMPLOYEE_ROLES or role == 'agent':
        return frozenset()
    if role == 'rep':
        kinds = {'cost', 'margin', 'commission', 'landed'} if doing == 'edit' and key not in REP_SELLS else set()
    else:
        kinds = {*FIGURE_KINDS, *OUTSIDE_KINDS, *(('internal',) if key in INTERNAL_LEAVES else ())}
    if key in VENDOR_PRICE_MODELS:
        kinds -= {'cost', *OUTSIDE_KINDS}
    return frozenset(kinds)


def rules_own_set(name: str) -> Optional[str]:
    """The set a narrowed copy was made from, when the name is one the rule itself writes: the
    set's name, DERIVED_SET, then only kinds of figure ('all_less_cost_margin' → 'all'). None for
    any other name: 'all_less_private' is a set its company named, and is theirs."""
    base, found, lacks = str(name).partition(DERIVED_SET)
    kinds = lacks.split('_') if found else []
    return base if base and kinds and all(kind in FIGURE_KINDS for kind in kinds) else None


def set_lacks(name: str) -> frozenset:
    """The kinds a set the rule narrowed lacks, read from its name. A copy for people
    outside the company ('..._commission_process') lacks OUTSIDE_KINDS and 'internal' too; what a rep edits of a customer
    or a contact ('..._cost_margin_commission') lacks the landed costs."""
    kinds = set(str(name).partition(DERIVED_SET)[2].split('_'))
    return frozenset(kinds | ({'landed'} if 'commission' in kinds else set()) | ({'freight', 'internal'} if 'process' in kinds else set()))


#: The lists that view figures as staff does: an agent's two (Q670), a rep's view (Q741).
AS_STAFF = {'agent': ('view', 'edit'), 'rep': ('view',)}


def _as_staff(acc: dict) -> tuple:
    """``(access, left)``: the lists of AS_STAFF pointed back at the sets they were narrowed from,
    and the ones that were left alone, as {role: [(kind, list)]}.

    The rule only takes away, so a definition written while an agent or a rep was held from cost and
    margin points them at a narrowed copy ('@all_less_cost_margin'); they now view what the set's
    other holders view. Only a pointer the rule itself made (rules_own_set): a list that names its
    leaves, or points at a set its company made and named, is the company's own and is left, and is
    reported so the migrations can say so. A copy the rule made that no role points at any more is
    removed; a company's set never is."""
    import copy
    acc = copy.deepcopy(acc or {})
    sets, roles = acc.get('sets') or {}, acc.get('roles') or {}
    left: dict = {}
    for role, kinds in AS_STAFF.items():
        block = roles.get(role)
        for kind in kinds if isinstance(block, dict) else ():
            paths = block.get(kind)
            if not isinstance(paths, list):
                continue
            moved = ['@' + rules_own_set(p[1:]) if isinstance(p, str) and p.startswith('@')
                     and rules_own_set(p[1:]) in sets else p for p in paths]
            whole = [p for p in moved if isinstance(p, str) and p.startswith('@') and p[1:] in sets
                     and DERIVED_SET not in p]
            if paths and not whole:                           # names its leaves, or a company's own set
                left.setdefault(role, []).append((kind, paths))
            block[kind] = moved
    _drop_unused_copies(acc)
    return acc, left


def _drop_unused_copies(acc: dict) -> None:
    """Remove the narrowed copies the rule made that no role points at any more. A company's set never goes."""
    sets, roles = acc.get('sets') or {}, acc.get('roles') or {}
    used = {p[1:] for b in roles.values() if isinstance(b, dict) for kind in ('view', 'edit')
            for p in (b.get(kind) if isinstance(b.get(kind), list) else []) if isinstance(p, str) and p.startswith('@')}
    for name in [n for n in sets if rules_own_set(n) and n not in used]:
        del sets[name]


def rep_edits_as_sales(key: str, acc: dict) -> tuple:
    """``(access, left)``: on a quote or order (REP_SELLS) the rep's edit list made the sales role's own, the one
    place a rep's right to change a document comes from. ``left`` is the rep's list where it is the company's and
    differs from sales': one that names leaves or a set the company named, an empty one, or one whose view list
    does not show all that sales edits. Only a list that is whole pointers at 'all', or at a copy the rule
    narrowed from it, is the rule's to replace. None when nothing was left."""
    import copy
    acc = copy.deepcopy(acc or {})
    sets, roles = acc.get('sets') or {}, acc.get('roles') or {}
    rep, sales = roles.get('rep'), roles.get('sales')
    if key not in REP_SELLS or not isinstance(rep, dict) or not isinstance(sales, dict):
        return acc, None
    held, theirs = rep.get('edit') or [], sales.get('edit') or []
    if held == theirs:
        return acc, None
    rules = bool(held) and all(isinstance(p, str) and p.startswith('@') and (p == '@all' or rules_own_set(p[1:]) == 'all')
                               for p in held)
    if not rules or not set(expand_sets(theirs, sets)) <= set(expand_sets(rep.get('view') or [], sets)):
        return acc, held
    rep['edit'] = list(theirs)
    _drop_unused_copies(acc)
    return acc, None


def agent_lists_left(key: str, acc: dict) -> list:
    """[(kind, list)]: the agent's view and edit lists that as_ruled leaves as the company wrote
    them (Q670 widens only what the rule narrowed). For the migrations to print."""
    return _as_staff(acc)[1].get('agent', [])


def without_company_figures(key: str, acc: dict) -> tuple:
    """``(access, removed)``: a model's access dict with the company's figures taken out of the
    view and edit lists of every role that may not view them; ``removed`` is {role: [leaves]}.

    A set every one of its roles is held from alike is narrowed in place (customer_view). A set
    shared with a role that keeps the figures ('all': admin and agent) is left, and the held role
    is pointed at a narrowed copy named for what it lacks (all_less_cost_margin). Running it
    again changes nothing."""
    import copy
    acc = copy.deepcopy(acc or {})
    sets, roles = acc.get('sets') or {}, acc.get('roles') or {}
    held = {(role, doing): figures_held_from(role, key, doing) for role in roles for doing in ('view', 'edit')}
    users: dict = {}
    for role, block in roles.items():
        for doing in ('view', 'edit'):
            for p in (block.get(doing) if isinstance(block, dict) else None) or []:
                if isinstance(p, str) and p.startswith('@'):
                    users.setdefault(p[1:], set()).add((role, doing))
    removed: dict = {}
    renamed: dict = {}
    for name, using in sorted(users.items()):
        members = sets.get(name)
        if not isinstance(members, list):
            continue
        whole = rules_own_set(name)                    # what a copy of the rule's own was made from
        without = set(name[len(whole + DERIVED_SET):].split('_')) if whole else set()
        for kinds in sorted({held[u] for u in using if held[u]}, key=sorted):
            lost = [m for m in members if figure_kind(m, key) in kinds]
            if not lost:
                continue
            alike = [u for u in using if held[u] == kinds]
            target = (whole or name) + DERIVED_SET + '_'.join(k for k in FIGURE_KINDS if k in kinds | without)
            if target == name or (not whole and len(alike) == len(using)):
                sets[name] = [m for m in members if m not in lost]
            else:
                sets[target] = [m for m in members if m not in lost]
                renamed.update({(*u, name): target for u in alike})
            for role, _doing in alike:
                removed.setdefault(role, set()).update(lost)
    for role, block in roles.items():
        if not isinstance(block, dict):
            continue
        for kind in ('view', 'edit'):
            paths = block.get(kind)
            if not isinstance(paths, list):
                continue
            kept = []
            for p in paths:
                if isinstance(p, str) and p.startswith('@'):
                    kept.append('@' + renamed.get((role, kind, p[1:]), p[1:]))
                elif isinstance(p, str) and figure_kind(p, key) in held[(role, kind)]:
                    removed.setdefault(role, set()).add(p)
                else:
                    kept.append(p)
            block[kind] = kept
    if sets:
        acc['sets'] = sets
    return acc, {role: sorted(lost) for role, lost in removed.items()}


#: Said in place of leaves when a role's whole block on a model is taken away.
WHOLE_BLOCK = '(the whole block)'
#: Said in place of a leaf when a role's right to create records of a model is taken away.
CREATE_RIGHT = '(the right to create)'
#: What a rep does not make (Q669, Bill 2026-12-25: "rep no"): an invoice. The door asks the create
#: right of a command that makes one (order~to_invoice and the like), so this is where it is held.
REP_CREATES_NO = frozenset({'invoice'})
#: What a rep does not change (Q624, Bill 2026-12-24: "Reps can also change orders but not
#: invoices"). Which orders: role_filter.edit_scope_q.
REP_CHANGES_NO = frozenset({'invoice'})


def _held_to_the_rulings(key: str, roles: dict) -> dict:
    """The resolved roles as the server applies them. What a rep never edits (an invoice, Q624; a cost,
    margin or commission anywhere but on a quote or order, REP_SELLS) is no part of their edit list, whatever
    a stored list says."""
    held = figures_held_from('rep', key, 'edit')
    rep = roles.get('rep')
    if rep:
        rep['edit'] = ([] if key in REP_CHANGES_NO
                       else [p for p in rep['edit'] if figure_kind(p, key) not in held])
    return roles


#: The rows a rep works, by model: their own customers and what is sold to them, the actions
#: that name them, every item (the catalogue they quote from), their own Alice log. The one
#: statement of it: init-bundle.json carries exactly these (the agreement test holds every
#: shipped bundle to as_ruled), and a rep block that names no scope is given them.
#: A quote, order or invoice a rep SEES when they are the rep on it or on its customer (Q732, Bill
#: 2026-12-26: "both"), and CHANGES when they are the rep on it (Q739, Bill 2026-12-26: "to change an
#: order the rep must be assigned"). Neither opens anything else: its customer, that customer's other
#: documents, and a document it was made from or that was made from it, each go by their own rep.
_REP_SEES = {'OR': [{'rep_id__in': '$user.org_ids.rep'}, {'customer__rep_id__in': '$user.org_ids.rep'}]}
_REP_CHANGES = {'rep_id__in': '$user.org_ids.rep'}

#: Who works with the company from outside on its projects (Bill, 2026-12-30: "Reps, vendors, manufacturers should
#: only see Projects and actions where they are listed in refs.links... These can display in Kanban and Gantt. We
#: want to collaborate with outside contributors.").
COLLABORATORS = ('rep', 'vendor', 'manufacturer')
#: The models that ruling names.
COLLABORATED = ('project', 'action')


def listed_in_links(role: str) -> dict:
    """The rows that list this login in refs.links: its organization under the role's own key (refs.links.vendor
    holds vendor organizations, and so on), or the person under refs.links.contact, where a project's people
    (Kanban's Project Contacts) and an Action's assignee are written. The one statement of it: the shipped files
    carry exactly this for each of COLLABORATORS on each of COLLABORATED, and core 0133 gives it to a stored
    definition that still has the scope shipped before it."""
    return {'OR': [{f'refs__links__{role}__contains': [{'id': f'$user.org_ids.{role}'}]},
                   {'refs__links__contact__contains': [{'id': '$user.contact_id'}]}]}


def collaborator_project_block(role: str) -> dict:
    """A collaborator's block on a project: what a customer may be shown of one (the definition's customer_view set:
    no budget, profit, process or partner comments), read only, the projects that list them."""
    return {'view': ['@customer_view'], 'edit': [], 'scope': listed_in_links(role), 'edit_scope': {},
            'create': False, 'delete': False}


#: The Actions a vendor changes (their tags and status): the ones assigned to them. Action.assigned_to is a list of
#: people, [{id, ...}]. The shipped files said {'assigned_to_id': ...}, a field an Action does not have, so a vendor
#: opening any Action by its id got a server error (found with the ruling above; core 0133 corrects a stored one).
VENDOR_CHANGES_ACTIONS = {'assigned_to__contains': [{'id': '$user.contact_id'}]}

REP_SCOPES = {
    'action': {'scope': listed_in_links('rep'), 'edit_scope': {}},
    'project': {'scope': listed_in_links('rep'), 'edit_scope': {}},
    'contact': {'scope': {'customer__rep_id__in': '$user.org_ids.rep'},
                'edit_scope': {'customer__rep_id__in': '$user.org_ids.rep'}},
    'customer': {'scope': {'rep_id__in': '$user.org_ids.rep'}, 'edit_scope': {'rep_id__in': '$user.org_ids.rep'}},
    'invoice': {'scope': _REP_SEES, 'edit_scope': _REP_CHANGES},
    'order': {'scope': _REP_SEES, 'edit_scope': _REP_CHANGES},
    'quote': {'scope': _REP_SEES, 'edit_scope': _REP_CHANGES},
    'item': {'scope': {}, 'edit_scope': {}},
    'package': {'scope': {}, 'edit_scope': {}},
    'log': {'scope': {'purpose__in': ['alice', 'quiz']}, 'edit_scope': {'user_id': '$user.contact_id'}},
    'setting': {'scope': {'purpose__in': list(REP_SETTINGS)}, 'edit_scope': {}},
    # Which of them: the reports a rep may print (report_access.rep_allowance), by ReportBehaviour.
    'report': {'scope': {}, 'edit_scope': {}},
    # A checklist on a quote or order, and the sets to ask (Q744). Whose quote or order: QuestionAnswerBehaviour.
    'question_answer': {'scope': {'purpose__in': ['checklist', 'signoff'], 'parent_model__in': ['quote', 'order']},
                        'edit_scope': {}},
    'document': {'scope': {'purpose': 'checklist'}, 'edit_scope': {}},
}
#: The rep's whole block on the Setting definition, as it ships (core 0112 gives it to a stored one).
REP_SETTING_BLOCK = {'view': ['@all'], 'edit': [], **REP_SCOPES['setting'], 'create': False, 'delete': False}
#: And on the Report definition, so a document's Report menu can list what a rep prints
#: (core 0119).
REP_REPORT_BLOCK = {'view': ['@all'], 'edit': [], **REP_SCOPES['report'], 'create': False, 'delete': False}
#: And on a checklist's questions and its sets (Q744; core 0121). The leaves are named, for the definitions that
#: ship no sets; what a rep does with the right to make and answer is role_filter's and QuestionAnswerBehaviour's.
REP_CHECKLIST_BLOCKS = {
    'question_answer': {
        'view': ['id', 'ida', 'uuid', 'version', 'is_active', 'dt_created', 'dt_modified', 'dt_completed', 'purpose',
                 'status', 'question', 'answer', 'answer_ids', 'answered_by.dt', 'answered_by.email',
                 'answered_by.id', 'document_id', 'question_id', 'round', 'sequence', 'parent_model', 'parent_id',
                 'config.checklist.answers.answer', 'config.checklist.answers.id', 'config.checklist.answers.rev',
                 'config.checklist.answers.uuid', 'config.checklist.category', 'config.checklist.corrects',
                 'config.checklist.rev', 'config.checklist.set', 'config.checklist.typed', 'config.checklist.uuid',
                 'config.signoff.answered', 'config.signoff.by', 'config.signoff.by_agent',
                 'config.signoff.entries.answer', 'config.signoff.entries.answer_ids',
                 'config.signoff.entries.answered_by', 'config.signoff.entries.dt_completed',
                 'config.signoff.entries.id', 'config.signoff.entries.question', 'config.signoff.entries.question_id',
                 'config.signoff.entries.rev', 'config.signoff.for_id', 'config.signoff.for_name',
                 'config.signoff.note', 'config.signoff.open', 'config.signoff.sha256'],
        'edit': ['answer', 'answer_ids'], **REP_SCOPES['question_answer'], 'create': True, 'delete': False},
    'document': {
        'view': ['id', 'ida', 'uuid', 'version', 'is_active', 'dt_created', 'dt_modified', 'purpose', 'status',
                 'name', 'description'],
        'edit': [], **REP_SCOPES['document'], 'create': False, 'delete': False},
}


def as_ruled(key: str, acc: dict) -> tuple:
    """``(access, removed)``: a model's access dict as the rulings leave it; ``removed`` is
    {role: [leaves, or WHOLE_BLOCK]}. The one statement of the shipped role rules: a new
    install's defaults (default_access), the stored definitions (core migration 0105) and the
    four shipped bundles (tests/test_company_figures_stay_inside.py holds each to it) all come
    from here. Running it again changes nothing.

    - a rep creates no invoice (Q669: REP_CREATES_NO) and changes none (Q624: REP_CHANGES_NO);
    - the company's figures and process comments stay inside (without_company_figures), and an
      agent is inside for them, as staff is, and a rep for viewing them (Q670, Q741: _as_staff);
    - on a quote or order a rep edits what sales does (Q742, Q743: rep_edits_as_sales);
    - an agent has no block on the ledger: with one it read every customer's receivables
      (L2c-022; the w3 review, 2026-12-25);
    - nor has a rep whose ledger block names no scope, which read the same (the w3 re-review,
      change 1). A rep's block with a written scope is the company's own decision and stays;
    - a rep's block that names no scope, on a model a rep works (REP_SCOPES), is given the
      shipped one: without a scope it reads no rows (role_filter), and a rep with no customers,
      orders or quotes cannot work (the w10 review, b). Nothing is listed in ``removed`` for it.
    """
    acc = rep_edits_as_sales(key, _as_staff(acc)[0])[0]
    rep = (acc.get('roles') or {}).get('rep')
    unedited = []
    if key in REP_CHANGES_NO and isinstance(rep, dict) and rep.get('edit'):
        unedited = expand_sets(rep['edit'], acc.get('sets') or {})
        rep['edit'] = []
    acc, removed = without_company_figures(key, acc)
    if unedited:
        removed['rep'] = sorted({*removed.get('rep', []), *unedited})
    roles = acc.get('roles') or {}
    rep = roles.get('rep')
    if key in REP_SCOPES and isinstance(rep, dict) and 'scope' not in rep:
        import copy
        roles['rep'] = {**rep, **copy.deepcopy({k: v for k, v in REP_SCOPES[key].items() if k not in rep})}
    if key in REP_CREATES_NO and isinstance(roles.get('rep'), dict) and roles['rep'].get('create'):
        roles['rep'] = {**roles['rep'], 'create': False}
        removed['rep'] = sorted([*removed.get('rep', []), CREATE_RIGHT])
    if key == 'ledger':
        for role in ('agent', 'rep'):
            block = roles.get(role)
            if role in roles and (role == 'agent' or not isinstance(block, dict) or 'scope' not in block):
                del roles[role]
                removed[role] = [WHOLE_BLOCK]
    return acc, removed


def grown(key: str, acc: dict) -> tuple:
    """``(access, added)``: the stored access with the model's current leaves added to its 'all'
    set and to the copies the rule narrowed from it. Nothing else moves: a role that names its paths
    gets nothing new (Bill, 2026-09-27), nor does a set the company named itself (rules_own_set;
    Q706, Bill: "yes"); sets_left_alone says which."""
    from apps.core.services import field_leaves as fl
    held = (acc.get('sets') or {}).get('all')
    if not isinstance(held, list):
        return acc, []
    added = sorted(set(fl.model_leaves(key)['leaves']) - set(held))
    if not added:
        return acc, []
    sets = {**acc['sets'], 'all': sorted({*held, *added})}
    # The narrowed copies of 'all' (without_company_figures) grow with it, less what they lack.
    for name, members in acc['sets'].items():
        if rules_own_set(name) == 'all' and isinstance(members, list):
            lacks = set_lacks(name)
            sets[name] = sorted({*members, *(leaf for leaf in added if figure_kind(leaf, key) not in lacks)})
    return {**acc, 'sets': sets}, added


def sets_left_alone(key: str, acc: dict, added: list) -> list[str]:
    """A line for each all_less_ set the company named itself, which grown() gave none of ``added``:
    what the commands that grow the sets print. It counts the leaves and names the first eight.
    None when nothing was added."""
    lines = []
    for name, members in sorted((acc.get('sets') or {}).items()):
        without = [leaf for leaf in added if leaf not in (members or [])]
        if name.startswith('all' + DERIVED_SET) and not rules_own_set(name) and without:
            count = f"{len(without)} {'leaf' if len(without) == 1 else 'leaves'}"
            lines.append(f"{key}: set {name} left as the company wrote it, without {count}: {', '.join(without[:8])}"
                         + (' …' if len(without) > 8 else ''))
    return lines


# ── Validation ──────────────────────────────────────────────────────────

def validate_access(key: str, acc: dict) -> list[str]:
    """Problems with a model's access dict ({sets, roles}). Empty list = valid."""
    from apps.core.services import field_leaves as fl
    problems: list[str] = []
    sets = (acc or {}).get('sets') or {}
    for name, members in sets.items():
        if not isinstance(members, list):
            problems.append(f'{key}/sets/{name}: must be a list of leaves')
        elif any(isinstance(m, str) and m.startswith('@') for m in members):
            problems.append(f'{key}/sets/{name}: sets may not reference sets')
    for role, block in ((acc or {}).get('roles') or {}).items():
        for kind in ('view', 'edit'):
            for p in (block or {}).get(kind, []) if isinstance(block, dict) else []:
                if isinstance(p, str) and p.startswith('@') and p[1:] not in sets:
                    problems.append(f'{key}/{role}/{kind}: unknown set {p!r}')
    roles = resolve_roles(acc or {})
    try:
        info = fl.model_leaves(key)
    except LookupError as e:
        return [str(e)]
    leaves, opaque = info['leaves'], info['opaque']
    for role, block in (roles or {}).items():
        where = f'{key}/{role}'
        if role not in ROLES:
            problems.append(f'{where}: unknown role')
            continue
        if not isinstance(block, dict):
            problems.append(f'{where}: block must be an object')
            continue
        extra = set(block) - BLOCK_KEYS
        if extra:
            problems.append(f'{where}: unknown keys {sorted(extra)}')
        for kind in ('view', 'edit'):
            paths = block.get(kind, [])
            if not isinstance(paths, list):
                problems.append(f'{where}/{kind}: must be a list of leaves')
                continue
            for p in paths:
                if not isinstance(p, str) or '*' in p:
                    problems.append(f'{where}/{kind}: {p!r} — no wildcards')
                elif '$user.' in p:
                    head = p.split('$user.')[0]
                    if not any(leaf.startswith(head) for leaf in leaves):
                        problems.append(f'{where}/{kind}: {p!r} — no leaf under {head!r}')
                elif p not in leaves:
                    problems.append(f'{where}/{kind}: {p!r} is not a leaf')
                elif role in PORTAL_ROLES and p in opaque:
                    problems.append(f'{where}/{kind}: {p!r} is opaque (untyped) — '
                                    'not shown outside the company until it has a schema')
        stray = set(block.get('edit', [])) - set(block.get('view', []))
        if stray:
            problems.append(f'{where}: edit not viewable {sorted(stray)[:5]}')
    return problems
