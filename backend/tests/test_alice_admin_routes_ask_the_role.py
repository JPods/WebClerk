"""Alice's admin routes ask the login's role, not its is_staff mark (L7b-014; Bill, Q572)."""
import pytest
from rest_framework.test import APIClient

from apps.ai_assistant import views
from apps.core.models import Contact
from tests.utils import sign_in

ROUTES = ('/wcapi/ai/diagnose/', '/wcapi/ai/reindex/')


@pytest.mark.django_db
def test_the_staff_mark_opens_neither_route_and_the_admin_role_opens_both(monkeypatch):
    monkeypatch.setattr(views, 'call_command', lambda *a, **k: None)
    marked = Contact.objects.create(email='mark@example.test', role='sales', is_staff=True)
    admin = Contact.objects.create(email='ada@example.test', role='admin', is_staff=False)
    for route in ROUTES:
        assert sign_in(APIClient(), marked).post(route, {}, format='json').status_code == 403, route
        assert sign_in(APIClient(), admin).post(route, {}, format='json').status_code != 403, route
    assert sign_in(APIClient(), marked).get(ROUTES[0]).status_code == 403
