"""Add Time shows and applies only hours its caller may read and change (review change 6).

A rep reads no time entry, yet <order|invoice>~time_waiting gave them each person's name, hours,
billing rate, amount and internal note, and add_time let them apply those hours, which locks
them. The hours aimed at the customer's other documents were listed without asking whether the
caller may open those documents.
"""
import pytest

from apps.core.models import Setting
from apps.core.services import access
from apps.core.services.door import Actor
from apps.core.services.save import save_record
from apps.orgs.models import OrgBase
from apps.transactions.models import Invoice, Order, TimeEntry
from tests.command_roles import login, rep_of, result, run, shipped_access  # noqa: F401
from tests.test_time_billing import _week_on, direct, hours_order  # noqa: F401
from tests.test_time_entry import _approve, new_york, steve, task  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def ready(shipped_access, steve, task, direct):
    """An invoice of a customer, and two approved entries of Steve's waiting for that customer."""
    invoice = direct['invoice']
    buyer = OrgBase.objects.get(pk=invoice.customer_id)
    for model, pks in ((OrgBase, [buyer.pk]), (Invoice, [invoice.pk]), (TimeEntry, direct['ids'])):
        model.objects.filter(pk__in=pks).update(security_level=1)
    TimeEntry.objects.filter(pk=direct['ids'][0]).update(notes='slow going at the creek')
    return buyer, invoice, direct['ids'][:2]


def _reps_own(buyer, invoice):
    person, client = rep_of(buyer)
    Invoice.objects.filter(pk=invoice.pk).update(rep_id=buyer.rep_id)
    return client


def test_a_rep_is_not_shown_the_hours_waiting_for_their_customers_invoice(ready):
    buyer, invoice, _ids = ready

    refused = run(_reps_own(buyer, invoice), 'invoice', invoice.pk, 'time_waiting')

    assert refused.status_code == 403, refused.content
    assert refused.json()['error']['code'] == 'command_not_permitted'
    said = refused.content.decode()
    assert 'Steve' not in said and 'slow going' not in said and '"rate"' not in said


def test_a_rep_does_not_apply_an_employees_hours(ready):
    buyer, invoice, ids = ready

    refused = run(_reps_own(buyer, invoice), 'invoice', invoice.pk, 'add_time', {'entries': ids})

    assert refused.status_code == 403, refused.content
    assert refused.json()['error']['code'] == 'edit_not_permitted'
    assert not invoice.lines.exists()
    assert not TimeEntry.objects.filter(pk__in=ids, invoice_line__isnull=False).exists()


def test_a_rep_does_not_apply_hours_to_their_customers_order_either(shipped_access, steve, hours_order):
    buyer = OrgBase.objects.get(pk=hours_order.customer_id)
    line = hours_order.lines.get()
    _approve(steve, _week_on(steve, line, [3]))
    OrgBase.objects.filter(pk=buyer.pk).update(security_level=1)
    _person, client = rep_of(buyer)
    Order.objects.filter(pk=hours_order.pk).update(rep_id=buyer.rep_id, security_level=1)
    entry = TimeEntry.objects.get(order_line_id=line.pk)

    shown = run(client, 'order', hours_order.pk, 'time_waiting')
    applied = run(client, 'order', hours_order.pk, 'add_time', {'entries': [entry.pk]})

    assert (shown.status_code, applied.status_code) == (403, 403), (shown.content, applied.content)
    entry.refresh_from_db()
    assert not entry.dt_applied


def test_someone_who_keeps_time_is_shown_the_hours_and_applies_them(ready):
    _buyer, invoice, ids = ready
    client = login('sales')[1]

    waiting = result(run(client, 'invoice', invoice.pk, 'time_waiting'))
    assert sorted(e['id'] for e in waiting['entries']) == sorted(ids)
    first = next(e for e in waiting['entries'] if e['id'] == ids[0])
    assert (first['person'], first['hours'], first['rate'], first['notes']) == ('Steve', 2.0, 175.0, 'slow going at the creek')

    done = result(run(client, 'invoice', invoice.pk, 'add_time', {'entries': ids}))
    assert (done['entries'], done['hours']) == (2, 5.0)
    assert TimeEntry.objects.filter(pk__in=ids, invoice_line__isnull=False).count() == 2


def test_hours_outside_the_callers_rows_are_not_theirs_to_apply(ready):
    """A role that edits time, on its own rows only: another person's hours answer as not there."""
    _buyer, invoice, ids = ready
    person, client = login('sales')
    setting = Setting.objects.get(purpose='wc:model', parent_model='time_entry')
    roles = setting.config['access']['roles']
    roles['sales'] = {**roles['sales'], 'scope': {'contact_id': '$user.contact_id'}}
    setting.save()
    access.clear_cache()

    waiting = result(run(client, 'invoice', invoice.pk, 'time_waiting'))
    refused = run(client, 'invoice', invoice.pk, 'add_time', {'entries': ids})

    assert waiting['entries'] == []
    assert refused.status_code == 404 and refused.json()['error']['code'] == 'time_entry_not_found'
    assert not invoice.lines.exists()


def test_hours_aimed_at_a_document_the_caller_may_not_open_are_left_out(shipped_access, steve, hours_order):
    line = hours_order.lines.get()
    _approve(steve, _week_on(steve, line, [3]))
    invoice = Invoice.objects.get(pk=save_record(Actor(user=steve), {
        'model_name': 'invoice', 'customer_id': hours_order.customer_id, 'terms': 'N30', 'attention': 'Pat'}).obj_id)
    client = login('support')[1]

    seen = result(run(client, 'invoice', invoice.pk, 'time_waiting'))
    assert [(e['order_id'], e['hours']) for e in seen['elsewhere']] == [(hours_order.pk, 3.0)]

    setting = Setting.objects.get(purpose='wc:model', parent_model='order')
    roles = setting.config['access']['roles']
    roles['support'] = {**roles['support'], 'scope': {'customer_id': 0}}      # support opens no order
    setting.save()
    access.clear_cache()

    assert result(run(client, 'invoice', invoice.pk, 'time_waiting'))['elsewhere'] == []
