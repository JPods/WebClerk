"""Commands that did more than they were asked: a mistyped model seeded every model (L8b-055), and an
audit called read-only rewrote records (L8b-058, L9-104)."""
from io import StringIO

import pytest
from django.core.management import CommandError, call_command, get_commands

from apps.core import layouts
from apps.core.models import Action, Setting
from tests.conftest import make_setting

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize('name', ['selectlist_bundle'])
def test_a_command_that_wrote_a_second_copy_of_a_shipped_list_is_gone(name):
    """L8b-075 lost an account list's GL accounts on the way back in; L8b-048 and L8b-051 laid layouts
    beside the definition; L8b-083 kept the cards twice. The bundles and the definitions hold them."""
    assert name not in get_commands()
