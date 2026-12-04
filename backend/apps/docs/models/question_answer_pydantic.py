"""
Pydantic schemas for Doc QuestionAnswer JSON envelopes.

Inherits standard bases. Add model-specific fields only.
"""
from __future__ import annotations

from typing import Optional
from pydantic import BaseModel, Field

from common.schemas.envelopes import ConfigBase, MetadataBase, RecordPrefsBase, RefsBase, SourceRef
from common.schemas.record_aspects import QuestionGuess


# -- .config ----------------------------------------------------------------

class QuestionBackground(BaseModel):
    """What led to the final answer (Bill, 2026-12-04). The answer itself is the record's
    ``answer``; the Action for work the question needs is in refs.links.action, the standard
    link. Written only by the commands question_answer~guess and ~score."""
    #: Each person's best guess, made before the answer and never changed; score is set after it.
    guesses: list[QuestionGuess] = Field(default_factory=list)


class QuestionAnswerConfig(ConfigBase):
    background: Optional[QuestionBackground] = None


# -- .metadata (inherits MetadataBase) --------------------------------------

class QuestionAnswerMetadata(MetadataBase):
    pass


# -- .prefs (inherits RecordPrefsBase) --------------------------------------

class QuestionAnswerPrefs(RecordPrefsBase):
    pass


# -- .refs (inherits RefsBase) ----------------------------------------------

class QuestionAnswerRefs(RefsBase):
    tags: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    source: Optional[SourceRef] = None
