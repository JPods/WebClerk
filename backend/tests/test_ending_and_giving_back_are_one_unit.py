"""A document's ending word and what it gives back are one unit (review of merged12, S1: "a save outside a transaction can end a
document and give nothing back"). The review read HardDeleteOnly.save, which opens no transaction. The saves above it do:
TransactionBaseModel.save and Cash.save wrap the row and its post_save in transaction.atomic(), so a give-back that is refused takes
the status with it, with no transaction open around the save (a shell, a management command, a hook). These tests hold that."""
import pytest

from apps.core.services.door import Refused
from apps.transactions.models import InvoiceLine
from apps.transactions.services import ended
from tests.test_what_keeps_a_document_out_of_the_gl import _document

pytestmark = pytest.mark.django_db(transaction=True)        # no transaction around the test: the save is on its own


@pytest.mark.parametrize('kind', ['invoice', 'receipt', 'workorder', 'cash'])
def test_a_save_outside_a_transaction_that_cannot_give_back_does_not_end_the_document(monkeypatch, kind):
    document = _document(kind, 'released')

    def held(document):
        raise Refused(409, 'item_locked', f'Nothing was changed: another save holds an item of this {kind}. Try again.', {'id': document.pk})
    monkeypatch.setattr(ended, 'give_back', held)
    document.status = 'canceled'
    with pytest.raises(Refused) as refused:
        document.save()
    assert refused.value.code == 'item_locked'
    stored = type(document).objects.get(pk=document.pk)
    assert stored.status == 'released' and not ended.is_ended(stored)       # nothing was changed, as it says


def test_tried_again_it_ends_whole(monkeypatch):
    invoice = _document('invoice', 'released')
    line = InvoiceLine.objects.get(invoice=invoice)
    with monkeypatch.context() as patched:
        patched.setattr(ended, 'give_back', lambda document: (_ for _ in ()).throw(Refused(409, 'item_locked', 'Try again.', {})))
        invoice.status = 'void'
        with pytest.raises(Refused):
            invoice.save()
    again = type(invoice).objects.get(pk=invoice.pk)
    again.status = 'void'
    again.save()                                                             # not skipped as "already ended"
    line.refresh_from_db()
    assert type(invoice).objects.get(pk=invoice.pk).status == 'void' and (line.quantity['active'], line.quantity['cancel']) == (0, 1)
