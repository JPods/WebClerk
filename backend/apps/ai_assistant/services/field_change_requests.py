"""
Field Change Request Service — users request field type changes, Alice creates
action records, administrators approve.

Flow:
  1. User pastes element in GetHelpDialog → clicks "Request Change"
  2. This service creates:
     - AliceObservation (category='field-change-request')
     - Action record (project='Field Change Requests', status='open')
  3. Alice adds to her vector store for pattern detection
  4. An admin or a superuser reviews the action record → approves or rejects (Bill, 2026-12-28, Q810c)
  5. On approval the model's definition (its wc:model Setting) is saved through the door
  6. Field immediately changes behavior everywhere (DataBrowser, forms, etc.)

The user CANNOT change the field directly. Only request.
"""
from __future__ import annotations

import json
import time
from django.apps import apps as dj_apps
from apps.core.services.door import Actor
from apps.core.services.save import save_record


def _now_ms():
    return int(time.time() * 1000)


def request_field_change(
    model: str,
    field: str,
    change_type: str,
    values_source: str = 'static',
    options: list = None,
    query_model: str = '',
    query_field: str = '',
    query_filter: str = '',
    setting_name: str = '',
    reason: str = '',
    field_label: str = '',
    contact_id: int = None,
) -> dict:
    """Process a field change request from a user.

    Creates:
      1. AliceObservation with full request details
      2. Action record for administrator review

    Does NOT change the field — that requires admin approval.

    Returns: {observation_id, action_id, message}
    """
    now = _now_ms()

    # Build the request detail
    request_detail = {
        'model': model,
        'field': field,
        'field_label': field_label,
        'change_type': change_type,
        'values_source': values_source,
        'reason': reason,
        'requested_by': contact_id,
        'dt_requested': now,
    }

    if options:
        request_detail['options'] = options
    if query_model:
        request_detail['query_model'] = query_model
    if query_field:
        request_detail['query_field'] = query_field
    if query_filter:
        request_detail['query_filter'] = query_filter
    if setting_name:
        request_detail['setting_name'] = setting_name

    # Build human-readable description
    if change_type == 'select' and values_source == 'static' and options:
        desc = f'Make {model}.{field} a dropdown with values: {", ".join(options)}'
    elif change_type == 'select' and values_source == 'query':
        desc = f'Make {model}.{field} a dropdown from {query_model}.{query_field}'
        if query_filter:
            desc += f' where {query_filter}'
    elif change_type == 'select' and values_source == 'setting':
        desc = f'Make {model}.{field} a dropdown from Setting "{setting_name}"'
    elif change_type == 'select' and values_source == 'distinct':
        desc = f'Make {model}.{field} a dropdown from distinct values in the data'
    elif change_type == 'lookup':
        desc = f'Make {model}.{field} a lookup to {query_model} (display: {query_field})'
    elif change_type == 'readonly':
        desc = f'Make {model}.{field} read-only (system driven)'
    elif change_type == 'datetime':
        desc = f'Make {model}.{field} a date/time picker'
    else:
        desc = f'Change {model}.{field} to type: {change_type}'

    if reason:
        desc += f'. Reason: {reason}'

    # 1. Create AliceObservation
    observation_id = None
    try:
        AliceObservation = dj_apps.get_model('ai_assistant', 'AliceObservation')
        obs = AliceObservation.objects.create(
            category='field-change-request',
            source='power-user',
            priority=1,
            message=desc,
            detail=json.dumps(request_detail),
            target_model=model,
            contact_id=contact_id,
            dedup_key=f'field_change:{model}:{field}:{change_type}',
        )
        observation_id = obs.pk
    except Exception:
        # AliceObservation model may not exist yet — create via raw SQL
        pass

    # 2. Create Action record for admin review
    Action = dj_apps.get_model('core', 'Action')
    # The owner is the person asking, else whoever is acting; with no one it is refused,
    # never given a made-up contact (core.models audit V-3, 2026-10-29).
    from apps.core.models.log import Log
    owner, _refs = Log.responsible(contact_id, None)
    if not owner:
        raise ValueError('A field change request needs the person asking (contact_id).')
    action = save_record(Actor.system(source='field_change'), dict(
        ida=f'FCR-{model}-{field}'[:40],
        project_name='Field Change Requests',
        status='open',
        kanban_column='Backlog',
        priority=2,
        difficulty=1,
        action={'en': f'Field change: {model}.{field} → {change_type}'},
        description={'en': desc},
        contact_id=owner,
        metadata={
            'field_change_request': request_detail,
            'observation_id': observation_id,
            'requires_approval': True,
            'approved': False,
            'approved_by': None,
            'dt_approved': None,
        },
    ), model_key='action').obj

    # 3. Send agent message to Alice
    try:
        from apps.core.services.agent_bus import send_to_bus
        send_to_bus(
            'user', 'alice',
            f'Field change request: {model}.{field}',
            body=desc,
            priority=1,
            category='field-change-request',
            context=request_detail,
        )
    except Exception:
        pass

    return {
        'observation_id': observation_id,
        'action_id': action.pk,
        'action_ida': action.ida,
        'message': f'Request submitted. Action {action.ida} created for admin review.',
        'description': desc,
    }


CHANGE_TYPES = ('select', 'lookup', 'readonly', 'datetime')
VALUES_SOURCES = ('static', 'query', 'setting', 'distinct')


def _known(model, field) -> bool:
    """Whether the model has this field: a column, or a leaf beneath one."""
    from apps.core.services.field_leaves import model_leaves
    try:
        leaves = model_leaves(str(model or ''))['leaves']
    except LookupError:
        return False
    return bool(field) and any(leaf == field or leaf.startswith(f'{field}.') for leaf in leaves)


def _behavior(request: dict, held: dict) -> dict:
    """The field's behavior as the request asks for it. What the request says was typed by another person,
    so what does not name a real type, field or list is refused, not written for every screen to read."""
    from apps.core.services.door import Refused

    def refuse(what):
        raise Refused(400, 'field_change_invalid', f'Nothing was changed: {what} Cancel this request and ask for '
                      'the change again.', {'model': request.get('model'), 'field': request.get('field')})
    change_type, source = request.get('change_type'), request.get('values_source') or 'static'
    if not _known(request.get('model'), request.get('field')):
        refuse(f"{request.get('model')} has no field {request.get('field')}.")
    if change_type not in CHANGE_TYPES:
        refuse(f"a field can become one of {', '.join(CHANGE_TYPES)}, not {change_type}.")
    if (change_type == 'lookup' or change_type == 'select' and source == 'query') \
            and not _known(request.get('query_model'), request.get('query_field')):
        refuse(f"{request.get('query_model') or 'no model'} has no field {request.get('query_field') or '(none named)'}.")
    made = {**held, 'type': change_type}
    if change_type == 'select':
        if source not in VALUES_SOURCES:
            refuse(f"a list's values come from one of {', '.join(VALUES_SOURCES)}, not {source}.")
        made['options_source'] = source
        if source == 'static':
            options = request.get('options')
            if not isinstance(options, list) or not options or not all(isinstance(o, str) and o.strip() for o in options):
                refuse('a list needs its values.')
            made['options'] = options
        elif source == 'query':
            made.update(options_model=request['query_model'], options_field=request['query_field'],
                        options_filter=request.get('query_filter', ''))
        elif source == 'setting':
            made['options_setting'] = request.get('setting_name', '')
    elif change_type == 'lookup':
        made.update(lookup_model=request['query_model'], lookup_display=request['query_field'])
    elif change_type == 'readonly':
        made.update(editable=False, system_driven=True)
    else:
        made['editable'] = True
    return made


def approve_field_change(actor: Actor, action_id: int) -> dict:
    """An admin or a superuser approves a field change (Bill, 2026-12-28, Q810c with Q801: "admin. If we make
    it superuser, users may assign superuser to everyone").

    The model's definition is a superuser's to write, so the server saves it, through the door (checked,
    versioned, merged into what is stored), once it has asked who approves; the Log names them. The request's
    Action is completed as the approver's own save. Both are saved, or neither."""
    from django.db import transaction
    from apps.core.models import Action, Setting
    from apps.core.models.log import Log
    from apps.core.services import definition
    from apps.core.services.access import is_admin
    from apps.core.services.action_complete import completion
    from apps.core.services.door import Refused
    if not is_admin(actor):
        raise Refused(403, 'role_required', 'Approving a field change is for an admin or a superuser.', {})
    with transaction.atomic():
        action = Action.objects.select_for_update().filter(pk=action_id).first()
        meta = dict(action.metadata or {}) if action else {}
        request = meta.get('field_change_request')
        if not isinstance(request, dict):
            raise Refused(404, 'no_field_change_request', f'Action {action_id} asks for no field change.', {'id': action_id})
        if meta.get('approved'):
            raise Refused(409, 'already_approved', f'Action {action.ida} was already approved.', {'id': action.pk})
        model, field = request.get('model'), request.get('field')
        setting = Setting.objects.select_for_update().filter(
            parent_model=model, purpose='wc:model', is_active=True).order_by('id').first()
        if setting is None:
            raise Refused(404, 'no_definition', f'{model} has no definition (a wc:model Setting) to change.', {'model': model})
        held = ((setting.config or {}).get('behaviors') or {}).get(field) or {}
        made = _behavior(request, held)
        save_record(Actor.system(source='field_change'),
                    {'id': setting.pk, 'config': {'behaviors': {field: made}}}, model_key='setting')
        Log.write('audit', 'field_change_approved', model_name='setting', record_id=setting.pk,
                  name=f'{model}.behaviors.{field}', changes={field: {'old': held, 'new': made}}, user=actor.user)
        meta.update(approved=True, approved_by=actor.user.pk, dt_approved=_now_ms())
        save_record(actor, {'id': action.pk}, model_key='action', server_set={**completion(), 'metadata': meta})
    definition.clear(model)
    return {
        'success': True,
        'model': model,
        'field': field,
        'change_type': request['change_type'],
        'action_ida': action.ida,
        'message': f"{model}.{field} changed to {request['change_type']}. Effective immediately.",
    }
