from django.contrib import admin
from django.urls import include, path
from django.conf import settings
from django.conf.urls.static import static
from django.views.generic import RedirectView
from django.http import FileResponse
from django.views.static import serve as static_serve
import os
from drf_spectacular.views import (
    SpectacularAPIView,
    SpectacularRedocView,
    SpectacularSwaggerView
)
from apps.core.views.channel_view import (CommandChannelView, ModelChannelView,
                                           ReceiveChannelView)
from apps.docs.urls import upload_urlpatterns
# SystemDispatchView registered in apps.core.urls (after specific _ routes)

urlpatterns = [
    # Root redirect → Swagger docs
    path('', RedirectView.as_view(url='/wcapi/swagger/', permanent=False), name='root'),

    # API Documentation
    path('wcapi/schema/', SpectacularAPIView.as_view(), name='schema'),
    path('wcapi/swagger/', SpectacularSwaggerView.as_view(url_name='schema'), name='swagger-ui'),
    path('wcapi/redoc/', SpectacularRedocView.as_view(url_name='schema'), name='redoc'),
    
    # Document upload endpoints
    path('wcapi/', include(upload_urlpatterns)),

    # Settings bootstrap — available before full auth (database may be empty)
    path('wcapi/_settings_health/', __import__('apps.core.views.settings_bootstrap_view', fromlist=['SettingsHealthView']).SettingsHealthView.as_view(), name='settings-health'),
    path('wcapi/_settings_bootstrap/', __import__('apps.core.views.settings_bootstrap_view', fromlist=['SettingsBootstrapView']).SettingsBootstrapView.as_view(), name='settings-bootstrap'),
    path('wcapi/_settings_fetch_hq/', __import__('apps.core.views.settings_bootstrap_view', fromlist=['SettingsFetchHqView']).SettingsFetchHqView.as_view(), name='settings-fetch-hq'),

    # Transaction endpoints: wcapi/<model_name>/... — no app name in the path.
    # Registered before apps.core.urls, whose wcapi/<model>/<field>/<from>/<to>/
    # range query would otherwise swallow them.
    path('wcapi/', include('apps.transactions.urls')),

    # Core API endpoints (includes _ prefixed system plumbing)
    path('', include('apps.core.urls')),
    path('wcapi/ai/', include('apps.ai_assistant.urls')),
    path('wcapi/jpods/', include('apps.jpods.urls')),
    path('wcapi/reports/', include('apps.accounts.urls')),
    path('wcapi/docs/', include('apps.docs.urls')),
    path('wcapi/products/', include('apps.products.urls')),
    path('wcapi/sync/', include('apps.sync.urls')),
    path('wcapi/webserving/', include('apps.webserving.urls')),

    # The REST channel — last, so every named route above is matched first (Bill,
    # 2026-09-24: REST only). GET/POST /wcapi/<model>/; GET/PUT/PATCH/DELETE /wcapi/<model>/<id>/.
    path('wcapi/<str:model_name>/_receive/<str:provider>/', ReceiveChannelView.as_view(),
         name='wcapi-receive'),
    path('wcapi/<str:model_name>/<int:record_id>/<str:command>/', CommandChannelView.as_view(),
         name='wcapi-command'),
    path('wcapi/<str:model_name>/', ModelChannelView.as_view(), name='wcapi-model'),
    path('wcapi/<str:model_name>/<int:record_id>/', ModelChannelView.as_view(),
         name='wcapi-record'),

    # Admin swagger
    path('admin/swagger/', SpectacularSwaggerView.as_view(url_name='schema'), name='admin-swagger'),

    # Standalone tools (HTML+JS, no server — like Statement Sorter)
    path('tools/journal_formatter.html', lambda r: FileResponse(
        open(os.path.join(settings.BASE_DIR, 'tools', 'journal_formatter.html'), 'rb'),
        content_type='text/html',
    ), name='journal-formatter'),

    # Customer / Vendor portal (plain HTML+JS, no build step)
    path('portal/', lambda r: FileResponse(
        open(os.path.join(settings.BASE_DIR, '..', 'frontend', 'portal', 'index.html'), 'rb'),
        content_type='text/html',
    ), name='portal'),
    path('portal/<path:subpath>', lambda r, subpath: static_serve(
        r, subpath,
        document_root=os.path.join(settings.BASE_DIR, '..', 'frontend', 'portal'),
    ), name='portal-static'),

    *([] if getattr(settings, 'READ_ONLY_MODE', False) else [path('admin/', admin.site.urls)]),
    # path('explorer/', include('explorer.urls')),  # TODO: install django-sql-explorer in lib/python3.13
]

# Static files in development. MEDIA_ROOT is not served (2026-11-29): it served copied supplier
# documents and old test uploads to anyone. Item images have /wcapi/_image/; the company's logos
# (stored as media/company/logos/<file>) have their own route, which serves that folder only.
if settings.DEBUG:
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATICFILES_DIRS[0])

LOGO_TYPES = ('.png', '.jpg', '.jpeg', '.gif', '.webp', '.svg', '.ico')


def company_logo(request, name):
    """A company logo, by file name, from MEDIA_ROOT/company/logos only; anything else is not found."""
    from django.http import Http404
    root = os.path.realpath(os.path.join(str(settings.MEDIA_ROOT), 'company', 'logos'))
    full = os.path.realpath(os.path.join(root, name))
    if not full.startswith(root + os.sep) or not name.lower().endswith(LOGO_TYPES) or not os.path.isfile(full):
        raise Http404('no such logo')
    response = FileResponse(open(full, 'rb'))
    response['X-Content-Type-Options'] = 'nosniff'
    if name.lower().endswith('.svg'):
        response['Content-Security-Policy'] = "default-src 'none'; style-src 'unsafe-inline'; sandbox"
    return response


urlpatterns += [path('media/company/logos/<str:name>', company_logo, name='company-logo')]

# JSON-only error handlers
handler400 = "django.views.defaults.bad_request"
handler403 = "django.views.defaults.permission_denied"
handler404 = "django.views.defaults.page_not_found"
handler500 = "django.views.defaults.server_error"