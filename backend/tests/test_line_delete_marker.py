"""A removed line arrives marked, and the backend does the delete (Bill, 2026-09-22).

"Deleting a line on the front end requires the array element be identified as deleted, not
just missed in the send. So the front end removing a line should not remove it from the
collection of lines but identify it as deleted so the backend does the delete."

The line stays in the payload carrying `_delete: true`; the save deletes the row inside the
same transaction as the header, and the line's own door writes the Pending that releases
what it held. A line the user never saved has no id and simply never arrives.
~/Allie/readmes/assessments/2026-09-22-one-door-line-pendings.md §12
"""
import pytest

pytestmark = pytest.mark.django_db




def _item(ida='DEL-1'):
    from apps.products.models import Item
    return Item.objects.create(ida=ida, name=ida)


def _order_with_two_lines(item):
    from apps.transactions.models import Order, OrderLine
    order = Order.objects.create(status='open')
    a = OrderLine.objects.create(order=order, item_fk=item, item={'id': item.pk, 'item_id': item.pk},
                                 quantity={'active': 5}, status='open')
    b = OrderLine.objects.create(order=order, item_fk=item, item={'id': item.pk, 'item_id': item.pk},
                                 quantity={'active': 3}, status='open')
    return order, a, b


def _on_so(item):
    item.refresh_from_db()
    return float((item.quantity or {}).get('on_so') or 0)


def test_a_marked_line_is_deleted_by_the_save_and_releases_what_it_held():
    from apps.transactions.models import OrderLine
    from tests.utils import save_document

    item = _item()
    order, keep, remove = _order_with_two_lines(item)
    assert _on_so(item) == 8

    save_document(
        'order',
        {'id': order.pk, 'status': 'open'},
        [
            {'id': keep.pk, '_dirty': False, 'item': {'item_id': item.pk}, 'quantity': {'active': 5}},
            {'id': remove.pk, '_delete': True, 'item': {'item_id': item.pk}, 'quantity': {'active': 3}},
        ],
    )

    assert not OrderLine.objects.filter(pk=remove.pk).exists()      # the backend did the delete
    assert OrderLine.objects.filter(pk=keep.pk).exists()
    assert _on_so(item) == 5                                        # its commitment came back


def test_the_marker_never_reaches_the_row():
    """_delete is a transport directive, not a field: a line that stays must not carry it."""
    from apps.transactions.models import OrderLine
    from tests.utils import save_document

    item = _item('DEL-2')
    order, keep, _remove = _order_with_two_lines(item)
    save_document(
        'order', {'id': order.pk, 'status': 'open'},
        [{'id': keep.pk, '_dirty': True, '_delete': False,
          'item': {'item_id': item.pk}, 'quantity': {'active': 6}}]
    )
    keep.refresh_from_db()
    assert float(keep.quantity['active']) == 6
    assert not hasattr(keep, '_delete')
    assert '_delete' not in (keep.item or {}) and '_delete' not in (keep.quantity or {})


def test_a_marked_line_that_is_not_on_the_document_fails_hard():
    """A delete for a line this document does not have means the client is out of step.
    Reporting it as skipped would hide that (Bill, 2026-09-22: fail hard)."""
    from tests.utils import save_document

    item = _item('DEL-3')
    order, _keep, remove = _order_with_two_lines(item)
    pk = remove.pk
    remove.delete()
    from apps.core.services.door import Refused
    with pytest.raises(Refused, match=str(pk)) as refused:
        save_document(
            'order', {'id': order.pk, 'status': 'open'},
            [{'id': pk, '_delete': True, 'item': {'item_id': item.pk}, 'quantity': {'active': 3}}]
        )
    assert refused.value.code == 'line_not_found'
    assert _on_so(item) == 5                                        # released once, not twice


@pytest.mark.parametrize('role', ['admin', 'accounting', 'sales', 'production', 'warehouse', 'support',
                                  'customer', 'vendor', 'agent'])
def test_any_employee_may_remove_a_line_and_nobody_else(role, monkeypatch):
    """Bill, 2026-12-19, Q403: "any employee", on a document their role may edit. The marker was judged
    as a field no role's list names, so every person was refused."""
    from apps.core.services import access
    from apps.core.services.door import Actor
    from apps.core.models import Contact
    from apps.transactions.views.wcapi import _not_enumerated

    monkeypatch.setattr(access, 'block_for', lambda actor, model: {'edit': ['lines.quantity.active']})
    actor = Actor(user=Contact.objects.create(email=f'{role}@example.com', role=role, attention=role))
    employee = role in access.EMPLOYEE_ROLES
    assert employee is (role not in ('customer', 'vendor', 'agent'))
    assert _not_enumerated(actor, 'order', {'lines': [{'id': 1, '_delete': True}]}) == (
        [] if employee else ['lines._delete'])


def test_an_admin_removes_a_line_through_the_door():
    from apps.core.models import Contact
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    from apps.transactions.models import OrderLine

    order, _keep, remove = _order_with_two_lines(_item('DEL-ADMIN'))
    person = Contact.objects.create(email='admin@example.com', role='admin', attention='admin')
    save_record(Actor(user=person), {'model_name': 'order', 'id': order.pk, 'lines': [{'id': remove.pk, '_delete': True}]})
    assert not OrderLine.objects.filter(pk=remove.pk).exists()


@pytest.mark.parametrize('through_the_door', [True, False])
def test_a_removed_line_leaves_the_documents_list_of_lines(through_the_door):
    """It stayed on refs.links and the form showed a blank line in its place (2026-12-19)."""
    from tests.utils import save_document

    order, keep, remove = _order_with_two_lines(_item(f'DEL-LINK-{through_the_door}'))
    order.refresh_from_db()
    assert sorted(e['id'] for e in order.refs['links']['order_line']) == sorted([keep.pk, remove.pk])
    if through_the_door:
        save_document('order', {'id': order.pk, 'status': 'open'}, [{'id': remove.pk, '_delete': True}])
    else:
        remove.delete()
    order.refresh_from_db()
    assert [e['id'] for e in order.refs['links']['order_line']] == [keep.pk]
    order.delete()
