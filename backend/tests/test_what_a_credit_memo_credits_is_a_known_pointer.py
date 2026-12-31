"""What a credit memo credits (refs.credits) and a touch's contact link are pointers the one registry knows
(bundle_references), now that their definitions say them (whole suite 2026-12-31: `refs.credits.id` was a number
under a name the registry could not place).

What the registry is for, and what holds for these pointers:

- A merge. Only organizations and contacts are merged (merge_links.MERGEABLE): an invoice and a line are never
  merged away, so nothing a memo's refs.credits names can be. A touch's contact can: the merge gives the touch's
  contact_id and its element in refs.links.contact to the contact kept.
- A load. The one loader that carries invoices (load_demo_data) keeps every record's id and refuses a file one of
  whose ids is taken, so a loaded memo names the invoice and the line it named when packed; and it refuses a file
  whose memo names an invoice or a line the file does not hold. The importers that give records new ids
  (bundle import, record import) take no invoice, and refuse any id in a row: there a row names another record by
  its uuid.
"""
import pytest

from apps.communications.models import Touch
from apps.core.services import bundle_references, record_dedup
from apps.core.services.bundle_references import references
from apps.core.services.door import Refused
from apps.transactions.models import Invoice, InvoiceLine
from tests.command_roles import result, run, shipped_access  # noqa: F401  (a fixture)
from tests.test_merge_moves_every_pointer import _merge, _two, boss, journal  # noqa: F401  (fixtures)

pytestmark = pytest.mark.django_db
_INVOICE, _LINE, _CONTACT = 'transactions.Invoice', 'transactions.InvoiceLine', 'core.Contact'


def _credits(label, refs):
    return {ref.path: ref for ref in references(label, {'refs': refs}) if ref.path.startswith('refs.credits')}


# ── the registry reads them ───────────────────────────────────────────

def test_the_memos_own_pointer_is_an_invoice_by_what_its_entry_says():
    found = _credits(_INVOICE, {'credits': {'model': 'invoice', 'id': 7, 'ida': '7-inv'}})
    assert set(found) == {'refs.credits.id'}
    ref = found['refs.credits.id']
    assert (ref.label, ref.value, ref.sure, ref.fault) == (_INVOICE, 7, True, '')


def test_a_memo_lines_pointers_are_the_invoice_and_its_line_by_their_names():
    found = _credits(_LINE, {'credits': {'invoice_id': 7, 'invoice_line_id': 8}})
    assert {path: (ref.label, ref.value, ref.sure, ref.fault) for path, ref in found.items()} == {
        'refs.credits.invoice_id': (_INVOICE, 7, True, ''), 'refs.credits.invoice_line_id': (_LINE, 8, True, '')}


def test_a_touchs_contact_link_is_a_contact():
    found = [ref for ref in references('communications.Touch', {'refs': {'links': {'contact': [{'id': 7, 'ida': 'A', 'attention': 'Ada'}]}}})]
    assert [(ref.path, ref.label, ref.value, ref.sure) for ref in found] == [('refs.links.contact.id', _CONTACT, 7, True)]


def test_a_number_that_is_no_id_in_their_place_is_a_fault():
    assert _credits(_INVOICE, {'credits': {'model': 'invoice', 'id': 7.5}})['refs.credits.id'].fault == bundle_references.NOT_AN_ID
    assert _credits(_LINE, {'credits': {'invoice_id': True}})['refs.credits.invoice_id'].fault == bundle_references.NOT_AN_ID


# ── a merge ───────────────────────────────────────────────────────────

@pytest.mark.parametrize('name', ['invoice', 'invoice_line'])
def test_what_a_memo_credits_is_never_merged_away(boss, name):  # noqa: F811
    """So there is no merge that could leave refs.credits naming a record that is gone."""
    with pytest.raises(Refused) as refused:
        record_dedup.merge_records(boss, name, 1, [2])
    assert refused.value.code == 'kind_not_merged'


def test_a_merge_of_two_contacts_gives_the_touch_and_its_link_to_the_one_kept(boss):  # noqa: F811
    from apps.core.models import Contact
    winner, loser = _two(Contact)
    other = Contact.objects.create(name_first='O')
    touch = Touch.objects.create(channel='call', subject='Hello', contact_id=loser.pk)
    Touch.objects.filter(pk=touch.pk).update(refs={'links': {'contact': [
        {'id': loser.pk, 'ida': 'L', 'attention': 'As written', 'purpose': 'kept'}, {'id': other.pk}]}})
    _merge(boss, 'contact', winner, loser)
    touch.refresh_from_db()
    assert touch.contact_id == winner.pk
    first, second = touch.refs['links']['contact']
    assert first['id'] == winner.pk and second == {'id': other.pk}
    assert first['purpose'] == 'kept' and first['attention'] == 'W'     # the link's own key stays; the facts are the kept contact's
    from apps.communications.models.touch_pydantic import TouchRefs
    TouchRefs.model_validate(touch.refs)


def test_the_winner_already_linked_is_on_the_touch_once(boss):  # noqa: F811
    from apps.core.models import Contact
    winner, loser = _two(Contact)
    touch = Touch.objects.create(channel='call', subject='Both', contact_id=loser.pk)
    Touch.objects.filter(pk=touch.pk).update(refs={'links': {'contact': [{'id': loser.pk}, {'id': winner.pk}]}})
    _merge(boss, 'contact', winner, loser)
    touch.refresh_from_db()
    assert [e['id'] for e in touch.refs['links']['contact']] == [winner.pk]


# ── a load ────────────────────────────────────────────────────────────

@pytest.fixture
def memo(shipped_access, chart_of_accounts):  # noqa: F811
    """An invoice and the credit memo Workflow, Credit Memo makes of it, as rows of a file: {label: [row]}."""
    from apps.products.models import Warehouse
    from tests.test_clone_as_if_entered import _client
    from tests.test_the_credit_memo_of_an_invoice import _invoice
    Warehouse.objects.get_or_create(code='MAIN', defaults={'name': 'Main', 'is_active': True})
    invoice, _item = _invoice()
    made = Invoice.objects.get(pk=result(run(_client('sales')[1], 'invoice', invoice.pk, 'credit_memo'))['invoice_id'])
    rows = {_INVOICE: list(Invoice.objects.filter(pk__in=[invoice.pk, made.pk]).values()),
            _LINE: list(InvoiceLine.objects.filter(invoice_id__in=[invoice.pk, made.pk]).values())}
    return invoice, made, rows


def _outside(rows, held=True):
    return sorted((label, ref.path, ref.label) for label, _row, ref in bundle_references.outside(rows, held=held)
                  if ref.path.startswith('refs.credits'))


def test_a_file_that_holds_the_memo_and_its_invoice_names_nothing_outside_itself(memo):
    """The loader that keeps ids (refuse_rows keeps_ids=True reads this list): nothing of refs.credits is refused,
    and nothing is renumbered, so the memo loads naming the invoice and the lines it named."""
    invoice, made, rows = memo
    assert _outside(rows) == []
    held = {row['id']: row for row in rows[_LINE]}
    sold = {line_id for line_id, row in held.items() if row['invoice_id'] == invoice.pk}
    for row in (r for r in held.values() if r['invoice_id'] == made.pk):
        assert row['refs']['credits']['invoice_id'] == invoice.pk and row['refs']['credits']['invoice_line_id'] in sold
    assert next(r for r in rows[_INVOICE] if r['id'] == made.pk)['refs']['credits']['id'] == invoice.pk


def test_a_file_with_the_memo_and_not_its_invoice_is_refused_for_each_pointer(memo):
    invoice, made, rows = memo
    alone = {_INVOICE: [r for r in rows[_INVOICE] if r['id'] == made.pk],
             _LINE: [r for r in rows[_LINE] if r['invoice_id'] == made.pk]}
    lines = len(alone[_LINE])
    assert _outside(alone) == sorted([(_INVOICE, 'refs.credits.id', _INVOICE)]
                                     + [(_LINE, 'refs.credits.invoice_id', _INVOICE)] * lines
                                     + [(_LINE, 'refs.credits.invoice_line_id', _LINE)] * lines)


def test_the_packer_leaves_out_a_pointer_to_an_invoice_it_does_not_pack(memo):
    """pack_demo_bundle calls leave_out on each: the memo is packed as one that names no invoice, not a wrong one."""
    invoice, made, rows = memo
    alone = {_INVOICE: [r for r in rows[_INVOICE] if r['id'] == made.pk],
             _LINE: [r for r in rows[_LINE] if r['invoice_id'] == made.pk]}
    for _label, _row, ref in bundle_references.outside(alone):
        if ref.path.startswith('refs.credits'):
            ref.leave_out()
    assert _outside(alone) == []
    assert alone[_INVOICE][0]['refs']['credits'] == {'model': 'invoice', 'ida': invoice.ida or ''}
    assert all(row['refs']['credits'] == {} for row in alone[_LINE])
    from apps.transactions.models.invoice_line_pydantic import InvoiceLineRefs
    from apps.transactions.models.invoice_pydantic import InvoiceRefs
    InvoiceRefs.model_validate(alone[_INVOICE][0]['refs'])
    InvoiceLineRefs.model_validate(alone[_LINE][0]['refs'])


def test_an_importer_that_gives_new_ids_refuses_them_as_it_does_every_id(memo):
    """keeps_ids False (bundle import, record import): no id in a row names a record of the file. It takes no invoice
    at all (bundle_import.IMPORTABLE); were one sent, its refs.credits is refused, never carried to a wrong record."""
    from apps.sync.services.bundle_import import IMPORTABLE
    invoice, made, rows = memo
    assert 'invoice' not in IMPORTABLE
    refused = _outside(rows, held=False)
    assert (_INVOICE, 'refs.credits.id', _INVOICE) in refused and (_LINE, 'refs.credits.invoice_line_id', _LINE) in refused
