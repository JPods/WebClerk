"""The row importer asks the one check every importer makes before anything is written (bundle door
review B1, B2; apps.core.services.row_refusals.refuse_rows, which the demo and init loader owns).

These tests need that module: fix/w13 merges after jpods-init.
"""
import uuid

import pytest

row_refusals = pytest.importorskip('apps.core.services.row_refusals')

from apps.orgs.models import Customer                                  # noqa: E402
from apps.sync.models import Bundle, Connection                         # noqa: E402
from apps.sync.services import bundle_import                            # noqa: E402
from apps.sync.services.bundle_import import Refused                    # noqa: E402

pytestmark = pytest.mark.django_db


def _bundle(records):
    conn = Connection.objects.create(name='Outside cleanup', type='manual')
    return Bundle.objects.create(connection=conn, direction='push', model_name='item', payload={'records': records})


def _item(**kw):
    return {'model_name': 'item', 'uuid': str(uuid.uuid4()), 'name': 'zz Widget', **kw}


def _refusal(records):
    with pytest.raises(Refused) as refused:
        bundle_import._records(_bundle(records))
    return refused.value


def test_the_importer_calls_the_shared_check_with_its_own_list(monkeypatch):
    seen = {}
    monkeypatch.setattr(row_refusals, 'refuse_rows', lambda data, allowed, *, keeps_ids: seen.update(data=data, allowed=list(allowed), keeps_ids=keeps_ids))
    row = _item(sku='ZZ-1')
    bundle_import._records(_bundle([row]))
    assert seen['data'] == {'products.Item': [{'uuid': row['uuid'], 'name': 'zz Widget', 'sku': 'ZZ-1'}]}
    assert set(seen['allowed']) == set(bundle_import.importable_labels())
    assert seen['keeps_ids'] is False, 'the door gives each record its own id here'
    assert 'sync.Connection' not in seen['allowed'] and 'core.Setting' not in seen['allowed']


def test_a_refusal_of_the_shared_check_stops_preview_approval_and_import(monkeypatch):
    def refuse(data, allowed, *, keeps_ids):
        raise row_refusals.RowsRefused(['products.Item zz: a fault the shared check found'])
    monkeypatch.setattr(row_refusals, 'refuse_rows', refuse)
    refusal = _refusal([_item()])
    assert (refusal.status, refusal.code) == (409, 'rows_refused')
    assert 'a fault the shared check found' in refusal.message


def test_ordinary_rows_pass():
    here = Customer.objects.create(company='zz Here')
    rows = [_item(sku='ZZ-2', description='plain'),
            {'model_name': 'contact', 'uuid': str(uuid.uuid4()), 'email': 'zz-ok@example.com', 'name_first': 'Zz',
             '_points_to': {'customer': str(here.uuid)}},
            {'model_name': 'order', 'uuid': str(uuid.uuid4()), 'attention': 'zz', '_points_to': {'customer': str(here.uuid)},
             'lines': [{'quantity': {'active': 2}, 'price': {'unit': 4.0}, '_dirty': True}]}]
    assert len(bundle_import._records(_bundle(rows))) == 3


def test_an_id_of_a_record_outside_the_file_is_refused():
    here = Customer.objects.create(company='zz Here')
    refusal = _refusal([{'model_name': 'order', 'uuid': str(uuid.uuid4()), 'customer_id': here.pk}])
    assert refusal.code == 'rows_refused' and 'customer_id' in refusal.message


def test_a_senders_id_admits_no_reference():
    """A file row's own id is not kept, so another row's id cannot lean on it."""
    rows = [{'model_name': 'customer', 'uuid': str(uuid.uuid4()), 'id': 7, 'company': 'zz Theirs'},
            {'model_name': 'order', 'uuid': str(uuid.uuid4()), 'customer': 7}]
    refusal = _refusal(rows)
    assert refusal.code == 'rows_refused' and 'customer_id' in refusal.message


def test_a_key_that_is_no_column_is_refused():
    refusal = _refusal([_item(zz_not_a_column=1)])
    assert refusal.code == 'rows_refused' and 'zz_not_a_column' in refusal.message


def test_lines_are_judged_under_their_own_model():
    stored = bundle_import.as_stored([{'model_name': 'order', 'uuid': str(uuid.uuid4()), 'attention': 'zz',
                                       'lines': [{'quantity': {'active': 1}, '_dirty': True, '_points_to': {'item': 'x'}}]}])
    assert stored['transactions.OrderLine'] == [{'quantity': {'active': 1}}]
    assert list(stored['transactions.Order'][0]) == ['uuid', 'attention']
