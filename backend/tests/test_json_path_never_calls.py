"""``get_nested_value`` reads; it never runs anything (S2-002, Q632).

The path text may be written by a person, so a part that names a method is not followed, and
neither is a part that begins with an underscore. The route that took such text from a request,
``/wcapi/_resolve_template/``, is removed (Q635).
"""
from types import SimpleNamespace

import pytest

from common.json_path import get_nested_value

MISSING = object()


class _Thing:
    """An object whose method records that it ran."""

    def __init__(self):
        self.ran = False
        self.name = 'widget'
        self._hidden = 'kept back'
        self.config = {'colour': {'en': 'red'}, '_private': 1}
        self.owner = SimpleNamespace(name='Ada', config={'city': 'Tulsa'})

    def act(self):
        self.ran = True
        return self.owner

    @property
    def label(self):
        return f'{self.name}!'


def test_a_method_on_the_path_is_not_run():
    thing = _Thing()
    assert get_nested_value(thing, 'act', default=MISSING) is MISSING
    assert get_nested_value(thing, 'act.name', default=MISSING) is MISSING
    assert get_nested_value(thing, 'act') is None
    assert thing.ran is False


def test_a_callable_held_in_a_dict_is_not_run_or_returned():
    thing = _Thing()
    assert get_nested_value({'go': thing.act}, 'go', default=MISSING) is MISSING
    assert get_nested_value({'cls': _Thing}, 'cls.name', default=MISSING) is MISSING
    assert thing.ran is False


def test_a_part_beginning_with_an_underscore_is_refused():
    thing = _Thing()
    assert get_nested_value(thing, '_hidden', default=MISSING) is MISSING
    assert get_nested_value(thing, '__class__', default=MISSING) is MISSING
    assert get_nested_value(thing, 'owner.__dict__', default=MISSING) is MISSING
    assert get_nested_value(thing, 'config._private', default=MISSING) is MISSING
    assert get_nested_value({'_k': 1}, '_k', default=MISSING) is MISSING


def test_dict_attribute_and_property_paths_still_resolve():
    thing = _Thing()
    assert get_nested_value({'a': {'b': {'c': 3}}}, 'a.b.c') == 3
    assert get_nested_value({'a': {'b': 0}}, 'a.b', default=MISSING) == 0
    assert get_nested_value({'a': {}}, 'a.b', default=MISSING) is MISSING
    assert get_nested_value(thing, 'name') == 'widget'
    assert get_nested_value(thing, 'label') == 'widget!'
    assert get_nested_value(thing, 'config.colour.en') == 'red'
    assert get_nested_value(thing, 'owner.name') == 'Ada'
    assert get_nested_value(thing, 'owner.config.city') == 'Tulsa'
    assert get_nested_value(thing, 'owner.nothing', default=MISSING) is MISSING
    assert get_nested_value(None, 'a', default=MISSING) is MISSING


def test_the_template_route_is_gone(authenticated_client):
    """Q635: the route that fed request text to the reader is removed, not narrowed."""
    from django.urls import NoReverseMatch, resolve, reverse
    assert resolve('/wcapi/_resolve_template/').url_name == 'wcapi-system'  # the catch-all, no view of its own
    with pytest.raises(NoReverseMatch):
        reverse('wcapi-resolve-template')
    # The address now falls to the ``wcapi/_<action>/`` catch-all, which reads only and knows no
    # such action: a POST is refused (405) and a GET is not found (404).
    assert authenticated_client.post('/wcapi/_resolve_template/', {}, format='json').status_code == 405
    assert authenticated_client.get('/wcapi/_resolve_template/').status_code == 404
