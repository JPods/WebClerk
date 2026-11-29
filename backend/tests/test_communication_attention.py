"""A phone's and an email's attention is its contact's (Bill, 2026-11-28)."""
import pytest

from apps.communications.models import Email, Phone
from apps.core.models import Contact

pytestmark = pytest.mark.django_db


def _contact(first='Ada', last='Lovelace'):
    return Contact.objects.create(name_first=first, name_last=last, email=f'{first}.{last}@example.fake'.lower())


def test_a_new_phone_and_email_take_the_contacts_attention():
    c = _contact()
    phone = Phone.objects.create(contact=c, number='+16125550100')
    email = Email.objects.create(contact=c, email='second@example.fake')
    assert phone.attention == 'Ada Lovelace'
    assert email.attention == 'Ada Lovelace'


def test_a_typed_attention_is_replaced_by_the_contacts():
    c = _contact()
    phone = Phone.objects.create(contact=c, number='+16125550101', attention='Front desk')
    assert Phone.objects.get(pk=phone.pk).attention == 'Ada Lovelace'


def test_records_follow_the_contact_when_its_name_changes():
    c = _contact()
    phone = Phone.objects.create(contact=c, number='+16125550102')
    before = Phone.objects.get(pk=phone.pk).version
    c.name_last = 'King'
    c.save()
    after = Phone.objects.get(pk=phone.pk)
    assert after.attention == 'Ada King'
    assert after.version == before + 1
    assert set(Email.objects.filter(contact=c).values_list('attention', flat=True)) == {'Ada King'}


def test_a_record_with_no_contact_keeps_what_it_has():
    phone = Phone.objects.create(number='+16125550103', attention='Switchboard')
    phone.name = 'main'
    phone.save()
    assert Phone.objects.get(pk=phone.pk).attention == 'Switchboard'


def test_a_partial_save_still_writes_the_attention():
    c = _contact()
    phone = Phone.objects.create(contact=c, number='+16125550104')
    Phone.objects.filter(pk=phone.pk).update(attention='')
    phone = Phone.objects.get(pk=phone.pk)
    phone.name = 'cell'
    phone.save(update_fields=['name'])
    assert Phone.objects.get(pk=phone.pk).attention == 'Ada Lovelace'


def test_an_address_a_domain_and_a_touch_take_it_too():
    from apps.communications.models import Address, Domain, Touch
    c = _contact('Grace', 'Hopper')
    address = Address.objects.create(contact=c, address1='1 Navy Way', city='Arlington', state='VA', zip='22202', country='US')
    domain = Domain.objects.create(contact=c, path='hopper.fake')
    touch = Touch.objects.create(contact_id=c.pk, channel='call', subject='Intro call')
    assert (address.attention, domain.attention, touch.attention) == ('Grace Hopper',) * 3
    c.name_last = 'Murray'
    c.save()
    assert Address.objects.get(pk=address.pk).attention == 'Grace Murray'
    assert Domain.objects.get(pk=domain.pk).attention == 'Grace Murray'
    assert Touch.objects.get(pk=touch.pk).attention == 'Grace Murray'
