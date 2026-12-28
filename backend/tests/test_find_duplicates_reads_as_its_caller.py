"""The duplicate search shows its caller what a read would (S2-106). It failed on every run until the merge it
leads to kept what pointed at the loser (L1-038)."""
import pytest
from django.utils.crypto import get_random_string

from apps.core.models import Contact
from apps.core.services.door import Actor, Refused
from apps.core.services.record_dedup import find_duplicates
from apps.orgs.models import Customer

pytestmark = pytest.mark.django_db


@pytest.fixture
def boss(django_user_model):
    return Actor(user=django_user_model.objects.create_superuser(
        email='finder@example.com', password=get_random_string(20), name_first='F', name_last='R'))


def test_two_people_of_one_name_are_found(boss):
    one, two = [Contact.objects.create(name_first='Ada', name_last='Lovelace', email=e) for e in ('a1@example.com', None)]
    Contact.objects.create(name_first='Ada', name_last='Byron')
    [group] = find_duplicates(boss, 'contact', ['name_first+name_last'])['groups']
    assert {r['id'] for r in group['records']} == {one.pk, two.pk} and group['recommended_winner'] == one.pk


def test_customers_are_searched_among_customers(boss):
    for _ in range(2):
        Customer.objects.create(company='Twice Co')
    assert find_duplicates(boss, 'customer', ['company'])['total_duplicates'] == 1


@pytest.mark.parametrize('field', ['password', 'customer__company', 'metadata', 'no_such_field'])
def test_a_field_the_caller_does_not_read_is_neither_compared_nor_shown(boss, field):
    with pytest.raises(Refused) as caught:
        find_duplicates(boss, 'contact', ['name_first', field])
    assert caught.value.code == 'match_field_not_yours'
