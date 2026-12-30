"""A line of a journalized document is not deleted, and the refusal says how that kind of document is corrected, in the words
reversal.py has for it (one source). It said "a credit memo, or a reversing cash" for every kind: wrong advice for an inventory
adjustment (a workorder), which is corrected by another inventory adjustment (Bill, Q847)."""
import pytest
from django.db import transaction

from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.transactions.models.hard_delete import JournalizedDeleteRefused
from apps.transactions.services import reversal
from tests.test_what_keeps_a_document_out_of_the_gl import _document

pytestmark = pytest.mark.django_db

SAYS = {'workorder': ('make an inventory adjustment (a count workorder)', ('credit memo', 'reversing cash')),
        'invoice': ('a credit memo, a new invoice with the same lines at negative quantities', ('inventory adjustment', 'reversing cash')),
        'receipt': ('unjournalize it, with a reason', ('credit memo', 'reversing cash'))}


def _journalized(kind):
    document = _document(kind)
    type(document).objects.filter(pk=document.pk).update(dt_journaled=1790000000000)
    document.refresh_from_db()
    line = document.lines.first()
    if kind == 'receipt':       # no goods in: "received" is another refusal, with its own words (a count workorder)
        type(line).objects.filter(pk=line.pk).update(quantity={'staged': 1, 'active': 0})
        line.refresh_from_db()
    return document, line


@pytest.mark.parametrize('kind', sorted(SAYS))
def test_the_refusal_is_the_one_reversal_has_for_that_kind(kind):
    document, line = _journalized(kind)
    says, never = SAYS[kind]
    with pytest.raises(JournalizedDeleteRefused) as refused, transaction.atomic():
        line.delete()
    said = str(refused.value)
    assert reversal.how_reversed(document) in said and says in said and 'journalized' in said, said
    assert not [words for words in never if words in said], said
    assert type(line).objects.filter(pk=line.pk).exists()


@pytest.mark.parametrize('kind', sorted(SAYS))
def test_a_save_that_deletes_the_line_never_gives_another_kinds_advice(kind):
    document, line = _journalized(kind)
    with pytest.raises((Refused, JournalizedDeleteRefused)) as refused:
        save_record(Actor.system(), {'id': document.pk, 'lines': [{'id': line.pk, '_delete': True}]}, model_key=kind)
    said = f"{refused.value} {getattr(refused.value, 'message', '')} {getattr(refused.value, 'details', '')}"
    assert 'journalized' in said and not [words for words in SAYS[kind][1] if words in said], said
    assert type(line).objects.filter(pk=line.pk).exists()
