"""Q813 (Bill, 2026-12-28: "accounting and admin both; sales may charge but not refund", then "support cards also"):
the card commands name their roles, whatever a role's access to Cash lets it edit."""
import importlib
from decimal import Decimal

import pytest
from django.apps import apps as django_apps

from apps.core.services import access, definition
from apps.core.services.door import Actor, Refused
from apps.core.services.verbs import run_command
from apps.transactions.models import Cash
from tests.test_cash_commands import _balance, _payservice_cash, gateway, invoice  # noqa: F401

pytestmark = pytest.mark.django_db
CHARGE, REFUND = ('charge_preview', 'pay'), ('refund_preview', 'refund', 'settle_refund', 'settle_charge')
MAY = {**{role: {*CHARGE, *REFUND} for role in ('superuser', 'admin', 'accounting')},
       'sales': {*CHARGE}, 'support': {*CHARGE}, 'customer': {*CHARGE}, 'buyer': {*CHARGE}}


@pytest.fixture(autouse=True)
def employees_edit_cash():
    """The access an installation has: every employee role edits every Cash (core 0080)."""
    importlib.import_module('apps.core.migrations.0080_employee_roles_do_their_job').forward(django_apps, None)
    definition.clear()
    yield
    definition.clear()


def _actor(role):
    user = django_apps.get_model('core', 'Contact').objects.create(
        email=f'zz-{role}@wc.test', role=role, is_superuser=role == 'superuser')
    return Actor(user=user, kind='user')


def _seen(record):
    type(record).objects.filter(pk=record.pk).update(security_level=access.NEW_RECORD_LEVEL)
    return record


@pytest.mark.parametrize('role', access.ROLES)
def test_the_commands_are_open_to_their_roles_only(role, invoice):  # noqa: F811
    actor, cash, admitted = _actor(role), _seen(_payservice_cash(invoice)), set()
    for command in (*CHARGE, *REFUND):
        with pytest.raises(Refused) as refused:            # nothing is charged here, so each has something to refuse
            run_command(actor, command, 'cash', cash.pk, {})
        if refused.value.code != 'command_not_permitted':
            admitted.add(command)
    assert admitted == MAY.get(role, set())


@pytest.mark.parametrize('role', ['sales', 'support'])
def test_sales_or_support_charges_a_card_and_accounting_refunds_it(role, invoice, gateway, django_capture_on_commit_callbacks):  # noqa: F811
    charger, accounting, cash = _actor(role), _actor('accounting'), _seen(_payservice_cash(invoice))
    _seen(invoice)
    with django_capture_on_commit_callbacks(execute=True):
        run_command(charger, 'pay', 'cash', cash.pk, {'payment_method_token': 'pm-1', 'amount': '100.00'})
    assert _balance(invoice) == Decimal('0')
    with pytest.raises(Refused, match='done by these roles: admin, accounting') as refused:
        run_command(charger, 'refund', 'cash', cash.pk, {})
    assert refused.value.status == 403 and gateway.refunds == []
    with django_capture_on_commit_callbacks(execute=True):
        run_command(accounting, 'refund', 'cash', cash.pk, {})
    assert _balance(invoice) == Decimal('100')
