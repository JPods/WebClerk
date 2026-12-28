"""HTTP doors that nothing needed are gone (fix seat w1, 2026-12-25; second scrub D1, D2).

A route no screen and no agent calls is a door with no user. Each address below once had a
view of its own; it must no longer reach that view. Addresses that begin ``wcapi/_`` now fall
to the system dispatcher, which knows no such action and says so; the rest fall to the REST
channel or to nothing.
"""
import pytest
from django.urls import Resolver404, resolve
from rest_framework.test import APIClient

from apps.core.models import Contact

pytestmark = pytest.mark.django_db

#: (address, the view class that used to answer it)
REMOVED = [
    ('/wcapi/_sample_data/', 'SampleDataView'),           # D1-01 / D2-01
    ('/wcapi/_component_parade_preview/', 'ComponentParadePreviewView'),   # L8b-041 / D2-02
    # D1-08: routed, and called by no screen, test helper, agent script or other service.
    ('/wcapi/order/dt_created/1/2/', 'RangeQueryView'),
    ('/wcapi/_burndown/1/', 'BurndownView'),
    ('/wcapi/_qa_apply/', 'ApplyQuestionsView'),
    ('/wcapi/_qa_groups/', 'ListQuestionGroupsView'),
    ('/wcapi/_qa/order/1/', 'ParentQAView'),
    ('/wcapi/docs/qa/apply/', 'ApplyQuestionsView'),
    ('/wcapi/docs/qa/groups/', 'ListQuestionGroupsView'),
    ('/wcapi/docs/qa/order/1/', 'ParentQAView'),
    ('/wcapi/docs/stats/', 'DocsStatsView'),
    ('/wcapi/_template_fields/', 'TemplateFieldsView'),
    ('/wcapi/', 'APIRootView'),
    ('/wcapi/quote/1/populate_commission/', 'QuoteViewSet'),
    ('/wcapi/order/1/populate_commission/', 'OrderViewSet'),
    ('/wcapi/invoice/1/populate_commission/', 'InvoiceViewSet'),
    ('/wcapi/invoice/1/cash_status/', 'InvoiceViewSet'),
    ('/wcapi/transfers/validate/', 'validate_transfer'),
    ('/wcapi/cash/history/', 'cash_history'),
    ('/wcapi/cash/checkout-pricing/1/', 'checkout_pricing'),
    ('/wcapi/products/inventory/adjustments/', 'InventoryAdjustmentHistoryView'),
    ('/wcapi/products/items/1/bom/recalc-cost/', 'BOMRecalcCostView'),
    ('/wcapi/products/items/1/bom/propagate-cost/', 'BOMPropagateCostView'),
    ('/wcapi/products/items/1/serials/receive/', 'SerialReceiveView'),
    ('/wcapi/products/items/1/serials/reference/', 'SerialReferenceView'),
    ('/wcapi/products/serials/search/', 'SerialSearchView'),
    ('/wcapi/products/serials/warranty/', 'SerialWarrantyView'),
    ('/wcapi/products/serials/1/issue/', 'SerialIssueView'),
    ('/wcapi/products/serials/1/return/', 'SerialReturnView'),
    ('/wcapi/ai/coaching/feedback/', 'CoachingFeedbackView'),
    ('/wcapi/ai/pii/parse/', 'PiiParseView'),
    ('/wcapi/ai/pii/correct/', 'PiiCorrectView'),
    ('/wcapi/ai/episodes/review/', 'EpisodeReviewView'),
    ('/wcapi/ai/episodes/review/bulk/', 'EpisodeBulkReviewView'),
    ('/wcapi/ai/episodes/summary/', 'EpisodeSummaryView'),
    ('/wcapi/ai/episodes/detect-patterns/', 'EpisodeDetectPatternsView'),
    ('/wcapi/ai/support/summary/', 'SupportSummaryView'),
    ('/wcapi/ai/support/detect-patterns/', 'SupportDetectPatternsView'),
    ('/portal/', '<lambda>'),
    ('/portal/index.html', '<lambda>'),
]


def _view_name(path):
    try:
        match = resolve(path)
    except Resolver404:
        return None
    return getattr(match.func, 'view_class', match.func).__name__


def _client(role):
    user = Contact.objects.create(email=f'{role}-doors@example.com', role=role)
    client = APIClient()
    client.force_authenticate(user=user)
    return client


@pytest.mark.parametrize('path,old_view', REMOVED)
def test_a_removed_address_no_longer_reaches_its_old_view(path, old_view):
    assert _view_name(path) != old_view


def test_sample_data_answers_no_one_with_a_file():
    """D1-01: the route joined the caller's ``model`` text into a file path. It is gone, so a
    name that is a real sample file gets the dispatcher's 'unknown action', even for an admin."""
    response = _client('admin').get('/wcapi/_sample_data/', {'model': 'invoice'})
    assert response.status_code == 404
    assert 'lines' not in response.json().get('data', {})


def test_component_preview_hands_no_one_a_model_s_rows():
    """L8b-041: the route answered any login with the newest rows of any model, every column.
    It is gone; the screens read sample rows through the channel, under the role's lists."""
    Contact.objects.create(email='seen-by-preview@example.com', role='customer')
    response = _client('admin').get('/wcapi/_component_parade_preview/', {'model': 'contact'})
    assert response.status_code == 404
    assert 'seen-by-preview@example.com' not in response.content.decode()


STAFF_PARADES = ['/wcapi/_component_parade/?type=list', '/wcapi/_setting_parade_manifest/',
                 '/wcapi/_setting_parade_preview/?setting_id=1']


@pytest.mark.parametrize('path', STAFF_PARADES)
@pytest.mark.parametrize('role', ['customer', 'vendor', 'user'])
def test_the_layout_and_setting_parades_are_for_staff(path, role):
    """D1-04: these answered any login, a self-registered customer included."""
    assert _client(role).get(path).status_code == 403


def test_a_staff_role_walks_the_setting_parade():
    """Read through the channel's rows (visible_queryset): a sales login, like on the channel, sees the
    installed Settings (level 1) and not one that is unpublished (security_level 0); an admin sees both."""
    from apps.core.models import Setting
    client = _client('admin')
    manifest = client.get('/wcapi/_setting_parade_manifest/')
    assert manifest.status_code == 200
    body = manifest.json()
    first = body.get('data', body)['groups'][0]['settings'][0]
    preview = client.get('/wcapi/_setting_parade_preview/', {'setting_id': first['id']})
    assert preview.status_code == 200
    assert client.get('/wcapi/_component_parade/', {'type': 'list'}).status_code == 200

    sales = _client('sales')

    def ids(who):
        body = who.get('/wcapi/_setting_parade_manifest/').json()
        return {row['id'] for group in body.get('data', body)['groups'] for row in group['settings']}
    assert first['id'] in ids(sales)
    assert sales.get('/wcapi/_setting_parade_preview/', {'setting_id': first['id']}).status_code == 200
    Setting.objects.filter(pk=first['id']).update(security_level=0)
    assert first['id'] in ids(client) and first['id'] not in ids(sales) and ids(sales)
    assert sales.get('/wcapi/_setting_parade_preview/', {'setting_id': first['id']}).status_code == 404


# ── The wcapi/_<action>/ catch-all (D1-06) ───────────────────────────────────

def test_the_dispatcher_refuses_a_stranger_for_an_action_not_named_public(monkeypatch):
    """It was AllowAny by class: the next action added would have been open to strangers."""
    from apps.core.views.system_dispatch import SystemDispatchView
    from rest_framework.response import Response
    monkeypatch.setitem(SystemDispatchView.ACTIONS, 'w1_probe', '_handle_w1_probe')
    monkeypatch.setattr(SystemDispatchView, '_handle_w1_probe',
                        lambda self, request: Response({'reached': True}), raising=False)
    assert APIClient().get('/wcapi/_w1_probe/').status_code in (401, 403)
    assert _client('customer').get('/wcapi/_w1_probe/').status_code == 200


def test_the_dispatcher_does_not_list_its_actions_to_a_stranger():
    response = APIClient().get('/wcapi/_no_such_action/')
    assert response.status_code in (401, 403)
    assert 'pjpv' not in response.content.decode()


def test_the_one_public_action_is_named():
    from apps.core.views.system_dispatch import SystemDispatchView
    assert SystemDispatchView.PUBLIC_ACTIONS == {'pjpv_fields'}
    assert SystemDispatchView.PUBLIC_ACTIONS <= set(SystemDispatchView.ACTIONS)
    assert _client('admin').get('/wcapi/_pjpv_envelopes/').status_code == 404   # no caller: removed
    assert APIClient().get('/wcapi/_pjpv_fields/', {'envelope': 'totals'}).status_code == 200
    # L9-108: an org's aspects and comments have one schema, elsewhere; the catalog served a second.
    for second in ('org_address', 'org_domain', 'financial_credit', 'comments'):
        assert APIClient().get('/wcapi/_pjpv_fields/', {'envelope': second}).status_code == 404, second


# ── What was a door once and is not routed must not come back by its old view ──

DEAD_MODULES = [
    'apps.core.views.admin_function_view', 'apps.core.views.schema_fields_view',
    'apps.docs.views.readme_view', 'apps.docs.views.tag_view', 'apps.products.views.item_variants',
    'apps.sync.views.google_calendar', 'apps.transactions.views.requisition_view',
    'apps.transactions.views.transaction_views', 'common.base_views', 'common.search_mixins',
    'common.error_views',
]


@pytest.mark.parametrize('module', DEAD_MODULES)
def test_a_view_module_nothing_routed_is_deleted(module):
    """D2-14: view classes no URL named; two would have answered strangers the day one did."""
    import importlib
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module(module)


def test_the_static_portal_is_not_a_door():
    """S2-016: a second portal of plain pages that called routes no longer defined."""
    from apps.core.services import doors
    assert not doors.is_door('/portal/')
    assert APIClient().get('/portal/').status_code == 404


# ── The JPods app is not part of WebClerk (Bill, 2026-12-25, Q643) ──────

JPODS_ADDRESSES = ['price/', 'invoice/', 'trip/', 'ui/contacts/', 'ui/identify/', 'ui/stations/',
                   'ui/price/', 'ui/travel/']


def test_the_jpods_app_is_not_installed():
    from importlib.util import find_spec
    from django.apps import apps
    from django.core.management import get_commands
    assert not apps.is_installed('apps.jpods')
    assert find_spec('apps.jpods') is None
    assert 'seed_jpods_demo' not in get_commands()


@pytest.mark.parametrize('tail', JPODS_ADDRESSES)
def test_no_jpods_address_reaches_a_view_of_its_own(tail):
    try:
        match = resolve(f'/wcapi/jpods/{tail}')
    except Resolver404:
        return
    assert 'jpods' not in match.func.__module__


def test_a_stranger_gets_nothing_from_a_jpods_address():
    for tail in JPODS_ADDRESSES:
        assert APIClient().get(f'/wcapi/jpods/{tail}').status_code in (401, 403, 404, 405), tail
