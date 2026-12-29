"""Deleting a Cash takes its money off what it paid, so a document locked by hand is unlocked first, as an unapply asks
(Bill, 2026-12-28, Q820; review of release/next-20261228, S3)."""
from decimal import Decimal

import pytest
from rest_framework.test import APIClient

from apps.core.services.verbs import run_command
from apps.transactions.models import Cash
from tests.test_a_hand_lock_holds_a_receipt import _document, boss  # noqa: F401
from tests.test_cash_commands import _balance
from tests.utils import sign_in

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]


@pytest.mark.parametrize('model', ['invoice', 'receipt'])
def test_a_cash_is_not_deleted_off_a_locked_document(boss, model):  # noqa: F811
    doc = _document(model)
    run_command(boss, 'add_cash', model, doc.pk, {'amount': '60', 'method': 'check'})
    cash, api = Cash.objects.get(), sign_in(APIClient(), boss.user)
    before = _balance(doc)
    assert before == Decimal('40')
    run_command(boss, 'lock', model, doc.pk, {'reason': 'x'})
    refused = api.delete(f'/wcapi/cash/{cash.pk}/')
    assert refused.status_code == 409 and refused.json()['error']['code'] == 'document_locked', refused.content
    assert 'unlock it first' in refused.json()['message']
    assert Cash.objects.filter(pk=cash.pk).exists() and _balance(doc) == before

    run_command(boss, 'unlock', model, doc.pk, {'reason': 'x'})
    assert api.delete(f'/wcapi/cash/{cash.pk}/').status_code == 200
    assert _balance(doc) == Decimal('100')


def test_a_cash_taken_back_off_first_is_deleted_whatever_the_lock(boss):  # noqa: F811
    """Nothing of it is on the locked invoice any more, so deleting it changes nothing there."""
    doc = _document('invoice')
    run_command(boss, 'add_cash', 'invoice', doc.pk, {'amount': '60', 'method': 'check'})
    cash = Cash.objects.get()
    [row] = run_command(boss, 'applied', 'cash', cash.pk, {})['applications']
    run_command(boss, 'unapply', 'cash', cash.pk, {'application': row['application'], 'reason': 'z'})
    run_command(boss, 'lock', 'invoice', doc.pk, {'reason': 'x'})
    assert sign_in(APIClient(), boss.user).delete(f'/wcapi/cash/{cash.pk}/').status_code == 200
    assert _balance(doc) == Decimal('100')
