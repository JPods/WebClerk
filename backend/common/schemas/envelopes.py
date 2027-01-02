"""
Base envelope schemas — shared structures reused across all models.

Architecture (established 2026-08-04):
  Every BaseModel record inherits from these bases.
  Model-specific schemas extend, never duplicate.

  MetadataBase — every record gets this (history, health, flags, etc.)
  RecordPrefsBase — every record gets this (userdefined, tags, pinned)
  RefsBase — every record gets this (links, source)

  Mixins — composed into model schemas only where needed:
  FinancialMetadataMixin — GL, reconciliation, ledger (transactions, cash)
  StaffPrefsMixin — nav, wcui, databrowser (contacts with is_staff)
  RepPrefsMixin — territory, commission (contacts with rep FK)
"""
from __future__ import annotations

from typing import Any, List, Optional, Union
from pydantic import BaseModel, Field, field_validator, model_validator

from common.schemas.images import ImageFlags


# ═══════════════════════════════════════════════════════════════════════
# userdefined constraints — flat scalar bag, bounded
# ═══════════════════════════════════════════════════════════════════════

USERDEFINED_MAX_KEYS = 20          # max name:value pairs
USERDEFINED_KEY_MAX_LEN = 64       # max chars per key name
USERDEFINED_VALUE_MAX_LEN = 255    # max chars per string value

# Allowed scalar types — no dicts, no lists, no nesting
UserDefinedValue = Union[str, int, float, bool, None]


def validate_userdefined(v: Any) -> dict[str, UserDefinedValue]:
    """Validate userdefined dict: flat scalars only, bounded count and length."""
    if v is None:
        return {}
    if not isinstance(v, dict):
        raise ValueError(f"userdefined is a set of keys and values, not a {type(v).__name__}")

    if len(v) > USERDEFINED_MAX_KEYS:
        raise ValueError(
            f"userdefined exceeds {USERDEFINED_MAX_KEYS} keys "
            f"(has {len(v)})"
        )

    clean: dict[str, UserDefinedValue] = {}
    for key, val in v.items():
        if not isinstance(key, str):
            raise ValueError(f"userdefined key must be str, got {type(key).__name__}")
        if len(key) > USERDEFINED_KEY_MAX_LEN:
            raise ValueError(
                f"userdefined key '{key[:20]}...' exceeds "
                f"{USERDEFINED_KEY_MAX_LEN} chars"
            )
        if isinstance(val, (dict, list)):
            raise ValueError(
                f"userdefined['{key}'] must be a flat scalar "
                f"(str/int/float/bool/None), got {type(val).__name__}"
            )
        if isinstance(val, str) and len(val) > USERDEFINED_VALUE_MAX_LEN:
            raise ValueError(
                f"userdefined['{key}'] string exceeds "
                f"{USERDEFINED_VALUE_MAX_LEN} chars"
            )
        clean[key] = val
    return clean


# ═══════════════════════════════════════════════════════════════════════
# Envelope-wide size and count limits
# ═══════════════════════════════════════════════════════════════════════

import re as _re

TAGS_MAX_COUNT = 50                 # max tags per record
TAG_MAX_LEN = 64                    # max chars per tag
COMMENT_TEXT_MAX_LEN = 1000         # max chars per comment entry
COMMENT_CHANNEL_MAX_COUNT = 500     # max entries per comment channel
SAVED_SEARCH_MAX_COUNT = 25         # max saved searches per record
SAVED_SEARCH_FIELDS_MAX = 20       # max fields in a saved search
SAVED_SEARCH_FILTERS_MAX_KEYS = 10  # max filter keys per saved search
SAVED_ADDRESSES_MAX_COUNT = 10      # max saved addresses per contact
AUDIT_TRAIL_MAX_ENTRIES = 500       # max audit entries before archival needed
AUDIT_DETAIL_MAX_SIZE = 2048        # max bytes per audit detail dict
EROSION_MAX_COUNT = 50              # max erosion entries
SMALL_STING_MAX_COUNT = 100         # max small-sting entries
TEMP_MAX_COUNT = 50                 # max temp entries
NOTIFICATIONS_MAX_KEYS = 20        # max notification preference keys
JSON_MAX_DEPTH = 8                  # max nesting depth for any JSON field
STRING_FIELD_MAX_LEN = 10000        # max chars for any string field in envelopes

# Base64 / binary detection — documents go through Document.path ONLY
_BASE64_PATTERN = _re.compile(
    r'^(?:[A-Za-z0-9+/]{4}){10,}(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?$'
)
_DATA_URI_PATTERN = _re.compile(r'^data:[^;]+;base64,')

BINARY_MIN_LEN = 500  # strings shorter than this are never flagged as binary


def looks_like_binary(value: str) -> bool:
    """Return True if a string value looks like base64 or a data URI.

    Documents go through Document.path — binary content in any other
    field is rejected.
    """
    if len(value) < BINARY_MIN_LEN:
        return False
    if _DATA_URI_PATTERN.match(value):
        return True
    # Check first 200 chars for base64 pattern (avoid scanning huge strings)
    sample = value[:200].strip()
    if _BASE64_PATTERN.match(sample):
        return True
    return False


# ═══════════════════════════════════════════════════════════════════════
# Shared types — building blocks
# ═══════════════════════════════════════════════════════════════════════

class AuditEntry(BaseModel):
    """One entry in the audit trail. Append-only."""
    action: str = Field(description="What was done, as a short name such as pay_requested.")
    dt: int = Field(0, description="When it was done: UTC milliseconds.")  # epoch ms
    details: dict = Field(default_factory=dict,
        description="The facts of the step, such as amounts or a message; what is in it depends on the action.")
    user_id: Optional[int] = Field(None,
        description="Contact id of the person who did it; blank when the system did.")

    @field_validator('details', mode='before')
    @classmethod
    def _cap_details_size(cls, v: Any) -> dict:
        if isinstance(v, dict):
            import json as _json
            size = len(_json.dumps(v).encode('utf-8'))
            if size > AUDIT_DETAIL_MAX_SIZE:
                raise ValueError(
                    f"audit detail exceeds {AUDIT_DETAIL_MAX_SIZE} bytes"
                )
        return {} if v is None else v

    @field_validator('action', mode='before')
    @classmethod
    def _cap_action(cls, v: Any) -> str:
        if isinstance(v, str) and len(v) > 255:
            raise ValueError("audit action exceeds 255 chars")
        return v or ''


class HistoryTimestamp(BaseModel):
    """Timestamp + who did it."""
    dt: int = Field(0, description="When it last happened: UTC milliseconds; 0 is never.")  # epoch ms
    contact_id: int = Field(0, description="Contact id of the person who did it; 0 is the system.")


class RecordHistory(BaseModel):
    """Record lifecycle timestamps — every record gets this."""
    synced: HistoryTimestamp = Field(default_factory=HistoryTimestamp,
        description="When the record was last exchanged with another system, and by whom. WebClerk does not fill it in.")
    created: HistoryTimestamp = Field(default_factory=HistoryTimestamp,
        description="When the record was made and by whom. Set by the system.")
    accessed: HistoryTimestamp = Field(default_factory=HistoryTimestamp,
        description="When the record was made or, for files and tags, last opened. Set by the system.")
    modified: HistoryTimestamp = Field(default_factory=HistoryTimestamp,
        description="When the record was last saved and by whom. Set by the system on every save.")
    verified: HistoryTimestamp = Field(default_factory=HistoryTimestamp,
        description="When someone last confirmed the record is right, and who. A recent date raises the data-quality score.")


class LockedBy(BaseModel):
    """Who set or lifted a lock: a contact, named so the record reads without a query."""
    id: Optional[int] = Field(None, description="Contact id of the person.")
    name: str = Field('', description="The person's name as it was at the time, so it reads without a lookup.")


class DocumentLock(BaseModel):
    """A document locked by hand (Bill, 2026-09-29): who, when, why, and the status it replaced.
    Written only by the lock and unlock commands (transactions/services/document_lock.py)."""
    dt: int = Field(0, description="When the document was locked: UTC milliseconds.")
    by: LockedBy = Field(default_factory=LockedBy, description="The person who locked the document.")
    reason: str = Field('', description="Why the document was locked, typed by the person who locked it.")
    status_before: str = Field('', description="The document's status before the lock; unlocking puts it back.")


class ClosedLock(DocumentLock):
    """A lock that was lifted, kept with who lifted it and why."""
    unlocked_dt: int = Field(0, description="When the lock was lifted: UTC milliseconds.")
    unlocked_by: LockedBy = Field(default_factory=LockedBy, description="The person who lifted the lock.")
    unlock_reason: str = Field('', description="Why the lock was lifted, typed by the person who lifted it.")


class HealthScores(BaseModel):
    """Data quality scores — machine-calculated — and a document's lock."""
    rating: int = Field(0,
        description="A 0 to 100 score. On a contact it rates the customer relationship and is set by a nightly scan.")
    accuracy: int = Field(0, description="0 to 100: how correct the record's data is. WebClerk does not fill it in.")
    freshness: int = Field(0,
        description="0 to 100: how recently the record's data was confirmed. WebClerk does not fill it in.")
    consistency: int = Field(0,
        description="0 to 100: how well the record agrees with the records it links to. WebClerk does not fill it in.")
    completeness: int = Field(0,
        description="0 to 100: how much of the record is filled in. WebClerk does not fill it in.")
    lock: Optional[DocumentLock] = Field(None,
        description="The hand-set lock on a document: who, when and why. Present only while it is locked; payments and comments still go through.")
    lock_history: List[ClosedLock] = Field(default_factory=list,
        description="Locks that were lifted, each with who lifted it and why. Kept by the system.")


class RecordFlags(BaseModel):
    """System flags — schema version, processing state."""
    schema_rev: int = Field(1, description="Version of this block's layout, always 1. Set by the system.")
    keywords_pending: bool = Field(False,
        description="True from a save until the system has rebuilt the record's search words.")


class AccessControl(BaseModel):
    """Record-level access control lists."""
    edit: list[int] = Field(default_factory=list,
        description="Contact ids of people who may change the record. WebClerk does not fill it in. Role and security level decide.")  # contact IDs
    view: list[int] = Field(default_factory=list,
        description="Contact ids of people who may see the record. WebClerk does not fill it in. Role and security level decide.")


class VersioningInfo(BaseModel):
    """Field change tracking."""
    size_activity: dict = Field(default_factory=dict,
        description="For each JSON field that has grown large, the highest warning mark it has reached, as a share of its size limit.")
    changed_fields: list[str] = Field(default_factory=list,
        description="Names of the fields the last save changed. Set by the system.")


class ImportProvenance(BaseModel):
    """Where this record came from during import — with lifecycle management.

    Without dt_delete_on, import artifacts accumulate forever.
    status tracks the record through review: imported → reviewed → cleared → expired.
    """
    source: str = Field('',
        description="Where the record was imported from, such as a file, an address book or another system. WebClerk does not fill it in.")  # mac-contacts, csv, sync, manual
    dt_imported: int = Field(0,
        description="When the record was imported: UTC milliseconds. WebClerk does not fill it in.")  # epoch ms — when the record was imported
    dt_delete_on: int = Field(0,
        description="When the imported copy may be deleted: UTC milliseconds; 0 is never. WebClerk does not fill it in.")  # epoch ms — auto-cleanup deadline; 0 = no expiry
    status: str = Field('',
        description="How far the import has been reviewed: imported, reviewed, cleared or expired. WebClerk does not fill it in.")  # imported, reviewed, cleared, expired
    risk: str = Field('',
        description="How risky the import is judged to be: low, medium or high. WebClerk does not fill it in.")  # low, medium, high
    original: dict = Field(default_factory=dict,
        description="The values as they came in, before any change. WebClerk does not fill it in.")


class SourceRef(BaseModel):
    """Points back to the originating document."""
    type: str = Field('', description="The kind of record this one was made from, such as quote, order or purchase.")  # invoice, order, purchase, etc.
    id: int = Field(0, description="Database id of the record this one was made from.")
    # A converted line's parent line (line_parent.PARENT_OF names which one a child reads).
    # Declared so a person's convert passes the door (Bill, 2026-09-28).
    quote_line_id: Optional[int] = Field(None, description="The quote line this line was made from.")  # order line ← quote line
    order_line_id: Optional[int] = Field(None,
        description="The order line this line was made from, on an invoice or purchase line.")  # invoice / purchase line ← order line
    purchase_line_id: Optional[int] = Field(None, description="The purchase line this receipt line was made from.")  # receipt line ← purchase line


# ═══════════════════════════════════════════════════════════════════════
# MetadataBase — EVERY record inherits this
# ═══════════════════════════════════════════════════════════════════════

class MetadataBase(BaseModel):
    """Standard metadata fields inherited by every BaseModel record.

    Machine-managed. Never user-written.
    Model-specific schemas extend this, never duplicate these fields.
    """
    flow: dict = Field(default_factory=dict,
        description="How the record has been used: on a report, the use count, who used it and when. Empty on other records.")
    temp: list = Field(default_factory=list,
        description="Short-lived hints about the record, each with a date after which the system removes it.")
    flags: RecordFlags = Field(default_factory=RecordFlags, description="Small system markers about the record.")
    access: AccessControl = Field(default_factory=AccessControl,
        description="People given access to this one record by name. WebClerk does not fill it in. Role and security level decide.")
    health: HealthScores = Field(default_factory=HealthScores,
        description="Scores for the record and, on a document, the lock set by hand.")
    source: dict = Field(default_factory=dict,
        description="Where the record came from, such as a web inquiry. Empty when a person made it here.")
    history: RecordHistory = Field(default_factory=RecordHistory,
        description="When the record was made, changed, opened and verified, and by whom.")
    publish: str = Field("", description="Whether or where the record is published. WebClerk does not fill it in.")
    version: str = Field("1.0",
        description="Version of this block's layout, 1.0. It is not the record's version number.")
    erosions: list = Field(default_factory=list,
        description="Notes of money lost on this record. On save, each with an amount above 0 becomes an Erosion record.")
    priority: str = Field("", description="How urgent the record is. WebClerk does not fill it in.")
    security: str = Field("",
        description="A note about who may see the record. WebClerk does not fill it in. The security level column decides.")
    resources: dict = Field(default_factory=dict,
        description="What the work needs (required) and what has been set aside for it (allocated). WebClerk does not fill it in.")
    versioning: VersioningInfo = Field(default_factory=VersioningInfo,
        description="Which fields the last save changed, and which JSON fields have grown large.")
    small_stings: list = Field(default_factory=list,
        description="Notes of small costs and annoyances. On save, each with an amount above 0 becomes an Erosion record.")
    explanation: str = Field("",
        description="Plain words on what the record is for. Filled in on settings and reports; blank on most records.")
    audit_trail: list[AuditEntry] = Field(default_factory=list,
        description="Steps taken on the record, oldest first. Cash keeps its payment steps here; written by the system only.")
    import_data: Optional[ImportProvenance] = Field(None,
        description="Where an imported record came from and how far it was reviewed. WebClerk does not fill it in.")
    userdefined: dict[str, UserDefinedValue] = Field(default_factory=dict,
        description="Extra name and value pairs, up to 20. WebClerk does not fill it in. A person's own fields go in prefs.userdefined.")
    images: ImageFlags = Field(default_factory=ImageFlags,
        description="Which sizes of the record's picture exist, and where they come from. Only item pictures are shown.")
    documents: list = Field(default_factory=list,
        description="Files that belong to the record, such as a supplier's data sheet. WebClerk does not fill it in. Linked files are Document records.")

    @field_validator('userdefined', mode='before')
    @classmethod
    def _validate_userdefined(cls, v: Any) -> dict:
        return validate_userdefined(v)

    @field_validator('audit_trail', mode='before')
    @classmethod
    def _cap_audit_trail(cls, v: Any) -> list:
        if isinstance(v, list) and len(v) > AUDIT_TRAIL_MAX_ENTRIES:
            raise ValueError(
                f"audit_trail exceeds {AUDIT_TRAIL_MAX_ENTRIES} entries"
            )
        return [] if v is None else v

    @field_validator('erosions', mode='before')
    @classmethod
    def _cap_erosions(cls, v: Any) -> list:
        if isinstance(v, list) and len(v) > EROSION_MAX_COUNT:
            raise ValueError(
                f"erosions exceed {EROSION_MAX_COUNT} entries"
            )
        return [] if v is None else v

    @field_validator('small_stings', mode='before')
    @classmethod
    def _cap_small_stings(cls, v: Any) -> list:
        if isinstance(v, list) and len(v) > SMALL_STING_MAX_COUNT:
            raise ValueError(
                f"small_stings exceed {SMALL_STING_MAX_COUNT} entries"
            )
        return [] if v is None else v

    @field_validator('temp', mode='before')
    @classmethod
    def _cap_temp(cls, v: Any) -> list:
        if isinstance(v, list) and len(v) > TEMP_MAX_COUNT:
            raise ValueError(
                f"temp exceeds {TEMP_MAX_COUNT} entries"
            )
        return [] if v is None else v

    @field_validator('explanation', 'publish', 'priority', 'security', mode='before')
    @classmethod
    def _cap_metadata_strings(cls, v: Any) -> str:
        if isinstance(v, str) and len(v) > STRING_FIELD_MAX_LEN:
            raise ValueError(
                f"metadata string field exceeds {STRING_FIELD_MAX_LEN} chars"
            )
        if isinstance(v, str) and looks_like_binary(v):
            raise ValueError(
                "binary/base64 content not allowed — use Document.path"
            )
        return '' if v is None else v


# ═══════════════════════════════════════════════════════════════════════
# RecordPrefsBase — EVERY record inherits this
# ═══════════════════════════════════════════════════════════════════════

class SavedSearch(BaseModel):
    """A user's personal saved search definition.

    Stored in a Report record marked purpose='search-stored'.
    """
    name: str = Field("", description="Name of the saved search.")
    model_name: str = Field("", description="The kind of record it searches, such as order or item.")
    keyword: Optional[str] = Field(None, description="The words searched for.")
    search_fields: list[str] = Field(default_factory=list,
        description="The fields the words are looked for in, up to 20.")
    filters: dict = Field(default_factory=dict, description="Field and value pairs that narrow the list, up to 10.")
    ordering: Optional[str] = Field(None,
        description="The field the list is sorted by; a minus sign in front means newest or highest first.")
    limit: Optional[int] = Field(None, description="The most records to return.")
    relative_period: Optional[dict] = Field(None,
        description="A date range counted from today, such as the last 30 days.")
    dt_saved: int = Field(0, description="When the search was saved: UTC milliseconds.")

    class Config:
        extra = "forbid"

    @field_validator('search_fields', mode='before')
    @classmethod
    def _cap_search_fields(cls, v: Any) -> list:
        if isinstance(v, list) and len(v) > SAVED_SEARCH_FIELDS_MAX:
            raise ValueError(
                f"search_fields exceeds {SAVED_SEARCH_FIELDS_MAX} items"
            )
        return [] if v is None else v

    @field_validator('filters', mode='before')
    @classmethod
    def _cap_filters(cls, v: Any) -> dict:
        if isinstance(v, dict) and len(v) > SAVED_SEARCH_FILTERS_MAX_KEYS:
            raise ValueError(
                f"search filters exceed {SAVED_SEARCH_FILTERS_MAX_KEYS} keys"
            )
        return {} if v is None else v

    @field_validator('name', 'model_name', mode='before')
    @classmethod
    def _cap_names(cls, v: Any) -> str:
        if isinstance(v, str) and len(v) > 255:
            raise ValueError("search name/model_name exceeds 255 chars")
        return v or ''


class RecordPrefsBase(BaseModel):
    """Standard prefs fields inherited by every BaseModel record.

    User-written. Never system-managed.
    """
    userdefined: dict[str, UserDefinedValue] = Field(default_factory=dict,
        description="Your own fields on this record: up to 20 name and value pairs, each value text, a number or yes/no.")
    tags: list[str] = Field(default_factory=list,
        description="Words people add to group records: up to 50, each up to 64 characters.")
    pinned: bool = Field(False, description="Marks the record to keep at hand. WebClerk does not fill it in.")
    search: list[SavedSearch] = Field(default_factory=list,
        description="Saved searches. WebClerk does not fill it in. Searches people save are kept as Report records.")

    @field_validator('userdefined', mode='before')
    @classmethod
    def _validate_userdefined(cls, v: Any) -> dict:
        return validate_userdefined(v)

    @field_validator('tags', mode='before')
    @classmethod
    def _validate_tags(cls, v: Any) -> list:
        if v is None:
            return []
        if not isinstance(v, list):
            raise ValueError(f"tags is a list, not a {type(v).__name__}")
        if len(v) > TAGS_MAX_COUNT:
            raise ValueError(f"tags exceed {TAGS_MAX_COUNT} entries")
        for i, tag in enumerate(v):
            if not isinstance(tag, str):
                raise ValueError(f"tag[{i}] must be a string")
            if len(tag) > TAG_MAX_LEN:
                raise ValueError(
                    f"tag '{tag[:20]}...' exceeds {TAG_MAX_LEN} chars"
                )
        return v

    @field_validator('search', mode='before')
    @classmethod
    def _validate_search_count(cls, v: Any) -> list:
        if isinstance(v, list) and len(v) > SAVED_SEARCH_MAX_COUNT:
            raise ValueError(
                f"saved searches exceed {SAVED_SEARCH_MAX_COUNT}"
            )
        return [] if v is None else v


# ═══════════════════════════════════════════════════════════════════════
# RefsBase — EVERY record inherits this
# ═══════════════════════════════════════════════════════════════════════

class RefsBase(BaseModel):
    """Standard refs fields. Links are denormalized cache — FKs are truth."""
    links: dict = Field(default_factory=dict,
        description="Records linked to this one, by kind: each with its id and a few facts to show. The system rewrites it on save.")
    source: Optional[SourceRef] = Field(None,
        description="The record this one was made from, such as the quote behind an order.")
    demo_source: str = Field('',
        description="Name of the demo data set the record came with; blank on real records. Removing the demo data deletes what carries it.")  # demo bundle tag — remove_demo_data deletes by it


def without_bundle_tag(refs) -> dict:
    """These refs for a copy of the record. The copy is the person's own work, so the tag of the
    bundle its source was loaded from does not go with it: remove_demo_data deletes by that tag."""
    return {k: v for k, v in (refs if isinstance(refs, dict) else {}).items() if k != 'demo_source'}


# ═══════════════════════════════════════════════════════════════════════
# Financial mixin — transactions + cash_entries only
# ═══════════════════════════════════════════════════════════════════════

class GlStage(BaseModel):
    """GL posting stage — DEPRECATED. Use model.dt_journaled instead.

    dt_journaled on the model (0=editable, non-zero=locked) replaces
    metadata.gl_accounts.posted. This schema remains for reading legacy data.
    """
    event: str = Field('', description="What the preview is for, such as cash-received or cash-disbursed.")
    posted: bool = Field(False,
        description="Whether the entry is in the ledger. WebClerk does not fill it in. The dt_journaled column tells.")
    dt_posted: int = Field(0,
        description="When the entry went to the ledger: UTC milliseconds. WebClerk does not fill it in. The dt_journaled column tells.")
    postings: list[dict] = Field(default_factory=list,
        description="The debits and credits that journalizing would post: side, account, purpose and amount of each.")
    journal_count: int = Field(0, description="How many ledger entries were made. WebClerk does not fill it in.")
    error: str = Field('', description="Why the record cannot post to the ledger as it stands; blank when it can.")  # why it cannot post as it stands


class ReconciliationData(BaseModel):
    """Reconciliation state for financial records."""
    batch_id: Optional[str] = Field(None,
        description="The reconciliation batch the record was cleared in. WebClerk does not fill it in.")
    statement_date: Optional[str] = Field(None,
        description="Date of the bank statement the record was matched to. WebClerk does not fill it in.")
    notes: str = Field('', description="Notes about matching the record to the bank statement.")


class LedgerSync(BaseModel):
    """Ledger ↔ invoice sync state."""
    entries: list[dict] = Field(default_factory=list)
    total_original: float = 0.0
    dt_sync: int = 0


class FinancialMetadataMixin(BaseModel):
    """Mixed into transaction/cash metadata. Not on contacts or items."""
    gl_accounts: Optional[GlStage] = None
    ledger: Optional[LedgerSync] = None
    reconciliation: Optional[ReconciliationData] = None
    gateway_metadata: dict = Field(default_factory=dict)


# ═══════════════════════════════════════════════════════════════════════
# Staff prefs mixin — contacts with is_staff only
# ═══════════════════════════════════════════════════════════════════════

class NavPrefs(BaseModel):
    """Sidebar navigation customization."""
    models: list[str] = Field(default_factory=lambda: [
        "contact", "customer", "quote", "order", "invoice", "purchase"
    ], description="Kinds of record in the person's menu. Not used: the left menu reads config.ui.navbar.")
    dashboards: list[str] = Field(default_factory=lambda: [
        "dashboard", "products", "transactions", "orgs", "administration",
        "kanban", "gantt", "alice", "databrowser"
    ], description="Dashboards in the person's menu. Not used: the left menu reads config.ui.navbar.")
    cards: list[str] = Field(default_factory=lambda: [
        "order", "invoice", "quote", "customer", "contact", "purchase"
    ], description="Kinds of record shown as cards on the person's card dashboard.")


class WcuiPrefs(BaseModel):
    """UI preferences — font, theme, feature toggles."""
    theme: str = Field("dark", description="Dark or light screens. Not used: the screens read config.ui.theme.")
    font_size: int = Field(12, description="Text size in pixels. Not used: the screens read config.ui.theme.")

    class Config:
        extra = "forbid"


class DatabrowserPrefs(BaseModel):
    """Databrowser-specific preferences."""
    theme: str = Field("dark", description="Dark or light data browser. Not used: the screens read config.ui.theme.")
    font_size: str = Field("L",
        description="Text size in the data browser, such as S, M or L. Not used: the screens read config.ui.theme.")
    active_layout: str = Field("",
        description="Name of the data browser layout the person last used. WebClerk does not fill it in.")


class ColorModePrefs(BaseModel):
    """Per-zone light/dark mode."""
    list: str = Field("dark", description="Dark or light for lists. Not used: the screens read config.ui.theme.")
    detail: str = Field("dark",
        description="Dark or light for the record itself. Not used: the screens read config.ui.theme.")


class LayoutPrefs(BaseModel):
    """Per-model detail view preferences."""
    detail_view: str = Field("app",
        description="How a record opens. Not used: the screens read config.ui.detail.default_view.")  # "app" or "db" — which detail renderer
    active_view: dict[str, str] = Field(default_factory=dict,
        description="For each kind of record, the named view the person last used. WebClerk does not fill it in.")  # model → named view

    class Config:
        extra = "forbid"


class StaffPrefsMixin(BaseModel):
    """Mixed into contact.prefs.staff for internal users only."""
    nav: NavPrefs = Field(default_factory=NavPrefs,
        description="The person's menu choices and the cards on their card dashboard.")
    wcui: WcuiPrefs = Field(default_factory=WcuiPrefs,
        description="Older screen settings. Not used: the screens read config.ui.")
    databrowser: DatabrowserPrefs = Field(default_factory=DatabrowserPrefs,
        description="Older data browser settings. Not used: the screens read config.ui.")
    color_mode: ColorModePrefs = Field(default_factory=ColorModePrefs,
        description="Older dark or light choices. Not used: the screens read config.ui.theme.")
    layout: LayoutPrefs = Field(default_factory=LayoutPrefs,
        description="Older choices of how records open. Not used: the screens read config.ui.detail.")
    gantt: dict = Field(default_factory=dict,
        description="Older schedule chart settings. Not used: the chart reads config.ui.gantt.")
    training: bool = Field(False, description="Marks a person in training. WebClerk does not fill it in.")


# ═══════════════════════════════════════════════════════════════════════
# Rep prefs mixin — contacts with rep FK only
# ═══════════════════════════════════════════════════════════════════════

class RepPrefsMixin(BaseModel):
    """Mixed into contact.prefs.rep for sales reps."""
    territory: list[str] = Field(default_factory=list,
        description="Areas the sales rep covers. WebClerk does not fill it in.")
    commission_display: str = Field("percentage",
        description="How the rep sees commission, such as percentage. WebClerk does not fill it in.")
    default_price_level: str = Field("",
        description="Price level the rep starts a sale with. WebClerk does not fill it in. The customer's own price level is used.")
    account_sort: str = Field("name",
        description="How the rep's accounts are sorted, such as by name. WebClerk does not fill it in.")
    notifications: dict = Field(default_factory=dict,
        description="Which notices the rep wants, up to 20. WebClerk does not fill it in.")

    class Config:
        extra = "forbid"

    @field_validator('notifications', mode='before')
    @classmethod
    def _cap_notifications(cls, v: Any) -> dict:
        if isinstance(v, dict) and len(v) > NOTIFICATIONS_MAX_KEYS:
            raise ValueError(
                f"notifications exceeds {NOTIFICATIONS_MAX_KEYS} keys"
            )
        return {} if v is None else v


# ═══════════════════════════════════════════════════════════════════════
# Employee prefs mixin — contacts with employee FK only
# ═══════════════════════════════════════════════════════════════════════

class EmployeePrefsMixin(BaseModel):
    """Mixed into contact.prefs.employee for employees."""
    department: str = Field("",
        description="Department the employee works in. WebClerk does not fill it in. The department column on the contact is used.")
    schedule: dict = Field(default_factory=dict,
        description="The employee's usual working hours. WebClerk does not fill it in.")
    notifications: dict = Field(default_factory=dict,
        description="Which notices the employee wants, up to 20. WebClerk does not fill it in.")
    dashboard: str = Field("", description="The dashboard the employee starts on. WebClerk does not fill it in.")

    class Config:
        extra = "forbid"

    @field_validator('notifications', mode='before')
    @classmethod
    def _cap_notifications(cls, v: Any) -> dict:
        if isinstance(v, dict) and len(v) > NOTIFICATIONS_MAX_KEYS:
            raise ValueError(
                f"notifications exceeds {NOTIFICATIONS_MAX_KEYS} keys"
            )
        return {} if v is None else v


# ═══════════════════════════════════════════════════════════════════════
# Cart prefs mixin — customer-facing contacts only
# ═══════════════════════════════════════════════════════════════════════

class CartPrefsMixin(BaseModel):
    """Mixed into contact.prefs.cart for shopping cart users."""
    language: str = Field("en",
        description="Language the shopper reads, as a two-letter code. WebClerk does not fill it in. prefs.language is used.")
    currency: str = Field("USD", description="Currency the shopper sees, such as USD. WebClerk does not fill it in.")
    shipping_default: dict = Field(default_factory=dict,
        description="How and where the shopper usually has goods sent. WebClerk does not fill it in.")
    cash_method: str = Field("", description="How the shopper usually pays. WebClerk does not fill it in.")
    notifications: dict = Field(default_factory=dict,
        description="Which notices the shopper wants, up to 20. WebClerk does not fill it in.")
    saved_addresses: list[dict] = Field(default_factory=list,
        description="Addresses the shopper can pick from, up to 10. WebClerk does not fill it in.")

    class Config:
        extra = "forbid"

    @field_validator('saved_addresses', mode='before')
    @classmethod
    def _cap_addresses(cls, v: Any) -> list:
        if isinstance(v, list) and len(v) > SAVED_ADDRESSES_MAX_COUNT:
            raise ValueError(
                f"saved_addresses exceeds {SAVED_ADDRESSES_MAX_COUNT}"
            )
        return [] if v is None else v

    @field_validator('notifications', mode='before')
    @classmethod
    def _cap_notifications(cls, v: Any) -> dict:
        if isinstance(v, dict) and len(v) > NOTIFICATIONS_MAX_KEYS:
            raise ValueError(
                f"notifications exceeds {NOTIFICATIONS_MAX_KEYS} keys"
            )
        return {} if v is None else v


# ═══════════════════════════════════════════════════════════════════════
# CommentsBase — EVERY record inherits this
# ═══════════════════════════════════════════════════════════════════════

class CommentEntry(BaseModel):
    """One entry in a comment channel. Append-only.

    The stamp a person's entry carries in CommentsPanel, and a hook's or the cash door's
    through ``comment_stamp.append_comment`` (Bill, 2026-09-24/25): who, what, when.
    ``time`` is a displayed dt with its zone (accepted deviation). ``key`` makes a
    system write idempotent.
    """
    user: str = Field('', description="Name of who wrote the comment, or system.")  # display name, or 'system'
    user_id: Optional[int] = Field(None, description="Contact id of who wrote it; blank for the system.")  # Contact id; None for the system
    mgs: str = Field('', description="The comment itself, up to 1,000 characters.")  # the message — max 1000 chars, enforced
    time: str = Field('', description="When it was written, as date, time and time zone. Set by the system.")  # "Sep 25, 2026, 02:06 PM CDT"
    source: str = Field('', description="Which part of the program wrote it; blank when a person did.")  # who wrote it when not a person: hook:<ida>, cash_door
    key: str = Field('',
        description="Keeps the system from writing the same comment twice; blank when a person wrote it.")  # idempotency key for system writes

    @field_validator('mgs', mode='before')
    @classmethod
    def _cap_text(cls, v: Any) -> str:
        if isinstance(v, str) and len(v) > COMMENT_TEXT_MAX_LEN:
            raise ValueError(
                f"comment text exceeds {COMMENT_TEXT_MAX_LEN} chars"
            )
        return v or ''

    @field_validator('user', 'source', 'time', 'key', mode='before')
    @classmethod
    def _cap_short_strings(cls, v: Any) -> str:
        if isinstance(v, str) and len(v) > 255:
            raise ValueError("comment field exceeds 255 chars")
        return v or ''


class CommentsBase(BaseModel):
    """Standard comments inherited by every record (CoreModel.comments): one flat level,
    ``comments.<channel>`` → list of entries. Replaced ``general``/``records`` scopes on
    2026-09-25 (Bill: one standard): the panel, hooks and the cash door already wrote flat.
    """
    public: list[CommentEntry] = Field(default_factory=list,
        description="Comments customers can read; on a document they also print.")
    process: list[CommentEntry] = Field(default_factory=list,
        description="Internal comments for staff; the system's own notes go here too.")
    partner: list[CommentEntry] = Field(default_factory=list,
        description="Comments meant for partners, apart from the public and internal ones.")  # Bill 09-25: the third channel is 'partner'

    @field_validator('public', 'process', 'partner', mode='before')
    @classmethod
    def _cap_channel_count(cls, v: Any) -> list:
        if isinstance(v, list) and len(v) > COMMENT_CHANNEL_MAX_COUNT:
            raise ValueError(
                f"comment channel exceeds {COMMENT_CHANNEL_MAX_COUNT} entries"
            )
        return [] if v is None else v


# ═══════════════════════════════════════════════════════════════════════
# ActionsBase — EVERY record inherits this
# ═══════════════════════════════════════════════════════════════════════

class ActionsBase(BaseModel):
    """Standard actions fields inherited by every BaseModel record.

    Next-action metadata — frequently indexed for dashboard queries.
    Kept small (32KB max) for queryability.
    """
    required: bool = Field(False,
        description="Whether something still has to be done on this record. WebClerk does not fill it in. To-dos are Action records.")
    status: str = Field('',
        description="Where the next step stands: pending, done or blocked. WebClerk does not fill it in.")  # pending, done, blocked
    who: Optional[int] = Field(None,
        description="Contact id of the person who is to do the next step. WebClerk does not fill it in.")  # contact_id
    when: int = Field(0,
        description="When the next step is due: UTC milliseconds; 0 is no date. WebClerk does not fill it in.")  # epoch ms — due/next date
    what: str = Field('',
        description="The next step in words, such as call the vendor. WebClerk does not fill it in.")  # action description
    kind: str = Field('',
        description="The kind of next step: followup, review, ship or approve. WebClerk does not fill it in.")  # followup, review, ship, approve
    extra: dict = Field(default_factory=dict,
        description="Anything else about the next step. WebClerk does not fill it in.") # free-form per domain


# ═══════════════════════════════════════════════════════════════════════
# ConfigBase — model-specific structural data
# ═══════════════════════════════════════════════════════════════════════

class FormattingBlock(BaseModel):
    """How money, numbers and dates look: a definition's config.defaults.formatting, and an
    org's, overlaid on its documents (readme 106; core/services/defaults.FORMATTING_KEYS)."""
    currency: Optional[str] = Field(None, description="Currency code, such as USD or CAD. Blank uses the company's.")
    locale: Optional[str] = Field(None,
        description="Language and country that set how numbers look, such as en-US. Blank uses the company's.")
    date_format: Optional[str] = Field(None,
        description="How dates look: short (11/7/2026), medium (Nov 7, 2026) or long (November 7, 2026). Blank uses the company's.")
    number_precision: Optional[int] = Field(None,
        description="How many decimals numbers show. Blank uses the company's.")

    class Config:
        extra = 'forbid'


class OrgDefaultFields(BaseModel):
    """What an org's documents start with that the org has no column for (the lead, readme 106
    "Orgs carry their own defaults"; core/services/defaults.ORG_DEFAULT_FIELDS). Terms, price
    level and source are the org's own columns, never here."""
    ship_via: Optional[str] = Field(None,
        description="How goods usually ship; a new document for this organization starts with it. It must be on the document's list.")
    priority: Optional[str] = Field(None,
        description="Priority a new document for this organization starts with. It must be on the document's list.")
    dt_needed_days: Optional[int] = Field(None,
        description="Days from today that set the needed date on a new document for this organization.")
    rep_id: Optional[int] = Field(None,
        description="Organization id of the sales rep credited on a new document for this organization.")

    class Config:
        extra = 'forbid'


class OrgDefaults(BaseModel):
    """An org's config.defaults = {fields, formatting}, the same shape as a definition's."""
    fields: OrgDefaultFields = Field(default_factory=OrgDefaultFields,
        description="Values a new document starts with when this organization is chosen.")
    formatting: FormattingBlock = Field(default_factory=FormattingBlock,
        description="How money, numbers and dates look on this organization's documents.")

    class Config:
        extra = 'forbid'


class ConfigBase(BaseModel):
    """Base config — models with no specific config fields inherit this.

    Default: extra = 'forbid'. Models that need flexibility override
    with their own Config class. This forces deliberate schema decisions.

    Images live in metadata.images (not config) — enforced by
    _init_metadata_if_needed on every save.
    """

    #: Set by the `new` verb: the record was saved empty and handed to the front end. The
    #: next save clears it (a card Cash: the gateway's reply). Hooks case on it to populate;
    #: Alice sweeps what stays marked. Written by the door only (Bill, 2026-09-26).
    is_new: bool = Field(False, description="True from New until the record's first real save. Set by the system.")

    class Config:
        extra = 'forbid'


# ═══════════════════════════════════════════════════════════════════════
# Setting types
# ═══════════════════════════════════════════════════════════════════════

class DisplayPrefs(BaseModel):
    """DataBrowser display preferences. Lives in Setting.prefs.display."""
    detail_width: int = 420
    font_size: int = 12
    theme: str = ''
    density: str = 'comfortable'
