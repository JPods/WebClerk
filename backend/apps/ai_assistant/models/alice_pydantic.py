"""
Pydantic schemas for AliceObservation and AlicePreset JSON envelopes.

Mirrors alice.py — three models in one file.
(AliceInsight became core.Lesson, 2026-10-28.)
"""
from __future__ import annotations

from typing import Optional
from pydantic import BaseModel, Field

from common.schemas.envelopes import (
    ConfigBase, MetadataBase, RecordPrefsBase, RefsBase, SourceRef,
)


# ═══════════════════════════════════════════════════════════════════════
# AliceObservation
# ═══════════════════════════════════════════════════════════════════════

class CleanupMasked(BaseModel):
    """The two values with every letter an A and every digit a 9: what may leave the company."""
    was: str = ''
    proposed: str = ''

    class Config:
        extra = 'forbid'


class CleanupProposal(BaseModel):
    """A correction the nightly cleanup proposes (services/data_cleanup.py). One object, not flattened."""
    record: str = ''                      # the link's text: the target's model and id
    field: str = ''                       # the target's field
    was: str = ''                         # what it held when proposed
    proposed: str = ''                    # what a confirm saves
    method: str = ''                      # the rule that proposed it
    masked: CleanupMasked = Field(default_factory=CleanupMasked)
    found: Optional[str] = None           # stale: what the field held instead of `was`
    applied: Optional[str] = None         # confirmed: what the door stored

    class Config:
        extra = 'forbid'


class AliceObservationConfig(ConfigBase):
    amount: Optional[float] = None        # the money it is about, when it is about money
    cleanup: Optional[CleanupProposal] = None

class AliceObservationMetadata(MetadataBase):
    pass

class AliceObservationPrefs(RecordPrefsBase):
    pass

class AliceObservationRefs(RefsBase):
    tags: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    source: Optional[SourceRef] = None


# ═══════════════════════════════════════════════════════════════════════
# AlicePreset
# ═══════════════════════════════════════════════════════════════════════

class AlicePresetConfig(ConfigBase):
    pass

class AlicePresetMetadata(MetadataBase):
    pass

class AlicePresetPrefs(RecordPrefsBase):
    pass

class AlicePresetRefs(RefsBase):
    tags: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    source: Optional[SourceRef] = None
