"""A bundle's rows are settled once, to {column: value}, and every check and the save read that one
form (review of fix/w13, M1: a row that named one column by two names was judged by one of them and
saved by the other, so an order landed on a customer the file had no way to name).
"""
import uuid

import pytest

from apps.orgs.models import Customer
from apps.sync.models import Bundle, Connection
from apps.sync.services import bundle_import
from apps.sync.services.bundle_import import Refused

pytestmark = pytest.mark.django_db


def _bundle(records):
    conn = Connection.objects.create(name='Outside cleanup', type='manual')
    return Bundle.objects.create(connection=conn, direction='push', model_name='order', payload={'records': records})


def _order(**kw):
    return {'model_name': 'order', 'uuid': str(uuid.uuid4()), 'attention': 'zz', **kw}


def _refusal(records):
    with pytest.raises(Refused) as refused:
        bundle_import._records(_bundle(records))
    return refused.value


@pytest.mark.parametrize('first, second', [('customer', 'customer_id'), ('customer_id', 'customer')])
def test_a_row_that_names_one_column_twice_is_refused_by_name(first, second):
    here = Customer.objects.create(company='zz Here')
    row = _order()
    row[first], row[second] = here.pk, None

    refusal = _refusal([row])

    assert (refusal.status, refusal.code) == (409, 'row_not_settled'), refusal.message
    assert 'customer and customer_id' in refusal.message or 'customer_id and customer' in refusal.message
    assert 'Row 0' in refusal.message and 'Name it once' in refusal.message


def test_a_line_that_names_one_column_twice_is_refused_by_name():
    row = _order(lines=[{'uuid': str(uuid.uuid4()), 'order': 1, 'order_id': None}])
    refusal = _refusal([row])
    assert refusal.code == 'row_not_settled' and 'line 0' in refusal.message, refusal.message


def test_a_field_is_named_by_its_column_and_an_edit_by_its_value():
    row = _order(customer=None, terms={'mode': 'update', 'value': 'zz terms'}, id=12, dt_created=5,
                 lines=[{'id': 7, 'uuid': str(uuid.uuid4()), 'quantity': {'active': 1}}])
    [settled] = bundle_import.settled([row])
    assert 'customer' not in settled and settled['customer_id'] is None
    assert settled['terms'] == 'zz terms'
    assert 'id' not in settled and 'dt_created' not in settled, "the sender's id and stamps mean nothing here"
    assert settled['lines'] == [{'uuid': row['lines'][0]['uuid'], 'quantity': {'active': 1}}]
    assert (settled['model_name'], settled['uuid']) == ('order', row['uuid'])


@pytest.mark.parametrize('form', [{'mode': 'delete'}, {'task': 'insert', 'value': 'zz'},
                                  {'mode': 'update', 'value': {'mode': 'delete'}}])
def test_any_other_edit_form_is_refused(form):
    refusal = _refusal([_order(terms=form)])
    assert refusal.code == 'row_not_settled' and 'terms' in refusal.message and 'value itself' in refusal.message


def test_the_checks_and_the_door_are_given_the_settled_row(monkeypatch):
    from apps.core.services import row_refusals
    seen = {}
    monkeypatch.setattr(row_refusals, 'refuse_rows', lambda data, allowed, *, keeps_ids: seen.update(data))
    row = _order(customer=None, terms={'mode': 'update', 'value': 'zz terms'})

    [read] = bundle_import._records(_bundle([row]))

    assert seen['transactions.Order'] == [{'uuid': row['uuid'], 'attention': 'zz', 'customer_id': None, 'terms': 'zz terms'}]
    for_door = bundle_import._row_for_door(read)
    assert for_door == {'model_name': 'order', 'uuid': row['uuid'], 'attention': 'zz', 'customer_id': None, 'terms': 'zz terms'}
