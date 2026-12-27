"""What a completed Action holds: one answer for every service that completes one."""
from django.utils import timezone


def completion() -> dict:
    return {'status': 'complete', 'kanban_column': 'Complete',
            'dt_completed': int(timezone.now().timestamp() * 1000)}
