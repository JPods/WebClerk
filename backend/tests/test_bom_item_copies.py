"""A bill of material line's ida and description copies are its items' (Bill, 2026-11-28)."""
import pytest

from apps.products.models import BillOfMaterial, Item

pytestmark = pytest.mark.django_db


def _item(ida, description):
    return Item.objects.create(ida=ida, name=ida.title(), description=description)


def test_a_line_takes_both_items_ida_and_description():
    cart, wheel = _item('CART', 'Hand cart'), _item('WHEEL', 'Cart wheel')
    line = BillOfMaterial.objects.create(parent_item=cart, child_item=wheel, quantity=2)
    assert (line.parent_ida, line.parent_description) == ('CART', 'Hand cart')
    assert (line.child_ida, line.child_description) == ('WHEEL', 'Cart wheel')


def test_lines_follow_an_item_whose_description_changes():
    cart, wheel = _item('CART', 'Hand cart'), _item('WHEEL', 'Cart wheel')
    line = BillOfMaterial.objects.create(parent_item=cart, child_item=wheel, quantity=2)
    before = BillOfMaterial.objects.get(pk=line.pk).version
    cart.description = 'Hand cart, two wheels'
    cart.save()
    wheel.description = 'Wheel, 10 in'
    wheel.save()
    after = BillOfMaterial.objects.get(pk=line.pk)
    assert after.parent_description == 'Hand cart, two wheels'
    assert after.child_description == 'Wheel, 10 in'
    assert after.version == before + 2


def test_an_item_with_no_description_gives_its_name():
    cart = Item.objects.create(ida='CART2', name='Cart Two', description='')
    wheel = _item('WHEEL2', 'Wheel two')
    line = BillOfMaterial.objects.create(parent_item=cart, child_item=wheel, quantity=1)
    assert line.parent_description == 'Cart Two'
