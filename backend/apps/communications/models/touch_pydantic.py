"""
Pydantic schemas for Touch JSON envelopes.

Touch records log communication events (calls, emails, visits, texts, meetings).
Inherits standard bases. Add model-specific fields only.
"""
from __future__ import annotations

from typing import Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator

from apps.core.models.contact_pydantic import ContactLink
from common.schemas.envelopes import ConfigBase, MetadataBase, RecordPrefsBase, RefsBase, SourceRef


# ── .config ────────────────────────────────────────────────────────

class TouchConfig(ConfigBase):
    class Config:
        extra = 'allow'


# ── .metadata (inherits MetadataBase) ──────────────────────────────

class TouchMetadata(MetadataBase):
    pass


# ── .prefs (inherits RecordPrefsBase) ──────────────────────────────

class TouchPrefs(RecordPrefsBase):
    pass


# ── .refs (inherits RefsBase) ─────────────────────────────────────

class TouchRefsLinks(BaseModel):
    """What a touch's refs.links holds. ``contact``: the people the touch is linked to, and first among them the
    touch's own contact (contact_id), kept there by the save (behaviours TouchBehaviour._contact_in_links; Bill, Q903,
    2026-12-30: "store that contact info in rich .refs.links without a migration"). A data point kept in refs until
    it is a field of its own (Bill, 2026-12-31: "we can use .metadata, .config, .refs, and .prefs to manage data
    points we think should eventually become canonical field ... We have to update the pydantic definitions").

    Any model may be linked (Bill, 2026-10-31), so other keys are allowed and are not described here.
    """
    model_config = ConfigDict(extra='allow')
    contact: list[ContactLink] = Field(default_factory=list)

    @field_validator('contact', mode='before')
    @classmethod
    def _a_bare_id_is_a_link(cls, v):
        """A link may be stored as its id alone (reciprocal_links._ids reads both): judged as {id}."""
        if not isinstance(v, list):
            return v
        return [{'id': e} if isinstance(e, (int, str)) and not isinstance(e, bool) else e for e in v]


class TouchRefs(RefsBase):
    #: Described and judged by TouchRefsLinks. The annotation stays the envelope's own (a dict): ``refs.links`` is
    #: one leaf that every role's view and edit list of a touch names, shipped and installed, and a links class
    #: here would replace that leaf with refs.links.contact.* and leave those lists naming what is no longer one
    #: (access_signals refuses the definition). Naming the class here is for the day those lists are moved.
    links: dict = Field(default_factory=dict, description='The records this touch is linked to; see TouchRefsLinks')

    @field_validator('links')
    @classmethod
    def _as_touch_links_describes(cls, v):
        TouchRefsLinks.model_validate(v)
        return v

    tags: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    source: Optional[SourceRef] = None
