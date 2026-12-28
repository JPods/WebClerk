"""Contact.is_staff opens nothing (S2-012, Q572): the role does."""
from types import SimpleNamespace

import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact

pytestmark = pytest.mark.django_db


def _user(role, **extra):
    return Contact.objects.create(email=f'{role}-box@example.com', role=role, **extra)


def _client(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def test_report_fields_are_for_staff_by_role():
    assert _client(_user('customer', is_staff=True)).get('/wcapi/_report_fields/', {'model': 'order'}).status_code == 403
    assert _client(_user('sales')).get('/wcapi/_report_fields/', {'model': 'order'}).status_code == 200


def test_a_cash_rows_own_notes_are_for_staff_by_role():
    from apps.transactions.serializers.cash_serializer import CashSerializer
    from apps.transactions.models import Cash
    row = Cash.objects.create(amount=5, type='cash-in', method='check')
    shown = lambda user: set(CashSerializer(row, context={'request': SimpleNamespace(user=user)}).data)  # noqa: E731
    ticked, staff = shown(_user('customer', is_staff=True)), shown(_user('accounting'))
    assert ticked < staff
