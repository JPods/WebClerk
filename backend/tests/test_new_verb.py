"""The `new` verb — the backend makes the record and hands it to the front end.

Bill, 2026-09-26: POST /wcapi/<model>/ saves an empty record, populated by the model's
Setting defaults and its hooks, marked ``config.is_new``; the hooks case on the mark; the
next save removes it. Plan: Allie readmes/assessments/2026-09-26-new-verb.md.
"""
import time

import pytest

from apps.core.models import Report, Setting
from apps.core.services import report_hooks as rh
from apps.core.services import verbs
from apps.core.services.behaviours import HookContext, ModelBehaviour, register
from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from tests.utils import sign_in

pytestmark = pytest.mark.django_db


def _new(model='item', payload=None, actor=None):
    return verbs.run(actor or Actor.system(), 'new', model, dict(payload or {}))


def _defaults(model, defaults):
    setting = Setting.objects.filter(purpose='wc:model', parent_model=model).first()
    if setting is None:
        setting = Setting(purpose='wc:model', parent_model=model, name=model, config={})
    setting.prefs = {**(setting.prefs or {}), 'defaults': defaults}
    setting._setting_create_authorized = True
    setting.save()


@pytest.fixture
def naked():
    """A code hook that populates only a naked record, as Bill's case reads."""
    seen = []

    class Populate(ModelBehaviour):
        def before_save(self, ctx: HookContext) -> None:
            is_new = bool((ctx.obj.config or {}).get('is_new'))
            seen.append(is_new)
            if is_new and not ctx.obj.name:
                ctx.obj.name = 'Populated by the hook'

    register('item', Populate())
    yield seen
    register('item', ModelBehaviour())


def test_new_saves_an_empty_record_marked_new():
    result = _new()
    assert result.created and result.obj_id
    assert result.obj.config['is_new'] is True
    assert result.record['config']['is_new'] is True, 'the front end is handed the mark'


def test_a_models_own_prefs_defaults_are_no_longer_read():
    """Readme 106 (Bill, 2026-11-07): one home for defaults, the company profile. A model's
    Setting.prefs.defaults — the 09-26 plan — is not a source any more."""
    _defaults('item', {'name': 'From the Setting', 'dt_created_offset_days': 3})
    item = _new().obj
    assert item.name != 'From the Setting'


def test_the_code_hook_sees_the_mark_and_the_next_save_does_not(naked):
    item = _new().obj
    assert item.name == 'Populated by the hook'
    save_record(Actor.system(), {'model_name': 'item', 'id': item.pk, 'description': 'typed'})
    item.refresh_from_db()
    assert naked == [True, False], 'the hook ran on new with the mark, on the save without'
    assert 'is_new' not in (item.config or {}), 'the next save removes the mark'


def test_a_user_before_hook_cases_on_the_mark():
    points = {'item~save_pre': {'may_set': ['metadata.review.*'], 'may_block': True}}
    registry = Setting(name='Hook Points', purpose=rh.HOOK_POINTS_PURPOSE, scope='system',
                       config={'points': points})
    registry._setting_create_authorized = True
    registry.save()
    report = Report(ida='RPT-NEW', name='RPT-NEW', category='function', config={'hooks': {
        'point': 'item~save_pre', 'athena': {'required': False},
        'before': [{'when': {'config.is_new': True},
                    'set': {'metadata.review.populated': 'yes'}}]}})
    report._hooks_authorized = True
    report.save()

    marked = _new().obj
    assert marked.metadata['review']['populated'] == 'yes'
    plain = save_record(Actor.system(), {'model_name': 'item', 'name': 'Plain'}).obj
    assert 'populated' not in ((plain.metadata or {}).get('review') or {})


def test_the_front_ends_echo_of_the_mark_does_not_keep_it():
    item = _new().obj
    save_record(Actor.system(), {'model_name': 'item', 'id': item.pk, 'name': 'Typed',
                                 'config': {'is_new': True}})
    item.refresh_from_db()
    assert 'is_new' not in (item.config or {})


def test_a_create_through_save_is_never_marked():
    """Convert, hook actions and the admin write complete records; only `new` marks."""
    item = save_record(Actor.system(), {'model_name': 'item', 'name': 'Whole',
                                        'config': {'is_new': True}}).obj
    assert 'is_new' not in (item.config or {})


def test_new_takes_no_values_and_no_id():
    with pytest.raises(Refused) as refused:
        _new(payload={'name': 'Typed', 'description': 'x'})
    assert refused.value.status == 400 and refused.value.code == 'new_takes_no_values'
    assert 'PUT the values' in refused.value.message
    with pytest.raises(Refused) as refused:
        _new(payload={'id': 5})
    assert refused.value.code == 'id_in_new'


def test_the_routes(client, django_user_model):
    admin = django_user_model.objects.create_user(email='new-admin@test.com', password='x',
                                                  username='', role='admin')
    sign_in(client, admin)
    made = client.post('/wcapi/item/', {}, content_type='application/json')
    assert made.status_code in (200, 201), made.content
    item_id = made.json()['data']['id']
    assert made.json()['data']['record']['config']['is_new'] is True

    refused = client.post('/wcapi/item/', {'name': 'x'}, content_type='application/json')
    assert refused.status_code == 400
    assert refused.json()['error']['code'] == 'new_takes_no_values'

    saved = client.put(f'/wcapi/item/{item_id}/', {'name': 'Typed'},
                       content_type='application/json')
    assert saved.status_code == 200, saved.content
    assert 'is_new' not in (saved.json()['data']['record']['config'] or {})

    not_a_command = client.post(f'/wcapi/item/{item_id}/new/', {},
                                content_type='application/json')
    assert not_a_command.status_code == 404


def test_a_model_that_cannot_exist_empty_declares_what_new_takes():
    from apps.products.models import Item
    parent, child = Item.objects.create(name='P'), Item.objects.create(name='C')
    with pytest.raises(Refused) as refused:
        _new('bill_of_material')
    assert refused.value.code == 'new_requires'
    assert refused.value.details == ['parent_item_id', 'child_item_id']
    bom = _new('bill_of_material', {'parent_item_id': parent.pk, 'child_item_id': child.pk}).obj
    assert bom.config['is_new'] is True and bom.child_item_id == child.pk
    with pytest.raises(Refused) as refused:          # only what it declares; the rest is the save
        _new('bill_of_material', {'parent_item_id': parent.pk, 'child_item_id': child.pk,
                                  'quantity': 3})
    assert refused.value.code == 'new_takes_no_values'


def test_a_line_names_its_document_and_the_route_spelling_finds_its_behaviour():
    with pytest.raises(Refused) as refused:
        _new('order_line')
    assert refused.value.code == 'new_requires' and refused.value.details == ['order_id']


def test_a_new_org_is_named_until_someone_names_it():
    customer = _new('customer').obj
    assert customer.company == 'New Customer' and customer.org_type == 'customer'


def test_a_model_that_cannot_be_saved_empty_is_coached_never_a_500():
    with pytest.raises(Refused) as refused:
        _new('item_usage')
    assert refused.value.status == 400 and refused.value.code == 'new_incomplete'


@pytest.mark.parametrize('model', ['setting', 'report', 'action', 'touch', 'phone', 'email',
                                   'document', 'item', 'contact', 'invoice', 'order', 'cash'])
def test_the_models_the_front_end_makes_can_be_made_empty(model):
    """A field turned required would make every create from the front end a 400 (Fable)."""
    made = _new(model)
    assert made.obj_id and made.obj.config['is_new'] is True


def test_a_new_cash_filled_with_money_is_seeded_and_a_payservice_cash_is_not():
    """Cash.save seeds available/tendered on an insert; under `new` the insert is empty, so
    the save that fills it seeds them — only when the Cash holds money (Fable; allie-75)."""
    from decimal import Decimal
    manual = _new('cash').obj
    save_record(Actor.system(), {'model_name': 'cash', 'id': manual.pk, 'amount': '100.00',
                                 'type': 'cash-in', 'method': 'check'})
    manual.refresh_from_db()
    assert manual.available == Decimal('100.00') and manual.tendered == Decimal('100.00')

    card = _new('cash').obj
    save_record(Actor.system(), {'model_name': 'cash', 'id': card.pk,
                                 'purpose': 'connection-payservice', 'method': 'card'})
    card.refresh_from_db()
    assert card.available == Decimal('0') and not card.holds_money


# ── Born linked: + add on a panel (Bill, 2026-10-30) ─────────────────────────────────────

def test_a_record_added_from_a_panel_is_born_linked_and_still_new():
    from apps.communications.models import Phone
    from apps.core.models import Contact
    from apps.orgs.models import OrgBase, OrgType
    org = OrgBase.objects.create(company='Panel Parent', org_type=OrgType.CUSTOMER)

    contact = _new('contact', {'_parent': {'field': 'customer_id', 'id': org.pk}}).obj
    assert contact.customer_id == org.pk
    assert contact.config['is_new'] is True, 'linked at birth, still swept if abandoned'

    phone = _new('phone', {'_parent': {'field': 'contact', 'id': contact.pk}}).obj
    assert Phone.objects.get(pk=phone.pk).contact_id == contact.pk
    assert Contact.objects.get(pk=contact.pk).config['is_new'] is True


def test_a_parent_that_is_no_link_or_no_record_is_refused():
    from apps.orgs.models import OrgBase, OrgType
    org = OrgBase.objects.create(company='Panel Parent', org_type=OrgType.CUSTOMER)
    with pytest.raises(Refused) as e:
        _new('contact', {'_parent': {'field': 'company', 'id': org.pk}})
    assert e.value.code == 'parent_field' and 'customer_id' in e.value.message
    with pytest.raises(Refused) as e:
        _new('contact', {'_parent': {'field': 'customer_id', 'id': 987654321}})
    assert e.value.code == 'parent_not_found'
    with pytest.raises(Refused) as e:
        _new('contact', {'_parent': {'field': 'customer_id'}})
    assert e.value.code == 'carrier_signal'


# ── Bill, 2026-12-08: a record made inside another — the door decides how it belongs ──────────────

def _customer(company='Parent Co'):
    from apps.orgs.models import OrgBase, OrgType
    return OrgBase.objects.create(company=company, org_type=OrgType.CUSTOMER)


def _invoice(customer):
    from apps.transactions.models import Invoice
    return Invoice.objects.create(customer=customer)


def test_made_in_a_customer_a_contact_takes_it_in_its_own_field():
    org = _customer()
    contact = _new('contact', {'_parent': {'model': 'customer', 'id': org.pk}}).obj
    assert contact.customer_id == org.pk
    assert not ((contact.refs or {}).get('links') or {}).get('customer_parent')
    assert contact.config['is_new'] is True


def test_made_in_an_invoice_a_contact_is_linked_both_ways_and_takes_the_customer():
    from apps.transactions.models import Invoice
    org = _customer()
    invoice = _invoice(org)
    contact = _new('contact', {'_parent': {'model': 'invoice', 'id': invoice.pk}}).obj
    assert contact.customer_id == org.pk, 'the invoice\'s customer is inherited at birth'
    assert [e['id'] for e in contact.refs['links']['invoice']] == [invoice.pk]
    listed = Invoice.objects.get(pk=invoice.pk).refs['links']['contact']
    assert [e['id'] for e in listed] == [contact.pk], 'the invoice lists the contact back, in the same save'


def test_nothing_is_made_in_a_document_that_has_no_customer_or_vendor():
    from apps.core.models import Contact
    from apps.transactions.models import Invoice
    invoice = Invoice.objects.create()
    before = Contact.objects.count()
    with pytest.raises(Refused) as e:
        _new('contact', {'_parent': {'model': 'invoice', 'id': invoice.pk}})
    assert e.value.code == 'parent_unassigned' and 'customer' in e.value.message
    assert Contact.objects.count() == before, 'nothing is made'
    # Every record waits for the party, not only the one that takes it (Bill, 2026-12-09).
    for child in ('action', 'touch', 'document', 'question_answer'):
        with pytest.raises(Refused) as e:
            _new(child, {'_parent': {'model': 'invoice', 'id': invoice.pk}})
        assert e.value.code == 'parent_unassigned', child


def test_a_value_field_named_for_the_parent_is_the_link():
    from apps.core.models import Action
    action = _new('action', {}).obj
    touch = _new('touch', {'_parent': {'model': 'action', 'id': action.pk}}).obj
    assert touch.action_id == action.pk
    assert 'action' not in ((touch.refs or {}).get('links') or {})
    assert Action.objects.filter(pk=action.pk).exists()


def test_a_parent_named_by_model_must_exist_and_be_a_model():
    with pytest.raises(Refused) as e:
        _new('contact', {'_parent': {'model': 'customer', 'id': 987654321}})
    assert e.value.code == 'parent_not_found'
    with pytest.raises(Refused) as e:
        _new('contact', {'_parent': {'model': 'no_such_model', 'id': 1}})
    assert e.value.code == 'parent_model'
    with pytest.raises(Refused) as e:
        _new('contact', {'_parent': {'model': 'customer', 'field': 'customer_id', 'id': 1}})
    assert e.value.code == 'carrier_signal'
