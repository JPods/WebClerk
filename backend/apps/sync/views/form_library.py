"""
Form Library endpoint — serves the catalog of form Report records
and handles checkout/submit operations.

GET  /wcapi/sync/form-library/                → catalog of available forms
GET  /wcapi/sync/form-library/?model=customer  → forms for one model
POST /wcapi/sync/form-library/checkout/        → check out a form by uuid
POST /wcapi/sync/form-library/submit/          → submit a form back to library

The library source of truth is Andi/Alice. Local installations check out
forms on demand. Each checked-out form carries its library original in
config.library_original for restore. Users can edit locally, save as new,
or submit improvements back.

LastChecked: 2026-08-07 | WhereUsed: ReportsDialog | WhoCreated: Bill+Claude
"""
from __future__ import annotations

import logging
import time

import requests as http_requests
from rest_framework.permissions import IsAuthenticated, AllowAny
from rest_framework.views import APIView

from apps.core.models import Report
from apps.sync.models.connection import Connection
from apps.sync.services import bundle_record
from apps.sync.services.connections import ConnectionUnavailable, outbound_key, refusal
from common.api_responses import api_response

logger = logging.getLogger(__name__)


def _valid_sync_key(request):
    """Check if the request carries a valid X-Sync-Key header."""
    key = request.headers.get('X-Sync-Key', '')
    if not key:
        return False
    return Connection.by_sync_key(key) is not None


class FormLibraryCatalogView(APIView):
    """GET — return catalog of form reports available in the local library.

    On Andi, this is the full library. On local installations, this returns
    what's available locally. The React UI calls Andi's endpoint directly
    for the canonical catalog.

    Auth: X-Sync-Key header (machine-to-machine) or Django session/JWT.
    """
    # Use default DRF auth (JWT/session) for browser users.
    # X-Sync-Key checked manually in get() for machine-to-machine.
    permission_classes = [AllowAny]

    def get(self, request):
        if not (request.user and request.user.is_authenticated) and not _valid_sync_key(request):
            return api_response(success=False, status_code=401, error={'code': 'not_authenticated', 'details': 'Authentication required'})

        model_filter = request.query_params.get('model', '')
        source = request.query_params.get('source', '')

        # If source=library, proxy the request to the library server (Andi)
        if source == 'library':
            return self._proxy_to_library(model_filter)

        qs = Report.objects.filter(is_active=True, category='form')
        if model_filter:
            qs = qs.filter(target_model=model_filter)

        catalog = []
        for r in qs.order_by('target_model', 'name'):
            cfg = r.config or {}
            # Form data may be in config.form (PrintLayout) or directly in config (rows/fields)
            form = cfg.get('form', {})
            if isinstance(form, dict) and (form.get('rows') or form.get('fields')):
                rows = form.get('rows', [])
                fields = form.get('fields', {})
            else:
                rows = cfg.get('rows', [])
                fields = cfg.get('fields', {})
            catalog.append({
                'id': r.id,
                'uuid': str(r.uuid),
                'ida': r.ida,
                'name': r.name,
                'target_model': r.target_model,
                'description': r.description,
                'category': r.category,
                'row_count': len(rows),
                'field_count': len(fields),
                'dt_modified': r.dt_modified,
                'version': r.version,
            })

        return api_response(data={
            'forms': catalog,
            'total': len(catalog),
            'source': 'local',
        })

    def _proxy_to_library(self, model_filter):
        """Proxy the catalog request to the library server (Andi) via Connection."""
        conn = Connection.objects.filter(name='Mac-Andi', is_active=True).first()
        if not conn:
            return api_response(success=False, status_code=400, error={'code': 'no_library_connection_configur', 'details': 'No library connection configured'})

        cfg = conn.config or {}
        endpoint = cfg.get('endpoint', '')
        try:
            key = outbound_key(conn)
        except ConnectionUnavailable as e:
            why = refusal(e)
            return api_response(success=False, status_code=why.status, error={'code': why.code, 'details': str(e)})
        if not endpoint or not key:
            return api_response(success=False, status_code=400, error={'code': 'library_connection_missing_end', 'details': 'Library connection missing endpoint or key'})

        # Build the library URL from the receive endpoint
        # endpoint is like http://192.168.1.114/wcapi/sync/receive/
        # we need       http://192.168.1.114/wcapi/sync/form-library/
        base = endpoint.rsplit('/receive', 1)[0]
        library_url = f'{base}/form-library/'

        params = {}
        if model_filter:
            params['model'] = model_filter

        try:
            resp = http_requests.get(
                library_url,
                params=params,
                headers={'X-Sync-Key': key},
                timeout=10,
                allow_redirects=False,     # the key goes to the address asked and no other
            )
        except http_requests.RequestException as e:
            return api_response(success=False, status_code=502, error={'code': 'library_error', 'details': f'Library connection failed: {e}'})

        if resp.status_code != 200:
            return api_response(success=False, status_code=502, error={'code': 'library_error', 'details': f'Library returned {resp.status_code}'})

        data = resp.json().get('data', resp.json())
        data['source'] = 'library'
        return api_response(data=data)


def _refused(refused):
    return api_response(success=False, status_code=refused.status, message=refused.message,
                        error=refused.as_error())


class FormLibraryCheckoutView(APIView):
    """POST — keep a library form here as a Report.

    Body: { "uuid": "...", "form_data": {...} }

    The Report is written through the save door as the person asking: who may create or change a
    Report is what their role's access says, as for a Report typed at its own screen (L7c-003: this
    asked only for the is_staff tick-box, and wrote beside the door). config.library_original keeps
    the library's version for restore.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        from django.db import transaction
        from apps.core.services.door import Actor, Refused
        from apps.core.services.save import save_record

        uuid_str = request.data.get('uuid')
        form_data = request.data.get('form_data')

        if not uuid_str:
            return api_response(success=False, status_code=400, error={'code': 'uuid_is_required', 'details': 'uuid is required'})

        if not isinstance(form_data, dict) or not form_data:
            return api_response(success=False, status_code=400, error={'code': 'form_data_is_required', 'details': 'form_data is required'})

        config = form_data.get('config') if isinstance(form_data.get('config'), dict) else {}
        library_original = {
            'form': config.get('form', {}),
            'checked_out_at': int(time.time() * 1000),
            'source_uuid': str(uuid_str),
        }
        actor = Actor.from_request(request)
        try:
            with transaction.atomic():
                existing = Report.objects.filter(uuid=uuid_str).first()
                if existing:
                    # Local edits stay in place; only the library's copy is refreshed.
                    values = {'uuid': str(uuid_str),
                              'config': {**(existing.config or {}), 'library_original': library_original}}
                    action = 'updated'
                else:
                    values = {'uuid': str(uuid_str),
                              'ida': form_data.get('ida', ''),
                              'name': form_data.get('name', ''),
                              'target_model': form_data.get('target_model', ''),
                              'description': form_data.get('description', ''),
                              'category': form_data.get('category', 'form'),
                              'output_type': form_data.get('output_type', 'screen'),
                              'config': {**config, 'library_original': library_original}}
                    action = 'created'
                report = Report.objects.get(pk=save_record(actor, values, model_key='report').obj_id)

                # The checkout's own record of itself, kept once the door has taken the Report.
                connection = Connection.objects.filter(name='Mac-Andi', is_active=True).first()
                if connection:
                    bundle_record.make(
                        {'uuid': str(uuid_str)},
                        connection=connection,
                        direction='pull',
                        model_name='report',
                        status='success',
                        config={
                            'action': 'form_checkout',
                            'form_uuid': str(uuid_str),
                            'form_name': report.name,
                        },
                        response={'action': action, 'local_id': report.id},
                    )
        except Refused as refused:
            return _refused(refused)

        return api_response(data={
            'action': action,
            'report_id': report.id,
            'uuid': str(report.uuid),
            'name': report.name,
        })


class FormLibrarySubmitView(APIView):
    """POST — submit a local form improvement back to the library.

    Body: { "report_id": N }

    Packages the local Report record as a Bundle for the library. Who may: a person whose role
    may change that Report and may create a Bundle, as the save door would judge each (L7c-004:
    any login could store any Report's whole config as a Bundle).
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        from apps.core.services.door import Actor
        from apps.core.services.role_filter import can_create
        from apps.core.services.save import STAFF_ONLY_MODELS, may_edit
        from apps.core.services import access

        report_id = request.data.get('report_id')
        if not report_id:
            return api_response(success=False, status_code=400, error={'code': 'report_id_is_required', 'details': 'report_id is required'})

        actor = Actor.from_request(request)
        try:
            report = Report.objects.get(id=report_id, is_active=True)
        except (Report.DoesNotExist, TypeError, ValueError):
            report = None
        if report is None or not may_edit(actor, report, 'report'):
            # One answer for a Report that is not there and one that is not theirs to send.
            return api_response(success=False, status_code=404, error={'code': 'report_not_found', 'details': 'Report not found'})
        if not can_create(actor, 'bundle') or ('bundle' in STAFF_ONLY_MODELS and not access.is_admin(actor)):
            message = 'Sending a form to the library makes a bundle, which your role may not create. Ask someone whose role does.'
            return api_response(success=False, status_code=403, message=message,
                                error={'code': 'create_not_permitted', 'details': message})

        connection = Connection.objects.filter(
            name='Mac-Andi', is_active=True
        ).first()
        if not connection:
            return api_response(success=False, status_code=400, error={'code': 'no_wc_hq_connection_configured', 'details': 'No WC_HQ connection configured'})

        # Package the form as a bundle
        payload = {
            'uuid': str(report.uuid),
            'ida': report.ida,
            'name': report.name,
            'target_model': report.target_model,
            'description': report.description,
            'category': report.category,
            'config': report.config,
        }

        bundle = bundle_record.make(
            payload,
            connection=connection,
            direction='push',
            model_name='report',
            status='pending',
            config={
                'action': 'form_submission',
                'form_uuid': str(report.uuid),
                'form_name': report.name,
                'submitted_by': request.user.pk,
            },
        )

        return api_response(data={
            'bundle_id': bundle.id,
            'status': 'submitted',
            'uuid': str(report.uuid),
            'name': report.name,
        })


class FormLibraryRestoreView(APIView):
    """POST — restore a form to its library original.

    Body: { "report_id": N }
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        # Reports are admin-edited; so is putting one back to its library copy (security audit
        # M4, 2026-11-29: any login could overwrite a Report's form).
        from apps.core.services import access
        from apps.core.services.door import Actor, Refused
        from apps.core.services.save import save_record
        actor = Actor.from_request(request)
        if not access.is_admin(actor):
            return api_response(success=False, status_code=403, message='Restoring a form is for an admin.',
                                error={'code': 'admin_required', 'details': 'Restoring a form is for an admin.'})
        report_id = request.data.get('report_id')
        if not report_id:
            return api_response(success=False, status_code=400, error={'code': 'report_id_is_required', 'details': 'report_id is required'})

        try:
            report = Report.objects.get(id=report_id, is_active=True)
        except Report.DoesNotExist:
            return api_response(success=False, status_code=404, error={'code': 'report_not_found', 'details': 'Report not found'})

        config = report.config or {}
        library_original = config.get('library_original', {})
        original_form = library_original.get('form')

        if not original_form:
            return api_response(success=False, status_code=400, error={'code': 'no_library_original_found__thi', 'details': 'No library original found — this form was not checked out from the library'})

        try:
            save_record(actor, {'config.form': original_form},     # the leaf: put in place, not merged
                        model_key='report', record_id=report.pk)
        except Refused as refused:
            return _refused(refused)

        return api_response(data={
            'report_id': report.id,
            'name': report.name,
            'restored': True,
        })
