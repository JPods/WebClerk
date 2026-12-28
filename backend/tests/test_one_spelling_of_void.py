"""An invoice that no longer stands is void on every list and in every check (L2a-002)."""
from io import StringIO

import pytest
from django.core.management import call_command

from apps.core.services.door import Actor, Refused
from apps.core.services.verbs import run_command
from apps.support.services import campaigns
from apps.transactions.management.commands import settle_document_statuses
from apps.transactions.models import Invoice, Order
from apps.transactions.services import recalc_commands
from apps.transactions.services.validate_status import GONE, TERMINAL

pytestmark = pytest.mark.django_db


def test_one_list():
    assert {recalc_commands.GONE, campaigns.GONE, settle_document_statuses.GONE} == {GONE} and 'void' in TERMINAL


@pytest.mark.parametrize('status', GONE)
def test_an_order_closes_when_its_invoice_no_longer_stands(status):
    order = Order.objects.create()
    invoice = Invoice.objects.create(parent_model='order', parent_id=order.pk)
    with pytest.raises(Refused) as refused:
        run_command(Actor.system(), 'close', 'order', order.pk, {'status': 'canceled', 'reason': 'not wanted'})
    assert refused.value.code == 'order_has_invoices'
    Invoice.objects.filter(pk=invoice.pk).update(status=status)
    run_command(Actor.system(), 'close', 'order', order.pk, {'status': 'canceled', 'reason': 'not wanted'})
    order.refresh_from_db()
    assert order.status == 'canceled'


def test_a_void_document_is_done():
    invoice = Invoice.objects.create()
    invoice.status = 'void'
    invoice.save()
    assert invoice.dt_completed


def test_the_migration_gives_an_old_record_the_one_spelling():
    from importlib import import_module

    from django.apps import apps
    old, dated = Invoice.objects.create(), Invoice.objects.create()
    Invoice.objects.filter(pk=old.pk).update(status='voided', dt_completed=5)
    Invoice.objects.filter(pk=dated.pk).update(status='void', dt_completed=0, dt_modified=9)
    move = import_module('apps.transactions.migrations.0088_void_is_one_word').void_is_one_word
    version = Invoice.objects.get(pk=old.pk).version
    for _ in range(2):
        move(apps, None)
        assert list(Invoice.objects.filter(pk__in=(old.pk, dated.pk)).order_by('pk').values_list('status', 'dt_completed')) == [
            ('void', 5), ('void', 9)]
    assert Invoice.objects.get(pk=old.pk).version == version + 1      # a form opened before is refused
