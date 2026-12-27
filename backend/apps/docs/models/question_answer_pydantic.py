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


class ChecklistAnswer(BaseModel):
    """A standard answer as it was offered when the question was asked."""
    id: int
    uuid: str = ''
    rev: int = 1
    answer: str = ''


class ChecklistEntry(BaseModel):
    """What a set asked, as it was then: a later edit of the set changes nothing here."""
    set: str = ''                           # the set's name
    uuid: str = ''                          # the question's, the same in every company
    rev: int = 1                            # of the question's words
    corrects: Optional[int] = None          # the signed round this one takes the place of
    category: str = ''
    typed: str = ''                         # the words that are no standard answer
    answers: list[ChecklistAnswer] = Field(default_factory=list)


class SignedEntry(BaseModel):
    id: int
    question_id: Optional[int] = None
    rev: Optional[int] = None
    question: str = ''
    answer_ids: list[int] = Field(default_factory=list)
    answer: str = ''
    answered_by: Optional[dict] = None
    dt_completed: int = 0                   # epoch ms


class Signoff(BaseModel):
    """What was signed, whole, with its hash. The login that signed is the record's answered_by."""
    by: str = ''
    by_agent: bool = False                  # an agent's login signed, not a person's
    for_name: str = ''                      # whom they signed for
    for_id: Optional[int] = None            # that person's contact, when there is one
    note: str = ''
    answered: int = 0
    open: int = 0
    entries: list[SignedEntry] = Field(default_factory=list)
    sha256: str = ''


class QuestionAnswerConfig(ConfigBase):
    background: Optional[QuestionBackground] = None
    checklist: Optional[ChecklistEntry] = None
    signoff: Optional[Signoff] = None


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
