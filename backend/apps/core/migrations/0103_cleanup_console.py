"""The cleanup console: the corrections Alice proposes, one line per change, in the standard
alice_observation list (Bill, 2026-12-25, Q640: "One line per data change with a link to open the record in
another browser window"; ai_assistant/services/data_cleanup.py).

Nothing is added but definition:
- category gains `correction` and status the four decisions, where the definition lists them: code that
  writes an unlisted value is refused. behaviors.status.options is left alone, so no screen offers a decision
  as an edit; alice_observation~confirm and ~refuse write them.
- a list layout named `cleanup` (/db/alice_observation?layout=cleanup): record, field, was, proposed, method.
- config.cleanup.record is a record_link: the cell opens target_model / record_id in another tab.
- the config.cleanup leaves join the set `all`, which superuser, admin and agent view, and no other role's
  list: they hold a customer's values. No other role keeps the path `config` whole (with_readers).
One stored search, "Proposed corrections", finds the open ones. The job's switch is one Setting,
alice-data-cleanup, made here for every database: without it the job refuses to run.
The layouts, the seed and the bundles say the same; tests/test_cleanup_console.py holds them together.
"""
import copy
import time
import uuid

from django.db import migrations

CATEGORY = {'label': 'Proposed Correction', 'value': 'correction'}
STATUSES = [{'label': 'Proposed', 'value': 'proposed'}, {'label': 'Confirmed', 'value': 'confirmed'},
            {'label': 'Refused', 'value': 'refused'}, {'label': 'Stale', 'value': 'stale'}]
LEAVES = ['config.cleanup.applied', 'config.cleanup.field', 'config.cleanup.found', 'config.cleanup.masked.proposed',
          'config.cleanup.masked.was', 'config.cleanup.method', 'config.cleanup.proposed', 'config.cleanup.record',
          'config.cleanup.was']
LINK = {'type': 'record_link', 'label': 'record', 'model_field': 'target_model', 'id_field': 'record_id'}
LIST = {'form': 'default', 'detail': 'default', 'columns': [
    {'field': 'config.cleanup.record', 'label': 'record', 'width': 110, 'visible': True},
    {'field': 'target_model', 'label': 'target_model', 'width': 100, 'visible': True},
    {'field': 'config.cleanup.field', 'label': 'field', 'width': 100, 'visible': True},
    {'field': 'config.cleanup.was', 'label': 'was', 'width': 180, 'visible': True},
    {'field': 'config.cleanup.proposed', 'label': 'proposed', 'width': 180, 'visible': True},
    {'field': 'config.cleanup.method', 'label': 'method', 'width': 150, 'visible': True},
    {'field': 'status', 'label': 'status', 'width': 90, 'visible': True},
    {'field': 'dt_created', 'label': 'dt_created', 'width': 90, 'visible': True},
]}
SEARCH = {
    'uuid': '8f3b1d6a-2c47-4e0b-9d1e-6a5c0b7e4f21',
    'ida': 'search-proposed-corrections',
    'name': 'Proposed corrections',
    'description': 'The data cleanup: each change Alice proposes and nobody has confirmed or refused yet.',
    'target_model': 'alice_observation',
    'purpose': 'search-stored',
    'output_type': 'search',
    'category': 'search',
    'config': {
        'filters': {'category': 'correction', 'status': 'proposed'},
        'ordering': '-dt_created',
        'rules': [
            {'field': 'category', 'lookup': 'exact', 'operatorKey': 'eq', 'value': 'correction',
             'combine': '', 'valueType': 'text'},
            {'field': 'status', 'lookup': 'exact', 'operatorKey': 'eq', 'value': 'proposed',
             'combine': 'AND', 'valueType': 'text'},
        ],
    },
}
SETTING = {
    'uuid': '3d9a7c52-5b1e-4f86-a2d4-71c8e0f95b63',
    'ida': 'alice-data-cleanup',
    'name': 'Alice: nightly data cleanup',
    'scope': 'system',
    'purpose': 'wc:feature',
    'parent_model': '',
    'explanation': ('The nightly data cleanup (03:10 UTC). It proposes corrections to phone and address records '
                    'and changes nothing: a person confirms or refuses each one at '
                    '/db/alice_observation?layout=cleanup&category__in=correction&status__in=proposed. '
                    'config.enabled false stops it proposing. config.nightly_cap is the most it proposes in one '
                    'night. Each run writes one Log row, purpose alice, action data_cleanup.'),
    'config': {'enabled': True, 'nightly_cap': 200},
}


def _with_values(options, wanted):
    have = {o.get('value') if isinstance(o, dict) else o for o in options}
    return options + [dict(o) for o in wanted if o['value'] not in have]


def with_console_layout(layout):
    """An alice_observation layout with the list named cleanup. One already there stays as it is."""
    layout = copy.deepcopy(layout or {})
    if isinstance(layout.get('list'), dict):
        layout['list'].setdefault('cleanup', copy.deepcopy(LIST))
    return layout


READERS = ('superuser', 'admin', 'agent')


def _model_leaves():
    """Every leaf of an observation, from the code that defines them."""
    from apps.core.services import field_leaves
    return sorted(field_leaves.model_leaves('alice_observation')['leaves'])


def with_readers(access):
    """Access in which superuser, admin and agent view the set `all`, which holds the proposal's leaves,
    and no other role is given `config` whole.

    An older definition has no sets and gives admin `view: '*'`, which grants nothing: the console showed
    its rows with no values. It gave rep, sales and warehouse the path `config`, which hands over every
    leaf under it: they keep config.amount, which is what 0099 meant them to see. Rows of category
    correction are also withheld from every other role where rows are read (AliceObservationBehaviour)."""
    access = copy.deepcopy(access or {})
    sets = access.setdefault('sets', {})
    names = sets.get('all')
    if not isinstance(names, list):
        sets['all'] = _model_leaves()
    else:
        missing = [leaf for leaf in LEAVES if leaf not in names]
        if missing:
            was_sorted = names == sorted(names)
            names.extend(missing)
            if was_sorted:
                names.sort()
    roles = access.setdefault('roles', {})
    for role in READERS:
        block = roles.get(role)
        if not isinstance(block, dict):
            roles[role] = {'edit': ['@all'], 'view': ['@all'], 'scope': {}, 'create': True,
                           'delete': role != 'agent', 'edit_scope': {}}
        elif not (isinstance(block.get('view'), list) and '@all' in block['view']):
            block['view'] = ['@all']
    for role, block in roles.items():
        view = block.get('view') if isinstance(block, dict) else None
        if role not in READERS and isinstance(view, list) and 'config' in view:
            at = view.index('config')
            view[at:at + 1] = [] if 'config.amount' in view else ['config.amount']
    return access


def with_console(config):
    """The alice_observation definition with the console's lists, layout, link and leaves."""
    config = dict(config or {})
    lists = config.get('selectlists')
    if isinstance(lists, dict):
        lists = dict(lists)
        if isinstance(lists.get('category'), list):
            lists['category'] = _with_values(lists['category'], [CATEGORY])
        if isinstance(lists.get('status'), list):
            lists['status'] = _with_values(lists['status'], STATUSES)
        config['selectlists'] = lists
    if config.get('layout'):
        config['layout'] = with_console_layout(config['layout'])
    if config.get('access'):
        config['access'] = with_readers(config['access'])
    config['behaviors'] = {**(config.get('behaviors') or {})}
    config['behaviors'].setdefault('config.cleanup.record', dict(LINK))
    return config


def forward(apps, schema_editor):
    Setting, Report = apps.get_model('core', 'Setting'), apps.get_model('core', 'Report')
    now = int(time.time() * 1000)
    definitions = list(Setting.objects.filter(purpose='wc:model', parent_model='alice_observation'))
    for setting in definitions:
        config = with_console(setting.config)
        if config != setting.config:
            Setting.objects.filter(pk=setting.pk).update(config=config)
    # A new database has no definition yet: the bundle that brings it brings the search.
    if definitions and not Report.objects.filter(target_model=SEARCH['target_model'], name=SEARCH['name'],
                                                 purpose=SEARCH['purpose']).exists():
        Report.objects.create(**copy.deepcopy(SEARCH), is_active=True, dt_created=now, dt_modified=now)
    # The job's switch is every database's, new or installed: the job refuses to run without it.
    if not Setting.objects.filter(purpose=SETTING['purpose'], ida=SETTING['ida']).exists():
        switch = Setting(**{**copy.deepcopy(SETTING), 'uuid': uuid.UUID(SETTING['uuid'])},
                         is_active=True, dt_created=now, dt_modified=now)
        switch._setting_create_authorized = True        # what the model's own save asks of code that makes one
        switch.save()


class Migration(migrations.Migration):

    dependencies = [('core', '0102_dt_completed')]

    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
