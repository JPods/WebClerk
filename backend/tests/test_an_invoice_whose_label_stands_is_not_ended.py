"""An invoice that is not journalized, whose package has a carrier label bought and still standing, is not voided, canceled or
deleted: the carrier is paid to move goods the invoice would give back. Bill, Q872: "reject and coach until the label has been
removed or voided." The test of a standing label is packages.label_stands, the one the package's own void and the order's end ask."""
import pytest

from apps.core.services.delete import delete_record
from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.transactions.models import Invoice, Package
from tests.test_packages import WHEN, _item, _on, _order, _pack

pytestmark = pytest.mark.django_db


def _invoiced(**label):
    order, [line] = _order((_item('BOLT'), 10))
    invoice = Invoice.objects.get(pk=_pack(order, (line, 6), tracking='1Z9')['invoice_id'])
    package = Package.objects.get()
    Package.objects.filter(pk=package.pk).update(label={**package.label, **label})
    return invoice, package


def _end(invoice, how):
    actor = Actor.system(source='command')
    if how == 'delete':
        return delete_record(actor, 'invoice', invoice.pk)
    return save_record(actor, {'id': invoice.pk, 'status': how}, model_key='invoice')


@pytest.mark.parametrize('how', ['void', 'canceled', 'delete'])
@pytest.mark.parametrize('state', ['bought', 'requested'])
def test_it_is_refused_and_says_to_void_the_label_first(how, state):
    invoice, package = _invoiced(state=state, dt_bought=WHEN)
    with pytest.raises(Refused) as refused:
        _end(invoice, how)
    said = refused.value.message
    assert refused.value.code == 'cannot_go_back' and refused.value.details['package_id'] == package.pk, said
    assert f'package {package.ida}' in said and 'carrier label' in said and '1Z9' in said and 'Void the label first' in said, said
    assert 'nothing was changed' in said
    package.refresh_from_db()
    assert Invoice.objects.get(pk=invoice.pk).status != 'void' and (package.status, package.invoice_id) == ('closed', invoice.pk)


@pytest.mark.parametrize('how', ['void', 'canceled', 'delete'])
@pytest.mark.parametrize('label', [{'state': 'voided', 'dt_bought': WHEN}, {}], ids=['voided', 'removed'])
def test_once_the_label_is_voided_or_removed_it_goes_through(how, label):
    invoice, package = _invoiced(state='bought', dt_bought=WHEN)
    with pytest.raises(Refused):
        _end(invoice, how)
    Package.objects.filter(pk=package.pk).update(label=label)
    _end(invoice, how)
    package.refresh_from_db()
    assert package.status == 'void'
    assert not Invoice.objects.filter(pk=invoice.pk).exists() if how == 'delete' else Invoice.objects.get(pk=invoice.pk).status == how


def test_a_package_marked_shipped_with_no_label_bought_is_not_asked_about():
    invoice, package = _invoiced()
    _on(package, 'tracking', carrier='UPS', service='Ground', dt_shipped=WHEN)
    _end(invoice, 'void')
    assert Invoice.objects.get(pk=invoice.pk).status == 'void'
