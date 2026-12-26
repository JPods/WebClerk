"""conform_envelopes moves what has a home before it drops the rest: the shipped demo's own cases."""
import pytest
from django.core.management import call_command

from apps.core.models.report import Report
from apps.core.services.save_envelope import validate_envelope
from apps.orgs.models import Customer
from apps.transactions.models import Order

pytestmark = pytest.mark.django_db


def _raw(obj, **values):
    type(obj).objects.filter(pk=obj.pk).update(**values)
    return obj.pk


def test_an_orgs_loose_ship_via_becomes_its_default_and_never_replaces_one():
    loose = _raw(Customer.objects.create(company='Loose'), config={'ship_via': 'USPS'})
    both = _raw(Customer.objects.create(company='Both'),
                config={'ship_via': 'USPS', 'defaults': {'fields': {'ship_via': 'fedex', 'priority': 'high'}}})
    call_command('conform_envelopes', model=['customer'], apply=True)
    assert Customer.objects.get(pk=loose).config['defaults']['fields'] == {'ship_via': 'usps'}
    kept = Customer.objects.get(pk=both)
    assert kept.config['defaults']['fields'] == {'ship_via': 'fedex', 'priority': 'high'} and 'ship_via' not in kept.config
    assert not validate_envelope(kept, 'customer')


def test_a_reports_confirm_message_is_its_confirm():
    pk = _raw(Report.objects.create(name='Split', target_model='order'),
              config={'confirm_message': 'Split this order?', 'function_path': 'gone'})
    call_command('conform_envelopes', model=['report'], apply=True)
    assert Report.objects.get(pk=pk).config == {'confirm': 'Split this order?'}


def test_a_nested_user_field_goes_alone():
    order = Order.objects.create(status='planned')
    prefs = {**(order.prefs or {}), 'userdefined': {'customer_config': {}, 'gate': 'B4'}}
    pk = _raw(order, prefs=prefs)
    call_command('conform_envelopes', model=['order'], apply=True)
    assert Order.objects.get(pk=pk).prefs['userdefined'] == {'gate': 'B4'}
