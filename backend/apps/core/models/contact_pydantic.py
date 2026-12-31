"""
Pydantic schemas for Contact JSON envelopes.

Inherits standard bases from envelopes.py.
Adds contact-specific fields only.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from common.schemas.envelopes import (
    ConfigBase, MetadataBase, RecordPrefsBase, RefsBase, SourceRef,
    StaffPrefsMixin, RepPrefsMixin, EmployeePrefsMixin, CartPrefsMixin,
)


# ── .config ────────────────────────────────────────────────────────────

class TouchConfig(BaseModel):
    """Touch preferences — how this contact initiates calls, emails, texts.
    Set by admins in the contact's config.touch JSON.
    tel: uses Apple Continuity (Mac → iPhone on same network).
    facetime / facetime-audio: FaceTime video or audio.
    log_only: open touch form without initiating communication.
    """
    default_channel: str = "call"        # call | email | visit | text | meeting
    default_direction: str = "out"       # out | in
    phone_action: str = "tel"            # tel | facetime | facetime-audio | log_only
    email_action: str = "mailto"         # mailto | log_only
    text_action: str = "sms"             # sms | log_only
    auto_log: bool = True                # auto-open touch form after URI launch

    class Config:
        extra = "forbid"


class MergeBackup(BaseModel):
    """Snapshot of a contact's fields before a merge overwrote them.

    Temporary — Alice cleans these after 24 hours via alice_clean_backups.
    Exists only so a bad merge can be undone within the same day.
    """
    dt_backup: str = ""                         # ISO-8601 UTC
    merged_from: Optional[int] = None           # contact_id that was merged in
    reason: str = "row_merge"
    # Pre-merge field values (only non-empty fields are stored)
    name_prefix: Optional[str] = None
    name_first: Optional[str] = None
    name_last: Optional[str] = None
    name_suffix: Optional[str] = None
    title: Optional[str] = None
    company: Optional[str] = None
    department: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    address1: Optional[str] = None
    address2: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    zip: Optional[str] = None
    country: Optional[str] = None

    class Config:
        extra = "allow"


class DeactivatedByMerge(BaseModel):
    """Audit trail: why this contact was deactivated."""
    dt: str = ""                                # ISO-8601 UTC
    merged_into: Optional[int] = None           # contact_id that absorbed this one

    class Config:
        extra = "allow"


class _UIBlock(BaseModel):
    class Config:
        extra = "forbid"


class UIThemeFont(_UIBlock):
    size: int = 14


class UIThemeMode(_UIBlock):
    colors: dict[str, str] = Field(default_factory=dict)   # text | surface | accent → hex
    font: UIThemeFont = Field(default_factory=UIThemeFont)


class UITheme(_UIBlock):
    active: str = "dark"                                   # dark | light
    dark: UIThemeMode = Field(default_factory=UIThemeMode)
    light: UIThemeMode = Field(default_factory=UIThemeMode)


class UINavbar(_UIBlock):
    models: list[str] = Field(default_factory=list)
    dashboards: list[str] = Field(default_factory=list)


class UIConsole(_UIBlock):
    visible: bool = True
    position: str = "bottom"
    height: int = 200


class UIDetail(_UIBlock):
    auto_edit: bool = True
    default_view: str = "app"
    collapsed: dict[str, list[str]] = Field(default_factory=dict)   # model → collapsed section keys


class UIList(_UIBlock):
    page_size: int = 50
    default_sort: str = "dt_modified"


class UIBadge(_UIBlock):
    bg_color: str = ""
    text_color: str = ""
    initials: str = ""


class UIFormat(_UIBlock):
    button_style: str = "glass"
    phone_display: str = "local"
    date_format: str = "MM/DD/YYYY"
    currency_locale: str = "en-US"
    phone_separator: Optional[str] = None
    default_country: Optional[str] = None


class UIGantt(_UIBlock):
    scale: Optional[str] = None                            # day | week | month | quarter ...
    font_scale: Optional[int] = None
    show_full_text: Optional[bool] = None
    show_all_levels: Optional[bool] = None


class UIDedup(_UIBlock):
    font_size: Optional[int] = None


class ContactUIConfig(_UIBlock):
    """config.ui — the user's interface configuration (one namespace).

    Writer: apps/core/services/ui_config.py save_ui_config (wcapi/manage
    save_ui_config), fed by frontend/src/utils/contactUI.ts setUI().
    Shape mirrors DEFAULT_UI_CONFIG plus the gantt/dedup/detail.collapsed
    paths the frontend writes.
    """
    theme: Optional[UITheme] = None
    navbar: Optional[UINavbar] = None
    console: Optional[UIConsole] = None
    detail: Optional[UIDetail] = None
    list: Optional[UIList] = None
    badge: Optional[UIBadge] = None
    format: Optional[UIFormat] = None
    gantt: Optional[UIGantt] = None
    dedup: Optional[UIDedup] = None
    # form.<model>.columns — the person's own arrangement of a form's header cards, laid over
    # the company's form in the browser (frontend hooks/useDetailLayout.ts, Bill 2026-11-14).
    form: Optional[Dict[str, Any]] = None


class AgentMark(BaseModel):
    """config.agent — which of this installation's agents the login is: alice, andi or athena.

    Writer: manage.py sync_agent_logins (and core migration 0123). Reader: core/services/agent_logins.py.
    No save writes it (save.SERVER_KEPT_LEAVES)."""
    key: str


class ContactConfig(ConfigBase):
    """Structural data — import originals, touch preferences, merge backup, UI config."""
    original_mac: Optional[dict] = None
    phone_original: Optional[str] = None
    touch: TouchConfig = Field(default_factory=TouchConfig)
    backup: Optional[MergeBackup] = None
    deactivated_by_merge: Optional[DeactivatedByMerge] = None
    ui: Optional[ContactUIConfig] = None
    agent: Optional[AgentMark] = None

    class Config:
        extra = "forbid"


# ── .metadata (inherits MetadataBase) ──────────────────────────────

class ZeroBounceValidation(BaseModel):
    """Email validation result from ZeroBounce."""
    domain: str = ""
    status: str = ""
    validated: str = ""
    free_email: bool = False
    sub_status: str = ""
    did_you_mean: Optional[str] = None
    smtp_provider: str = ""

    class Config:
        extra = "forbid"


class SearchLogEntry(BaseModel):
    dt: int = 0
    term: str = ""
    model: str = ""
    results: int = 0

    class Config:
        extra = "forbid"


class NavigationLogEntry(BaseModel):
    dt: int = 0
    model: str = ""

    class Config:
        extra = "forbid"


class ContactMetadata(MetadataBase):
    """Contact-specific metadata. Inherits all standard fields."""
    zb: Optional[ZeroBounceValidation] = None
    images: dict = Field(default_factory=dict)    # legacy image paths
    search_log: list[SearchLogEntry] = Field(default_factory=list)
    navigation_log: list[NavigationLogEntry] = Field(default_factory=list)
    #: Document emails this person caused that did not go, until they send or dismiss each one
    #: (transactions/services/unsent_emails.py), and how many older ones the list no longer holds.
    unsent_emails: list[dict] = Field(default_factory=list)
    unsent_emails_older: int = 0


# ── .prefs (inherits RecordPrefsBase) ──────────────────────────────

class OrgLink(BaseModel):
    """One org relationship this contact cares about.

    Users add what matters for their context — buyer adds customer,
    purchasing adds vendor + terms. No canonical fields for every
    possible org relationship. Users control what's here.
    """
    model: str                                # org_type: customer, vendor, manufacturer, employee, rep
    id: Optional[int] = None                  # OrgBase FK
    company: Optional[str] = None             # display name (denormalized for convenience)
    role: Optional[str] = None                # contact's role at this org
    terms: Optional[str] = None               # cash terms if relevant
    note: Optional[str] = None                # user's note about this relationship

    class Config:
        extra = 'allow'                       # users will add fields we haven't thought of


class ContactPrefs(RecordPrefsBase):
    """Contact prefs — role-conditional sections activated by Setting.

    Base (every contact): userdefined, tags, pinned, language
    orgs: org relationships this contact cares about
    staff: is_staff or employee FK
    employee: employee FK
    rep: rep FK
    cart: customer-facing contacts
    """
    orgs: list[OrgLink] = Field(default_factory=list)
    staff: Optional[StaffPrefsMixin] = None
    employee: Optional[EmployeePrefsMixin] = None
    rep: Optional[RepPrefsMixin] = None
    cart: Optional[CartPrefsMixin] = None
    #: The language this person reads and writes: an ISO 639-1 code (en, es, ar, bn). Empty
    #: means en. A bare string saved to a translated field lands in it (Bill, 2026-09-26).
    language: Optional[str] = None
    #: Where email this person causes on demo data goes, instead of to the demo's contacts
    #: (Bill, 2026-12-20; common/outbound_mail.py). Only the person fills it in: the save door
    #: refuses anyone else (save_view._contact_account_denial).
    demo_email: Optional[str] = None

    @field_validator('demo_email', mode='before')
    @classmethod
    def _one_address(cls, v):
        from common.outbound_mail import clean_demo_address
        return clean_demo_address(v) or None

    @field_validator('language', mode='before')
    @classmethod
    def _iso_639_1(cls, v):
        if v in (None, ''):
            return None
        code = str(v).strip().lower()
        if not re.fullmatch(r'[a-z]{2}', code):
            raise ValueError(f'language is a two-letter ISO 639-1 code (en, es, ar); got {v!r}')
        return code


# ── .refs ──────────────────────────────────────────────────────────

class ContactLink(BaseModel):
    """One contact in another record's ``refs.links.contact[]``, as the one writer of a link writes it
    (denorm_registry.link_entry): the contact's id and the facts Contact.DENORM_FIELDS names, so the record shows
    who without a query. The contact_id column, where the record has one, is the truth; this is what the contact
    read when the record was saved. A test holds these fields to Contact.DENORM_FIELDS.

    Every fact may be missing: an element written before the fact was declared, or by the other side of a
    two-sided link (reciprocal_links writes {id}), is a link all the same. The element keeps keys that are the
    link's own (purpose), so others are allowed.
    """
    model_config = ConfigDict(extra='allow')
    id: Optional[int] = None                  # Contact pk
    ida: Optional[str] = None                 # the contact's own code
    display_name: Optional[str] = None
    company: Optional[str] = None
    title: Optional[str] = None
    role: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    attention: Optional[str] = None           # the name the touch, address or domain is marked for


class ContactRefsLinks(BaseModel):
    """Communication and relationship cache."""
    action: list[dict] = Field(default_factory=list)   # [{id, action, assigned_to, dt_deadline, status}] — services/action_summary
    rep: list = Field(default_factory=list)
    item: list = Field(default_factory=list)
    email: list[dict] = Field(default_factory=list)
    order: list = Field(default_factory=list)
    phone: list[dict] = Field(default_factory=list)
    domain: list[dict] = Field(default_factory=list)   # [{id, ida, path, type, status}] — link_entry, rebuilt from Domain rows in Contact.save
    vendor: list = Field(default_factory=list)
    address: list[dict] = Field(default_factory=list)
    contact: list = Field(default_factory=list)
    project: list = Field(default_factory=list)
    customer: list = Field(default_factory=list)
    document: list = Field(default_factory=list)
    location: list = Field(default_factory=list)
    manufacturer: list = Field(default_factory=list)

    # Any model may be linked (Bill, 2026-10-31: "any and all models can be related to each other
    # via .refs.links"): a contact made in an invoice lists the invoice (2026-12-08). A key that
    # is not a model with refs, or does not hold a list, is still refused.
    model_config = ConfigDict(extra='allow')

    @model_validator(mode='after')
    def _only_models(self):
        from apps.core.services.reciprocal_links import _linkable
        for key, value in (self.model_extra or {}).items():
            if _linkable(key) is None:
                raise ValueError(f'refs.links.{key}: {key} is not a model a contact can be linked to')
            if not isinstance(value, list):
                raise ValueError(f'refs.links.{key} is a list of {{id}}')
        return self


class ContactRefs(RefsBase):
    links: ContactRefsLinks = Field(default_factory=ContactRefsLinks)  # type: ignore[assignment]
    tags: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    categories: list[str] = Field(default_factory=list)
    parents: list = Field(default_factory=list)
    depends_on: dict = Field(default_factory=dict)
    related_ids: list[int] = Field(default_factory=list)
    source: Optional[SourceRef] = None


# ── Setting defaults ──────────────────────────────────────────────

class ContactSettingDefaults(BaseModel):
    role: str = "user"
    is_active: bool = True

    class Config:
        extra = "forbid"
    status: str = ""
