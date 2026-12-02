# Core app URLs
# Convention: _ prefix = system plumbing (React-to-WC3 metadata/config)
#             no prefix = data CRUD + auth
# See: readmes/topics/architecture/wcapi-system-endpoints.md
from django.urls import path, register_converter


class RangeModelConverter:
    """A model name for the range-query route, never an app's mounted prefix.

    wcapi/<model>/<field>/<from>/<to>/ sits in core's urls, which load before the apps', so it
    caught any four-segment path below wcapi/: /wcapi/sync/bundle/<uuid>/approve/ never reached
    its view (2026-11-29). The prefixes named here are refused, so the app's own route answers.
    Each prefix opened after a look at the views it un-shadows (2026-11-29): sync; then ai,
    docs and products, whose views were gated first (tests/test_shadowed_routes_open_behind_roles.py).
    """
    MOUNTED_PREFIXES = ('sync', 'ai', 'docs', 'products')
    regex = r'(?!(?:' + '|'.join(MOUNTED_PREFIXES) + r')/)[^/]+'

    def to_python(self, value):
        return value

    def to_url(self, value):
        return value


register_converter(RangeModelConverter, 'range_model')
from apps.core.views.cookie_token_refresh import CookieTokenRefreshView
from apps.core.token_views import RoleTokenObtainPairView

from apps.core.views.auth_views import AuthAcceptView, AuthResetView, AuthLoginView, AuthLogoutView, AuthMeView, AuthRegisterView
from apps.core.views.wcapi import (
    ModelNameListView,
    ModelDetailView,
    SearchPresetListView,
)
from apps.core.views.range_query_view import RangeQueryView
from apps.core.views.save_search_view import SaveSearchView
from apps.core.views.layout_reset_view import LayoutResetView
from apps.core.views.select_list_view import SelectListView
from apps.core.views.manage_view import ManageWcapiView
from apps.core.views.report_view import ReportDownloadView
from apps.core.views.report_fields_view import ReportFieldsView
from apps.core.views.burndown_view import BurndownView
from apps.core.views.selectlist_view import SelectListCatalogView
from apps.core.views.view_query import ViewQueryView
from apps.core.views.system_info import SystemInfoView
from apps.core.views.wchq_submit_view import WchqSubmitView
from apps.core.views.inquiry_view import InquiryStartView, InquiryView
from apps.core.views.bootstrap_view import BootstrapView
from apps.core.views.refs_mismatch_view import RefsMismatchView
from apps.core.views.permissions import UserPermissionsView, ModelPermissionsView
from apps.core.views.image_view import ImageView
from apps.core.views.template_views import ResolveTemplateView, TemplateFieldsView
from apps.core.views.sample_data_view import SampleDataView
from apps.core.views.parade_preview_view import ParadePreviewView, ParadeManifestView, ParadeFeedbackView
from apps.core.views.setting_parade import SettingParadeManifestView, SettingParadePreviewView, SettingParadeFeedbackView
from apps.core.views.testing_parade import TestParadeManifestView, TestParadeRunView, TestParadeFeedbackView
from apps.core.views.layout_parade import LayoutParadeView
from apps.core.views.component_parade import ComponentParadeView, ComponentParadePreviewView
from apps.core.views.system_dispatch import SystemDispatchView
from apps.core.views.init_bundle_view import InitBundleView, NamedBundleView
from apps.core.views.register_installation_view import RegisterInstallationView, SubscriptionView
from apps.core.views.instance_submit_view import InstanceSubmitView
from apps.core.views.hook_clearance_view import HookClearanceView
from apps.core.views.hook_submit_view import HookSubmitView
from apps.docs.views.qa_view import ApplyQuestionsView, ListQuestionGroupsView, ParentQAView

urlpatterns = [
    # ── Auth (no prefix — user-facing) ─────────────────────────────
    path("wcapi/register/", AuthRegisterView.as_view(), name="api-auth-register"),
    path("wcapi/signup/", AuthRegisterView.as_view(), name="api-auth-signup"),
    path("wcapi/login/", AuthLoginView.as_view(), name="api-auth-login"),
    path("wcapi/accept/", AuthAcceptView.as_view(), name="api-auth-accept"),
    path("wcapi/reset/", AuthResetView.as_view(), name="api-auth-reset"),
    path("wcapi/logout/", AuthLogoutView.as_view(), name="api-auth-logout"),
    path("wcapi/me/", AuthMeView.as_view(), name="api-auth-me"),
    path("wcapi/token/", RoleTokenObtainPairView.as_view(), name="token_obtain_pair"),
    path("wcapi/token_refresh/", CookieTokenRefreshView.as_view(), name="token_refresh"),

    # ── Data CRUD (no prefix — business records) ───────────────────
    # What this user may see and change, and what the record's own state locks
    path("wcapi/<str:model_name>/fields/",
         __import__('apps.core.views.field_rules_view', fromlist=['FieldRulesView']).FieldRulesView.as_view(),
         name="wcapi-field-rules"),

    path("wcapi/<range_model:model_name>/<str:field>/<str:from_val>/<str:to_val>/", RangeQueryView.as_view(), name="wcapi-range-query"),
    path("wcapi/report/run/", ReportDownloadView.as_view(), name="wcapi-report-run"),

    # ── System plumbing (_ prefix — React-to-WC3 metadata/config) ──
    path("wcapi/_manage/", ManageWcapiView.as_view(), name="wcapi-manage"),
    path("wcapi/_report_fields/", ReportFieldsView.as_view(), name="wcapi-report-fields"),
    path("wcapi/_burndown/<int:project_id>/", BurndownView.as_view(), name="wcapi-burndown"),
    path("wcapi/_model_list/", ModelNameListView.as_view(), name="model-name-list"),
    path("wcapi/_model_detail/", ModelDetailView.as_view(), name="model-detail"),
    path("wcapi/_search_presets/", SearchPresetListView.as_view(), name="search-preset-list"),
    path("wcapi/_save_search/", SaveSearchView.as_view(), name="wcapi-save-search"),
    path("wcapi/_selectlist/", SelectListView.as_view(), name="wcapi-selectlist"),
    path("wcapi/_layout_reset/", LayoutResetView.as_view(), name="wcapi-layout-reset"),
    path("wcapi/_selectlists/", SelectListCatalogView.as_view(), name="wcapi-selectlist-catalog"),
    path("wcapi/_view/", ViewQueryView.as_view(), name="wcapi-view-query"),
    path("wcapi/_bootstrap/", BootstrapView.as_view(), name="wcapi-bootstrap"),
    path("wcapi/_system_info/", SystemInfoView.as_view(), name="system-info"),
    path("wcapi/_wchq_submit/", WchqSubmitView.as_view(), name="wchq-submit"),
    path("wcapi/_inquiry/start/", InquiryStartView.as_view(), name="wcapi-inquiry-start"),
    path("wcapi/_inquiry/", InquiryView.as_view(), name="wcapi-inquiry"),
    # QA
    path("wcapi/_qa_apply/", ApplyQuestionsView.as_view(), name="wcapi-qa-apply"),
    path("wcapi/_qa_groups/", ListQuestionGroupsView.as_view(), name="wcapi-qa-groups"),
    path("wcapi/_qa/<str:parent_model>/<int:parent_id>/", ParentQAView.as_view(), name="wcapi-qa-parent"),
    # Dev tools
    # Refs mismatch audit
    path("wcapi/_refs_mismatch/", RefsMismatchView.as_view(), name="refs-mismatch"),
    # Sample data + parade
    path("wcapi/_sample_data/", SampleDataView.as_view(), name="wcapi-sample-data"),
    path("wcapi/_parade_preview/", ParadePreviewView.as_view(), name="wcapi-parade-preview"),
    path("wcapi/_parade_manifest/", ParadeManifestView.as_view(), name="wcapi-parade-manifest"),
    path("wcapi/_parade_feedback/", ParadeFeedbackView.as_view(), name="wcapi-parade-feedback"),
    # Setting parade
    path("wcapi/_setting_parade_manifest/", SettingParadeManifestView.as_view(), name="wcapi-setting-parade-manifest"),
    path("wcapi/_setting_parade_preview/", SettingParadePreviewView.as_view(), name="wcapi-setting-parade-preview"),
    path("wcapi/_setting_parade_feedback/", SettingParadeFeedbackView.as_view(), name="wcapi-setting-parade-feedback"),
    # Layout parade
    path("wcapi/_layout_parade/", LayoutParadeView.as_view(), name="wcapi-layout-parade"),
    # Component parade
    path("wcapi/_component_parade/", ComponentParadeView.as_view(), name="wcapi-component-parade"),
    path("wcapi/_component_parade_preview/", ComponentParadePreviewView.as_view(), name="wcapi-component-parade-preview"),
    # Test parade
    path("wcapi/_test_parade_manifest/", TestParadeManifestView.as_view(), name="wcapi-test-parade-manifest"),
    path("wcapi/_test_parade_run/", TestParadeRunView.as_view(), name="wcapi-test-parade-run"),
    path("wcapi/_test_parade_feedback/", TestParadeFeedbackView.as_view(), name="wcapi-test-parade-feedback"),
    # Template resolution
    path("wcapi/_resolve_template/", ResolveTemplateView.as_view(), name="wcapi-resolve-template"),
    path("wcapi/_template_fields/", TemplateFieldsView.as_view(), name="wcapi-template-fields"),
    # RBAC Permissions
    path("wcapi/_permissions/", UserPermissionsView.as_view(), name="wcapi-permissions"),
    path("wcapi/_permissions/<str:model_name>/", ModelPermissionsView.as_view(), name="wcapi-permissions-model"),
    # Image library
    path("wcapi/_image/<str:model_name>/<str:ida>/<str:size>", ImageView.as_view(), name="wcapi-image"),
    # WCHQ services — no auth required (system config only, no business data)
    path("wcapi/init-bundle/", InitBundleView.as_view(), name="wcapi-init-bundle"),
    # Named recommended sets — an installation asks for the one it is missing
    path("wcapi/get/bundle_<str:name>.json", NamedBundleView.as_view(), name="wcapi-named-bundle"),
    path("wcapi/register-installation/", RegisterInstallationView.as_view(), name="wcapi-register-installation"),
    path("wcapi/register-installation/subscribe/", SubscriptionView.as_view(), name="wcapi-subscribe"),
    path("wcapi/instance/submit/", InstanceSubmitView.as_view(), name="wcapi-instance-submit"),
    path("wcapi/hooks/review/", HookClearanceView.as_view(), name="wcapi-hook-review"),
    path("wcapi/hooks/submit/", HookSubmitView.as_view(), name="wcapi-hook-submit"),
    # System dispatcher — catch-all for _pjpv_* and future system actions
    # MUST be last so specific _ routes above take priority
    path("wcapi/_<str:action>/", SystemDispatchView.as_view(), name="wcapi-system"),
]
