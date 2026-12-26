"""
Pydantic schemas for Bill Of Material JSON envelopes.

Inherits standard bases. Add model-specific fields only.
"""
from __future__ import annotations

from typing import Optional
from pydantic import BaseModel, Field

from common.schemas.envelopes import ConfigBase, MetadataBase, RecordPrefsBase, RefsBase, SourceRef
from common.schemas.transaction_envelopes import cost_log_field


# -- .config ----------------------------------------------------------------

class BillOfMaterialConfig(ConfigBase):
    cost_log: Optional[list] = cost_log_field()      # a BOM's cost is a column (cost_snapshot), so its log is here


# -- .metadata (inherits MetadataBase) --------------------------------------

class BillOfMaterialMetadata(MetadataBase):
    pass


# -- .prefs (inherits RecordPrefsBase) --------------------------------------

class BillOfMaterialPrefs(RecordPrefsBase):
    pass


# -- .refs (inherits RefsBase) ----------------------------------------------

class BillOfMaterialRefs(RefsBase):
    tags: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    source: Optional[SourceRef] = None
