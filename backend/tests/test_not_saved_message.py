"""A save that ignores a field the role may not change says so (Bill, 2026-11-28)."""
import types

import pytest

from apps.core.services import save as door

pytestmark = pytest.mark.django_db


class _Actor:
    role = 'accounting'


def _record(**not_saved):
    return types.SimpleNamespace(**not_saved)


def test_names_the_field_and_the_role():
    msg = door.not_saved_message(_Actor(), _record(_not_saved=['dt_needed']))
    assert msg == 'Not saved: dt_needed. The accounting role may not change it; an admin can.'


def test_several_fields_read_as_them():
    msg = door.not_saved_message(_Actor(), _record(_not_saved=['priority', 'status']))
    assert msg.startswith('Not saved: priority, status. The accounting role may not change them')


def test_nothing_ignored_says_nothing():
    assert door.not_saved_message(_Actor(), _record()) is None
    assert door.not_saved_message(_Actor(), _record(_not_saved=[])) is None


def test_an_echo_of_the_stored_value_is_not_a_request():
    from apps.core.models import Contact
    c = Contact.objects.create(name_first='Ada', name_last='Lovelace', email='ada@example.fake', title='Analyst')
    assert door._echoes_stored(c, 'title', 'Analyst') is True
    assert door._echoes_stored(c, 'title', 'Director') is False
    assert door._echoes_stored(c, 'refs.links.action', []) is False
