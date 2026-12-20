"""The maintenance functions the scheduled tasks run, by name. When they run is
settings.CELERY_BEAT_SCHEDULE."""

from __future__ import annotations

from typing import Any, Callable

from common.tasks import (
    refresh_keywords_task,
    recompute_relationship_counts,
    recompute_basic_stats,
    refresh_model_registry_docs,
)

# Task names map to concrete maintenance callables.
MAINTENANCE_FUNCTIONS: dict[str, Callable[..., Any]] = {
    "refresh_keywords": refresh_keywords_task,
    "recompute_relationship_counts": recompute_relationship_counts,
    "recompute_basic_stats": recompute_basic_stats,
    "refresh_model_registry_docs": refresh_model_registry_docs,
}


def run_maintenance_function(task_name: str, **kwargs: Any) -> Any:
    """Execute a registered maintenance function by task name."""
    func = MAINTENANCE_FUNCTIONS.get(task_name)
    if func is None:
        raise KeyError(f"No registered maintenance function for task '{task_name}'")
    return func(**kwargs)
