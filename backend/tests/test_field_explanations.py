"""Every column and JSON leaf of the models staff open most says what it is for, where it is declared: a column in
help_text, a leaf in Field(description=...). A new field without an explanation fails here by name.

/json-tree shows these on Shift+hover and the databrowser shows them in its schema popup (field_leaves.model_json).
"""
import typing

import pytest
from django.db.models import JSONField

from apps.core.services import field_leaves as fl

MODELS = ('order', 'invoice', 'item', 'contact', 'customer', 'purchase', 'cash')

#: What has no explanation, and why: a guess would be worse than none. Take a name off this list by explaining it.
WHY_BLANK = {
    'Django declares it': ('Contact.last_login',),
    'nothing reads or writes it on a contact': ('ContactRefs.parents', 'ContactRefs.depends_on'),
    'nothing reads or writes it, or says what the ids are': ('ContactRefs.related_ids', 'CustomerRefs.related_ids'),
    'nothing reads or writes it, or says its shape': (
        'ItemPrefs.import', 'ItemPrefs.import_details', 'ItemPrefs.display', 'ItemPrefs.restrictions'),
    'nothing reads it, and its purpose is not clear': ('ItemFlags.linked', 'ItemFlags.pacing', 'ItemFlags.tally_by_type'),
}
BLANK = {name for names in WHY_BLANK.values() for name in names}

#: JSON fields that no class describes: only the column can be explained.
NO_CLASS = {'order.events', 'invoice.events', 'purchase.events', 'cash.gateway_response'}

#: The longest text the tooltip and the tree show well.
LONGEST = 220


def _classes_in(annotation):
    annotation = fl._unwrap(annotation)
    if fl._is_schema(annotation):
        return [annotation]
    return [cls for arg in typing.get_args(annotation) for cls in _classes_in(arg)]


def _walk(cls, seen, found):
    if cls in seen:
        return
    seen.add(cls)
    for name, field in cls.model_fields.items():
        found[f'{_owner(cls, name).__name__}.{field.alias or name}'] = field.description or ''
        for under in _classes_in(field.annotation):
            _walk(under, seen, found)


def _owner(cls, name):
    """The furthest base that has the field."""
    return [base for base in cls.__mro__ if name in getattr(base, 'model_fields', {})][-1]


def _explanations():
    """{where it is declared: its explanation} for the models, their lines, and every class their JSON reaches."""
    found, seen, no_class = {}, set(), set()
    for model in MODELS:
        for key in (model, *(child for child, _rows in fl.collections(model).values())):
            Model = fl.resolve_model(key)
            for field in Model._meta.concrete_fields:
                found[f'{Model.__name__}.{field.name}'] = str(field.help_text)
                if isinstance(field, JSONField):
                    cls = fl.schema_for(key, field.name)
                    if cls is None:
                        no_class.add(f'{key}.{field.name}')
                    else:
                        _walk(cls, seen, found)
    return found, no_class


@pytest.fixture(scope='module')
def explained():
    return _explanations()


def test_every_field_has_an_explanation_or_is_a_named_blank(explained):
    found, _ = explained
    assert len(found) > 1000, 'the walk no longer reaches the JSON of these models'
    missing = sorted(name for name, text in found.items() if not text.strip() and name not in BLANK)
    assert not missing, ('These fields say nothing of themselves. Write what each is for, in help_text (a column) or '
                         f'Field(description=...) (a JSON leaf), or name it in WHY_BLANK: {missing}')


def test_the_blanks_are_still_blank_and_still_there(explained):
    found, _ = explained
    assert sorted(BLANK) == sorted(name for name, text in found.items() if not text.strip())


def test_the_json_fields_with_no_class_are_the_known_ones(explained):
    assert explained[1] == NO_CLASS


def test_an_explanation_is_one_line_and_short(explained):
    found, _ = explained
    wrong = {name: text for name, text in found.items() if '\n' in text or len(text) > LONGEST}
    assert not wrong


def test_the_definition_carries_the_explanations_of_json_fields():
    """help: what the model says of each JSON field, one with no class included. The schema stays the class's own."""
    answer = fl.model_json('invoice')
    Invoice = fl.resolve_model('invoice')
    assert answer['help']['totals'] == Invoice._meta.get_field('totals').help_text
    assert 'events' in answer['undefined'] and answer['help']['events']
    assert set(answer['help']) <= set(answer['schema']) | set(answer['undefined'])
    assert answer['schema']['totals']['properties']['balance']['description']
