"""A row of a bundle carries no underscore signal but the ones the importer itself settles (review of
fix/w13, M2: signals were never judged, and one copied a real contact's details onto an order).
"""
import uuid

import pytest

from apps.sync.models import Bundle, Connection
from apps.sync.services import bundle_import
from apps.sync.services.bundle_import import Refused

pytestmark = pytest.mark.django_db


def _records(records, direction='push'):
    conn = Connection.objects.create(name='Outside cleanup', type='manual')
    return bundle_import._records(Bundle.objects.create(connection=conn, direction=direction, model_name='order',
                                                        payload={'records': records}))


def _order(**kw):
    return {'model_name': 'order', 'uuid': str(uuid.uuid4()), 'attention': 'zz', **kw}


@pytest.mark.parametrize('signal', ['_party_from', '_attachments', '_unlock', '_zz_not_yet_invented'])
def test_a_signal_on_a_row_is_refused_by_name(signal):
    row = _order(**{signal: {'zz': 1}})
    with pytest.raises(Refused) as refused:
        _records([_order(), row])
    assert (refused.value.status, refused.value.code) == (409, 'signal_refused')
    assert signal in refused.value.message and f'Row 1 (order {row["uuid"]})' in refused.value.message
    assert 'Row 0' not in refused.value.message


def test_a_signal_on_a_line_is_refused_by_name():
    with pytest.raises(Refused) as refused:
        _records([_order(lines=[{'uuid': str(uuid.uuid4()), 'quantity': {'active': 1}, '_party_from': {'zz': 1}}])])
    assert refused.value.code == 'signal_refused' and 'line 0' in refused.value.message and '_party_from' in refused.value.message


def test_the_importers_own_signals_stay():
    assert set(bundle_import.ROW_SIGNALS) == {'_points_to'}
    assert set(bundle_import.LINE_SIGNALS) == {'_points_to', '_dirty', '_delete'}
    line = {'uuid': str(uuid.uuid4()), 'quantity': {'active': 1}, '_dirty': True, '_delete': False,
            '_points_to': {'item': str(uuid.uuid4())}}
    [row] = bundle_import.settled([_order(lines=[line], _points_to={'customer': str(uuid.uuid4())})])
    assert set(row['lines'][0]) == set(line) and '_points_to' in row


def test_a_line_signal_is_not_a_row_signal():
    with pytest.raises(Refused) as refused:
        _records([_order(_delete=True)])
    assert refused.value.code == 'signal_refused' and '_delete' in refused.value.message
