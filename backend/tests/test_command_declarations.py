"""Every command says what its answer holds and what it changes (review F4).

The door shows a caller only what a command's registration declares, and refuses, before the
command runs, a caller who may not change what it writes. So a registration that is wrong is a
leak or a hole, and this walks all of them. What a command really answers and writes is checked
where it runs: the door undoes a command whose answer has an undeclared key
(verbs._declared), and tests/command_writes.py fails any test in which a command writes a model
it did not declare.
"""
import pytest

from apps.core.services import verbs
from apps.core.services.door import resolve_model
from apps.core.services.field_leaves import model_leaves
from apps.core.services.field_projection import shown_leaf, undeclared_in
from apps.core.services.verbs import Holds, command_spec

pytestmark = pytest.mark.django_db

COMMANDS = sorted(verbs.COMMANDS)


def _is_leaf(model_key: str, leaf: str) -> bool:
    leaves = model_leaves(model_key)['leaves']
    return any(known == leaf or known.startswith(leaf + '.') or leaf.startswith(known + '.') for known in leaves)


def _parts(spec):
    return [*spec['answer'].nested(), *spec['refused'].nested()]


def test_there_are_commands_to_walk():
    assert len(COMMANDS) > 250 and len({verb for _model, verb in COMMANDS}) > 70


@pytest.mark.parametrize('model_key,verb', COMMANDS, ids=[f'{m}~{v}' for m, v in COMMANDS])
def test_a_command_declares_real_models_and_real_leaves(model_key, verb):
    spec = verbs.COMMANDS[(model_key, verb)]
    for part in _parts(spec):
        resolve_model(part.model)
        for key, leaf in part.shows.items():
            of, name = shown_leaf(part.model, leaf)
            assert _is_leaf(of, name), f'{model_key}~{verb}: {key!r} shows {leaf!r}, which is no leaf of {of}'
        for key, other in part.names.items():
            resolve_model(other)
        once = [*part.says, *part.tells, *part.shows, *part.holds]
        assert len(once) == len(set(once)), f'{model_key}~{verb}: a key is declared twice in {part.model}'
    for other in (*spec['writes'], *spec['makes'], *spec['posts']):
        if '.' in other:
            from django.apps import apps
            apps.get_model(other)           # a table with no registry key, named as Django names it
        else:
            resolve_model(other)
    named = [*spec['writes'], *spec['makes'], *spec['posts']]
    assert len(named) == len(set(named)), f'{model_key}~{verb}: a model is declared twice in writes, makes, posts'
    assert model_key not in spec['writes'], f'{model_key}~{verb}: its own model needs no declaring'


def test_an_answer_with_an_undeclared_key_is_found():
    part = command_spec('order', lambda ctx: {}, says=('count',), shows={'margin': 'totals.margin'},
                        holds={'rows': Holds('cash', by='cash_id', says=('state',))})['answer']
    assert undeclared_in(part, {'id': 1, 'count': 2, 'margin': 3, 'rows': [{'cash_id': 4, 'state': 'moved'}]}) == []
    assert undeclared_in(part, {'count': 2, 'someone': 'a name'}) == ['someone']
    assert undeclared_in(part, {'rows': [{'cash_id': 4, 'person': 'a name'}]}) == ['rows.person']
    assert undeclared_in(part, {'count': {'a': 'row'}}) == ['count: a word that is not a plain value']


def test_the_door_undoes_a_command_whose_answer_is_not_declared(monkeypatch):
    from apps.core.services.door import Actor
    from apps.products.models import Item
    item = Item.objects.create(name='Declared', ida='DECL-1')

    def base(ctx):
        Item.objects.filter(pk=ctx.obj.pk).update(name='Changed')
        return {'checked': True, 'cost_of_it': 12}
    monkeypatch.setitem(verbs.COMMANDS, ('item', 'recalc'), command_spec('item', base, says=('checked',)))

    with pytest.raises(verbs.UndeclaredAnswer, match='cost_of_it'):
        verbs.run_command(Actor.system(source='test'), 'recalc', 'item', item.pk, {})

    item.refresh_from_db()
    assert item.name == 'Declared'


def test_a_test_is_failed_when_a_command_writes_a_model_it_did_not_declare():
    from tests import command_writes
    spec = command_spec('item', lambda ctx: {}, posts=('serial',))
    assert 'products.serial' in command_writes.may_write('item', spec)
    assert 'transactions.cash' not in command_writes.may_write('item', spec)
    assert {'transactions.order', 'transactions.orderline'} <= command_writes.may_write('order_line', spec)
    assert 'orgs.orgbase' in command_writes.may_write('item', command_spec('item', lambda ctx: {}, posts=('customer',)))
