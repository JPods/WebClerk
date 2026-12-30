"""Q872 refuses to end an invoice whose package has a carrier label that stands, and tells the person to void the label. This is
the control that does it: package~void_label (Workflow, Void label on the package). Where the carrier can void it, the carrier is
asked and the label is voided only when it confirms; where it cannot, the person says so with a reason, kept with who and when
(the lead, 2026-12-29: coach, not police). No label is bought here yet (carriers.base.LABELS_OFFERED), so today every one is by hand."""
import pytest

from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.sync.models.connection import Connection
from apps.transactions.models import Invoice, Package
from apps.transactions.services.fulfillment import packages
from apps.transactions.services.fulfillment.carriers import base
from tests.test_packages import WHEN, _item, _on, _order, _pack

pytestmark = pytest.mark.django_db


def _labelled(state='bought', **more):
    order, [line] = _order((_item('BOLT'), 10))
    invoice = Invoice.objects.get(pk=_pack(order, (line, 6), tracking='1Z9')['invoice_id'])
    package = Package.objects.get()
    Package.objects.filter(pk=package.pk).update(label={**package.label, 'state': state, 'dt_bought': WHEN}, **more)
    package.refresh_from_db()
    return invoice, package


def _no(package, **data):
    with pytest.raises(Refused) as refused:
        _on(package, 'void_label', **data)
    return refused.value


def _void(invoice):
    save_record(Actor.system(source='command'), {'id': invoice.pk, 'status': 'void'}, model_key='invoice')
    return Invoice.objects.get(pk=invoice.pk).status


def test_the_refusal_names_the_control_and_the_control_lets_the_invoice_end():
    invoice, package = _labelled()
    with pytest.raises(Refused) as refused:
        _void(invoice)
    assert 'open the package and choose Workflow, Void label' in refused.value.message, refused.value.message
    assert 'remove it from the package' not in refused.value.message        # no save removes a label: it is the commands' to write
    answer = _on(package, 'void_label', reason='Voided on ups.com, refund requested')
    assert answer['label_state'] == 'voided' and answer['asked_carrier'] is False
    package.refresh_from_db()
    assert package.label['state'] == 'voided' and package.label['dt_voided'] > WHEN and package.label['dt_bought'] == WHEN
    note = package.comments['process'][-1]
    assert 'label voided by hand; no carrier was asked; it was bought. Reason: Voided on ups.com, refund requested' in note['mgs']
    assert note['time']                                                         # who and when are the stamp's
    assert not packages.label_stands(package) and _void(invoice) == 'void'


def test_by_hand_needs_a_reason_and_a_label_that_stands():
    _invoice, package = _labelled('requested')
    refused = _no(package)
    assert (refused.status, refused.code) == (400, 'reason_required') and 'Say why' in refused.message
    assert _no(package, reason='x', state='voided').code == 'nothing_to_record'
    package.refresh_from_db()
    assert package.label['state'] == 'requested'
    _on(package, 'void_label', reason='Never printed')
    package.refresh_from_db()
    assert _no(package, reason='again').code == 'no_label_to_void'


def test_a_persons_save_does_not_write_the_label():
    """Whether a label can be removed from a package by a save: no. A package's label is its commands' to write (save.py: the
    kept columns of a package). A save that sends one is made without it and says so, with the way a person does it on the
    screen. It was told the request text of a superuser's unlock, {"_unlock": ["label"]}, which no screen sends (browser walk
    2026-12-30, defect 28)."""
    from tests.test_packing import _client
    _invoice, package = _labelled()
    answer = _client().put(f'/wcapi/package/{package.pk}/', {'version': package.version, 'label': {'state': 'voided'}}, format='json')
    package.refresh_from_db()
    assert package.label['state'] == 'bought'
    said = ' '.join(answer.json()['data']['messages'])
    assert said == ('Not saved: label. WebClerk writes it itself. A package is changed by its own commands, not by a save. '
                    'To void a label: open the package and choose Workflow, Void label. Its contents, carrier, service and '
                    'tracking are set on the packing screen: Workflow, Pack on its order, or Workflow, Packages on its invoice.')
    assert '_unlock' not in said and '{' not in said


class _Voids(base.CarrierBase):
    carrier_code, carrier_name = 'voids', 'Voids Freight'
    says = True
    asked = []

    def get_rates(self, *a, **k): ...
    def create_shipment(self, *a, **k): ...
    def track(self, *a, **k): ...

    def cancel_shipment(self, tracking_number):
        self.asked.append(tracking_number)
        if isinstance(self.says, Exception):
            raise self.says
        return self.says


@pytest.fixture
def carrier(monkeypatch):
    """Labels bought here, through a Connection whose carrier has a cancel call."""
    monkeypatch.setattr(base, 'LABELS_OFFERED', True)
    monkeypatch.setitem(base._CARRIER_REGISTRY, 'voids', _Voids)
    monkeypatch.setattr(_Voids, 'asked', [])
    connection = Connection.objects.create(name='Voids', config={'carrier_code': 'voids'})
    monkeypatch.setattr(base, 'get_carrier', lambda c: _Voids(c.config or {}))
    return connection


def test_the_carrier_is_asked_and_the_label_is_voided_only_when_it_confirms(carrier, monkeypatch):
    invoice, package = _labelled(connection_id=carrier.pk)
    for says, code in ((False, 'label_not_voided'), (Refused(502, 'carrier_unreachable', 'Voids Freight did not answer.'), 'carrier_unreachable')):
        monkeypatch.setattr(_Voids, 'says', says)
        assert _no(package, reason='my word').code == code        # a reason does not stand in for the carrier's answer
        package.refresh_from_db()
        assert package.label['state'] == 'bought'
    monkeypatch.setattr(_Voids, 'says', True)
    answer = _on(package, 'void_label')
    package.refresh_from_db()
    assert answer['asked_carrier'] is True and _Voids.asked == ['1Z9'] * 3 and package.label['state'] == 'voided'
    assert 'by Voids Freight, which confirmed it' in package.comments['process'][-1]['mgs']
    assert _void(invoice) == 'void'


def test_a_carrier_with_no_cancel_call_or_labels_not_bought_here_is_by_hand(carrier, monkeypatch):
    _invoice, package = _labelled(connection_id=carrier.pk)
    monkeypatch.delattr(_Voids, 'cancel_shipment')
    assert _no(package).code == 'reason_required'
    monkeypatch.undo()
    assert base.LABELS_OFFERED is False and _no(package).code == 'reason_required' and _Voids.asked == []
