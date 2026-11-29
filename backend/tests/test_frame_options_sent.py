"""The server tells browsers who may frame it (security audit M6, 2026-11-29).

X_FRAME_OPTIONS was set but XFrameOptionsMiddleware was not installed, so nothing was sent and
any site could frame the app (manage.py check --deploy: security.W002). SAMEORIGIN, not DENY:
the admin dashboard and the report parade frame the app's own pages.
"""
import pytest
from django.conf import settings

pytestmark = pytest.mark.django_db


def test_the_middleware_is_installed_and_the_policy_is_sameorigin():
    assert 'django.middleware.clickjacking.XFrameOptionsMiddleware' in settings.MIDDLEWARE
    assert settings.X_FRAME_OPTIONS == 'SAMEORIGIN'


@pytest.mark.parametrize('path', ['/wcapi/health/', '/admin/login/'])
def test_a_response_carries_the_header(client, path):
    response = client.get(path)
    assert response.headers.get('X-Frame-Options') == 'SAMEORIGIN', (path, response.status_code)


def test_django_check_no_longer_warns_w002():
    from django.core.checks.security.base import check_xframe_options_middleware
    assert check_xframe_options_middleware(None) == []
