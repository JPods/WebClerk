"""
seed_dd_cards — Seed the dd-card base Setting record.

One Setting, one behavior pattern. Contains:
  - cards:      per-model metric definitions (what to show)
  - dashboards: named dashboard compositions (which cards, which list)

Usage:
    ./bin/python manage.py seed_dd_cards           # create if missing
    ./bin/python manage.py seed_dd_cards --force    # overwrite existing
"""
from django.core.management.base import BaseCommand
from apps.core.models.setting import Setting


DD_CARD_CONFIG = {
    "cards": {
        # ── Transaction cards ──
        "order": {
            "label": "Orders",
            "link": "/order",
            "filters": {"is_active": True},
            "metrics": [
                {"field": "id", "agg": "count", "label": "Count"},
                {"field": "totals.total", "agg": "sum", "label": "Value", "format": "currency"},
                {"field": "totals.cost", "agg": "sum", "label": "Cost", "format": "currency"},
                {"agg": "margin_pct", "fields": ["totals.total", "totals.cost"], "label": "Margin", "format": "percent"},
            ],
            "distribution": {
                "field": "totals.margin_pc",
                "buckets": [10, 25, 40],
                "labels": ["<10%", "10-25%", "25-40%", ">40%"],
            },
        },
        "invoice": {
            "label": "Invoices",
            "link": "/invoice",
            "filters": {"is_active": True},
            "metrics": [
                {"field": "id", "agg": "count", "label": "Count"},
                {"field": "totals.total", "agg": "sum", "label": "Total", "format": "currency"},
                {"field": "totals.balance", "agg": "sum", "label": "Balance", "format": "currency"},
                {"agg": "pct", "fields": ["totals.balance", "totals.total"], "label": "Collected", "format": "percent", "invert": True},
            ],
        },
        "quote": {
            "label": "Quotes",
            "link": "/quote",
            "filters": {"is_active": True},
            "metrics": [
                {"field": "id", "agg": "count", "label": "Count"},
                {"field": "totals.total", "agg": "sum", "label": "Value", "format": "currency"},
            ],
        },
        "purchase": {
            "label": "Purchases",
            "link": "/purchase",
            "filters": {"is_active": True},
            "metrics": [
                {"field": "id", "agg": "count", "label": "Count"},
                {"field": "totals.total", "agg": "sum", "label": "Total", "format": "currency"},
            ],
        },
        "cash": {
            "label": "Cash",
            "link": "/cash",
            "filters": {"is_active": True},
            "metrics": [
                {"field": "id", "agg": "count", "label": "Count"},
                # Money only: a discount, write-off, small-balance or FX Cash is an adjustment, never
                # money received (plan 102; cash_pending.ADJUSTMENT_METHODS).
                {"field": "amount", "agg": "sum", "label": "Received", "format": "currency", "filters": {"type": "cash-in"},
                 "exclude": {"method__in": ["write-off", "small-balance", "fx-gain", "fx-loss", "discount"]}},
                {"field": "amount", "agg": "sum", "label": "Disbursed", "format": "currency", "filters": {"type": "cash-out"},
                 "exclude": {"method__in": ["write-off", "small-balance", "fx-gain", "fx-loss", "discount"]}},
            ],
        },
        "receipt": {
            "label": "Receipts",
            "link": "/receipt",
            "metrics": [
                {"field": "id", "agg": "count", "label": "Count"},
            ],
        },
        "workorder": {
            "label": "Work Orders",
            "link": "/workorder",
            "filters": {"is_active": True},
            "metrics": [
                {"field": "id", "agg": "count", "label": "Count"},
            ],
            "distribution": {
                "field": "status",
                "type": "category",
                "labels": ["open", "in-progress", "complete"],
            },
        },
        "requisition": {
            "label": "Requisitions",
            "link": "/requisition",
            "metrics": [
                {"field": "id", "agg": "count", "label": "Count"},
            ],
        },
        # ── Org cards ──
        "contact": {
            "label": "Contacts",
            "link": "/contact",
            "server_action": "get_contact_health",
            "metrics": [],
        },
        "customer": {
            "label": "Customers",
            "link": "/customer",
            "server_action": "get_customer_summary",
            "metrics": [],
        },
        "vendor": {
            "label": "Vendors",
            "link": "/vendor",
            "server_action": "get_vendor_summary",
            "metrics": [],
        },
        "manufacturer": {
            "label": "Manufacturers",
            "link": "/manufacturer",
            "metrics": [
                {"field": "id", "agg": "count", "label": "Count"},
            ],
        },
        "rep": {
            "label": "Reps",
            "link": "/rep",
            "server_action": "get_rep_summary",
            "metrics": [],
        },
        "employee": {
            "label": "Employees",
            "link": "/employee",
            "metrics": [
                {"field": "id", "agg": "count", "label": "Count"},
            ],
        },
        # ── Product cards ──
        "item": {
            "label": "Items",
            "link": "/item",
            "server_action": "get_item_summary",
            "metrics": [],
        },
        "catalog": {
            "label": "Catalogs",
            "link": "/catalog",
            "metrics": [
                {"field": "id", "agg": "count", "label": "Count"},
            ],
        },
        "warehouse": {
            "label": "Warehouses",
            "link": "/warehouse",
            "metrics": [
                {"field": "id", "agg": "count", "label": "Count"},
            ],
        },
        "serial": {
            "label": "Serials",
            "link": "/serial",
            "metrics": [
                {"field": "id", "agg": "count", "label": "Count"},
            ],
        },
        "specification": {
            "label": "Specifications",
            "link": "/specification",
            "metrics": [
                {"field": "id", "agg": "count", "label": "Count"},
            ],
        },
        "bill_of_material": {
            "label": "BOM",
            "link": "/bill_of_material",
            "metrics": [
                {"field": "id", "agg": "count", "label": "Count"},
            ],
        },
        "variant": {
            "label": "Variants",
            "link": "/variant",
            "metrics": [
                {"field": "id", "agg": "count", "label": "Count"},
            ],
        },
        # ── Action cards ──
        "action": {
            "label": "Actions",
            "link": "/action",
            "server_action": "get_action_summary",
            "metrics": [],
        },
        # ── Administration cards ──
        "document": {
            "label": "Documents",
            "link": "/document",
            "metrics": [
                {"field": "id", "agg": "count", "label": "Count"},
            ],
            "distribution": {
                "field": "status",
                "type": "category",
                "labels": ["draft", "active", "archived"],
            },
        },
        "gl_journal": {
            "label": "GL Journal",
            "link": "/gl_journal",
            "metrics": [
                {"field": "id", "agg": "count", "label": "Entries"},
                {"field": "debit", "agg": "sum", "label": "Debits", "format": "currency"},
                {"field": "credit", "agg": "sum", "label": "Credits", "format": "currency"},
            ],
        },
        "ledger": {
            "label": "Ledger",
            "link": "/ledger",
            "metrics": [
                {"field": "id", "agg": "count", "label": "Count"},
                {"field": "value_original", "agg": "sum", "label": "Original", "format": "currency"},
                {"field": "value_available", "agg": "sum", "label": "Available", "format": "currency"},
            ],
        },
        "connection": {
            "label": "Sync Connections",
            "link": "/connection",
            "metrics": [
                {"field": "id", "agg": "count", "label": "Count"},
            ],
            "distribution": {
                "field": "status",
                "type": "category",
                "labels": ["active", "pending", "error", "disabled"],
            },
        },
        "campaign": {
            "label": "Campaigns",
            "link": "/campaign",
            "metrics": [
                {"field": "id", "agg": "count", "label": "Count"},
                {"field": "tally.customers", "agg": "sum", "label": "customers"},
                {"field": "tally.value_invoices", "agg": "sum", "label": "value_invoices", "format": "currency"},
            ],
        },
        "audit": {
            "label": "Audit",
            "link": "/audit",
            "metrics": [
                {"field": "id", "agg": "count", "label": "Count"},
            ],
        },
        "report": {
            "label": "Reports",
            "link": "/report",
            "metrics": [
                {"field": "id", "agg": "count", "label": "Count"},
            ],
        },
        "pending": {
            "label": "Pending",
            "link": "/pending",
            "server_action": "get_pending_summary",
            "metrics": [],
        },
        "setting": {
            "label": "Settings",
            "link": "/setting",
            "metrics": [
                {"field": "id", "agg": "count", "label": "Count"},
            ],
        },
        "dbsr_health": {
            "label": "DB Health",
            "link": "/databrowser?model=setting&view=dbsr_review",
            "server_action": "get_dbsr_health",
            "metrics": [],
            "model_list": [
                "setting", "report", "gl_account", "tax_jurisdiction",
                "term", "currency", "document", "connection",
            ],
        },
        # Bill, 2026-10-16: emails with no contact, for admins to assign by hand.
        "email": {
            "label": "Unassigned Emails",
            "link": "/databrowser?model=email&contact__isnull=true",
            "server_action": "get_email_health",
            "metrics": [],
        },
        "project": {
            "label": "Projects",
            "link": "/project",
            "filters": {"is_active": True},
            "metrics": [
                {"field": "id", "agg": "count", "label": "Count"},
            ],
        },
    },
    "dashboards": {
        "sales": {
            "label": "Sales & Service",
            "route": "/dashboard",
            "rows": [
                ["order", "invoice", "quote", "customer", "contact", "cash", "rep"],
            ],
            "default_model": "action",
            "quick_adds": [
                {"label": "+ Order", "to": "/order?action=new", "accent": "blue"},
                {"label": "+ Quote", "to": "/quote?action=new", "accent": "indigo"},
                {"label": "+ Purchase", "to": "/purchase?action=new", "accent": "emerald"},
                {"label": "+ Customer", "to": "/customer?action=new", "accent": "amber"},
                {"label": "+ Contact", "to": "/contact?action=new", "accent": "purple"},
            ],
        },
        "products": {
            "label": "Products",
            "route": "/products",
            "rows": [
                ["item", "catalog", "warehouse", "purchase", "workorder"],
                ["serial", "specification", "bill_of_material"],
            ],
            "default_model": "action",
        },
        "transactions": {
            "label": "Transactions",
            "route": "/transactions",
            "rows": [
                ["order", "invoice", "purchase", "cash"],
                ["quote", "receipt", "workorder", "requisition"],
            ],
            "default_model": "action",
        },
        "orgs": {
            "label": "Organizations",
            "route": "/orgs",
            "rows": [
                ["customer", "vendor", "manufacturer", "rep", "employee"],
            ],
            "default_model": "action",
        },
        "operations": {
            "label": "Administration",
            "route": "/administration",
            "rows": [
                ["document", "gl_journal", "connection", "campaign"],
                ["audit", "report", "pending", "dbsr_health"],
                ["email"],
            ],
            "default_model": "action",
        },
        "alice": {
            "label": "Alice",
            "route": "/alice-dashboard",
            "rows": [
                ["action", "setting"],
            ],
            "default_model": "action",
        },
    },
}


class Command(BaseCommand):
    help = "Seed the dd-card base Setting — one record, all card + dashboard configs"

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true", help="Overwrite existing")

    def handle(self, *args, **options):
        force = options.get("force", False)

        existing = Setting.objects.filter(purpose="wc:dd_card", name="dd_card:base").first()

        if existing and not force:
            self.stdout.write(self.style.WARNING(
                f"dd_card:base already exists (id={existing.id}). Use --force to overwrite."
            ))
            return

        dd_expl = "Dashboard card and dashboard definitions. Cards are reusable visual widgets; dashboards arrange cards into named layouts."

        if existing:
            existing.config = DD_CARD_CONFIG
            existing.explanation = dd_expl
            existing.save()
            self.stdout.write(self.style.SUCCESS(
                f"Updated dd_card:base (id={existing.id}) — "
                f"{len(DD_CARD_CONFIG['cards'])} cards, "
                f"{len(DD_CARD_CONFIG['dashboards'])} dashboards"
            ))
        else:
            obj = Setting.authorized_create(
                name="dd_card:base",
                purpose="wc:dd_card",
                config=DD_CARD_CONFIG,
                explanation=dd_expl,
            )
            self.stdout.write(self.style.SUCCESS(
                f"Created dd_card:base (id={obj.id}) — "
                f"{len(DD_CARD_CONFIG['cards'])} cards, "
                f"{len(DD_CARD_CONFIG['dashboards'])} dashboards"
            ))
