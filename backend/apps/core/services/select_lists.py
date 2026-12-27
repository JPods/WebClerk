"""Select lists — each model's own, in its definition (Bill, 2026-10-28).

config.selectlists.<field> on a model's wc:model Setting lists the values that field offers:
the dropdown, and what the door expects. They support, they do not police (Bill, 2026-10-29):
a person who saves a value not on its list is asked first, and one click adds it (add_value).
Code that writes a value not on the list is refused (Bill, 2026-11-04): that is a bug in the
writer, and letting it add the value as it saved put two spellings on the lists. Code adds a
value on purpose with add_value (a purpose it introduces), logged. An admin or a superuser changes
any list, by their role (Q731, 2026-12-26: "admin and superusers"); a login flagged is_staff may add
a value it is asked about on a save (Bill, 2026-10-29) and nothing more. A field with no list, and an
empty value, are never checked.

source_name is the one list no definition stores: it is the active campaigns (Bill, 2026-11-28:
"The list of active campaign records should comprise the source_name list";
apps/support/services/campaigns.py). lists() reads it for the door, served() puts it in the
definition a screen reads, and adding a value makes a campaign.
"""
from __future__ import annotations

from typing import Any, Optional

from django.db import transaction


def _build(selectlists) -> dict[str, dict[str, str]]:
    """{field: {value: label}}; an entry with no label is its value."""
    out = {}
    for field, options in (selectlists or {}).items() if isinstance(selectlists, dict) else ():
        if isinstance(options, list):
            out[field] = {}
            for o in options:
                value = str(o.get('value') if isinstance(o, dict) else o)
                out[field].setdefault(value, str((o.get('label') if isinstance(o, dict) else '') or value))
    return out


def _key(name: str) -> str:
    from apps.core.services.access import model_key
    return model_key(name) or name


def labels(name: str) -> dict[str, dict[str, str]]:
    """{field: {listed value: label}} for model `name` (cached; definition.py). source_name, on a
    model whose source_name says where a record came from, is the active campaigns; none
    active, no list."""
    from apps.core.services import definition
    stored = definition.part(_key(name), ('selectlists',), _build)
    if not _campaign_listed(name):
        return stored
    from apps.support.services import campaigns
    out = {f: v for f, v in stored.items() if f != campaigns.FIELD}
    options = campaigns.options()
    if options:
        out[campaigns.FIELD] = {o['value']: o['label'] for o in options}
    return out


def lists(name: str) -> dict[str, frozenset]:
    """{field: its listed values} for model `name`: what the door checks."""
    return {field: frozenset(values) for field, values in labels(name).items()}


def label(name: str, field: str, value: Any) -> str:
    """What a stored value reads as on paper: its entry's label (Bill, 2026-12-20, Q437). A value the list
    does not have reads as stored; each value of a comma list reads as its own. The screens' rule is
    labelOfValue (frontend utils/fieldBehaviorsOf.ts)."""
    if value is None:
        return ''
    listed, stored = labels(name).get(field) or {}, str(value)
    if not listed or stored in listed:
        return listed.get(stored, stored)
    return ', '.join(listed.get(v.strip(), v.strip()) for v in stored.split(','))


def _campaign_listed(name: str) -> bool:
    from apps.core.utils.registry import resolve
    from apps.support.services import campaigns
    try:
        return campaigns.lists_source_name(resolve(_key(name)))
    except Exception:
        return False


def owned_by_campaigns(name: str, field: str) -> bool:
    """Whether this field's list is the campaigns, not a stored list."""
    from apps.support.services import campaigns
    return field == campaigns.FIELD and _campaign_listed(name)


def served(actor, setting_data: dict) -> dict:
    """A model definition as a screen reads it: config.selectlists.source_name is the active
    campaigns (what lists() checks against), never a stored copy."""
    if not isinstance(setting_data, dict) or setting_data.get('purpose') != 'wc:model':
        return setting_data
    target = setting_data.get('parent_model') or ''
    config = setting_data.get('config')
    if not target or not isinstance(config, dict) or not _campaign_listed(target):
        return setting_data
    from apps.support.services import campaigns
    selectlists = {f: v for f, v in (config.get('selectlists') or {}).items() if f != campaigns.FIELD} \
        if isinstance(config.get('selectlists'), dict) else {}
    options = campaigns.options()
    if options:
        selectlists[campaigns.FIELD] = options
    return {**setting_data, 'config': {**config, 'selectlists': selectlists}}


def unlisted(name: str, values: dict[str, Any]) -> dict[str, Any]:
    """The {field: value} pairs of `values` that are set and not on their field's list."""
    listed = lists(name)
    return {f: v for f, v in values.items()
            if v not in (None, '') and f in listed and str(v) not in listed[f]}


def may_change(actor) -> bool:
    """Rename, remove or reorder a list's values: an admin or a superuser (Q731), or the code."""
    from apps.core.services import access
    from apps.core.services.door import as_actor
    actor = as_actor(actor)
    return not actor.is_guarded or access.is_admin(actor)


def may_add(actor) -> bool:
    """Add one value to a list: whoever may change it, or a login flagged is_staff."""
    from apps.core.services import definition
    return may_change(actor) or definition.may_change(actor)


def _write(name: str, field: str, change, actor, allowed=may_change) -> list:
    """Apply change(options) -> options to one field's list; returns the new list."""
    from apps.core.models import Setting
    from apps.core.models.log import Log
    from apps.core.services import definition
    from apps.core.services.door import Refused, as_actor
    key = _key(name)
    if actor is not None and not allowed(actor):
        raise Refused(403, 'list_edit_forbidden',
                      f"Only an admin or a superuser changes lists; ask one to change the {key} {field} "
                      f"list.", {'model_name': key, 'field': field})
    with transaction.atomic():
        model_def = (Setting.objects.select_for_update()
                     .filter(purpose='wc:model', parent_model=key).order_by('id').first())
        if model_def is None:
            raise Refused(404, 'no_definition', f'{key} has no model definition to hold a list.',
                          {'model_name': key})
        config = dict(model_def.config or {})
        selectlists = dict(config.get('selectlists') or {})
        before = list(selectlists.get(field) or [])
        after = change(before)
        if after == before:
            return after
        selectlists[field] = after
        config['selectlists'] = selectlists
        Setting.objects.filter(pk=model_def.pk).update(config=config)
        definition.clear(key)              # before the log row, which reads the log's own list
        Log.write('audit', 'list_changed', model_name='setting', record_id=model_def.pk,
                  name=f'{key}.{field}', changes={field: {'old': before, 'new': after}},
                  user=as_actor(actor).user if actor is not None and as_actor(actor).user else None)
    return after


def add_value(name: str, field: str, value, *, actor=None, label: Optional[str] = None) -> list:
    """Add one value to a field's list (no-op when it is there). actor None = the code.
    On the source_name list the value is a campaign: one is made, through the door as the
    caller."""
    if owned_by_campaigns(name, field):
        from apps.support.services import campaigns
        return campaigns.add(str(value).strip(), actor=actor)
    def add(options):
        if str(value) in {str(o.get('value') if isinstance(o, dict) else o) for o in options}:
            return options
        return options + [{'value': value, 'label': label or str(value)}]
    return _write(name, field, add, actor, allowed=may_add)


def replace_list(name: str, field: str, options: list, *, actor) -> list:
    """Rename, remove or reorder: the field's list becomes `options` ([{value, label}]). What else a
    stored entry says (a cash category's gl_account, expense: false) stays with its value."""
    from apps.core.services.door import Refused
    if owned_by_campaigns(name, field):
        raise Refused(400, 'list_is_campaigns',
                      'The source_name list is the active campaigns: rename, close or add a '
                      'campaign on the campaign list.', {'model_name': _key(name), 'field': field})
    if not isinstance(options, list) or not all(isinstance(o, dict) and 'value' in o for o in options):
        raise Refused(400, 'list_invalid', 'A list is [{"value": …, "label": …}, …].', options)
    def replace(stored):
        kept = {str(o.get('value')): o for o in stored if isinstance(o, dict)}
        return [{'value': o['value'], **(old := kept.get(str(o['value']), {})),
                 'label': o.get('label') or old.get('label') or str(o['value'])} for o in options]
    return _write(name, field, replace, actor)
