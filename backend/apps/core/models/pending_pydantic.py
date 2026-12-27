"""
Pydantic schemas for Pending JSON envelopes.

Pending — lightweight ephemeral queue (CoreModel, config only).
"""
from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel

from common.schemas.envelopes import ConfigBase, MetadataBase


# ── .config (CoreModel — only envelope) ──────────────────────────────

class LineQuantityAt(BaseModel):
    active: Optional[float] = None
    remaining: Optional[float] = None
    cancel: Optional[float] = None


class LineQuantityChange(BaseModel):
    """The document line's own quantity before and after the edit that wrote this Pending
    (Bill, 2026-11-30). Read by people; no applier reads it. Writer: line_door._write."""
    before: Optional[LineQuantityAt] = None
    after: Optional[LineQuantityAt] = None


class PendingConfig(ConfigBase):
    """Pending config. Changes payload lives on the `changes` field.

    What a pending is for goes in the `purpose` scalar and which record in
    `model_name` / `record_id` — never duplicated here.
    """
    # Stale inventory alert de-dup (apps/products/tasks.py stale check).
    stale_alert_sent: bool = False
    stale_alert_time: Optional[str] = None   # UTC ISO-8601
    # The document line that caused a stock move (line_door._write).
    line_id: Optional[int] = None
    line_model: Optional[str] = None
    source_type: Optional[str] = None
    source_id: Optional[int] = None
    line_quantity: Optional[LineQuantityChange] = None
    event: Optional[dict] = None                # the line event it answers (line_door._write; pending.py reads it)
    # Why, by whom and on what: allocations, commitment repairs, a demo reset.
    item_id: Optional[int] = None
    by: Any = None
    reason: Optional[str] = None
    verb: Optional[str] = None                  # allocate | release
    epoch: Optional[str] = None                 # closed history: the journal is summed without it
    demo_source: Optional[str] = None           # the bundle it was loaded from (it has no refs)


# ── .metadata — what has happened to the Pending since it was made ──────

class IncrementalApply(BaseModel):
    """One partial apply (Bill, 2026-09-21); remaining = the change's qty − Σ qty.
    Writer: apps/products/services/inventory/inventory_layers.py."""
    qty: float = 0
    dt: Optional[int] = None
    unit_cost: Optional[float] = None
    layer_id: Optional[int] = None
    source_pending_id: Optional[int] = None
    gl_journal_ids: list[int] = []
    variance: Optional[float] = None


class PendingMetadata(MetadataBase):
    incremental_apply: list[IncrementalApply] = []
