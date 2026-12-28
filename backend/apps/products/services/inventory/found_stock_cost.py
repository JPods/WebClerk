"""Found stock nobody could value, told to the admins (Bill, 2026-12-28, Q797: "In real data, we should
report these to users to clean up"): one open Action per item, naming every line that brought some in."""
from __future__ import annotations

KEY = 'found_without_cost'


def tell_unvalued(line, quantity: float) -> None:
    """``quantity`` of this count or adjust line's item came into stock at 0. Called by the line's save."""
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    from apps.core.services.verbs import open_admin_action, open_admin_actions
    from apps.products.models import Item
    from apps.transactions.models.base_line_model import line_item_id
    item = Item.objects.only('id', 'ida', 'name').get(pk=line_item_id(line))
    name = item.ida or item.name or item.pk
    row = f'- {quantity:g} on workorder {line.workorder.ida or line.workorder_id}, line {line.line_number or line.pk}'
    action = open_admin_actions(**{f'refs__{KEY}__item_id': item.pk}).order_by('id').first()
    if action is None:
        open_admin_action(
            source='inventory', title=f'{name}: found stock is in at a cost of 0', priority=3,
            description=(f'Stock of {name} was found, no cost was given, and the item has no average cost, so it is '
                         'in stock at 0 and will sell at a cost of 0. To value it, adjust it out, then in again with '
                         f'the right unit cost, on a count workorder.\n\n{row}'),
            refs={KEY: {'item_id': item.pk, 'lines': [line.pk]}})
        return
    said = (action.description or {}).get('en') or ''
    lines = [*action.refs[KEY]['lines'], line.pk]
    save_record(Actor.system(source='inventory'), {
        'id': action.pk, 'description': {'en': f'{said}\n{row}'},
        f'refs.{KEY}': {'item_id': item.pk, 'lines': list(dict.fromkeys(lines))}}, model_key='action')
