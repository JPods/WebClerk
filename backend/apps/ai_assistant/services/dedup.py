"""
Duplicate detection — Alice flags; a person decides.

Bill: Alice flags; she does not merge or delete before a person reviews. The weekly scan
(``tasks.dedup_scan_task``) reads every active customer, vendor (any org), contact and item, groups the
records that look like the same thing, and makes one AliceObservation per group naming every record in
it. It writes nothing else: no record is changed, merged, deactivated or deleted. Merging stays a
person's action (``core.services.record_dedup.merge_records``, the manage door's ``merge_records``).

Until 2026-12-20 this module named ``orgs.Contact`` (Contact has lived in ``core`` since WebClerk 3
began), so every scheduled run since 2026-09-27 failed before it reported anything. Three of its rules
also named fields no model has (an org's ``address``, a contact's ``name``, an item's ``upc``), and
read as "no duplicates" instead of failing. A rule now names a real attribute or the scan stops and says
which (``check_rules``).

Usage:
    from apps.ai_assistant.services.dedup import scan_model, scan_all
    groups = scan_model('contact')     # find, write nothing
    summary = scan_all()               # find in every model and flag each group
"""
from __future__ import annotations

import logging

from django.apps import apps

logger = logging.getLogger(__name__)

#: The models the scan reads: name → (app label, model).
DEDUP_MODELS: dict[str, tuple[str, str]] = {
    'orgbase': ('orgs', 'OrgBase'),
    'contact': ('core', 'Contact'),
    'item': ('products', 'Item'),
}


def _same(value) -> str:
    return str(value).strip().lower() if value not in (None, '') else ''


def _phone_digits(value) -> str:
    """The whole number. The old rule compared the last 7 digits, which matched +1 612 414-4211 with
    +1 918 414-4211 (two different people on wc_demo); phones are stored normalized, area code included."""
    digits = ''.join(c for c in str(value or '') if c.isdigit())
    return digits if len(digits) >= 7 else ''


#: Per model, in order: (rule, what it means, ((attribute, normalizer), ...), confidence).
#: A record matched by one rule is not matched again by a later one.
RULES: dict[str, list[tuple[str, str, tuple, str]]] = {
    'orgbase': [
        ('email', 'the same email', (('email', _same),), 'high'),
        ('company', 'the same company name', (('display_name', _same),), 'medium'),
        ('phone', 'the same phone number', (('phone', _phone_digits),), 'medium'),
    ],
    'contact': [
        ('name_email', 'the same name and email', (('display_name', _same), ('email', _same)), 'high'),
        ('email', 'the same email', (('email', _same),), 'high'),
        ('phone', 'the same phone number', (('phone', _phone_digits),), 'medium'),
    ],
    'item': [
        ('sku', 'the same SKU', (('sku', _same),), 'high'),
        ('name_vendor', 'the same name from the same vendor', (('name', _same), ('vendor_id', _same)), 'medium'),
    ],
}


def model_of(model_name: str):
    """The Django model for one of DEDUP_MODELS; anything else is refused."""
    if model_name not in DEDUP_MODELS:
        raise ValueError(f"dedup scans {', '.join(DEDUP_MODELS)}; not {model_name!r}")
    return apps.get_model(*DEDUP_MODELS[model_name])


def check_rules() -> None:
    """Every rule names a model that exists and an attribute it has, or the scan does not run."""
    if set(RULES) != set(DEDUP_MODELS):
        raise ValueError(f"dedup rules cover {sorted(RULES)} but the models are {sorted(DEDUP_MODELS)}")
    for model_name, rules in RULES.items():
        Model = model_of(model_name)
        for rule, _meaning, keys, _confidence in rules:
            for attribute, _normalize in keys:
                if not hasattr(Model, attribute):
                    raise ValueError(f"dedup rule {model_name}.{rule} reads {attribute!r}, which "
                                     f"{Model.__name__} does not have")


def _label(obj) -> str:
    return (getattr(obj, 'display_name', '') or getattr(obj, 'name', '') or getattr(obj, 'ida', '')
            or f'#{obj.pk}')


def scan_model(model_name: str) -> list[dict]:
    """Every group of active records that one rule says are the same. Reads every active record;
    writes nothing. The suggested keep is the highest health_rating, then the oldest."""
    check_rules()
    Model = model_of(model_name)
    records = list(Model.objects.filter(is_active=True).order_by('pk'))
    seen: set[int] = set()
    groups = []
    for rule, meaning, keys, confidence in RULES[model_name]:
        buckets: dict[tuple, list] = {}
        for obj in records:
            if obj.pk in seen:
                continue
            key = tuple(normalize(getattr(obj, attribute)) for attribute, normalize in keys)
            if all(key):
                buckets.setdefault(key, []).append(obj)
        for key, group in buckets.items():
            if len(group) < 2:
                continue
            group.sort(key=lambda o: (-(o.health_rating or 0), o.pk))
            seen.update(o.pk for o in group)
            groups.append({
                'model': model_name, 'rule': rule, 'meaning': meaning, 'confidence': confidence,
                'match_key': '|'.join(key),
                'record_ids': [o.pk for o in group],
                'records': [{'id': o.pk, 'ida': getattr(o, 'ida', ''), 'label': _label(o),
                             'org_type': getattr(o, 'org_type', None)} for o in group],
                'suggested_keep': group[0].pk,
            })
    logger.info('Dedup scan: model=%s records=%d groups=%d', model_name, len(records), len(groups))
    return groups


def _links(group: dict) -> dict:
    """The records a person opens from the observation, by the model key the screens use."""
    if group['model'] != 'orgbase':
        return {group['model']: group['record_ids']}
    links: dict = {}
    for record in group['records']:
        links.setdefault(record['org_type'], []).append(record['id'])
    return links


def flag(group: dict) -> bool:
    """One observation for one group, unless an open one already names the same records."""
    from apps.ai_assistant.services.watch_report import observe
    noun = 'org' if group['model'] == 'orgbase' else group['model']
    ids = group['record_ids']
    listed = ', '.join(f"#{r['id']} {r['label']}" for r in group['records'])
    return observe(
        category='anomaly', model_name=group['model'], record_id=group['suggested_keep'],
        priority=1 if group['confidence'] == 'high' else 0,
        dedup_key=f"duplicate_{group['model']}_{'_'.join(str(i) for i in sorted(ids))}",
        message=f"{len(ids)} {noun}s may be the same: {listed} ({group['meaning']})",
        detail=(f"Rule {group['rule']} ({group['confidence']} confidence), key {group['match_key']!r}. "
                f"Suggested to keep: #{group['suggested_keep']} (highest health rating, then oldest). "
                f"Nothing was merged, changed or deleted: a person decides."),
        links=_links(group))


def scan_all() -> dict:
    """Scan every model and flag each group. Returns, per model, the groups found and the
    observations made (an open observation for the same records is not made twice)."""
    check_rules()
    results = {}
    for model_name in DEDUP_MODELS:
        groups = scan_model(model_name)
        results[model_name] = {
            'groups_found': len(groups),
            'records_in_groups': sum(len(g['record_ids']) for g in groups),
            'observations': sum(flag(g) for g in groups),
        }
    return results
