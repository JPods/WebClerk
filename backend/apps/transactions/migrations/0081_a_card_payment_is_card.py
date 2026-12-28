"""What is stored as credit-card is card, the one name for a card payment (Bill, 2026-12-27, Q775: "card only,
now"). 0080 took credit-card off the cash lists; here go the records, in every place core 0092 wrote it:

- a Cash: its method, metadata.type, the purpose of a posting staged in metadata.gl_accounts, and the search
  word its method gave (refs.keywords);
- the events of a document, a line or a cash (kind, method), and a Pending's changes.kind;
- the saved choices: the cash definition's default method, what a dashboard card or its metric filters or
  excludes by the method, and the fields and filters of a Report on cash, a saved search (filters, rules) included.

No account, amount or date changes. Text that only mentions credit-card, and the payment term CreditCard, are not the
method and stay. A second run finds nothing. Backwards nothing goes: a card row does not say which name it had.
"""
import importlib

from django.db import migrations
from django.db.models import JSONField, Q

OLD, NEW = 'credit-card', 'card'
one_card = importlib.import_module('apps.transactions.migrations.0080_cash_lists_what_the_program_writes').one_card


def _word(value):
    """One value, a list of them, or a comma-joined filter."""
    if isinstance(value, list):
        return one_card(value)
    if isinstance(value, str):
        parts = [part.strip() for part in value.split(',')]
        if OLD in parts:
            return ','.join(dict.fromkeys(NEW if part == OLD else part for part in parts))
    return value


def _named(node, *names):
    """A dict with the value under each of these names moved; anything else as it is."""
    return {k: _word(v) if k in names else v for k, v in node.items()} if isinstance(node, dict) else node


def _each(entries, *names):
    return [_named(entry, *names) for entry in entries] if isinstance(entries, list) else entries


def _save(rows, pk, before, after):
    changed = {field: after[field] for field in after if after[field] != before[field]}
    if changed:
        rows.filter(pk=pk).update(**changed)


def _cash(Cash):
    held = (Q(method=OLD) | Q(metadata__contains={'type': OLD})
            | Q(metadata__contains={'gl_accounts': {'postings': [{'purpose': OLD}]}}))
    for row in Cash.objects.filter(held).values('pk', 'method', 'metadata', 'refs'):
        metadata, refs = _named(row['metadata'], 'type'), row['refs']
        stage = metadata.get('gl_accounts') if isinstance(metadata, dict) else None
        if isinstance(stage, dict):
            metadata['gl_accounts'] = {**stage, 'postings': _each(stage['postings'], 'purpose')} if 'postings' in stage else stage
        if isinstance(refs, dict) and isinstance(refs.get('keywords'), list) and row['method'] == OLD:
            refs = {**refs, 'keywords': one_card(refs['keywords'])}
        _save(Cash.objects, row['pk'], row, {'method': _word(row['method']), 'metadata': metadata, 'refs': refs})


def _events(apps):
    for model in apps.get_app_config('transactions').get_models():
        if any(f.name == 'events' and isinstance(f, JSONField) for f in model._meta.concrete_fields):
            held = Q(events__contains=[{'method': OLD}]) | Q(events__contains=[{'kind': OLD}])
            for row in model.objects.filter(held).values('pk', 'events'):
                _save(model.objects, row['pk'], row, {'events': _each(row['events'], 'kind', 'method')})


def _pending(Pending):
    for row in Pending.objects.filter(changes__contains={'kind': OLD}).values('pk', 'changes'):
        _save(Pending.objects, row['pk'], row, {'changes': _named(row['changes'], 'kind')})


def _definition(config):
    defaults = config.get('defaults')
    if not isinstance(defaults, dict):
        return config
    defaults = _named(defaults, 'method')
    if 'fields' in defaults:
        defaults['fields'] = _named(defaults['fields'], 'method')
    return {**config, 'defaults': defaults}


def _dashboard(config):
    cards = config.get('cards')
    if not isinstance(cards, dict):
        return config

    def chosen(node, name):
        """A card or a metric: what it filters and excludes by. A card is named for its model."""
        if not isinstance(node, dict):
            return node
        names = ('method', 'method__in', 'method__exact') if name == 'cash' else ()
        moved = {'filters': names, 'exclude': names or ('method__in',)}
        return {k: _named(v, *moved[k]) if k in moved else v for k, v in node.items()}

    def card(name, node):
        node = chosen(node, name)
        return ({**node, 'metrics': [chosen(m, name) for m in node['metrics']]}
                if isinstance(node, dict) and isinstance(node.get('metrics'), list) else node)
    return {**config, 'cards': {name: card(name, node) for name, node in cards.items()}}


def _settings(Setting):
    for row in Setting.objects.values('pk', 'purpose', 'parent_model', 'config').iterator():
        config = row['config']
        if isinstance(config, dict):
            if row['purpose'] != 'wc:model':
                config = _dashboard(config)
            elif row['parent_model'] == 'cash':
                config = _definition(config)
            _save(Setting.objects, row['pk'], row, {'config': config})


def _filter(field, spec):
    """One saved filter: {field: value}, or {name: {field, value}}. Only a filter on the method moves,
    also one that leaves rows out (exclude__method__icontains, a saved search's "does not contain")."""
    held = isinstance(spec, dict)
    if str((spec.get('field') if held else None) or field).removeprefix('exclude__').split('__')[0] != 'method':
        return spec
    return _named(spec, 'value') if held else _word(spec)


def _reports(Report):
    for row in Report.objects.filter(target_model='cash').values('pk', 'config'):
        config = dict(row['config']) if isinstance(row['config'], dict) else {}
        method = config['fields'].get('method') if isinstance(config.get('fields'), dict) else None
        if isinstance(method, dict) and 'options' in method:
            config['fields'] = {**config['fields'], 'method': {**method, 'options': one_card(method['options'])}}
        for part in ('filter', 'filters', 'request_filters'):
            if isinstance(config.get(part), dict):
                config[part] = {field: _filter(field, spec) for field, spec in config[part].items()}
        if isinstance(config.get('rules'), list):
            config['rules'] = [_filter('', rule) if isinstance(rule, dict) else rule for rule in config['rules']]
        if config:
            _save(Report.objects, row['pk'], row, {'config': config})


def forward(apps, schema_editor):
    _cash(apps.get_model('transactions', 'Cash'))
    _events(apps)
    _pending(apps.get_model('core', 'Pending'))
    _settings(apps.get_model('core', 'Setting'))
    _reports(apps.get_model('core', 'Report'))


class Migration(migrations.Migration):

    dependencies = [('transactions', '0080_cash_lists_what_the_program_writes')]

    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
