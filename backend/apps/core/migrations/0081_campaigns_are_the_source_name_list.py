import json
import time
import uuid
from pathlib import Path

from django.db import migrations


# Bill, 2026-11-28: "The list of active campaign records should comprise the source_name list."
# And: "We can populated records from what we have in the selectlist."
#
# 1. A Campaign for each value on the source_name list that was seeded into the definitions, for
#    each value a record already stores that the list lacked (mac_contacts and the like), so no
#    stored value becomes unlisted, and for each value our code writes. Each is active.
# 2. No definition keeps a source_name list, nor a copy in behaviors.source_name.options: the
#    campaigns are that list (select_lists.lists).
#    An item cross-reference's source_name is the supplier's name for the item, not where it came
#    from; its stored list goes too, and nothing replaces it.
# 3. 'user:campaign' leaves the setting purpose list: campaigns are records, not Settings.
# 4. The campaign model's definition (access per Bill: "campaigns view everyone, edit sales,
#    admin+"; layouts to readme 115), on a database that already has definitions. A new install
#    gets it from the bundle.

#: The list every definition was seeded with (select_lists.SOURCE_NAMES until this migration).
SEEDED = ('direct', 'referral', 'social_media', 'website', 'trade_show', 'cold_call',
          'email_campaign', 'repeat', 'partner', 'other')
#: Values our own code writes (inquiry_view, sync_agent_logins): code that writes a value off the
#: list is refused, so each is a campaign from the start.
#: 'jpods' was here until 2026-12-25, for the JPods app's invoices; that app left WebClerk (Q643),
#: so a new install no longer gets a jpods campaign. A database that already ran this migration
#: keeps its row, and one that stores the value on a record still gets it (_values_in_use).
CODE_WRITES = ('web inquiry', 'instance agent')
FIELD = 'source_name'
NOT_ATTRIBUTION = ('itemxref',)
DEFINITION = Path(__file__).with_name('0081_campaign_definition.json')


def _models_with_source_name(apps):
    out = []
    for m in apps.get_models():
        if m._meta.proxy or m._meta.model_name in NOT_ATTRIBUTION:
            continue
        if any(f.name == FIELD for f in m._meta.concrete_fields):
            out.append(m)
    return out


def _values_in_use(apps):
    values = set()
    for m in _models_with_source_name(apps):
        values.update(v.strip() for v in m.objects.exclude(**{FIELD: ''}).exclude(**{f'{FIELD}__isnull': True})
                      .values_list(FIELD, flat=True).distinct() if v and v.strip())
    return values


def _listed_values(Setting):
    values = set()
    for s in Setting.objects.filter(purpose='wc:model'):
        options = ((s.config or {}).get('selectlists') or {}).get(FIELD)
        if s.parent_model == 'item_xref' or not isinstance(options, list):
            continue
        for o in options:
            v = o.get('value') if isinstance(o, dict) else o
            if isinstance(v, str) and v.strip():
                values.add(v.strip())
    return values


def make_campaigns(apps, schema_editor):
    Campaign = apps.get_model('support', 'Campaign')
    Setting = apps.get_model('core', 'Setting')
    now = int(time.time() * 1000)
    wanted = set(SEEDED) | set(CODE_WRITES) | _listed_values(Setting) | _values_in_use(apps)
    have = set(Campaign.objects.values_list('name', flat=True))
    for name in sorted(wanted - have):
        # security_level 1, as the door stamps a new record: 0 is unpublished, seen by admins only.
        Campaign.objects.create(name=name[:80], status='active', uuid=uuid.uuid4(), security_level=1,
                                dt_created=now, dt_modified=now)


def drop_stored_lists(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    for s in Setting.objects.filter(purpose='wc:model'):
        config = dict(s.config or {})
        lists = config.get('selectlists')
        changed = False
        if isinstance(lists, dict) and FIELD in lists:
            lists = {k: v for k, v in lists.items() if k != FIELD}
            changed = True
        if s.parent_model == 'setting' and isinstance(lists, dict) and isinstance(lists.get('purpose'), list) \
                and not Setting.objects.filter(purpose='user:campaign').exists():
            kept = [o for o in lists['purpose']
                    if (o.get('value') if isinstance(o, dict) else o) != 'user:campaign']
            if kept != lists['purpose']:
                lists = {**lists, 'purpose': kept}
                changed = True
        behaviors = config.get('behaviors')
        held = behaviors.get(FIELD) if isinstance(behaviors, dict) else None
        if isinstance(held, dict):
            # A copy of the old list in the behavior is a second source; an item
            # cross-reference's source_name is text (the supplier's name for the item).
            fixed = {k: v for k, v in held.items() if k != 'options'}
            if s.parent_model == 'item_xref':
                fixed['type'] = 'text'
            if fixed != held:
                config['behaviors'] = {**behaviors, FIELD: fixed}
                changed = True
        if changed:
            if isinstance(lists, dict):
                config['selectlists'] = lists
            Setting.objects.filter(pk=s.pk).update(config=config)


def add_definition(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    if not Setting.objects.filter(purpose='wc:model').exists():
        return                               # a new install: the bundle brings every definition
    if Setting.objects.filter(purpose='wc:model', parent_model='campaign').exists():
        return
    row = json.loads(DEFINITION.read_text())
    now = int(time.time() * 1000)
    # The bundles carry the same uuid, so a later bundle import updates this row, never adds one.
    Setting.objects.create(dt_created=now, dt_modified=now, **row)


def forward(apps, schema_editor):
    make_campaigns(apps, schema_editor)
    drop_stored_lists(apps, schema_editor)
    add_definition(apps, schema_editor)


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0080_employee_roles_do_their_job'),
        ('support', '0001_campaign'),
        ('orgs', '0014_org_defaults_in_config'),
        ('transactions', '0063_receipt_freight_label'),
        ('products', '0028_inventory_layer_list_and_detail'),
    ]

    operations = [
        migrations.RunPython(forward, migrations.RunPython.noop),
    ]
