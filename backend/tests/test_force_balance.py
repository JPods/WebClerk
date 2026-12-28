"""An entry that does not balance is balanced by a command on its record: the name kept is the login's,
never one the request types, and the record says why (L2c-010). Nothing swallows a failure (L2c-008)."""
import pytest

from apps.accounts.models import GlJournal
from apps.accounts.services.journalize import journalize_invoice
from apps.core.services.door import Actor, Refused
from apps.core.services.verbs import run_command
from tests.test_gl_posting import invoice_with_line

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]
WHY = 'rounding on a very low cost item'


@pytest.fixture
def admin(django_user_model):
    return Actor(kind='user', user=django_user_model.objects.create_superuser(
        email='force@example.com', password=None, name_first='Fay', name_last='Forcer', username=''))


@pytest.fixture
def unbalanced():
    invoice = invoice_with_line(500.0)
    journalize_invoice(invoice.pk)
    GlJournal.objects.filter(source_model='invoice', source_id=invoice.pk, debit__gt=0).update(debit=499.98)
    return invoice


def _force(actor, invoice, **data):
    return run_command(actor, 'force_balance', 'invoice', invoice.pk, data)


def test_the_login_is_named_and_not_the_request(admin, unbalanced, chart_of_accounts):
    added = _force(admin, unbalanced, user_statement=WHY, forced_by=999)
    assert added == {'account': chart_of_accounts['fx_gain_loss'], 'amount': 0.02, 'side': 'debit', 'residual': -0.02}
    row = GlJournal.objects.get(source_model='invoice', source_id=unbalanced.pk, source='manual')
    assert (float(row.debit), row.credit) == (0.02, None) and WHY in row.note
    unbalanced.refresh_from_db()
    notes = [c for c in unbalanced.comments['process'] if c.get('source') == 'force_balance']
    assert len(notes) == 1 and WHY in str(notes[0]) and 'Fay' in str(notes[0]) and '999' not in str(notes[0])


def test_a_balanced_entry_and_a_missing_reason_are_refused(admin, unbalanced):
    with pytest.raises(Refused) as short:
        _force(admin, unbalanced, user_statement='because')
    assert short.value.code == 'reason_required'
    _force(admin, unbalanced, user_statement=WHY)
    with pytest.raises(Refused, match='already balanced'):
        _force(admin, unbalanced, user_statement=WHY)


def test_the_adjustment_is_not_kept_without_its_record(admin, unbalanced, monkeypatch):
    def fails(*args, **kwargs):
        raise RuntimeError('the note was not written')
    monkeypatch.setattr('apps.core.services.comment_stamp.append_comment', fails)
    before = GlJournal.objects.count()
    with pytest.raises(RuntimeError):
        _force(admin, unbalanced, user_statement=WHY)
    assert GlJournal.objects.count() == before
