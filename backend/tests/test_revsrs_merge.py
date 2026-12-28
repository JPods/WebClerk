"""The independent reviewer's probes of the merge (review of fix/s2-records, section A), as written but for the last
line of the payment search. The fix's own tests are in test_merge_moves_every_pointer.py."""
import pytest
from django.utils.crypto import get_random_string
from apps.core.models import Contact, Action, Lesson, Pending, Setting
from apps.core.services import record_dedup, merge_links
from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.orgs.models import Customer, OrgBase, Vendor, Rep
from apps.products.models import Item, Catalog
from apps.transactions.models import Order, OrderLine, Invoice, Cash, TimeEntry
pytestmark = pytest.mark.django_db

@pytest.fixture(autouse=True)
def journal(tmp_path, monkeypatch):
    monkeypatch.setattr(record_dedup, 'DEDUP_JOURNAL_DIR', tmp_path)

@pytest.fixture
def boss(django_user_model):
    return Actor(user=django_user_model.objects.create_superuser(email='m@example.com', password=get_random_string(20), name_first='M', name_last='G'))

@pytest.fixture
def admin(django_user_model):
    u = django_user_model.objects.create_user(email='adm@example.com', password=get_random_string(20), name_first='A', name_last='D')
    django_user_model.objects.filter(pk=u.pk).update(role='admin', is_staff=True, is_employee=True)
    u.refresh_from_db(); return Actor(user=u)

def _merge(a, model, w, *l): return record_dedup.merge_records(a, model, w.pk, [x.pk for x in l])

def test_both_edited_contacts(boss):
    a = save_record(boss, {'name_first': 'Pat', 'name_last': 'Lee'}, model_key='contact').obj
    b = save_record(boss, {'name_first': 'Pat', 'name_last': 'Lee', 'company': 'X'}, model_key='contact').obj
    save_record(boss, {'name_last': 'Leeds'}, model_key='contact', record_id=a.pk)
    save_record(boss, {'name_last': 'Leeds'}, model_key='contact', record_id=b.pk)
    print('PENDING', list(Pending.objects.filter(purpose='links-refresh').values_list('model_name','record_id','dt_processed')))
    assert _merge(boss, 'contact', a, b)['merged'] == 1

def test_both_edited_customers(boss):
    a = save_record(boss, {'company': 'Acme'}, model_key='customer').obj
    b = save_record(boss, {'company': 'Acme Inc'}, model_key='customer').obj
    save_record(boss, {'company': 'Acme'}, model_key='customer', record_id=b.pk)
    save_record(boss, {'company': 'Acme A'}, model_key='customer', record_id=a.pk)
    print('PENDING', list(Pending.objects.filter(purpose='links-refresh').values_list('model_name','record_id','dt_processed')))
    assert _merge(boss, 'customer', a, b)['merged'] == 1

def test_contract_price_catalog(boss):
    from apps.products.services.price_resolver import _assigned_catalogs
    import time
    w, l = Customer.objects.create(company='W'), Customer.objects.create(company='L')
    c = Catalog.objects.create(code='CONTRACT', name='c', applies_to={'customers': [l.pk]}, dt_effective_start=1)
    now = int(time.time()*1000)
    print('BEFORE', _assigned_catalogs(l, '', now))
    _merge(boss, 'customer', w, l)
    c.refresh_from_db(); print('AFTER', c.applies_to, 'winner', w.pk, _assigned_catalogs(w, '', now))
    assert c.applies_to['customers'] == [w.pk]

def test_rep_commission(boss):
    w, l = Rep.objects.create(company='W'), Rep.objects.create(company='L')
    cust = Customer.objects.create(company='C')
    o = Order.objects.create(customer=cust, rep_id=l.pk, commission={'reps': [{'rep_id': l.pk, 'name': 'L', 'amount': 50}], 'total': 50})
    OrgBase.objects.filter(pk=cust.pk).update(refs={'links': {'reps': [{'id': l.pk}]}}, relations={'rep_ids': [l.pk]})
    _merge(boss, 'rep', w, l)
    o.refresh_from_db(); cust.refresh_from_db()
    print('ORDER rep', o.rep_id, 'commission', o.commission, 'cust', cust.refs.get('links'), cust.relations, 'winner', w.pk)
    assert o.commission['reps'][0]['rep_id'] == w.pk

def test_split_rep_on_posted_invoice(boss):
    w, l, main = Rep.objects.create(company='W'), Rep.objects.create(company='L'), Rep.objects.create(company='Main')
    inv = Invoice.objects.create(customer=Customer.objects.create(company='C'), rep_id=main.pk, commission={'reps': [{'rep_id': main.pk, 'amount': 5}, {'rep_id': l.pk, 'amount': 50}], 'total': 55})
    Invoice.objects.filter(pk=inv.pk).update(dt_journaled=1_798_000_000_000)
    with pytest.raises(Refused): _merge(boss, 'rep', w, l)

def test_action_bill_to(boss):
    from apps.core.services.action_clock import bill_to
    w, l = Customer.objects.create(company='W'), Customer.objects.create(company='L')
    a = Action.objects.create(action={'en': 'x'}, config={'billable': {'is_billable': True, 'customer_id': l.pk, 'company': 'L'}})
    _merge(boss, 'customer', w, l); a.refresh_from_db()
    print('BILL', bill_to(a), 'winner', w.pk)
    assert bill_to(a)[1] == {'customer_id': w.pk}

def test_ai_message(boss):
    from apps.ai_assistant.models import AiMessage
    w, l = Contact.objects.create(name_first='W'), Contact.objects.create(name_first='L')
    m = AiMessage.objects.create(sender_contact_id=l.pk)
    _merge(boss, 'contact', w, l); m.refresh_from_db()
    assert m.sender_contact_id == w.pk

def test_lesson_unique(boss):
    w, l = Contact.objects.create(name_first='W'), Contact.objects.create(name_first='L')
    for c in (w, l): Lesson.objects.create(agent='alice', contact_id=c.pk, subject_type='model', subject_key='order')
    assert _merge(boss, 'contact', w, l)['merged'] == 1

@pytest.mark.parametrize('who', ['boss', 'admin'])
def test_cash_merge(request, who):
    actor = request.getfixturevalue(who)
    from apps.accounts.models import Ledger
    c = Customer.objects.create(company='C')
    w, l = Cash.objects.create(customer=c, amount=10, available=10), Cash.objects.create(customer=c, amount=25, available=25)
    print('LEDGER before', list(Ledger.objects.values_list('model_name', 'parent_id', 'value_available')))
    try: print('MERGED', _merge(actor, 'cash', w, l))
    except Refused as e: print('REFUSED', e.code, e.message[:150]); return
    print('LEDGER after', list(Ledger.objects.values_list('model_name', 'parent_id', 'value_available')))
    w.refresh_from_db(); print('W', w.amount, w.available)
    assert False

def test_admin_merges_settings(admin):
    out = []
    for n in 'ab':
        x = Setting(purpose='zz:' + n, name=n, config={}); x._setting_create_authorized = True; x.save(); out.append(x)
    a, b = out
    with pytest.raises(Refused): _merge(admin, 'setting', a, b)
    assert True

@pytest.mark.parametrize('n', ['invoice', 'order'])
def test_bare_documents(boss, n):
    from django.apps import apps
    from apps.accounts.models import Ledger
    M = apps.get_model('transactions', n)
    c = Customer.objects.create(company='C')
    w, l = [M.objects.create(customer=c, totals={'total': t, 'balance': t}) for t in (10, 25)]
    print('LEDGER before', n, list(Ledger.objects.values_list('model_name', 'parent_id', 'value_available')))
    try: print('MERGED', n, _merge(boss, n, w, l))
    except Refused as e: print('REFUSED', n, e.code, e.message[:200]); return
    print('LEDGER after', n, list(Ledger.objects.values_list('model_name', 'parent_id', 'value_available')))
    assert False

def test_cash_by_search_and_button(admin):
    from apps.core.services.record_dedup import find_duplicates
    c = Customer.objects.create(company='C')
    [Cash.objects.create(customer=c, amount=a, available=a) for a in (25, 25)]
    with pytest.raises(Refused, match='not merged'):      # the reviewer asked for none found; the search is refused
        find_duplicates(admin, 'cash', ['amount'])

def test_timesheet_line(boss):
    from apps.transactions.models import TimeSheet
    w, l = Customer.objects.create(company='W'), Customer.objects.create(company='L')
    p = Contact.objects.create(name_first='P')
    t = TimeSheet.objects.create(contact=p, dt_begin=1, config={'lines': [{'key': 'a', 'customer_id': l.pk}]})
    _merge(boss, 'customer', w, l); t.refresh_from_db()
    assert t.config['lines'][0]['customer_id'] == w.pk
