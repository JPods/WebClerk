"""Carrier signals — the `_variables` a record carries between client and server.

Bill, 2026-09-22: "_delete is better... We may have other reasons to create signaling tools
between the back and front that are not subject to view/edit", and on the shape: individual
`_variables` uniformly defined by a schema, not a nested object.

A carrier signal is **not a field**. It never reaches a column, it is never gated by the
field view/edit policy, and it says what to DO with a record rather than what the record IS:

    {"id": 12, "quantity": {...}, "_dirty": true, "_delete": true}

Why the aliases: pydantic treats a name beginning with an underscore as a private attribute,
so a field declared `_delete: bool` is **silently dropped** — the model ends up with no fields
at all and validates nothing (verified 2026-09-22). The wire name lives in the alias; the
python name does not carry the underscore.

Unknown or malformed signals raise. A misspelled `_delte` used to be dropped as "denied" and
the save reported success (Bill: "failing hard will make seeing the failure more clear").
"""
from __future__ import annotations

from typing import Any, List, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator


class ParentLink(BaseModel):
    """The record a new one is born under. A screen says only where it is, ``{model, id}``, and the
    door decides how the new record belongs to it (Bill, 2026-12-08: core/services/new.py
    ``_born_in``). The two older forms name the way themselves: the new record's own ``field``, or
    the refs.links bucket (``link``) of a parent no field points at."""

    model_config = ConfigDict(extra='forbid')

    field: Optional[str] = Field(None, description="The new record's field that links it (customer_id, contact_id).")
    link: Optional[str] = Field(None, description="A parent linked in refs.links, not by a field: 'action'.")
    model: Optional[str] = Field(None, description="The parent's model (invoice, customer): the door "
                                                   "chooses the field or the link.")
    id: int = Field(description="The parent record's id.")

    @model_validator(mode='after')
    def _one_way(self):
        if sum(bool(v) for v in (self.field, self.link, self.model)) != 1:
            raise ValueError('_parent names the parent by "model", by "field" or by "link", one of them')
        return self


class CarrierBase(BaseModel):
    """Signals a client may send with a record. One definition for every model."""

    model_config = ConfigDict(extra='forbid', populate_by_name=True)

    dirty: bool = Field(True, alias='_dirty',
                        description="The client changed this record; false means skip the save.")
    new: bool = Field(False, alias='_new',
                      description="The client made this record; it has no id yet.")
    delete: bool = Field(False, alias='_delete',
                         description="Delete this record. The delete runs in the same save as its "
                                     "parent, so the Pendings for what it held are written with it.")
    index: Optional[int] = Field(None, alias='_index',
                                 description="The record's position in the array it arrived in.")
    unlock: List[str] = Field(default_factory=list, alias='_unlock',
                              description="Locked fields a superuser changes in this save: ida, a "
                                          "system dt_ (Bill, 2026-09-29) or a leaf the server keeps (2026-12-26). Only a superuser may send it, "
                                          "and only for fields that are locked.")
    parent: Optional[Union[ParentLink, List[ParentLink]]] = Field(
        None, alias='_parent',
        description="`new` only: the panel the record is added from — the new record is saved already "
                    "linked (Bill, 2026-10-30: + add on every panel list). A list when it is born under "
                    "more than one (a serial under its item and its purchase).")


#: Every wire name this schema accepts — the registry the write policy checks against.
CARRIER_KEYS: frozenset[str] = frozenset(
    f.alias or name for name, f in CarrierBase.model_fields.items()
)


class CarrierError(ValueError):
    """A signal that is not one of ours, or not the type it should be."""

    def __init__(self, detail: str):
        super().__init__(
            f"{detail}. Carrier signals are {', '.join(sorted(CARRIER_KEYS))} — "
            f"a signal is not a field, and an unknown one is refused rather than ignored.")


def read_carrier(payload: dict[str, Any], declared: Optional[dict] = None) -> CarrierBase:
    """The signals on one record. Raises CarrierError on anything unknown or ill-typed.

    ``declared``: the signals this model's behaviour reads, beside the shared ones
    ({"_attachments": list} for an action). Bill, 2026-09-25: each ModelBehaviour declares
    the underscore signals it reads — one registry, so a hook's own signal is not refused at
    the door (Fable L3 H-2: every person's Kanban attach was a 400).
    """
    declared = declared or {}
    signals = {k: v for k, v in (payload or {}).items()
               if isinstance(k, str) and k.startswith('_') and k not in declared}
    for name, expected in declared.items():
        if name in (payload or {}) and not isinstance(payload[name], expected):
            raise CarrierError(f"{name}: expected {expected.__name__}, "
                               f"got {type(payload[name]).__name__}")
    try:
        return CarrierBase(**signals)
    except ValidationError as exc:
        raise CarrierError(
            '; '.join(f"{'.'.join(str(p) for p in e['loc']) or '?'}: {e['msg']}"
                      for e in exc.errors())
            + (f" (this model also reads {', '.join(sorted(declared))})" if declared else '')) from exc


def without_carrier(payload: dict[str, Any]) -> dict[str, Any]:
    """The record without its signals — what the field layer sees."""
    return {k: v for k, v in (payload or {}).items()
            if not (isinstance(k, str) and k.startswith('_'))}
