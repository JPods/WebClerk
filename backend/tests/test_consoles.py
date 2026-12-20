"""The flight simulator's consoles are Settings (readme 100; Bill 2026-11-05: wire the steps in),
and so is the defaults console (readme 106; kind 'defaults', beside the simulations)."""
import pytest
from django.core.management import CommandError, call_command

from apps.core.consoles import CONSOLES, EXERCISES, SCENARIOS, console_settings
from apps.core.models import Setting

pytestmark = pytest.mark.django_db


def _rates():
    """The inventory and cash scripts read the company's tax jurisdiction and carrier."""
    call_command('seed_shipping_service', verbosity=0)
    call_command('seed_tax_jurisdictions', verbosity=0)


def test_every_console_seeds_once_with_its_steps(chart_of_accounts):
    _rates()
    call_command('seed_consoles', verbosity=0)
    rows = {s.ida: s for s in Setting.objects.filter(purpose='wc:console')}
    assert sorted(rows) == sorted([c['id'] for c in CONSOLES] + [e['id'] for e in EXERCISES] + ['defaults'])
    assert [rows[c['id']].config['sequence'] for c in CONSOLES] == list(range(1, len(CONSOLES) + 1))
    assert rows['defaults'].config['kind'] == 'defaults' and 'steps' not in rows['defaults'].config
    assert all(rows[c['id']].config['kind'] == 'sim' for c in CONSOLES)
    for sim_id in SCENARIOS:
        steps = rows[sim_id].config['steps']
        assert steps and all({'step', 'title', 'instruction'} <= set(s) for s in steps), sim_id
    assert rows['gl-audit'].config['steps'] == []      # no scenario yet: the description only
    call_command('seed_consoles', verbosity=0)         # a second run keeps the company's edits
    assert Setting.objects.filter(purpose='wc:console').count() == len(CONSOLES) + len(EXERCISES) + 1


def test_one_named_lesson_is_rewritten_and_an_edited_one_beside_it_stays(chart_of_accounts):
    _rates()
    call_command('seed_consoles', verbosity=0)
    consoles = Setting.objects.filter(purpose='wc:console')
    for ida in ('week-to-accounting', 'first-sale'):
        one = consoles.get(ida=ida)
        Setting.objects.filter(pk=one.pk).update(config={**one.config, 'steps': [{'step': 1, 'title': 'Ours'}]})
    call_command('seed_consoles', force=True, only='week-to-accounting', verbosity=0)
    last = consoles.get(ida='week-to-accounting').config['steps'][-1]
    assert '"Close the books, send to accounting"' in last['instruction'] and 'month' not in last['instruction']
    assert consoles.get(ida='first-sale').config['steps'] == [{'step': 1, 'title': 'Ours'}]
    with pytest.raises(CommandError, match='No console is named nope'):
        call_command('seed_consoles', force=True, only='nope', verbosity=0)


def test_the_shipped_set_is_what_the_console_reads(chart_of_accounts):
    _rates()
    payloads = console_settings()
    first = next(p for p in payloads if p['ida'] == 'first-customer')
    assert first['config']['first_model'] == 'contact' and first['config']['needs_item'] is False
    assert first['config']['steps'][0]['title'] == 'Create a Contact'


def test_the_defaults_walk_sits_between_first_sale_and_inventory():
    """Bill, 2026-11-08: the d30338b walk is a lesson in the new-user sequence — after first-sale,
    before inventory; its ida is not 'defaults' (the defaults console's)."""
    ids = [c['id'] for c in CONSOLES]
    assert ids.index('first-sale') + 1 == ids.index('defaults-walk') == ids.index('inventory') - 1
    assert 'defaults' not in ids
    assert SCENARIOS['first-sale']()['next_sim'] == 'defaults-walk'
    walk = SCENARIOS['defaults-walk']()
    assert walk['prerequisite'] == 'first-sale' and walk['next_sim'] == 'inventory'
    assert [s['step'] for s in walk['steps']] == list(range(1, 8))
    assert [s['model'] for s in walk['steps']] == ['customer', 'quote', 'quote', 'invoice', 'purchase', 'setting', 'invoice']
    assert walk['steps'][2]['expected_fields']['price_level'] == 'wholesale'
    assert 'never automatic' in walk['steps'][6]['explanation']
    assert walk['steps'][6]['exit_point']['name']
    labels = [c['label'] for c in CONSOLES]
    assert labels[ids.index('defaults-walk')].startswith('4. ') and labels[ids.index('inventory')].startswith('5. ')


def test_send_the_week_to_accounting_walks_five_screens_and_ends():
    """Bill, 2026-11-27: users journalize at least weekly; the lesson posts the demo's latest week."""
    from apps.core.consoles import WEEK_FROM, WEEK_TO
    ids = [c['id'] for c in CONSOLES]
    assert ids[-1] == 'week-to-accounting'             # appended: a plain seed keeps the others' sequences
    scenario = SCENARIOS['week-to-accounting']()
    steps = scenario['steps']
    assert [s['step'] for s in steps] == [1, 2, 3, 4, 5]
    assert WEEK_FROM in steps[0]['instruction'] and WEEK_TO in steps[0]['instruction']
    assert 'exit_point' in steps[-1] and not any('exit_point' in s for s in steps[:-1])
    assert {s['model'] for s in steps} == {'invoice', 'cash', 'receipt', 'gl_journal'}
