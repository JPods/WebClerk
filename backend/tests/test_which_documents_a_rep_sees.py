"""A rep sees a quote, order or invoice when they are the rep on it OR on its customer (Q732, Bill
2026-12-26: "both"). One rule, the scope in access.REP_SCOPES, for the list, the record, what is related
to it, the dashboard's card and the printed report. Seeing one document opens nothing else: not the
customer, not the customer's other documents, not the document it came from nor one made from it. A rep
changes a quote or order when they are the rep on it (Q739, Bill 2026-12-26)."""
import importlib
import json

import pytest

from apps.core.models import Contact, Report, Setting
from apps.core.services import access
from apps.orgs.models import OrgBase
from apps.transactions.models import Invoice, Order, Quote
from tests.command_roles import login, shipped_access  # noqa: F401  the fixture
from tests.shipped_reports import BACKEND

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('shipped_access')]
MODELS = {'quote': Quote, 'order': Order, 'invoice': Invoice}
SEEN = {'security_level': 1}
TOTALS = {'total': 381.7, 'amount': 381.7, 'cost': 229.02, 'margin': 152.68, 'margin_pc': 40.0}


@pytest.fixture
def world():
    """A rep, a customer of theirs and one of another rep's."""
    mine = OrgBase.objects.create(org_type='rep', company='Rep Co', **SEEN)
    other = OrgBase.objects.create(org_type='rep', company='Other Rep', **SEEN)
    person, client = login('rep', rep=mine)
    return {'client': client, 'mine': mine.pk, 'other': other.pk,
            'my_customer': OrgBase.objects.create(org_type='customer', company='Mine Co', rep_id=mine.pk, **SEEN),
            'their_customer': OrgBase.objects.create(org_type='customer', company='Theirs Co', rep_id=other.pk, **SEEN)}


def _documents(world, model):
    """One document for each way a rep can be on it."""
    def made(customer, rep_id, **more):
        return MODELS[model].objects.create(customer_id=world[customer].pk, rep_id=rep_id, totals=TOTALS, **SEEN, **more)
    return {'on the document': made('their_customer', world['mine']),
            'on the customer': made('my_customer', None),
            'on the customer, another on the document': made('my_customer', world['other']),
            'on both': made('my_customer', world['mine']),
            'on neither': made('their_customer', world['other']),
            'on neither, none named': made('their_customer', None)}


def _listed(client, model, **params):
    answer = client.get(f'/wcapi/{model}/', {'limit': 100, **params})
    assert answer.status_code == 200, answer.content
    return {row['id'] for row in answer.json()['data']['results']}


def _record(client, model, pk):
    return (client.get(f'/wcapi/{model}/{pk}/').json().get('data') or {}).get('record')


@pytest.mark.parametrize('model', MODELS)
def test_the_list_the_record_and_the_card_go_by_the_one_rule(world, model):
    made, client = _documents(world, model), world['client']
    seen = {why: doc.pk for why, doc in made.items() if 'neither' not in why}
    assert len(seen) == 4
    assert _listed(client, model) == set(seen.values())
    assert {why for why, doc in made.items() if _record(client, model, doc.pk)} == set(seen)
    card = client.post('/wcapi/_manage/', {'action': 'dd_card_metrics', 'params': {'model': model, 'metrics': [
        {'agg': 'count', 'label': 'Count'}, {'agg': 'sum', 'field': 'totals.total', 'label': 'Value'}]}}, format='json')
    assert [m['value'] for m in card.json()['data']['metrics']] == [4, pytest.approx(4 * 381.7)]


@pytest.mark.parametrize('model', MODELS)
def test_cost_and_margin_are_shown_on_the_ones_they_see(world, model):
    """Q741, Bill 2026-12-26: "reps can see cost and margins"."""
    for why, doc in _documents(world, model).items():
        record = _record(world['client'], model, doc.pk)
        assert (record is None) == ('neither' in why), why
        if record is not None:
            assert (record['totals']['cost'], record['totals']['margin']) == (229.02, 152.68), why


def test_seeing_one_document_does_not_open_its_customer(world):
    client, theirs = world['client'], world['their_customer']
    contact = Contact.objects.create(email='buyer@theirs.example', customer_id=theirs.pk, **SEEN)
    order = _documents(world, 'order')['on the document']
    assert _record(client, 'order', order.pk)
    assert not _record(client, 'customer', theirs.pk) and not _record(client, 'contact', contact.pk)
    assert theirs.pk not in _listed(client, 'customer') and contact.pk not in _listed(client, 'contact')
    # Asked by the customer, the answer is still only the document they are on.
    assert _listed(client, 'order', customer_id=theirs.pk) == {order.pk}
    assert _listed(client, 'quote', customer_id=theirs.pk) == _listed(client, 'invoice', customer_id=theirs.pk) == set()


def test_what_is_related_is_shown_by_its_own_rep(world):
    client, theirs = world['client'], world['their_customer']
    quote = Quote.objects.create(customer_id=theirs.pk, rep_id=world['other'], totals=TOTALS, **SEEN)
    order = Order.objects.create(customer_id=theirs.pk, rep_id=world['mine'], parent_model='quote', parent_id=quote.pk, **SEEN)
    mine, _theirs = [Invoice.objects.create(customer_id=theirs.pk, rep_id=rep, parent_model='order', parent_id=order.pk, **SEEN)
                     for rep in (world['mine'], world['other'])]
    assert _listed(client, 'invoice', parent_model='order', parent_id=order.pk) == {mine.pk}
    assert not _record(client, 'quote', quote.pk)
    # The parent's value, served beside a document, is the parent's: shown to who sees the parent.
    source = Order.objects.create(customer_id=theirs.pk, rep_id=world['other'], totals=TOTALS, **SEEN)
    invoice = Invoice.objects.create(customer_id=theirs.pk, rep_id=world['mine'], parent_model='order', parent_id=source.pk, **SEEN)
    assert _record(client, 'invoice', invoice.pk).get('parent_summary') is None
    assert _record(login('sales')[1], 'invoice', invoice.pk)['parent_summary']['total'] == pytest.approx(381.7)


def test_the_report_prints_the_ones_they_see(world):
    report = Report.objects.create(ida='T-CONFIRM', name='Order Confirmation', target_model='order', is_active=True,
                                   config={'template': 'order_confirmation'}, **SEEN)
    for why, order in _documents(world, 'order').items():
        answer = world['client'].get('/wcapi/report/run/', {'report': report.name, 'model': 'order', 'id': order.pk})
        assert answer.status_code == (404 if 'neither' in why else 200), (why, answer.content[:300])


@pytest.mark.parametrize('model', ['quote', 'order'])
def test_a_rep_changes_the_ones_they_are_on(world, model):
    for why, doc in _documents(world, model).items():
        doc.refresh_from_db()
        answer = world['client'].put(f'/wcapi/{model}/{doc.pk}/', {'version': doc.version, 'attention': 'Ann'}, format='json')
        assert (answer.status_code == 200) == (why in ('on the document', 'on both')), (why, answer.content[:300])


@pytest.mark.parametrize('model', ['quote', 'order'])
def test_being_on_one_document_does_not_open_another_that_refers_to_it(world, model):
    """Q739: "Rep assigned to a document record does not give access to orders or quotes that reference
    that document, but are not assigned to the rep"."""
    client, theirs = world['client'], world['their_customer'].pk
    source = Quote.objects.create(customer_id=theirs, rep_id=world['mine'], **SEEN)
    made = {rep: MODELS[model].objects.create(customer_id=theirs, rep_id=rep, parent_model='quote', parent_id=source.pk,
                                              refs={'links': {'quote': [{'id': source.pk}]}}, **SEEN)
            for rep in (world['mine'], world['other'], None)}
    assert _record(client, 'quote', source.pk)
    for rep, doc in made.items():
        doc.refresh_from_db()
        answer = client.put(f'/wcapi/{model}/{doc.pk}/', {'version': doc.version, 'attention': 'Ann'}, format='json')
        assert (bool(_record(client, model, doc.pk)), answer.status_code == 200) == ((rep == world['mine'],) * 2), (rep, answer.content)
    assert _listed(client, model, parent_model='quote', parent_id=source.pk) == {made[world['mine']].pk}


@pytest.mark.parametrize('model', ['quote', 'order'])
def test_a_rep_gives_none_away_and_names_no_customer_of_another_rep(world, model):
    client, doc = world['client'], _documents(world, model)['on both']
    for change in ({'rep_id': world['other']}, {'rep_id': {'mode': 'delete'}}, {'customer_id': world['their_customer'].pk}):
        doc.refresh_from_db()
        answer = client.put(f'/wcapi/{model}/{doc.pk}/', {'version': doc.version, **change}, format='json')
        assert answer.status_code == 403 and answer.json()['error']['code'] == 'outside_scope', (change, answer.content)
    doc.refresh_from_db()
    assert (doc.rep_id, doc.customer_id) == (world['mine'], world['my_customer'].pk)
    count = MODELS[model].objects.count()
    answer = client.post(f'/wcapi/{model}/', {'customer_id': world['their_customer'].pk, 'lines': [
        {'item': {'description': 'x'}, 'quantity': {'active': 1}, 'price': {'unit': 5}}]}, format='json')
    assert answer.status_code in (400, 403) and MODELS[model].objects.count() == count, answer.content


def test_an_order_made_from_a_quote_they_are_on_keeps_its_customer(world):
    quote = Quote.objects.create(customer_id=world['their_customer'].pk, rep_id=world['mine'], status='released', terms='N30',
                                 finance={'sales_tax_rate': 0}, **SEEN)
    quote.lines.create(line_number=1, quantity={'active': 2, 'remaining': 2}, price={'unit': 50.0, 'precision': 2})
    answer = world['client'].post(f'/wcapi/quote/{quote.pk}/to_order/', {}, format='json')
    assert answer.status_code == 200, answer.content
    order = Order.objects.get(parent_model='quote', parent_id=quote.pk)
    assert (order.customer_id, order.rep_id) == (world['their_customer'].pk, world['mine'])


def test_the_migration_widens_the_shipped_scope_and_leaves_a_companys_own():
    step = importlib.import_module('apps.core.migrations.0119_rep_sees_their_documents_and_reports').rep_sees_documents
    old = {'rep_id__in': '$user.org_ids.rep', 'customer__rep_id__in': '$user.org_ids.rep'}

    def held(**block):
        return {'access': {'roles': {'rep': {'view': ['id'], **block}}}}
    shipped = access.REP_SCOPES['order']
    assert shipped['edit_scope'] == {'rep_id__in': '$user.org_ids.rep'}
    assert step(held(scope=old, edit_scope=old))['access']['roles']['rep'] == {'view': ['id'], **shipped}
    assert step(held(scope=old))['access']['roles']['rep'] == {'view': ['id'], **shipped}
    own = {'status': 'released'}                                                    # each is judged by itself
    assert step(held(scope=own, edit_scope=old))['access']['roles']['rep'] == {'view': ['id'], 'scope': own, 'edit_scope': shipped['edit_scope']}
    for config in (held(scope={'rep_id__in': '$user.org_ids.rep'}), held(scope={}), held(), {'access': {'roles': {}}}, {}):
        assert step(config) == config
    done = step(held(scope=old))
    assert step(done) == done


def test_every_shipped_file_and_the_seed_command_carry_the_one_scope():
    from apps.core.management.commands.seed_rep_access import REP_SCOPE
    assert all(REP_SCOPE[key] == access.REP_SCOPES[key] for key in REP_SCOPE)
    for name in ('init-bundle.json', 'settings-bundle.json', 'demo-bundle.json', '../settings-bundle.json'):
        for row in json.loads((BACKEND / name).read_text())['settings']:
            rep = (((row.get('config') or {}).get('access') or {}).get('roles') or {}).get('rep')
            if row['purpose'] == 'wc:model' and row['parent_model'] in MODELS and rep:
                assert {k: rep[k] for k in ('scope', 'edit_scope')} == access.REP_SCOPES[row['parent_model']], name
