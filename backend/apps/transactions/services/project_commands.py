"""project~reassign {action_ids}: move Actions onto this project, each through the save door (the lead,
2026-11-29). It was a bulk ORM update: no audit Log, no hooks, no per-record save."""
from __future__ import annotations

from typing import Any, Dict


def reassign(ctx) -> Dict[str, Any]:
    """Move the named Actions onto this project; each is saved through the door as the person acting.

    {action_ids: [id, ...]}. Each Action must be one the person sees and edits, within their edit
    scope; one that is not stops the whole move (the command's transaction rolls it back).
    """
    from apps.core.models import Action
    from apps.core.services.door import Refused
    from apps.core.services.record_serialize import visible_queryset
    from apps.core.services.save import save_record
    ids = [int(i) for i in ((ctx.data or {}).get('action_ids') or [])]
    if not ids:
        raise Refused(400, 'action_ids_required', 'Name the Actions to move: "action_ids".')
    project = ctx.obj
    # The project is only seen, not changed: the role need not edit projects (_seen_only below).
    if not visible_queryset('project', actor=ctx.actor)[1].filter(pk=project.pk).exists():
        raise Refused(404, 'not_found', 'Record not found', 'Record not found')
    name = project.name or project.ida or str(project.pk)
    seen = set(visible_queryset('action', actor=ctx.actor)[1].filter(pk__in=ids).values_list('pk', flat=True))
    missing = [i for i in ids if i not in seen]
    if missing:
        raise Refused(404, 'not_found', f'Action(s) {", ".join(map(str, missing))} not found.', {'action_ids': missing})
    # Each Action is changed, so the role must edit Actions and each must be within its edit scope,
    # refused before anything moves (a save would only drop the fields, in silence for a batch).
    if ctx.actor.is_guarded:
        from django.db.models import Q
        from apps.core.services.role_filter import get_edit_filters, get_user_filter_config
        if not (get_user_filter_config(ctx.actor, 'action') or {}).get('edit'):
            raise Refused(403, 'edit_not_permitted', 'Your role may not change action records.', 'action')
        edit_filters = get_edit_filters(ctx.actor, 'action')
        if edit_filters:
            allowed = set(Action.objects.filter(pk__in=ids).filter(Q(**edit_filters)).values_list('pk', flat=True))
            outside = [i for i in ids if i not in allowed]
            if outside:
                raise Refused(403, 'edit_filter_denied', f'You can only change action records assigned to you: '
                              f'{", ".join(map(str, outside))}.', {'action_ids': outside})
    for action in Action.objects.filter(pk__in=ids).order_by('pk'):
        save_record(ctx.actor, {'project_id': project.pk, 'project_name': name}, model_key='action',
                    record_id=action.pk, expected_version=action.version)
        if Action.objects.filter(pk=action.pk).values_list('project_id', flat=True).first() != project.pk:
            raise Refused(403, 'field_not_editable', 'Your role may not change an action\'s project_id.',
                          {'action_id': action.pk})
    return {'updated': len(ids), 'project_id': project.pk, 'project_name': name, 'action_ids': ids}


def _seen_only(actor) -> bool:
    """reassign changes the Actions, not the project: the door's role gate on the project is replaced
    by the visibility check in reassign, and each Action is checked by its own save."""
    return True


def register() -> None:
    from apps.core.services.verbs import register_command
    register_command('project', 'reassign', reassign, admit=_seen_only,
                     says=('updated', 'project_id', 'project_name', 'action_ids'), writes=('action',))
