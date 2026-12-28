"""Celery tasks of the core app."""
from celery import shared_task


@shared_task
def merge_records_task(user_id, model_name, winner_id, loser_ids, merge_strategy) -> dict:
    """A merge too long for a request, as the person who asked for it (record_dedup.merge_or_queue). They are
    read again: whoever has lost the role since merges nothing. A refusal is the answer, not a failure."""
    from apps.core.models import Contact
    from apps.core.services.access import own_role
    from apps.core.services.door import Actor, Refused
    from apps.core.services.record_dedup import merge_records
    from apps.core.views.manage_view import _role_refusal
    user = Contact.objects.filter(pk=user_id, is_active=True).first()
    try:
        why = _role_refusal('merge_records', own_role(user)) if user else 'Your login is not active.'
        if why:
            raise Refused(403, 'role_required', f'{why} Nothing was merged.')
        return merge_records(Actor(user=user, kind='user', source='command'), model_name, winner_id, loser_ids, merge_strategy)
    except Refused as refused:
        return {'refused': {'status': refused.status, 'code': refused.code, 'message': refused.message,
                            'details': refused.details}}
