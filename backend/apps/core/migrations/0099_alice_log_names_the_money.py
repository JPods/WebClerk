"""Alice's log of unusual transactions shows the money and the record each line is about, and leads to the
records it links; one stored search, "Unusual transactions", finds them (Bill, 2026-12-20, Q422).

The log is the alice_observation list: nothing is added but layout. Its list gains target_model, record_id
and config.amount, its form the cash, receipt and purchase tabs, which list refs.links. A role that sees
the message sees the amount, which no role's list named, so it was never served. A list that showed `name`,
a field an observation does not have, shows the message there. A column or tab already present stays as it is.

The search is every anomaly but select-list values nobody listed: those are settings, not transactions. An
exclusion, so a kind of finding added later is in the log without anyone listing it here.
The layouts, the seed and the bundles say the same; tests/test_alice_log.py holds them together.
"""
import copy
import time

from django.db import migrations

COLUMNS = [
    {'field': 'target_model', 'label': 'target_model', 'width': 110, 'visible': True},
    {'field': 'record_id', 'label': 'record_id', 'width': 80, 'visible': True},
    {'field': 'config.amount', 'label': 'amount', 'width': 90, 'visible': True},
]
MESSAGE = {'field': 'message', 'label': 'message', 'width': 200, 'visible': True}
AMOUNT = {'type': 'currency', 'label': 'amount', 'precision': 2}
TABS = ['cash', 'receipt', 'purchase']
SEARCH = {
    'uuid': '5c0e2f4e-6d0b-4c39-9a55-0f7c9a1d4220',
    'ida': 'search-unusual-transactions',
    'name': 'Unusual transactions',
    'description': "Alice's log of unusual transactions: every anomaly she found, newest first.",
    'target_model': 'alice_observation',
    'purpose': 'search-stored',
    'output_type': 'search',
    'category': 'search',
    'config': {
        'filters': {'category': 'anomaly', 'exclude__dedup_key__icontains': 'select_unlisted'},
        'ordering': '-dt_created',
        'rules': [
            {'field': 'category', 'lookup': 'exact', 'operatorKey': 'eq', 'value': 'anomaly',
             'combine': '', 'valueType': 'text'},
            {'field': 'dedup_key', 'lookup': 'icontains', 'operatorKey': 'not_contains',
             'value': 'select_unlisted', 'combine': 'AND', 'valueType': 'text'},
        ],
    },
}


def _field(column):
    return column.get('field') if isinstance(column, dict) else column


def with_log_layout(layout):
    """An alice_observation layout whose default list names the money and whose form leads to the records."""
    layout = copy.deepcopy(layout or {})
    shown = (layout.get('list') or {}).get('default') or {}
    if shown.get('columns'):
        columns = shown['columns']
        if 'message' not in map(_field, columns):
            columns[:] = [dict(MESSAGE) if _field(c) == 'name' else c for c in columns]
        fields = [_field(c) for c in columns]
        at = fields.index('message') + 1 if 'message' in fields else len(columns)
        columns[at:at] = [dict(c) for c in COLUMNS if c['field'] not in fields]
    if isinstance(layout.get('tabs'), list):
        layout['tabs'] = [t for t in TABS if t not in layout['tabs']] + layout['tabs']
    for form in (layout.get('form') or {}).values():
        for section in (form.get('sections') or []) if isinstance(form, dict) else []:
            if section.get('type') == 'tabs':
                have = {t.get('content') for t in section['tabs']}
                section['tabs'] = [{'label': t, 'content': t} for t in TABS if t not in have] + section['tabs']
    return layout


def with_amount_seen(access):
    """Access in which whoever sees an observation's message sees its amount."""
    access = copy.deepcopy(access or {})
    lists = [names for names in (access.get('sets') or {}).values() if isinstance(names, list)]
    lists += [block['view'] for block in (access.get('roles') or {}).values()
              if isinstance(block, dict) and isinstance(block.get('view'), list)]
    for names in lists:
        if 'message' in names and not {'config', 'config.amount'} & set(names):
            names.insert(names.index('config.is_new') if 'config.is_new' in names else len(names), 'config.amount')
    return access


def with_log(config):
    """The alice_observation definition, its layout, access and amount made the log's."""
    config = dict(config or {})
    if config.get('layout'):
        config['layout'] = with_log_layout(config['layout'])
    if config.get('access'):
        config['access'] = with_amount_seen(config['access'])
    config['behaviors'] = {**(config.get('behaviors') or {})}
    config['behaviors'].setdefault('config.amount', dict(AMOUNT))
    return config


def forward(apps, schema_editor):
    Setting, Report = apps.get_model('core', 'Setting'), apps.get_model('core', 'Report')
    definitions = list(Setting.objects.filter(purpose='wc:model', parent_model='alice_observation'))
    for setting in definitions:
        config = with_log(setting.config)
        if config != setting.config:
            Setting.objects.filter(pk=setting.pk).update(config=config)
    # A new database has no definition yet: the bundle that brings it brings the search.
    if definitions and not Report.objects.filter(target_model=SEARCH['target_model'], name=SEARCH['name'],
                                                 purpose=SEARCH['purpose']).exists():
        now = int(time.time() * 1000)
        Report.objects.create(**copy.deepcopy(SEARCH), is_active=True, dt_created=now, dt_modified=now)


class Migration(migrations.Migration):

    dependencies = [('core', '0098_statement_says_which_way_a_payment_went')]

    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
