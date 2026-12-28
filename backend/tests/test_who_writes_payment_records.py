"""Q822 (Bill, 2026-12-28): "production and warehouse, read only"; "accounting, sales and support read and write payment
records". The shipped lists say so, all alike; an installed list is brought into line; every door on Cash holds to it."""
import copy
import importlib
import json
from decimal import Decimal
from pathlib import Path

import pytest
from django.apps import apps as django_apps

from apps.core.models import Contact, Setting
from apps.core.services import access, definition
from apps.core.services.door import Actor, Refused
from apps.core.services.save import may_edit, save_record
from apps.core.services.verbs import COMMANDS, run_command
from apps.transactions.models import Cash, Order
from tests.test_cash_commands import _payservice_cash, gateway, invoice  # noqa: F401
from tests.test_migrations_on_a_used_database import _migrate
from tests.utils import sign_in

BACKEND = Path(__file__).resolve().parents[1]
SHIPPED = {name: BACKEND / name for name in ('init-bundle.json', 'demo-bundle.json', 'settings-bundle.json')}
SHIPPED['the settings-bundle.json of the repository'] = BACKEND.parent / 'settings-bundle.json'
READERS, WRITERS = ('production', 'warehouse'), ('accounting', 'sales', 'support')
MIGRATION = '0087_production_and_warehouse_read_cash'


def _shipped_access(path) -> dict:
    [found] = [s for s in json.loads(path.read_text())['settings'] if s.get('purpose') == 'wc:model' and s.get('parent_model') == 'cash']
    return found['config']['access']


# ── the shipped lists ─────────────────────────────────────────────────

@pytest.mark.django_db
def test_every_shipped_list_says_the_same_of_cash():
    """The seed (access.default_access) and the four bundles: one that is changed alone fails here."""
    def said(held):
        return {role: {'edit_scope': {}, **block, 'view': sorted(block['view']), 'edit': sorted(block['edit'])}
                for role, block in held['roles'].items()}
    seed = said(access.default_access('cash'))
    for name, path in SHIPPED.items():
        held = _shipped_access(path)
        assert said(held) == seed, name
        assert not access.validate_access('cash', held), name
    for role in WRITERS:
        assert seed[role]['edit'] == ['@all'] and seed[role]['create'] and not seed[role]['delete']
    for role in READERS:
        assert seed[role]['view'] == ['@all'] and seed[role]['edit'] == [] and not seed[role]['create']


# ── an installed list ─────────────────────────────────────────────────

@pytest.fixture
def installed(db):
    """The Cash definition of an installation: every employee role edits every Cash (core 0080)."""
    setting = Setting.objects.filter(purpose='wc:model', parent_model='cash').first()
    if setting is None:
        setting = Setting.authorized_create(purpose='wc:model', parent_model='cash', name='cash', config={})
    Setting.objects.filter(pk=setting.pk).update(config={'access': access.default_access('cash')})
    importlib.import_module('apps.core.migrations.0080_employee_roles_do_their_job').forward(django_apps, None)
    definition.clear()
    yield setting
    definition.clear()


def _roles(setting):
    return Setting.objects.values_list('config', flat=True).get(pk=setting.pk)['access']['roles']


def test_0087_makes_production_and_warehouse_readers_and_touches_nothing_else(installed, capsys):
    before = Setting.objects.values_list('config', flat=True).get(pk=installed.pk)
    assert before['access']['roles']['warehouse']['edit'] == ['@all']
    _migrate('transactions', MIGRATION)
    assert 'production and warehouse now read payment records only' in capsys.readouterr().out
    after = Setting.objects.values_list('config', flat=True).get(pk=installed.pk)
    expected = copy.deepcopy(before)
    expected['access']['roles'].update({r: access.cash_blocks()[r] for r in READERS})
    assert after == expected
    _migrate('transactions', MIGRATION)
    assert capsys.readouterr().out == '' and Setting.objects.values_list('config', flat=True).get(pk=installed.pk) == after


@pytest.mark.parametrize('role, own', [
    ('warehouse', {'edit': ['status']}), ('warehouse', {'create': False}), ('production', {'scope': {'status': 'zz'}}),
    ('sales', {'edit': [], 'create': False}), ('support', None)])
def test_0087_leaves_a_list_the_company_changed_and_names_it(installed, capsys, role, own):
    config = Setting.objects.values_list('config', flat=True).get(pk=installed.pk)
    if own is None:
        del config['access']['roles'][role]
    else:
        config['access']['roles'][role].update(own)
    Setting.objects.filter(pk=installed.pk).update(config=config)
    _migrate('transactions', MIGRATION)
    said = capsys.readouterr().out
    assert f'left as this company has it: {role}.' in said
    after = _roles(installed)
    assert after.get(role) == config['access']['roles'].get(role)
    assert all(after[r]['edit'] == [] for r in READERS if r != role)


# ── the doors ─────────────────────────────────────────────────────────

@pytest.fixture
def ruled(installed):
    _migrate('transactions', MIGRATION)
    definition.clear()


def _login(role):
    return Contact.objects.create(email=f'zz-{role}@wc.test', role=role)


def _actor(role):
    return Actor(user=_login(role), kind='user')


def _seen(record):
    type(record).objects.filter(pk=record.pk).update(security_level=access.NEW_RECORD_LEVEL)
    return record


def _check(invoice):  # noqa: F811
    return _seen(Cash.objects.create(customer_id=invoice.customer_id, amount=Decimal('10'), method='check', status='complete',
                                     purpose='payment'))


def _documents(invoice):  # noqa: F811
    return {'cash': _check(invoice), 'invoice': _seen(invoice),
            'order': _seen(Order.objects.create(customer_id=invoice.customer_id, status='open'))}


@pytest.mark.parametrize('role', READERS)
def test_a_reader_is_refused_every_command_on_cash_and_told_whom_to_ask(ruled, invoice, role):  # noqa: F811
    # Every command that works on a Cash or writes one. receive is the card processor's own webhook.
    commands = sorted((m, v) for (m, v), spec in COMMANDS.items()
                      if (m == 'cash' or 'cash' in (spec.get('writes') or ()) or v in ('applied', 'unapply')) and v != 'receive')
    assert {('invoice', 'add_cash'), ('order', 'add_cash'), ('receipt', 'add_cash'), ('invoice', 'apply_balance'),
            ('receipt', 'apply_balance'), ('cash', 'unapply'), ('cash', 'hold'), ('cash', 'release')} <= set(commands)
    actor, on = _actor(role), _documents(invoice)
    for model, command in commands:
        with pytest.raises(Refused) as refused:           # a receipt's is refused before the receipt is looked for
            run_command(actor, command, model, on[model].pk if model in on else 1,
                        {'cash_id': on['cash'].pk, 'amount': '5', 'write_off_rest': True})
        assert refused.value.status == 403 and 'Ask someone' in refused.value.message, (model, command, refused.value.message)
    assert Cash.objects.count() == 1


@pytest.mark.parametrize('role', READERS)
def test_a_reader_reads_cash_and_neither_makes_changes_nor_deletes_it(ruled, client, invoice, role):  # noqa: F811
    cash = _check(invoice)
    sign_in(client, _login(role))
    read = client.get(f'/wcapi/cash/{cash.pk}/').json()['data']
    assert read['record']['id'] == cash.pk and read['may_edit'] is False
    made = client.post('/wcapi/cash/', {}, content_type='application/json')
    assert made.status_code == 403 and 'Ask someone whose role does' in made.json()['message'], made.content
    client.put(f'/wcapi/cash/{cash.pk}/', {'amount': 7, 'status': 'canceled'}, content_type='application/json')
    assert client.delete(f'/wcapi/cash/{cash.pk}/').status_code == 403
    for action in ('apply_cash_to_invoice', 'apply_cash_to_receipt', 'apply_pending_cash_entries', 'transfer_credit'):
        moved = client.post('/wcapi/_manage/', {'action': action, 'params': {}}, content_type='application/json')
        assert moved.status_code == 403 and 'it is for admin, accounting' in moved.json()['message'], moved.content
    cash.refresh_from_db()
    assert (cash.amount, cash.status) == (Decimal('10'), 'complete') and Cash.objects.count() == 1


@pytest.mark.parametrize('role', WRITERS)
def test_a_writer_records_a_payment_and_a_deposit(ruled, invoice, role):  # noqa: F811
    actor, on = _actor(role), _documents(invoice)
    assert may_edit(actor, on['cash'], 'cash')
    save_record(actor, {'model_name': 'cash', 'id': on['cash'].pk, 'reference_number': 'zz-7'})
    on['cash'].refresh_from_db()
    assert on['cash'].reference_number == 'zz-7'
    run_command(actor, 'add_cash', 'invoice', invoice.pk, {'amount': '40', 'method': 'check', 'write_off_rest': True})
    run_command(actor, 'add_cash', 'order', on['order'].pk, {'amount': '5', 'method': 'check'})
    assert Cash.objects.count() == 4


def test_support_writes_payment_records_and_neither_charges_nor_refunds_a_card(ruled, invoice, gateway):  # noqa: F811
    support, cash = _actor('support'), _seen(_payservice_cash(invoice))
    for command in ('charge_preview', 'pay', 'refund_preview', 'refund', 'settle_refund', 'settle_charge'):
        with pytest.raises(Refused) as refused:
            run_command(support, command, 'cash', cash.pk, {})
        assert refused.value.code == 'command_not_permitted'
    assert gateway.refunds == []
