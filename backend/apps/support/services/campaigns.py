"""Campaigns — the source_name list, and what each campaign brought in (Bill, 2026-11-28).

"The list of active campaign records should comprise the source_name list." One source: the
campaigns table. select_lists.lists() reads active_values() for the door's check, and the model
definition a screen reads is served with options() in its config.selectlists.source_name
(select_lists.served), so the dropdown and the check cannot disagree. No definition stores a
source_name list (core 0081 took them off).

Active: status 'active'. Any other status ('closed', or 'delete' as a flag) takes the campaign off
the list; a record that already names it keeps its value, and is only checked again when its
source_name is changed. No active campaign at all means no list: the field is then not checked,
as for any field with no list.

The tally: one function (tally) counts the records whose source_name is the campaign's name, each
dated by its model's own period field (definition.period_field) within dt_start..dt_end. It is
stored on the campaign (campaign.tally), rewritten when the campaign is saved and by
tally_campaigns, never typed. Stored, not counted on each read: a list of campaigns would
otherwise run five aggregate queries per row, and the list read has no per-model hook for a
figure that is not a relation (calculated.py sums over foreign keys only).
"""
from __future__ import annotations

import time
from decimal import Decimal
from typing import Iterable, Optional

ACTIVE = 'active'
#: The name a campaign made by `new` holds until someone names it.
UNNAMED = 'new campaign '
#: The campaign statuses: on the list, off it. 'delete' joins as the flag (core 0080).
STATUSES = [{'value': ACTIVE, 'label': ACTIVE}, {'value': 'closed', 'label': 'closed'},
            {'value': 'delete', 'label': 'delete'}]
FIELD = 'source_name'
#: A model whose source_name is not where it came from: an item cross-reference's source_name is
#: the supplier's name for the item (ItemXRef.description), so the campaigns are not its list.
NOT_ATTRIBUTION = frozenset({'item_xref', 'itemxref'})
#: A document in one of these statuses is not counted.
NOT_COUNTED = ('canceled', 'void', 'delete')

#: How long a process keeps the active names before it reads them again, as definition.py does
#: for a definition: a change made in another process is seen within a second.
REVALIDATE_S = 1.0
_cache: dict = {}


def _now_ms() -> int:
    return int(time.time() * 1000)


def _model():
    from apps.support.models import Campaign
    return Campaign


# ── the definition ─────────────────────────────────────────────────────

#: Bill, 2026-11-28: "campaigns view everyone, edit sales, admin+". Everyone is the employee
#: roles; delete is admin and superuser, as on every model (core 0080). The tally is the
#: server's, so no role edits it.
VIEWERS = ('accounting', 'production', 'warehouse', 'support', 'agent')
EDITORS = ('sales',)
FULL = ('superuser', 'admin')


def access() -> dict:
    """The campaign definition's access block (seed_model_definitions, core 0081, the bundles)."""
    from apps.core.services import field_leaves
    leaves = sorted(field_leaves.model_leaves('campaign')['leaves'])
    entered = [p for p in leaves if not (p == 'tally' or p.startswith('tally.'))]

    def block(edit: bool, delete: bool) -> dict:
        return {'view': ['@all'], 'edit': ['@entered'] if edit else [], 'scope': {},
                'create': edit, 'delete': delete, 'edit_scope': {}}
    roles = {r: block(True, True) for r in FULL}
    roles.update({r: block(True, False) for r in EDITORS})
    roles.update({r: block(False, False) for r in VIEWERS})
    return {'sets': {'all': leaves, 'entered': entered}, 'roles': roles}


def statuses() -> list:
    return [dict(o) for o in STATUSES]


# ── the list ───────────────────────────────────────────────────────────

def active_values() -> frozenset:
    """The names of the active campaigns (cached for REVALIDATE_S)."""
    now = time.monotonic()
    hit = _cache.get('values')
    if hit and now - hit[0] < REVALIDATE_S:
        return hit[1]
    values = frozenset(_model().objects.filter(status=ACTIVE).values_list('name', flat=True))
    _cache['values'] = (now, values)
    return values


def options() -> list:
    """The source_name list as a screen reads it: [{value, label}], by name."""
    return [{'value': v, 'label': v} for v in sorted(active_values(), key=str.lower)]


def clear() -> None:
    _cache.clear()


def lists_source_name(model_cls) -> bool:
    """Whether the campaigns are this model's source_name list."""
    if model_cls is None or model_cls._meta.model_name in NOT_ATTRIBUTION:
        return False
    return any(f.name == FIELD for f in model_cls._meta.concrete_fields)


def models_naming_campaigns() -> list:
    """The concrete models whose source_name names a campaign (proxies share a table)."""
    from django.apps import apps
    return [m for m in apps.get_models()
            if not m._meta.proxy and not m._meta.abstract and lists_source_name(m)]


def in_use(name: str) -> Optional[str]:
    """The first model holding a record whose source_name is `name`, or None."""
    if not name:
        return None
    for m in models_naming_campaigns():
        if m.objects.filter(**{FIELD: name}).exists():
            return m._meta.model_name
    return None


def may_add(actor) -> bool:
    """Whether this caller may put a value on the source_name list: create a campaign."""
    from apps.core.services import access
    from apps.core.services.door import as_actor
    actor = as_actor(actor)
    if not actor.is_guarded:
        return True
    block = access.block_for(actor, 'campaign')
    return bool(block and block.get('create'))


def add(name: str, *, actor=None) -> list:
    """A value joins the source_name list: an active campaign of that name, made through the
    door as the caller (so the campaign's access decides), or made active if it was closed.
    actor None = the code."""
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    actor = actor or Actor.system('code')
    existing = _model().objects.filter(name=name).first()
    if existing is None:
        save_record(actor, {'name': name, 'status': ACTIVE}, model_key='campaign')
    elif existing.status != ACTIVE:
        save_record(actor, {'status': ACTIVE}, model_key='campaign', record_id=existing.pk,
                    expected_version=existing.version)
    clear()
    return options()


def stored_values() -> set:
    """Every source_name value a record now holds."""
    values = set()
    for m in models_naming_campaigns():
        values.update(v.strip() for v in m.objects.exclude(**{FIELD: ''})
                      .values_list(FIELD, flat=True).distinct() if v and v.strip())
    return values


def cover_stored_values() -> list:
    """A campaign for each stored source_name value that has none, so records loaded outside the
    door (a demo bundle) name only campaigns. The same rule core 0081 applied once. Returns the
    names made."""
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    missing = sorted(stored_values() - set(_model().objects.values_list('name', flat=True)))
    for name in missing:
        save_record(Actor.system('code'), {'name': name[:80], 'status': ACTIVE},
                    model_key='campaign')
    clear()
    return missing


# ── rewriting the value records hold ──────────────────────────────────

def holding(name: str) -> dict:
    """{model_name: how many records} store `name` in source_name."""
    out = {}
    for m in models_naming_campaigns():
        n = m.objects.filter(**{FIELD: name}).count()
        if n:
            out[m._meta.model_name] = n
    return out


def rewrite_value(old: str, new: str, *, why: str) -> dict:
    """Every record holding `old` in source_name takes `new`: {model_name: count}.

    A system write, not a save through the door, and said so: source_name is where a record came
    from, not a books field, so a journalized invoice takes it too (the door refuses to edit a
    journalized document whole; its amounts and GL rows are untouched here). Each record's version
    is bumped and dt_modified stamped, as a link side is (reciprocal_links), so a form holding it
    reloads before saving; one audit Log row per model names the ids, the old and the new value,
    and why. The one writer for a value change across records: merge uses it, and a rename would.
    """
    from django.db.models import F
    from apps.core.models.log import Log
    if not old or not new or old == new:
        return {}
    now = _now_ms()
    out = {}
    for m in models_naming_campaigns():
        qs = m.objects.filter(**{FIELD: old})
        ids = list(qs.values_list('pk', flat=True))
        if not ids:
            continue
        update = {FIELD: new}
        names = {f.name for f in m._meta.concrete_fields}
        if 'version' in names:
            update['version'] = F('version') + 1
        if 'dt_modified' in names:
            update['dt_modified'] = now
        m.objects.filter(pk__in=ids).update(**update)
        key = m._meta.model_name
        Log.write('audit', 'source_name_rewritten', model_name=key, name=f'{old} -> {new}',
                  changes={FIELD: {'old': old, 'new': new}},
                  details={'why': why, 'count': len(ids), 'ids': ids})
        out[key] = len(ids)
    return out


def merge(from_name: str, to_name: str) -> dict:
    """Campaign `from_name` joins `to_name`: its records take to_name (rewrite_value), the from
    campaign is removed, the to campaign is counted again. {model_name: records moved}."""
    from django.db import transaction
    from apps.core.services.delete import delete_record
    from apps.core.services.door import Actor, Refused
    Campaign = _model()
    source = Campaign.objects.filter(name=from_name).first()
    target = Campaign.objects.filter(name=to_name).first()
    if source is None or target is None:
        missing = from_name if source is None else to_name
        raise Refused(404, 'campaign_not_found', f"No campaign named '{missing}' to merge.",
                      {'name': missing})
    if source.pk == target.pk:
        return {}
    with transaction.atomic():
        moved = rewrite_value(from_name, to_name, why=f"campaign '{from_name}' merged into '{to_name}'")
        delete_record(Actor.system('campaign merge'), 'campaign', source.pk, visible_only=False)
        recount(Campaign.objects.get(pk=target.pk))
    clear()
    return moved


def close(name: str) -> bool:
    """Take a campaign off the source_name list; records keep the value. False if it was closed."""
    from apps.core.services.door import Actor, Refused
    from apps.core.services.save import save_record
    campaign = _model().objects.filter(name=name).first()
    if campaign is None:
        raise Refused(404, 'campaign_not_found', f"No campaign named '{name}' to close.", {'name': name})
    if campaign.status == 'closed':
        return False
    save_record(Actor.system('campaign close'), {'status': 'closed'}, model_key='campaign',
                record_id=campaign.pk, expected_version=campaign.version)
    clear()
    return True


# ── the tally ──────────────────────────────────────────────────────────

def _period_q(model_key: str, campaign):
    from django.db.models import Q
    from apps.core.services import definition
    field = definition.period_field(model_key)
    q = Q()
    if campaign.dt_start:
        q &= Q(**{f'{field}__gte': campaign.dt_start})
    if campaign.dt_end:
        q &= Q(**{f'{field}__lte': campaign.dt_end})
    return q


def _named(model_cls, model_key: str, campaign):
    return model_cls.objects.filter(_period_q(model_key, campaign), **{FIELD: campaign.name})


def _documents(model_cls, model_key: str, campaign):
    return _named(model_cls, model_key, campaign).exclude(status__in=NOT_COUNTED)


def _sum(qs, leaf: str) -> float:
    total = Decimal('0')
    for value in qs.values_list(f'totals__{leaf}', flat=True):
        if value not in (None, ''):
            total += Decimal(str(value))
    return float(round(total, 2))


def tally(campaign) -> dict:
    """What the campaign brought in, counted now (CampaignTally)."""
    from apps.core.models import Contact
    from apps.orgs.models import OrgBase
    from apps.transactions.models import Invoice, Order
    orders = _documents(Order, 'order', campaign)
    invoices = _documents(Invoice, 'invoice', campaign)
    return {
        'leads': _named(Contact, 'contact', campaign).count(),
        'customers': _named(OrgBase, 'customer', campaign).filter(org_type='customer').count(),
        'orders': orders.count(),
        'value_orders': _sum(orders, 'amount'),
        'invoices': invoices.count(),
        'value_invoices': _sum(invoices, 'amount'),
        'cost_invoices': _sum(invoices, 'cost'),
        'margin': _sum(invoices, 'margin'),
        'dt_tallied': _now_ms(),
    }


def recount(campaign) -> dict:
    """Write the campaign's tally; the version is not bumped (a figure the server keeps, as a
    link summary is, never something a person typed)."""
    figures = tally(campaign)
    type(campaign).objects.filter(pk=campaign.pk).update(tally=figures)
    campaign.tally = figures
    return figures


def recount_all(ids: Optional[Iterable[int]] = None) -> int:
    qs = _model().objects.all()
    if ids is not None:
        qs = qs.filter(pk__in=list(ids))
    count = 0
    for campaign in qs.order_by('pk'):
        recount(campaign)
        count += 1
    return count
