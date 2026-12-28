"""A delete holds the role's edit scope, as a save does, and answers 404 for a record the caller does not see
(L9-017)."""
import pytest

from apps.core.models import Contact
from apps.core.services.delete import delete_record
from apps.core.services.door import Actor, Refused
from apps.orgs.models import Vendor
from tests.test_admitted_commands import role_block  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def keeper(role_block):
    role_block('vendor', 'admin', delete=True, edit_scope={'attention': 'Theirs'})
    return Actor(user=Contact.objects.create(email='keeper@example.com', role='admin'))


def test_a_delete_holds_the_roles_edit_scope(keeper):
    other = Vendor.objects.create(company='Not Theirs', attention='Someone')
    theirs = Vendor.objects.create(company='Theirs', attention='Theirs')
    with pytest.raises(Refused) as caught:
        delete_record(keeper, 'vendor', other.pk)
    assert (caught.value.status, caught.value.code) == (403, 'edit_filter_denied')
    assert Vendor.objects.filter(pk=other.pk).exists()
    assert delete_record(keeper, 'vendor', theirs.pk).deleted


def test_a_delete_of_a_record_not_there_to_the_caller_is_not_found(keeper):
    with pytest.raises(Refused) as caught:
        delete_record(keeper, 'vendor', 99999999)
    assert caught.value.status == 404
