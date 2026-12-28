"""A GL row is written by journalize and answered by unjournalize; the save door makes, changes and
deletes none, a superuser's save included (L2c-002)."""
import pytest

from apps.accounts.models import GlJournal
from apps.accounts.services.journalize import journalize_invoice
from apps.core.services import verbs
from apps.core.services.delete import delete_record
from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.core.services.verbs import run_command
from tests.test_gl_posting import invoice_with_line

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]


@pytest.fixture
def admin(django_user_model):
    user = django_user_model.objects.create_superuser(
        email='gl-lock@example.com', password=None, name_first='Gl', name_last='Lock', username='')
    return Actor(user=user, kind='user')


def _posted():
    invoice = invoice_with_line(500.0)
    journalize_invoice(invoice.pk)
    return invoice, GlJournal.objects.filter(source_model='invoice', source_id=invoice.pk, debit__gt=0).get()


@pytest.mark.parametrize('payload', [{'debit': 5}, {'account': '9999'}, {'credit': 7}, {'note': 'mine'}])
def test_no_save_changes_a_posted_row(admin, payload):
    invoice, row = _posted()
    with pytest.raises(Refused) as refused:
        save_record(admin, {'id': row.pk, 'version': row.version, **payload}, model_key='gl_journal')
    assert refused.value.code == 'gl_row_is_posted' and f'unjournalize invoice {invoice.pk}' in str(refused.value.message)
    assert GlJournal.objects.filter(pk=row.pk).values('debit', 'account', 'note', 'dt_document').get() == {
        'debit': row.debit, 'account': row.account, 'note': row.note, 'dt_document': row.dt_document}


def test_no_one_deletes_a_posted_row(admin):
    _, row = _posted()
    for actor in (admin, Actor.system(source='command')):
        with pytest.raises(Refused, match='posted'):
            delete_record(actor, 'gl_journal', row.pk, visible_only=False)
    assert GlJournal.objects.filter(pk=row.pk).exists()


def test_no_one_types_a_row(admin):
    before = GlJournal.objects.count()
    with pytest.raises(Refused, match='only when its record is journalized'):
        save_record(admin, {'account': '1000', 'debit': 50}, model_key='gl_journal')
    with pytest.raises(Refused, match='only when its record is journalized'):
        verbs.run(admin, 'new', 'gl_journal', {})
    assert GlJournal.objects.count() == before


def test_unjournalize_still_reverses_the_rows(admin):
    invoice, row = _posted()
    run_command(admin, 'unjournalize', 'invoice', invoice.pk, {'reason': 'wrong price'})
    assert GlJournal.objects.filter(reversal_of=row.pk).exists()
