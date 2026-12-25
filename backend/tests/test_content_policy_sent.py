"""What the server's own answers let a browser do (D3-01, S1-006; 2026-12-25)."""
import pytest
from django.http import HttpResponse
from django.test import RequestFactory

from common.middleware import ContentPolicyMiddleware
from common.middleware.content_policy import API, FRAME


def _policy(path, **answer):
    headers = answer.pop('headers', {})
    return ContentPolicyMiddleware(lambda request: HttpResponse('x', headers=headers, **answer))(
        RequestFactory().get(path))['Content-Security-Policy']


@pytest.mark.django_db
def test_an_api_answer_carries_the_policy_and_nosniff(client):
    response = client.get('/wcapi/health/')
    assert response['Content-Security-Policy'] == API
    assert "default-src 'none'" in API and "frame-ancestors 'self'" in API and 'script-src' not in API
    assert response['X-Content-Type-Options'] == 'nosniff'


def test_a_report_page_may_draw_and_nothing_in_it_runs():
    assert _policy('/wcapi/_parade_preview/', content_type='text/html') == API


def test_a_pdf_and_a_page_outside_the_api_get_the_frame_rule_only():
    assert _policy('/wcapi/report/', content_type='application/pdf') == FRAME
    assert _policy('/admin/', content_type='text/html') == FRAME


def test_a_page_that_sends_its_own_policy_keeps_it():
    assert _policy('/wcapi/_shared/', headers={'Content-Security-Policy': "default-src 'self'"}) == "default-src 'self'"
