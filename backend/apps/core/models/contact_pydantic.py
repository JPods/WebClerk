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
    default_channel: str = Field("call",
        description="The kind of touch a new one starts as: call, email, visit, text or meeting.")  # call | email | visit | text | meeting
    default_direction: str = Field("out",
        description="Whether a new touch starts as out (we reached them) or in (they reached us).")  # out | in
    phone_action: str = Field("tel",
        description="What a phone click should do: tel, facetime, facetime-audio or log_only. No screen acts on it.")  # tel | facetime | facetime-audio | log_only
    email_action: str = Field("mailto",
        description="What an email click should do: mailto or log_only. No screen acts on it.")  # mailto | log_only
    text_action: str = Field("sms",
        description="What a text click should do: sms or log_only. No screen acts on it.")  # sms | log_only
    auto_log: bool = Field(True,
        description="Whether the touch form opens by itself after a call, email or text is started. No screen reads it.")  # auto-open touch form after URI launch

    class Config:
        extra = "forbid"


class MergeBackup(BaseModel):
    """Snapshot of a contact's fields before a merge overwrote them.

    Temporary — Alice cleans these after 24 hours via alice_clean_backups.
    Exists only so a bad merge can be undone within the same day.
    """
    dt_backup: str = Field("",
        description="When the values were set aside: UTC date and time as text. WebClerk does not fill it in.")  # ISO-8601 UTC
    merged_from: Optional[int] = Field(None,
        description="Contact id of the duplicate that was merged in. WebClerk does not fill it in.")  # contact_id that was merged in
    reason: str = Field("row_merge", description="Why the values were set aside. WebClerk does not fill it in.")
    # Pre-merge field values (only non-empty fields are stored)
    name_prefix: Optional[str] = Field(None,
        description="Title in front of the name, such as Dr., before the merge. WebClerk does not fill it in.")
    name_first: Optional[str] = Field(None, description="First name before the merge. WebClerk does not fill it in.")
    name_last: Optional[str] = Field(None, description="Last name before the merge. WebClerk does not fill it in.")
    name_suffix: Optional[str] = Field(None,
        description="Suffix, such as Jr., before the merge. WebClerk does not fill it in.")
    title: Optional[str] = Field(None, description="Job title before the merge. WebClerk does not fill it in.")
    company: Optional[str] = Field(None, description="Company name before the merge. WebClerk does not fill it in.")
    department: Optional[str] = Field(None, description="Department before the merge. WebClerk does not fill it in.")
    email: Optional[str] = Field(None, description="Email address before the merge. WebClerk does not fill it in.")
    phone: Optional[str] = Field(None, description="Phone number before the merge. WebClerk does not fill it in.")
    address1: Optional[str] = Field(None,
        description="First address line before the merge. WebClerk does not fill it in.")
    address2: Optional[str] = Field(None,
        description="Second address line before the merge. WebClerk does not fill it in.")
    city: Optional[str] = Field(None, description="City before the merge. WebClerk does not fill it in.")
    state: Optional[str] = Field(None,
        description="State or province before the merge. WebClerk does not fill it in.")
    zip: Optional[str] = Field(None, description="Postal code before the merge. WebClerk does not fill it in.")
    country: Optional[str] = Field(None, description="Country before the merge. WebClerk does not fill it in.")

    class Config:
        extra = "allow"


class DeactivatedByMerge(BaseModel):
    """Audit trail: why this contact was deactivated."""
    dt: str = Field("",
        description="When the contact was made inactive: UTC date and time as text. WebClerk does not fill it in.")  # ISO-8601 UTC
    merged_into: Optional[int] = Field(None,
        description="Contact id of the contact that was kept. WebClerk does not fill it in.")  # contact_id that absorbed this one

    class Config:
        extra = "allow"


class _UIBlock(BaseModel):
    class Config:
        extra = "forbid"


class UIThemeFont(_UIBlock):
    size: int = Field(14, description="Text size in pixels.")


class UIThemeMode(_UIBlock):
    colors: dict[str, str] = Field(default_factory=dict,
        description="Colors for text, surface and accent, as hex codes such as #1a1a1a.")  # text | surface | accent → hex
    font: UIThemeFont = Field(default_factory=UIThemeFont, description="Text size for these colors.")


class UITheme(_UIBlock):
    active: str = Field("dark", description="Which one the person uses: dark or light.")  # dark | light
    dark: UIThemeMode = Field(default_factory=UIThemeMode, description="Colors and text size when dark is on.")
    light: UIThemeMode = Field(default_factory=UIThemeMode, description="Colors and text size when light is on.")


class UINavbar(_UIBlock):
    models: list[str] = Field(default_factory=list,
        description="Kinds of record in the person's left menu, in order.")
    dashboards: list[str] = Field(default_factory=list, description="Dashboards in the person's left menu, in order.")


class UIConsole(_UIBlock):
    visible: bool = Field(True, description="Whether the message console shows. No screen reads it.")
    position: str = Field("bottom",
        description="Where the message console sits, such as bottom. No screen reads it.")
    height: int = Field(200, description="Height of the message console in pixels. No screen reads it.")


class UIDetail(_UIBlock):
    auto_edit: bool = Field(True, description="Whether a record opens ready to edit.")
    default_view: str = Field("app",
        description="How a record opens: form (the business form) or detail (every field). The older value app means form.")
    collapsed: dict[str, list[str]] = Field(default_factory=dict,
        description="For each kind of record, the sections the person has closed.")  # model → collapsed section keys


class UIList(_UIBlock):
    page_size: int = Field(50, description="How many rows a list shows at a time. No screen reads it.")
    default_sort: str = Field("dt_modified", description="The field lists are sorted by. No screen reads it.")


class UIBadge(_UIBlock):
    bg_color: str = Field("", description="Background color of the person's badge, as a hex code.")
    text_color: str = Field("", description="Color of the initials on the badge, as a hex code.")
    initials: str = Field("", description="Initials shown on the badge.")


class UIFormat(_UIBlock):
    button_style: str = Field("glass",
        description="Look of the buttons, such as glass. No screen reads it from here.")
    phone_display: str = Field("local",
        description="How phone numbers show, such as local. No screen reads it from here.")
    date_format: str = Field("MM/DD/YYYY",
        description="How dates show, such as MM/DD/YYYY. No screen reads it from here.")
    currency_locale: str = Field("en-US",
        description="Language and country that set how money looks, such as en-US. No screen reads it from here.")
    phone_separator: Optional[str] = Field(None,
        description="Character between the parts of a phone number. No screen reads it from here.")
    default_country: Optional[str] = Field(None,
        description="Country assumed for a phone number typed without one. No screen reads it from here.")


class UIGantt(_UIBlock):
    scale: Optional[str] = Field(None,
        description="Time scale of the schedule chart: day, week, month, quarter, fit or fit_both.")  # day | week | month | quarter ...
    font_scale: Optional[int] = Field(None, description="Text size on the schedule chart.")
    show_full_text: Optional[bool] = Field(None, description="Whether the schedule chart shows task names in full.")
    show_all_levels: Optional[bool] = Field(None,
        description="Whether the project picker shows projects at every level.")


class UIDedup(_UIBlock):
    font_size: Optional[int] = Field(None, description="Text size on the duplicates screen, 10 to 22.")


class ContactUIConfig(_UIBlock):
    """config.ui — the user's interface configuration (one namespace).

    Writer: apps/core/services/ui_config.py save_ui_config (wcapi/manage
    save_ui_config), fed by frontend/src/utils/contactUI.ts setUI().
    Shape mirrors DEFAULT_UI_CONFIG plus the gantt/dedup/detail.collapsed
    paths the frontend writes.
    """
    theme: Optional[UITheme] = Field(None, description="Dark or light, with the colors and text size of each.")
    navbar: Optional[UINavbar] = Field(None, description="What the person's left menu shows.")
    console: Optional[UIConsole] = Field(None, description="The message console. No screen reads it.")
    detail: Optional[UIDetail] = Field(None, description="How records open and which sections stay closed.")
    list: Optional[UIList] = Field(None, description="How lists show. No screen reads it.")
    badge: Optional[UIBadge] = Field(None, description="The person's badge, as shown on the schedule chart.")
    format: Optional[UIFormat] = Field(None,
        description="How buttons, phones, dates and money show. No screen reads it from here.")
    gantt: Optional[UIGantt] = Field(None, description="The person's settings for the schedule chart.")
    dedup: Optional[UIDedup] = Field(None, description="The person's settings for the duplicates screen.")
    # form.<model>.columns — the person's own arrangement of a form's header cards, laid over
    # the company's form in the browser (frontend hooks/useDetailLayout.ts, Bill 2026-11-14).
    form: Optional[Dict[str, Any]] = Field(None,
        description="The person's own arrangement of each form's columns, laid over the company's. Saved from the form's design mode.")


class AgentMark(BaseModel):
    """config.agent — which of this installation's agents the login is: alice, andi or athena.

    Writer: manage.py sync_agent_logins (and core migration 0123). Reader: core/services/agent_logins.py.
    No save writes it (save.SERVER_KEPT_LEAVES)."""
    key: str = Field(description="Which of the program's agents this login is: alice, andi or athena. Set by the system.")


class ContactConfig(ConfigBase):
    """Structural data — import originals, touch preferences, merge backup, UI config."""
    original_mac: Optional[dict] = Field(None,
        description="The contact as it came from the Mac address book, kept to compare when matching.")
    phone_original: Optional[str] = Field(None,
        description="The phone number as first typed, before it was put in standard form.")
    touch: TouchConfig = Field(default_factory=TouchConfig,
        description="How a new call, email or text starts for this person.")
    backup: Optional[MergeBackup] = Field(None,
        description="The contact's values before a merge, deleted after a day. WebClerk does not fill it in.")
    deactivated_by_merge: Optional[DeactivatedByMerge] = Field(None,
        description="Why the contact is inactive: it was merged into another. WebClerk does not fill it in.")
    ui: Optional[ContactUIConfig] = Field(None,
        description="How this person has set up their screens. Saved as they work.")
    agent: Optional[AgentMark] = Field(None,
        description="Marks the login of one of the program's own agents; blank for a person. Set by the system.")

    class Config:
        extra = "forbid"


# ── .metadata (inherits MetadataBase) ──────────────────────────────

class ZeroBounceValidation(BaseModel):
    """Email validation result from ZeroBounce."""
    domain: str = Field("", description="The part of the email address after the @. WebClerk does not fill it in.")
    status: str = Field("",
        description="The checker's answer, such as valid or invalid. WebClerk does not fill it in.")
    validated: str = Field("", description="When the address was checked. WebClerk does not fill it in.")
    free_email: bool = Field(False,
        description="True when the address is from a free service such as Gmail. WebClerk does not fill it in.")
    sub_status: str = Field("",
        description="More detail on the answer, such as why the address is invalid. WebClerk does not fill it in.")
    did_you_mean: Optional[str] = Field(None,
        description="The spelling the checker suggests when the address looks mistyped. WebClerk does not fill it in.")
    smtp_provider: str = Field("",
        description="The company that handles mail for the address. WebClerk does not fill it in.")

    class Config:
        extra = "forbid"


class SearchLogEntry(BaseModel):
    dt: int = Field(0, description="When the person searched: UTC milliseconds.")
    term: str = Field("", description="The words searched for.")
    model: str = Field("", description="The kind of record searched.")
    results: int = Field(0, description="How many records were found.")

    class Config:
        extra = "forbid"


class NavigationLogEntry(BaseModel):
    dt: int = Field(0, description="When the person opened it: UTC milliseconds.")
    model: str = Field("", description="The kind of record opened.")

    class Config:
        extra = "forbid"


class ContactMetadata(MetadataBase):
    """Contact-specific metadata. Inherits all standard fields."""
    zb: Optional[ZeroBounceValidation] = Field(None,
        description="Result of an outside check that the email address works. WebClerk does not fill it in.")
    images: dict = Field(default_factory=dict, description="Older picture paths. WebClerk does not fill it in.")  # legacy image paths
    search_log: list[SearchLogEntry] = Field(default_factory=list,
        description="The person's last 200 searches, used to suggest shortcuts. Kept by the system.")
    navigation_log: list[NavigationLogEntry] = Field(default_factory=list,
        description="The last 500 kinds of record the person opened, used to suggest shortcuts. Kept by the system.")
    #: Document emails this person caused that did not go, until they send or dismiss each one
    #: (transactions/services/unsent_emails.py), and how many older ones the list no longer holds.
    unsent_emails: list[dict] = Field(default_factory=list,
        description="Document emails from this person that did not go, newest 100, each until it is sent or dismissed.")
    unsent_emails_older: int = Field(0, description="How many older unsent emails are no longer in the list.")


# ── .prefs (inherits RecordPrefsBase) ──────────────────────────────

class OrgLink(BaseModel):
    """One org relationship this contact cares about.

    Users add what matters for their context — buyer adds customer,
    purchasing adds vendor + terms. No canonical fields for every
    possible org relationship. Users control what's here.
    """
    model: str = Field(description="The kind of organization: customer, vendor, manufacturer, employee or rep.")  # org_type: customer, vendor, manufacturer, employee, rep
    id: Optional[int] = Field(None, description="Database id of the organization.")  # OrgBase FK
    company: Optional[str] = Field(None, description="The organization's name.")  # display name (denormalized for convenience)
    role: Optional[str] = Field(None, description="What the contact does at that organization.")  # contact's role at this org
    terms: Optional[str] = Field(None, description="Payment terms, if they matter here.")  # cash terms if relevant
    note: Optional[str] = Field(None, description="A note about the relationship.")  # user's note about this relationship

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
    orgs: list[OrgLink] = Field(default_factory=list,
        description="Organizations the contact deals with, each with a role, terms and note. WebClerk does not fill it in.")
    staff: Optional[StaffPrefsMixin] = Field(None,
        description="Choices for people who work here. Only the card dashboard's cards are used.")
    employee: Optional[EmployeePrefsMixin] = Field(None,
        description="Choices for an employee. WebClerk does not fill it in.")
    rep: Optional[RepPrefsMixin] = Field(None, description="Choices for a sales rep. WebClerk does not fill it in.")
    cart: Optional[CartPrefsMixin] = Field(None,
        description="Choices for a web shopper. WebClerk does not fill it in.")
    #: The language this person reads and writes: an ISO 639-1 code (en, es, ar, bn). Empty
    #: means en. A bare string saved to a translated field lands in it (Bill, 2026-09-26).
    language: Optional[str] = Field(None,
        description="Language the person reads and writes, as a two-letter code such as en or es. Blank is English.")
    #: Where email this person causes on demo data goes, instead of to the demo's contacts
    #: (Bill, 2026-12-20; common/outbound_mail.py). Only the person fills it in: the save door
    #: refuses anyone else (save_view._contact_account_denial).
    demo_email: Optional[str] = Field(None,
        description="Where emails this person causes on demo data go, instead of to the demo contacts. Only the person can set it.")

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
    action: list[dict] = Field(default_factory=list,
        description="Actions linked to the contact, each with who has it, its deadline and status.")  # [{id, action, assigned_to, dt_deadline, status}] — services/action_summary
    rep: list = Field(default_factory=list, description="Sales reps linked to the contact.")
    item: list = Field(default_factory=list, description="Items linked to the contact.")
    email: list[dict] = Field(default_factory=list,
        description="The contact's email addresses, copied from its Email records on save.")
    order: list = Field(default_factory=list, description="Orders linked to the contact.")
    phone: list[dict] = Field(default_factory=list,
        description="The contact's phone numbers, copied from its Phone records on save.")
    domain: list[dict] = Field(default_factory=list,
        description="The contact's websites and online accounts, copied from its Domain records on save.")  # [{id, ida, path, type, status}] — link_entry, rebuilt from Domain rows in Contact.save
    vendor: list = Field(default_factory=list, description="Vendors linked to the contact.")
    address: list[dict] = Field(default_factory=list,
        description="The contact's addresses, copied from its Address records on save.")
    contact: list = Field(default_factory=list, description="Other contacts linked to this one.")
    project: list = Field(default_factory=list, description="Projects linked to the contact.")
    customer: list = Field(default_factory=list, description="Customers linked to the contact.")
    document: list = Field(default_factory=list, description="Documents and files linked to the contact.")
    location: list = Field(default_factory=list, description="Locations linked to the contact.")
    manufacturer: list = Field(default_factory=list, description="Manufacturers linked to the contact.")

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
    links: ContactRefsLinks = Field(default_factory=ContactRefsLinks,
        description="Records linked to the contact, by kind: each with its id and a few facts to show.")  # type: ignore[assignment]
    tags: list[str] = Field(default_factory=list, description="Words staff add to group contacts.")
    keywords: list[str] = Field(default_factory=list,
        description="Words that find the contact in a search. The system rebuilds them after each save.")
    categories: list[str] = Field(default_factory=list,
        description="Groups the contact belongs to. WebClerk does not fill it in.")
    parents: list = Field(default_factory=list)
    depends_on: dict = Field(default_factory=dict)
    related_ids: list[int] = Field(default_factory=list)
    source: Optional[SourceRef] = Field(None, description="The record the contact was made from.")


# ── Setting defaults ──────────────────────────────────────────────

class ContactSettingDefaults(BaseModel):
    role: str = "user"
    is_active: bool = True

    class Config:
        extra = "forbid"
    status: str = ""
