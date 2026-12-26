"""Demo bundle definition — the one place that says what a WebClerk sample dataset contains.

Used by:
  pack_demo_bundle --all          export every row of these models from the current DB
  load_demo_data --preserve-ids   load into an EMPTY database keeping original primary keys

Keeping original PKs means every FK column, refs.links id, and line `item.item_id`
stays valid without remapping. Use the uuid-remap loader path for non-empty databases.

Two lists (BUNDLE_MODEL_LISTS, `pack_demo_bundle --all --models <name>`):
  demo         the sample company WebClerk ships, with its stock layers and their movements, the count
               work order that opened its stock, and the journal of what was applied (Pending)
  operations   the same, and what a company that builds and maintains things keeps: projects,
               actions, receipts, serial units

The ledger is an echo of its documents, so no bundle carries it: the loader makes it again from the
invoices, receipts and cash it loaded.

Balances are recomputed from what was applied: a paid invoice loaded without its cash application
reads open at its first recalculation, and a shipped one without its movements posts no cost of
goods. So both lists carry the settled Pendings of stock and cash, and the shortages.
A Pending still waiting to be applied is work, not history: packing stops, and a file that holds
one is refused (belongs_in_a_bundle).

Never exported: superusers/staff, credentials, runtime logs, bank statements, connections, bundles,
and every other Pending. Projects and actions are left out of the demo list because a working
database's own are internal.
"""
from __future__ import annotations

import hashlib
import re
from decimal import Decimal
from datetime import datetime, date

# Dependency order: parents before children.
DEMO_BUNDLE_MODELS = [
    "core.Contact",
    "communications.Email",
    "communications.Phone",
    "communications.Address",
    "communications.Domain",
    "orgs.OrgBase",
    "accounts.Currency",
    "accounts.Term",
    "accounts.GlAccount",
    "products.Warehouse",
    "products.Item",
    "products.Catalog",
    "products.BillOfMaterial",
    "products.InventoryLayer",
    "products.InventoryMovement",
    "transactions.Quote",
    "transactions.QuoteLine",
    "transactions.Order",
    "transactions.OrderLine",
    "transactions.Invoice",
    "transactions.InvoiceLine",
    "transactions.Purchase",
    "transactions.PurchaseLine",
    "transactions.WorkOrder",
    "transactions.WorkOrderLine",
    "transactions.Cash",
    "accounts.GlJournal",
    "communications.Touch",
    "docs.Tag",
    "core.Report",
    "sync.Connection",           # carrier connection templates only, never credentials
    "core.Pending",              # last: it names its item, cash and document by number
]

# Added to the demo list, each group after the model named: parents before children.
_OPERATIONS_AFTER = {
    "products.InventoryMovement": ["products.Serial"],
    "transactions.PurchaseLine": [
        "transactions.Receipt", "transactions.ReceiptLine",
        "transactions.Project", "core.Action",
    ],
}
OPERATIONS_BUNDLE_MODELS = [
    label for demo in DEMO_BUNDLE_MODELS for label in (demo, *_OPERATIONS_AFTER.get(demo, ()))]

#: What `pack_demo_bundle --all --models` may be asked for.
BUNDLE_MODEL_LISTS = {"demo": DEMO_BUNDLE_MODELS, "operations": OPERATIONS_BUNDLE_MODELS}

# Loaded with the bundle but system infrastructure (like Settings): never tagged or removed as demo data.
INFRASTRUCTURE_MODELS = {"core.Report", "accounts.Currency", "accounts.Term", "accounts.GlAccount", "sync.Connection"}


def tag_column(Model) -> str:
    """The JSON column whose demo_source names the bundle a row came from: refs, or config on the
    one model without refs (Pending)."""
    return 'refs' if any(f.attname == 'refs' for f in Model._meta.concrete_fields) else 'config'


def demo_tables_children_first() -> list[tuple[str, str]]:
    """(DB table, tag column) of the models any bundle may load, children before parents (for
    removal, which takes only rows tagged with the bundle's source)."""
    from django.apps import apps
    return [(apps.get_model(label)._meta.db_table, tag_column(apps.get_model(label)))
            for label in reversed(OPERATIONS_BUNDLE_MODELS) if label not in INFRASTRUCTURE_MODELS]


# Columns that point at a contact; references to excluded (privileged) contacts become 0/None.
CONTACT_REF_COLUMNS = {"contact_id", "user_id", "created_by_id", "owner_id"}

# What a bundle carries where a contact's password was: Django reads it as "no password".
NO_PASSWORD = "!"


def privileged_contact_ids():
    from apps.core.models import Contact
    return set(Contact.objects.filter(is_superuser=True).values_list("pk", flat=True)) | \
        set(Contact.objects.filter(is_staff=True).values_list("pk", flat=True))


def serialize_value(val):
    if isinstance(val, Decimal):
        return str(val)
    if isinstance(val, (datetime, date)):
        return val.isoformat()
    if isinstance(val, (bytes, memoryview)):
        return None
    return val


def serialize_row(obj) -> dict:
    return {f.attname: serialize_value(getattr(obj, f.attname, None)) for f in obj._meta.concrete_fields}


# Contact JSON keys that carry pre-anonymization identity, validation results, or activity history.
CONTACT_HISTORY_KEYS = {
    "config": ("original_mac", "phone_original"),
    "metadata": ("email_history", "email2", "phone", "company", "import_data", "audit_trail",
                 "history", "search_log", "navigation_log", "zb", "databrowser", "unsent_emails", "unsent_emails_older"),
}

# Email domains allowed to appear verbatim in a public bundle.
_ALLOWED_EMAIL_DOMAIN = re.compile(r"(\.fake|\.test|\.invalid|\.local|example\.(com|org|net))$", re.I)
_EMAIL = re.compile(r"([A-Za-z0-9._%+-]+)@([A-Za-z0-9-]+)((?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})")


def _fake_email(match: re.Match) -> str:
    local, first_label, rest = match.group(1), match.group(2), match.group(3)
    domain = f"{first_label}{rest}"
    if _ALLOWED_EMAIL_DOMAIN.search(domain):
        return match.group(0)
    digest = hashlib.sha1(match.group(0).lower().encode()).hexdigest()[:8]
    return f"user{digest}@{first_label.lower()}.fake"


_PHONE = re.compile(r"(\(?\b)(\d{3})(\)?[-. ])(\d{3})([-. ])(\d{4})\b")


def _fake_phone(match: re.Match) -> str:
    if match.group(4) == "555":
        return match.group(0)
    digest = int(hashlib.sha1(match.group(0).encode()).hexdigest(), 16)
    return f"{match.group(1)}{match.group(2)}{match.group(3)}555{match.group(5)}01{digest % 100:02d}"


_E164_US = re.compile(r"\+1(\d{3})(\d{3})(\d{4})\b")
_BARE_10 = re.compile(r"\b1?(\d{3})(\d{3})(\d{4})\b")
# Bare 10-digit strings are phone numbers only under these keys (elsewhere they may be epoch seconds).
_PHONE_KEYS = re.compile(r"phone|mobile|fax|e164|keywords|search", re.I)


def _fake_digits(match: re.Match, prefix: str) -> str:
    if match.group(2) == "555":
        return match.group(0)
    digest = int(hashlib.sha1(match.group(0).encode()).hexdigest(), 16)
    return f"{prefix}{match.group(1)}55501{digest % 100:02d}"


def scrub_emails(value, _phone_context: bool = False):
    """Replace emails on non-allowed domains with stable .fake addresses and
    phone numbers outside the 555 range with stable 555-01xx numbers."""
    if isinstance(value, str):
        value = _EMAIL.sub(_fake_email, value)
        value = _PHONE.sub(_fake_phone, value)
        value = _E164_US.sub(lambda m: _fake_digits(m, "+1"), value)
        if _phone_context:
            value = _BARE_10.sub(lambda m: _fake_digits(m, ""), value)
        return value
    if isinstance(value, list):
        return [scrub_emails(v, _phone_context) for v in value]
    if isinstance(value, dict):
        return {k: scrub_emails(v, _phone_context or bool(_PHONE_KEYS.search(str(k)))) for k, v in value.items()}
    return value


def strip_contact_history(config: dict | None, metadata: dict | None, prefs: dict | None):
    """Return (config, metadata, prefs) without identity history. Shared by export and DB scrub."""
    config = dict(config or {})
    metadata = dict(metadata or {})
    prefs = dict(prefs or {})
    for key in CONTACT_HISTORY_KEYS["config"]:
        config.pop(key, None)
    for key in CONTACT_HISTORY_KEYS["metadata"]:
        metadata.pop(key, None)
    if isinstance(metadata.get("myCarryOn"), dict):
        metadata["myCarryOn"] = {k: v for k, v in metadata["myCarryOn"].items() if k != "token"}
    prefs["userdefined"] = {}
    prefs.pop("demo_email", None)          # a tester's own address, here only
    return config, metadata, prefs


def sanitize_contact(row: dict) -> dict:
    """Strip authority, credentials and identity history. No contact ships with a password: a bundle is
    public, so one login's hash in it is that login on every installation that loads it (D3-06). A
    person is given one by add_owner (typed at the shell, or its --link) or an invitation."""
    row["password"] = NO_PASSWORD
    row["is_superuser"] = False
    row["is_staff"] = False
    row["last_login"] = None
    row["config"], row["metadata"], row["prefs"] = strip_contact_history(
        row.get("config"), row.get("metadata"), row.get("prefs"))
    return row


def sanitize_setting(setting: dict) -> dict:
    """Remove company-identifying and cash-account details from Settings in a public bundle."""
    purpose = setting.get("purpose")
    config = setting.get("config") or {}
    if purpose == "wc:cash_gateway":
        for i, gw in enumerate(config.get("gateway") or []):
            if isinstance(gw, dict):
                gw["name"] = f"account_{i + 1}"
                gw["account"] = f"Demo account {i + 1}"
    if purpose == "wc:company_profile":
        # The role map points into a chart; it travels with the chart (the gls bundle, or
        # chart.install from apps/accounts/charts/), never ahead of it (Bill, 2026-10-30).
        config.pop("gl_defaults", None)
        primary = config.get("primary_org")
        if isinstance(primary, dict):
            primary.pop("wc2defaults", None)
        # Bundles are public. Keep city/state/zip (tax origin, shipping origin);
        # drop the tax id, phone, and street lines.
        company = config.get("company")
        if isinstance(company, dict):
            company["tax_id"] = ""
            company["registration_number"] = ""
            company["phone"] = ""
            company["fax"] = ""
            for aspect in ("addresses", "phones", "emails"):      # its own bill-to / ship-to blocks
                company.pop(aspect, None)
            address = company.get("address")
            if isinstance(address, dict):
                address["street1"] = ""
                address["street2"] = ""
                company["address_full"] = ", ".join(
                    p for p in (address.get("city"), f'{address.get("state", "")} {address.get("zip", "")}'.strip()) if p)
    setting["config"] = scrub_emails(config)
    return setting


class _LeftOut:
    """The people a bundle leaves out, as a row may name them: by id, by email, by name."""

    def __init__(self, contact_ids: set):
        from apps.core.models import Contact
        self.ids, self.names = set(contact_ids), set()
        for email, attention, first, last in Contact.objects.filter(pk__in=self.ids).values_list(
                'email', 'attention', 'name_first', 'name_last'):
            full = ' '.join(part for part in (first, last) if part)
            self.names |= {str(name).strip().lower() for name in (email, attention, full) if name}

    def is_one(self, person) -> bool:
        if not isinstance(person, dict):
            return str(person or '').strip().lower() in self.names
        return person.get('id') in self.ids or any(
            str(person.get(key) or '').strip().lower() in self.names for key in ('email', 'attention'))

    def comments(self, comments):
        """The comments with what was said kept, and the system named where one of them wrote it."""
        if not isinstance(comments, dict):
            return comments
        return {channel: [{**e, 'user': 'system', 'user_id': None}
                          if isinstance(e, dict) and e.get('user_id') in self.ids else e for e in entries]
                if isinstance(entries, list) else entries for channel, entries in comments.items()}


def belongs_in_a_bundle(purpose, dt_processed, changes) -> bool:
    """Whether a Pending is history a bundle carries. False: another kind of work, none of the
    bundle's. ValueError: stock or cash still waiting to be applied, which would be applied again,
    or never, where it is loaded."""
    from apps.core.models.pending import CASH_PURPOSES, DEFICIT_PURPOSE, INVENTORY_PURPOSES
    if purpose == DEFICIT_PURPOSE:
        return True             # open: the shelf is short by it. Filled: its receipt's journal reads it
    if purpose not in (*INVENTORY_PURPOSES, *CASH_PURPOSES):
        return False
    if dt_processed:
        return True
    if isinstance(changes, dict) and changes.get('state') in ('void', 'canceled'):
        return False
    raise ValueError(f'{purpose} is not applied yet')


def _export_pendings(left_out: _LeftOut) -> list[dict]:
    from apps.core.models import Pending
    rows, waiting = [], []
    for obj in Pending.objects.order_by('pk'):
        try:
            if not belongs_in_a_bundle(obj.purpose, obj.dt_processed, obj.changes):
                continue
        except ValueError as e:
            waiting.append(f'{obj.pk} ({e})')
            continue
        row = serialize_row(obj)
        if isinstance(row['changes'], dict) and row['changes'].get('acted_by') in left_out.ids:
            row['changes'] = {**row['changes'], 'acted_by': None}
        row['comments'] = left_out.comments(row['comments'])
        rows.append(row)
    if waiting:
        raise ValueError(f"core.Pending: {len(waiting)} waiting to be applied; apply or cancel them, then pack: "
                         f"{', '.join(waiting[:10])}")
    return rows


def export_rows(label: str, excluded_contacts: set) -> list[dict]:
    from django.apps import apps
    Model = apps.get_model(label)
    nullable = {f.attname: f.null for f in Model._meta.concrete_fields}
    rows = []
    missing = Model.objects.filter(uuid__isnull=True).count()
    if missing:
        raise ValueError(f"{label}: {missing} rows have no uuid — every bundled record must be uuid-addressable")
    left_out = _LeftOut(excluded_contacts)
    if label == "core.Pending":
        return [scrub_emails(row) for row in _export_pendings(left_out)]
    for obj in Model.objects.all().order_by("pk"):
        row = serialize_row(obj)
        if "comments" in row:
            row["comments"] = left_out.comments(row["comments"])
        if label == "core.Action":
            row["assigned_to"] = [p for p in row["assigned_to"] or [] if not left_out.is_one(p)]
            row["created_by"] = row["updated_by"] = None
        if label == "sync.Connection":
            # Only carrier templates ship in the demo, and never with credentials.
            if not (row.get("ida") or "").startswith("conn-carrier-"):
                continue
            # Keys live in encryption, which never leaves a server.
            row.pop("encryption", None)
        if label == "core.Contact":
            if obj.pk in excluded_contacts:
                continue
            rows.append(sanitize_contact(row))
            continue
        # Contact detail rows belonging to excluded contacts are not exported.
        if label.startswith("communications.") and label != "communications.Touch":
            if row.get("contact_id") in excluded_contacts:
                continue
        for col in CONTACT_REF_COLUMNS & row.keys():
            if row[col] in excluded_contacts:
                row[col] = None if nullable.get(col) else 0
        rows.append(row)
    return [scrub_emails(r) for r in rows]
