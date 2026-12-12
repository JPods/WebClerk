"""A contact's email makes no domain; a domain added to the contact starts with the email's
(Bill, 2026-12-12: "let's not offer it until they + add the domain ... I do like the idea of auto
filling it on opening the add record, even if it is gmail")."""
import pytest

from apps.core.services import verbs
from apps.core.services.door import Actor

pytestmark = pytest.mark.django_db


def _contact(email):
    from apps.core.models import Contact
    return Contact.objects.create(name_first='Mark', name_last='Twain', email=email)


def _add_domain(contact):
    from apps.communications.models import Domain
    made = verbs.run(Actor.system(), 'new', 'domain', {'_parent': {'model': 'contact', 'id': contact.pk}}).obj
    return Domain.objects.get(pk=made.pk)


def test_an_email_makes_no_domain():
    from apps.communications.models import Domain
    from apps.core.models import Contact
    contact = _contact('mark@hannibal.fake')
    assert not Domain.objects.filter(contact_id=contact.pk).exists()
    assert Contact.objects.get(pk=contact.pk).domain_id is None


@pytest.mark.parametrize('email, path', [('mark@hannibal.fake', 'hannibal.fake'), ('Mark@Gmail.com', 'gmail.com')])
def test_a_domain_added_to_a_contact_starts_with_the_emails(email, path):
    assert _add_domain(_contact(email)).path == path


def test_a_domain_added_to_a_contact_with_no_email_is_blank():
    assert _add_domain(_contact('')).path == ''
