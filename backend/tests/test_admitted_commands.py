"""A command that admits a caller past the role gate still finds its record through what that caller sees,
unless its registration says why it may not (L9-005)."""
import pytest

from apps.core.models import Setting
from apps.core.services import access
from apps.core.services.door import Actor, Refused
from apps.core.services.verbs import COMMANDS, command_spec, run_command
from apps.transactions.models import OrderLine
from tests.test_time_billing import hours_order  # noqa: F401
from tests.test_time_entry import new_york, steve, task  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def role_block():
    """Change a role's block for a model, for one test."""
    def change(model_key, role, **block):
        setting = Setting.objects.get(purpose='wc:model', parent_model=model_key)
        roles = setting.config['access']['roles']
        roles[role] = {**(roles.get(role) or {}), **block}
        setting.save()
        access.clear_cache()
    yield change
    access.clear_cache()


def test_the_commands_that_reach_a_record_unseen_are_these_and_say_why():
    unseen = {pair for pair, spec in COMMANDS.items() if spec['unseen']}
    assert unseen == {('document', 'clear'), ('document', 'reject'), ('bundle', 'approve'), ('bundle', 'import')}
    with pytest.raises(ValueError):
        command_spec('order', lambda ctx: None, unseen='no admit, so nothing to waive')


def test_every_other_admitted_command_answers_404_for_a_record_not_seen(steve, monkeypatch):
    """Asked of the registry, so the next command with admit is held too. The base never runs."""
    from apps.core.services import record_serialize
    real = record_serialize.visible_queryset
    monkeypatch.setattr(record_serialize, 'visible_queryset',
                        lambda key, *, actor: (real(key, actor=actor)[0], real(key, actor=actor)[1].none()))
    asked = []
    for (model, verb), spec in sorted(COMMANDS.items()):
        if not spec['admit'] or spec['unseen'] or not spec['needs_record']:
            continue
        ran = []
        monkeypatch.setitem(COMMANDS, (model, verb), {**spec, 'admit': lambda actor: True, 'roles': None,
                                                      'base': lambda ctx: ran.append(1)})
        with pytest.raises(Refused) as caught:
            run_command(Actor(user=steve), verb, model, 1, {})
        assert (caught.value.status, ran) == (404, []), f'{model}~{verb}'
        asked.append((model, verb))
    assert ('order', 'time_line') in asked and len(asked) >= 9


def test_hours_are_not_sent_to_an_order_outside_the_roles_scope(steve, hours_order, role_block):
    role_block('order', steve.role, scope={'id': -1})
    item = hours_order.lines.get().item_fk_id
    lines = OrderLine.objects.filter(order=hours_order).count()
    with pytest.raises(Refused) as caught:
        run_command(Actor(user=steve), 'time_line', 'order', hours_order.pk, {'item': item})
    assert caught.value.status == 404
    assert OrderLine.objects.filter(order=hours_order).count() == lines
