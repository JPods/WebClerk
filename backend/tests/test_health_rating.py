"""The health rating reads what each model has (L7b-102), and every active record is rated (L7b-002).
Bill, Q630: it is corrected and confirmed before it is shown."""
import time
from types import SimpleNamespace

import pytest
from django.apps import apps

from apps.ai_assistant.services import health_scorer
from apps.ai_assistant.services.health_scorer import DEFAULT_RULES, SCORING_RULES, HealthScorer, rules_for
from apps.core.models import Contact, Log
from apps.orgs.models import Customer, OrgBase, Vendor
from apps.products.models.item import default_cost, default_price
from common.models import BaseModel


def _rated_models():
    return [m for m in apps.get_models() if issubclass(m, BaseModel) and hasattr(m, 'health_rating')]


def test_every_rule_names_something_its_model_has():
    models = {m.__name__.lower(): m for m in _rated_models()}
    assert set(SCORING_RULES) <= set(models)
    for name, model in models.items():
        rules = rules_for(model)
        assert rules == SCORING_RULES.get(name, rules) and rules
    keys = {'price': default_price(), 'cost': default_cost()}
    for check, _points, _says in SCORING_RULES['item']:
        field, _, leaf = check.removeprefix('json_key:').partition('.')
        assert field not in keys or leaf in keys[field], check


def test_a_rule_that_names_a_missing_field_stops_the_run(monkeypatch):
    monkeypatch.setitem(SCORING_RULES, 'contact', [('field:nickname', 10, 'Has nickname')])
    with pytest.raises(ValueError, match='field:nickname'):
        HealthScorer().score_model('contact', apply=True)


def test_a_complete_contact_can_reach_a_hundred_points():
    contact = Contact(name_first='Ann', name_last='Oak', dt_modified=int(time.time() * 1000),
                      refs={'keywords': ['oak'], 'links': {'order': [1]}},
                      metadata={'history': {'verified': {'dt': 1}}})
    rules = [r for r in rules_for(Contact) if not r[0].startswith('related:')]     # rows need a database
    assert HealthScorer().score_record(contact, rules)['score'] == 100
    contact.dt_modified = 1
    assert HealthScorer().score_record(contact, rules)['score'] < 100
    assert any(r in DEFAULT_RULES for r in rules_for(OrgBase))


@pytest.mark.django_db
def test_an_org_keeps_the_rating_of_its_own_rules_and_the_run_is_logged(monkeypatch):
    customer = Customer.objects.create(company='Oak Co', terms='N30')
    vendor = Vendor.objects.create(company='Elm Co')
    before = Customer.objects.get(pk=customer.pk)
    monkeypatch.setattr(health_scorer, 'apps', SimpleNamespace(get_models=lambda: [Customer, Vendor, OrgBase]))
    result = HealthScorer().score_all(apply=True)
    assert result['total_processed'] == OrgBase.objects.filter(is_active=True).count()
    for row in (Customer.objects.get(pk=customer.pk), Vendor.objects.get(pk=vendor.pk)):
        assert row.health_rating == HealthScorer().score_record(row)['score'] > 0
    after = Customer.objects.get(pk=customer.pk)
    assert (after.version, after.dt_modified) == (before.version, before.dt_modified)
    logged = Log.objects.filter(purpose='alice', action='health_check').latest('id')
    assert logged.config['details']['processed'] == result['total_processed']


@pytest.mark.django_db
def test_a_record_past_the_first_five_hundred_is_rated():
    Contact.objects.bulk_create([Contact(email=f'n{n}@example.test', name_first='N') for n in range(505)])
    last = Contact.objects.order_by('pk').last()
    HealthScorer().score_model('contact', apply=True)
    assert Contact.objects.get(pk=last.pk).health_rating > 0
