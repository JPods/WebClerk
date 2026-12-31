"""
Pydantic schemas for Log JSON envelopes.

Log — the one log (CoreModel + RefsMixin). Why a row exists is the `purpose` scalar; which
record it is about is `model_name` / `record_id`; who is `user` — never duplicated here.
"""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, ConfigDict, Field

from common.schemas.envelopes import ConfigBase, RefsBase


class LogConfig(ConfigBase):
    """The entry's content: three typed leaves, so access can name them (an untyped key is no
    leaf and no reader sees it). What each purpose puts in details:

    audit           changes {field: {old, new}}; details: ip_address, user_agent, session_id
                    action cost_changed_by_hand (services/cost_by_hand.py): changes {figure path: {old, new}};
                    details: CostChangedByHand, validated where it is written (details stays an open dict, so
                    every other entry's details validate as before and no role's list of leaves changes);
                    the line a person reads is the entry's comments.process (CommentsBase)
    alice           name (the readable line); details: what Alice observed
    refs-mismatch   details: related_model, fk_field, fk_ids, refs_ids, only_in_fk, only_in_refs, caller
    coaching        details: drill_id, drill_name, category, score, duration_seconds,
                    dt_started, dt_completed, document_id, contact_id
    refused-edit    name: the answer given; details: code, asked [the fields], locked [those that refused]
    inventory       name: the readable line; details: item_code, document {model, id, ida},
                    line_id, quantity_before / after / delta, unit_cost, unit_price, on_hand,
                    on_order, on_purchase, available, reorder_point, org_id
    """
    name: str = ''
    changes: dict = Field(default_factory=dict)
    details: dict = Field(default_factory=dict)


class CostSource(BaseModel):
    """The document that changed a cost: an inventory adjustment (a count workorder) and its line. Ids as values."""
    model_config = ConfigDict(extra='forbid')

    model: str
    id: int
    ida: str = ''
    line_id: Optional[int] = None


class CostChangedByHand(BaseModel):
    """config.details of an audit entry whose action is cost_changed_by_hand (Bill, 2026-12-31, Q908, Q909): a cost
    on an item that a login changed by hand. Which item is the entry's model_name and record_id, who its user_id,
    when its dt_created, and each figure's old and new value its config.changes."""
    model_config = ConfigDict(extra='forbid')

    ida: str = ''                               # the item's ida when it was written
    how: str                                    # 'typed on the item' or 'inventory adjustment'
    reason: str = ''                            # the person's own words, when they gave any
    source: Optional[CostSource] = None         # the adjustment, when how is 'inventory adjustment'
    by_agent: bool = False                      # an agent login's: it is in the item's cost.log too


class ActorRef(BaseModel):
    """The kind of actor behind an entry and its channel; the person is Log.user_id."""
    kind: str                       # user, staff, public, sync, system
    source: str                     # wcapi, admin, command, task, sync
    connection_id: Optional[int] = None


class LogRefs(RefsBase):
    tags: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    actor: Optional[ActorRef] = None
