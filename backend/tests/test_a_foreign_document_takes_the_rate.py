"""A document made in another currency takes the company's rate; after that only a person changes it (Bill, Q805)."""
import pytest

from apps.accounts.services.exchange_rates import set_rate
from apps.core.models import Setting
from apps.core.services.door import Actor
from apps.core.services.save import save_record
from apps.orgs.models import Customer
from apps.transactions.models import Order

pytestmark = pytest.mark.django_db


@pytest.fixture
def pierre():
    profile = Setting.objects.get(purpose='wc:company_profile')
    profile.config = {**profile.config, 'exchange_rates': {'base_currency': 'USD', 'rates': {'EUR': {'rate': 0.92}}}}
    profile.save()
    return _customer('Pierre', 'EUR')


def _customer(name, currency=None):
    config = {'defaults': {'formatting': {'currency': currency}}} if currency else {}
    return Customer.objects.create(company=name, config=config)


def _save(data, model='order'):
    out = save_record(Actor.system(), data, model_key=model)
    out.obj.refresh_from_db()
    return out


def _rate(doc):
    return doc.finance.get('exchange_rate'), doc.finance.get('exchange_currency') or ''


def test_it_is_taken_once_and_a_person_changes_it(pierre):
    made = _save({'customer': pierre.pk})
    assert _rate(made.obj) == (0.92, 'EUR') and made.obj.finance['dt_exchange']
    assert any('0.92 EUR' in m for m in made.messages)
    set_rate('EUR', 0.80)
    assert _rate(_save({'id': made.obj.pk, 'comments': {'public': 'x'}}).obj) == (0.92, 'EUR')
    typed = _save({'id': made.obj.pk, 'finance': {**made.obj.finance, 'exchange_rate': 0.9}}).obj
    assert _rate(typed) == (0.9, 'EUR') and not typed.finance.get('dt_exchange')


def test_a_new_record_takes_the_days_rate_and_a_typed_one_goes_with_it(pierre):
    order = _save({'customer': pierre.pk}).obj
    set_rate('EUR', 0.80)
    copied = _save({'customer': pierre.pk, 'finance': dict(order.finance)}, 'invoice').obj
    assert _rate(copied) == (0.80, 'EUR')
    agreed = _save({'customer': pierre.pk, 'finance': {'exchange_rate': 0.95, 'exchange_currency': 'EUR'}}, 'invoice').obj
    assert _rate(agreed) == (0.95, 'EUR')


def test_home_currency_no_rate_and_a_change_of_customer(pierre):
    home = _customer('Ann')
    assert _rate(_save({'customer': home.pk}).obj) == (None, '')
    order = _save({'customer': pierre.pk}).obj
    assert _rate(_save({'id': order.pk, 'customer': home.pk}).obj) == (None, '')
    yen = _save({'customer': _customer('Kenji', 'JPY').pk})
    assert _rate(yen.obj) == (None, 'JPY')
    assert any('No exchange rate for JPY' in m for m in yen.messages)
    assert not Order.objects.get(pk=yen.obj.pk).finance.get('exchange_rate')
