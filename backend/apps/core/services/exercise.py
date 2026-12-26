"""Flight-simulator exercises: ``setting~start`` (work/exercises/DESIGN.md).

Bill, 2026-12-20: a short exercise for one question. The program makes the record and shows it,
enters the value on "Understood", shows the change and says what is normal. It works only in the
demo data, and the server decides that (data_set.is_demo): without ``start`` there is no exercise.

An exercise is a ``wc:console`` Setting whose ``config.kind`` is ``exercise``:

    start   {model, values}: the record and what it begins with. A value {model, ida} names a
            record and becomes its id; one that is missing refuses the start and is named.
    steps   [{title, instruction, ...}], and of a step that acts:
            point | button   the field (its path in the model) or the button (its data-wc)
            enter            the value put in the field; the form is then saved
            panel            the panel the target is in (its label), opened when it is closed
            then             more of the same, done on the one click: [{point, enter} | {button}]
            expect           what must change: [{of, field, change}], change a number, 'up' or 'down'
            show             'journal_preview': the entry the record would post
            print            the ida of the Report to preview
            explanation      what is normal

The record is kept (Bill, 2026-12-20, Q435: "it is a demo database. They add to the users
understanding of the paths"). Nothing marks it, and every start makes a fresh one.
"""
from __future__ import annotations

from typing import Any, Dict

from apps.core.services import data_set
from apps.core.services.door import Actor, Refused

PURPOSE = 'wc:console'
KIND = 'exercise'
#: The buttons an exercise may press. None of them posts, releases or sends; one is added here
#: after a look at what it does.
BUTTONS = ('span-add', 'span-save')
#: Fields no exercise sets: a status is how a document is released (and then emailed) or paid, and
#: the rest say it was posted or who may see it.
NEVER_SET = ('status', 'dt_journaled', 'dt_released', 'is_locked', 'security_level', 'is_active')
SHOWS = ('journal_preview',)
SELL_SIDE = ('quote', 'order', 'invoice')
STEP_KEYS = frozenset({'title', 'instruction', 'explanation', 'point', 'button', 'enter', 'then', 'expect',
                       'show', 'print', 'panel'})


# ── the script's shape ────────────────────────────────────────────────

def _wrong(said: str):
    raise Refused(400, 'exercise_shape', f'This exercise cannot be saved: {said}', {})


def _is_reference(value) -> bool:
    return isinstance(value, dict) and set(value) == {'model', 'ida'}


def _may_set(path: str, where: str) -> None:
    for part in str(path).replace('[', '.').replace(']', '').split('.'):
        if part in NEVER_SET or part.startswith('_'):
            _wrong(f'{where} sets {path}. An exercise never posts, releases or sends.')


def _check_values(values, where: str, named: Dict[str, str]) -> None:
    for key, value in values.items():
        _may_set(key, where)
        for one in (value if isinstance(value, list) else [value]):
            if _is_reference(one):
                if named.setdefault(one['model'], one['ida']) != one['ida']:
                    _wrong(f'it names two {one["model"]} records; expect could not tell them apart.')
            elif isinstance(one, dict):
                _check_values(one, where, named)


def _check_act(act, where: str) -> None:
    if not isinstance(act, dict) or ('point' in act) == ('button' in act):
        _wrong(f'{where} names one point (a field) or one button.')
    if 'button' in act:
        if act['button'] not in BUTTONS:
            _wrong(f'{where} presses {act["button"]!r}; an exercise may press {", ".join(BUTTONS)}.')
        if 'enter' in act:
            _wrong(f'{where} presses a button and enters a value; those are two acts.')
    else:
        _may_set(act['point'], where)
        if 'enter' not in act:
            _wrong(f'{where} points at {act["point"]} and enters nothing.')


def check_script(config: dict) -> None:
    """Refuse a script the screen could not run, or that would post, release or send."""
    from apps.core.constants.model_registry import get_model, normalize_table_key
    start, steps = config.get('start'), config.get('steps')
    if not isinstance(start, dict) or not isinstance(start.get('values'), dict):
        _wrong('start holds the model and the values it begins with.')
    model = start.get('model')
    if not model or model == 'setting' or get_model(normalize_table_key(model) or model) is None:
        _wrong(f'start.model {model!r} is not a record an exercise makes.')
    named = {model: ''}
    _check_values(start['values'], 'start', named)
    if not isinstance(steps, list) or not steps:
        _wrong('it has no steps.')
    for n, step in enumerate(steps, start=1):
        where = f'step {n}'
        if not isinstance(step, dict) or not step.get('title') or not step.get('instruction'):
            _wrong(f'{where} needs a title and an instruction.')
        unknown = sorted(set(step) - STEP_KEYS)
        if unknown:
            _wrong(f'{where} has {", ".join(unknown)}, which nothing reads.')
        if 'point' in step or 'button' in step:
            _check_act(step, where)
        elif 'enter' in step or 'then' in step:
            _wrong(f'{where} acts and points at nothing.')
        for act in step.get('then') or []:
            _check_act(act, where)
        for e in step.get('expect') or []:
            if not isinstance(e, dict) or set(e) != {'of', 'field', 'change'} or e['of'] not in named:
                _wrong(f'{where}: expect says of which record ({", ".join(named)}), the field and the change.')
            if not (e['change'] in ('up', 'down') or (isinstance(e['change'], (int, float))
                                                     and not isinstance(e['change'], bool))):
                _wrong(f'{where}: a change is a number, "up" or "down", not {e["change"]!r}.')
        if step.get('show') is not None and step['show'] not in SHOWS:
            _wrong(f'{where} shows {step["show"]!r}; it may show {", ".join(SHOWS)}.')


# ── start ─────────────────────────────────────────────────────────────

def _exercise(ctx) -> dict:
    setting = ctx.obj
    config = setting.config if isinstance(setting.config, dict) else {}
    if setting.purpose != PURPOSE or config.get('kind') != KIND or not setting.is_active:
        raise Refused(400, 'not_an_exercise', f'{setting.name or setting.ida} is not an exercise.', {'id': setting.pk})
    if not data_set.is_demo():
        raise Refused(403, 'demo_only', f'Exercises run only in the demo data. {data_set.disagreement()}', {})
    if ctx.actor.kind != 'user':
        raise Refused(403, 'exercise_needs_person', 'An exercise is started by the person doing it.', {})
    return config


def _resolve(actor: Actor, values, named: Dict[str, dict]):
    """The values with each {model, ida} replaced by that record's id."""
    if _is_reference(values):
        from apps.core.services.record_serialize import visible_queryset
        found = list(visible_queryset(values['model'], actor=actor)[1]
                     .filter(ida=values['ida'], is_active=True).values_list('pk', flat=True)[:2])
        if len(found) != 1:
            raise Refused(409, 'exercise_record_missing',
                          f'This exercise uses {values["model"]} {values["ida"]}, and there is '
                          f'{"more than one" if found else "none you can see"} in this data.', dict(values))
        named[values['model']] = {**values, 'id': found[0]}
        return found[0]
    if isinstance(values, dict):
        return {k: _resolve(actor, v, named) for k, v in values.items()}
    if isinstance(values, list):
        return [_resolve(actor, v, named) for v in values]
    return values


def _price(actor: Actor, values: dict) -> None:
    """A line as the item search adds it: the item's description, its price to this customer and
    its cost (price_resolver, the one that prices every line). Someone who is not shown the cost sends
    none, and the save fills it."""
    from apps.products.models import Item
    from apps.products.services.price_resolver import price_lines
    for line in values.get('lines') or []:
        item = Item.objects.get(pk=line['item']['item_id'])
        priced = price_lines(actor, [{'item_id': item.pk, 'qty': (line.get('quantity') or {}).get('active')}],
                             customer_id=values.get('customer_id'))['lines'][0]
        line['item'] = {**line['item'], 'description': item.description or item.name or ''}
        line['price'] = {'unit': priced['price']['price'], **(line.get('price') or {})}
        if 'unit' in priced['cost']:
            line['cost'] = {'unit': priced['cost']['unit'], **(line.get('cost') or {})}


def _in_stock(values: dict, steps: list) -> None:
    """An invoice takes its stock when it is saved, and WebClerk lets it go short. Every run sells
    for good, so one the stock cannot cover is refused by name, before anything is made."""
    from apps.products.models import Item
    acts = [a for step in steps for a in (step, *(step.get('then') or []))]
    sells: Dict[int, float] = {}
    for n, line in enumerate(values.get('lines') or []):
        most = max(float(q) for q in [(line.get('quantity') or {}).get('active') or 0]
                   + [a['enter'] for a in acts if a.get('point') == f'lines[{n}].quantity.active'])
        sells[line['item']['item_id']] = sells.get(line['item']['item_id'], 0) + most
    for item in Item.objects.filter(pk__in=sells):
        held = float((item.quantity or {}).get('on_hand') or 0)
        if held < sells[item.pk]:
            raise Refused(409, 'exercise_stock',
                          f'This exercise sells {sells[item.pk]:g} of item {item.ida}, and {held:g} are on hand. '
                          f'Receive more of it, then start again. Nothing was made.',
                          {'item': item.ida, 'on_hand': held, 'sells': sells[item.pk]})


def start(ctx) -> Dict[str, Any]:
    """Make the exercise's record, as the person doing it: {made, named}."""
    from apps.core.services.new import new_record
    from apps.core.services.role_filter import can_create
    from apps.core.services.save import save_record
    config, actor = _exercise(ctx), ctx.actor
    check_script(config)
    model = config['start']['model']
    if not can_create(actor, model):
        raise Refused(403, 'exercise_needs_create',
                      f'This exercise makes {model} records, and your role may not create them. '
                      f'Nothing was made.', {'model': model})
    named: Dict[str, dict] = {}
    values = _resolve(actor, config['start']['values'], named)
    if model == 'invoice':
        _in_stock(values, config['steps'])
    if model in SELL_SIDE:
        _price(actor, values)
    born = new_record(actor, model, {})
    saved = save_record(actor, {**values, 'id': born.obj.pk}, model_key=model)
    made = {'model': model, 'id': saved.obj.pk, 'ida': getattr(saved.obj, 'ida', '') or ''}
    return {'made': made, 'named': {**named, model: made}}


def register_exercise_commands() -> None:
    from apps.core.services.verbs import register_command
    # Not an edit of the Setting: any signed-in person of the company may do an exercise, and what
    # they may make is their role's, checked by start and by the doors it goes through.
    register_command('setting', 'start', start, admit=lambda actor: actor.kind == 'user',
                     tells=('made', 'named'),
                     # What an exercise makes, as the person doing it: the door checks their create right.
                     posts=('quote', 'quote_line', 'order', 'order_line', 'invoice', 'invoice_line', 'action', 'item',
                            'inventory_layer', 'products.inventorymovement'))
