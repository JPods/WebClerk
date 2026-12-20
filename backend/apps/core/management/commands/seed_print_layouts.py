"""Seed config.form PrintLayout JSON on Report records.

Writes the PrintLayout sections array into each Report's config.form,
which the new panel-based designer reads and the UniversalPrint renderer
uses for print output.

Usage: ./manage.py seed_print_layouts
       ./manage.py seed_print_layouts --dry-run
       ./manage.py seed_print_layouts --force   (overwrite existing config.form)
"""
from django.core.management.base import BaseCommand
from apps.core.models import Report


# ── Shared building blocks ──────────────────────────────────────────

COMPANY_HEADER = {"type": "company_header", "logo": True, "show_address": True, "show_contact": True}
COMPANY_HEADER_COMPACT = {"type": "company_header", "logo": True, "show_address": False, "show_contact": False}
COMMENTS = {"type": "comments", "source": "comments.public", "label": "Comments"}
CONDITIONS = {"type": "conditions", "source": "conditions_description"}


def sell_addresses(info_title, info_label):
    return {"type": "address_blocks", "columns": [
        {"title": "Bill To", "fields": [
            {"field": "attention", "label": "Attn"},
            {"field": "company", "label": "Company"},
            {"field": "addresses.bill_to.full_address", "label": "Address"},
        ]},
        {"title": "Ship To", "fields": [
            {"field": "addresses.ship_to.company", "label": "Company"},
            {"field": "addresses.ship_to.attention", "label": "Attn"},
            {"field": "addresses.ship_to.full_address", "label": "Address"},
        ]},
        {"title": info_title, "fields": [
            {"field": "ida", "label": f"{info_label} #"},
            {"field": "status", "label": "Status"},
            {"field": "dt_created", "label": "Date", "format": "date"},
            {"field": "terms", "label": "Terms"},
            {"field": "price_level", "label": "Price Level"},
        ]},
    ]}


def sell_lines(qty_field="quantity.active", qty_label="Qty"):
    return {"type": "line_items", "show_footer_totals": True, "columns": [
        {"field": "item.ida_item", "label": "Item #", "align": "left", "width": "15%"},
        {"field": "item.description", "label": "Description", "align": "left", "width": "35%"},
        {"field": qty_field, "label": qty_label, "align": "right", "format": "number"},
        {"field": "price.unit", "label": "Unit Price", "align": "right", "format": "currency"},
        {"field": "totals.amount", "label": "amount", "align": "right", "format": "currency"},
    ]}


def cost_lines(qty_field="quantity.staged", qty_label="Qty"):
    return {"type": "line_items", "show_footer_totals": True, "columns": [
        {"field": "item.ida_item", "label": "Item #", "align": "left", "width": "15%"},
        {"field": "item.description", "label": "Description", "align": "left", "width": "35%"},
        {"field": qty_field, "label": qty_label, "align": "right", "format": "number"},
        {"field": "cost.unit", "label": "Unit Cost", "align": "right", "format": "currency"},
        {"field": "totals.cost", "label": "cost", "align": "right", "format": "currency"},
    ]}


STANDARD_TOTALS = {"type": "totals", "left_text": "Thank you for your business.", "rows": [
    {"field": "totals.amount", "label": "Subtotal", "format": "currency"},
    {"field": "totals.tax", "label": "Tax", "format": "currency"},
    {"field": "totals.shipping", "label": "Shipping", "format": "currency"},
    {"field": "totals.total", "label": "Total", "format": "currency", "bold": True},
]}


# ── Layouts keyed by Report id ─────────────────────────────────────

REPORT_LAYOUTS = {

    # --- ORDER ---

    411: {  # Order Confirmation
        "model": "order", "title": "Order Confirmation", "paper": "letter",
        "sections": [
            COMPANY_HEADER,
            sell_addresses("Order Info", "Order"),
            COMMENTS,
            sell_lines("quantity.staged", "Qty Ordered"),
            STANDARD_TOTALS,
            CONDITIONS,
            {"type": "footer", "fields": [
                {"field": "ida", "label": "Order #"},
                {"field": "customer", "label": "Customer #"},
            ]},
        ],
    },

    412: {  # Pick Ticket — no prices, has bin location
        "model": "order", "title": "Pick Ticket", "paper": "letter",
        "sections": [
            COMPANY_HEADER_COMPACT,
            {"type": "meta_row", "fields": [
                {"field": "ida", "label": "Order #"},
                {"field": "company", "label": "Customer"},
                {"field": "dt_created", "label": "Date", "format": "date"},
                {"field": "status", "label": "Status"},
            ]},
            {"type": "address_blocks", "columns": [
                {"title": "Ship To", "fields": [
                    {"field": "addresses.ship_to.company", "label": "Company"},
                    {"field": "addresses.ship_to.attention", "label": "Attn"},
                    {"field": "addresses.ship_to.full_address", "label": "Address"},
                ]},
            ]},
            {"type": "line_items", "show_footer_totals": False, "columns": [
                {"field": "item.ida_item", "label": "Item #", "align": "left", "width": "20%"},
                {"field": "item.description", "label": "Description", "align": "left", "width": "35%"},
                {"field": "quantity.remaining", "label": "Qty", "align": "right", "format": "number"},
                {"field": "physical.weight", "label": "Weight", "align": "right", "format": "number"},
            ]},
            {"type": "footer", "fields": [
                {"field": "ida", "label": "Order #"},
            ]},
        ],
    },

    413: {  # Packing Slip — no prices
        "model": "order", "title": "Packing Slip", "paper": "letter",
        "sections": [
            COMPANY_HEADER,
            {"type": "address_blocks", "columns": [
                {"title": "Ship To", "fields": [
                    {"field": "addresses.ship_to.company", "label": "Company"},
                    {"field": "addresses.ship_to.attention", "label": "Attn"},
                    {"field": "addresses.ship_to.full_address", "label": "Address"},
                ]},
                {"title": "Order Info", "fields": [
                    {"field": "ida", "label": "Order #"},
                    {"field": "dt_created", "label": "Date", "format": "date"},
                    {"field": "ship_via", "label": "Ship Via"},
                ]},
            ]},
            {"type": "line_items", "show_footer_totals": False, "columns": [
                {"field": "item.ida_item", "label": "Item #", "align": "left", "width": "20%"},
                {"field": "item.description", "label": "Description", "align": "left", "width": "50%"},
                {"field": "quantity.packed", "label": "Qty Shipped", "align": "right", "format": "number"},
            ]},
            {"type": "footer", "fields": [
                {"field": "ida", "label": "Order #"},
                {"field": "customer", "label": "Customer #"},
            ]},
        ],
    },

    # --- INVOICE ---

    407: {  # Invoice
        "model": "invoice", "title": "Invoice", "paper": "letter",
        "sections": [
            COMPANY_HEADER,
            sell_addresses("Invoice Info", "Invoice"),
            COMMENTS,
            sell_lines(),
            {"type": "totals", "left_text": "Thank you for your business.", "rows": [
                {"field": "totals.amount", "label": "Subtotal", "format": "currency"},
                {"field": "totals.tax", "label": "Tax", "format": "currency"},
                {"field": "totals.shipping", "label": "Shipping", "format": "currency"},
                {"field": "totals.total", "label": "Total", "format": "currency", "bold": True},
                {"field": "totals.balance", "label": "Balance Due", "format": "currency", "bold": True},
            ]},
            CONDITIONS,
            {"type": "footer", "fields": [
                {"field": "ida", "label": "Invoice #"},
                {"field": "customer", "label": "Customer #"},
            ]},
        ],
    },

    408: {  # Credit Memo
        "model": "invoice", "title": "Credit Memo", "paper": "letter",
        "sections": [
            COMPANY_HEADER,
            {"type": "address_blocks", "columns": [
                {"title": "Bill To", "fields": [
                    {"field": "attention", "label": "Attn"},
                    {"field": "company", "label": "Company"},
                    {"field": "addresses.bill_to.full_address", "label": "Address"},
                ]},
                {"title": "Credit Memo Info", "fields": [
                    {"field": "ida", "label": "Credit Memo #"},
                    {"field": "status", "label": "Status"},
                    {"field": "dt_created", "label": "Date", "format": "date"},
                ]},
            ]},
            {"type": "comments", "source": "comments.public", "label": "Reason"},
            sell_lines(),
            {"type": "totals", "rows": [
                {"field": "totals.amount", "label": "Subtotal", "format": "currency"},
                {"field": "totals.tax", "label": "Tax", "format": "currency"},
                {"field": "totals.total", "label": "Credit Total", "format": "currency", "bold": True},
            ]},
            {"type": "footer", "fields": [
                {"field": "ida", "label": "Credit Memo #"},
                {"field": "customer", "label": "Customer #"},
            ]},
        ],
    },

    # --- QUOTE ---

    416: {  # Quote
        "model": "quote", "title": "Quote", "paper": "letter",
        "sections": [
            COMPANY_HEADER,
            {"type": "address_blocks", "columns": [
                {"title": "Prepared For", "fields": [
                    {"field": "attention", "label": "Attn"},
                    {"field": "company", "label": "Company"},
                    {"field": "addresses.bill_to.full_address", "label": "Address"},
                ]},
                {"title": "Quote Info", "fields": [
                    {"field": "ida", "label": "Quote #"},
                    {"field": "status", "label": "Status"},
                    {"field": "dt_created", "label": "Date", "format": "date"},
                    {"field": "terms", "label": "Terms"},
                ]},
            ]},
            COMMENTS,
            sell_lines("quantity.staged", "Qty"),
            STANDARD_TOTALS,
            CONDITIONS,
            {"type": "signature", "preamble": "Accepted and agreed:", "blocks": [
                {"label": "Customer Signature", "lines": ["Signature", "Printed Name", "Date"]},
            ]},
            {"type": "footer", "fields": [
                {"field": "ida", "label": "Quote #"},
            ]},
        ],
    },

    # --- PURCHASE ---

    414: {  # Purchase Order
        "model": "purchase", "title": "Purchase Order", "paper": "letter",
        "sections": [
            COMPANY_HEADER,
            {"type": "address_blocks", "columns": [
                {"title": "Vendor", "fields": [
                    {"field": "attention", "label": "Attn"},
                    {"field": "company", "label": "Company"},
                    {"field": "addresses.vendor.full_address", "label": "Address"},
                ]},
                {"title": "Ship To", "fields": [
                    {"field": "addresses.ship_to.company", "label": "Company"},
                    {"field": "addresses.ship_to.attention", "label": "Attn"},
                    {"field": "addresses.ship_to.full_address", "label": "Address"},
                ]},
                {"title": "PO Info", "fields": [
                    {"field": "ida", "label": "PO #"},
                    {"field": "status", "label": "Status"},
                    {"field": "dt_created", "label": "Date", "format": "date"},
                    {"field": "terms", "label": "Terms"},
                    {"field": "ship_via", "label": "Ship Via"},
                ]},
            ]},
            COMMENTS,
            cost_lines(),
            {"type": "totals", "rows": [
                {"field": "totals.amount", "label": "Subtotal", "format": "currency"},
                {"field": "totals.total", "label": "Total", "format": "currency", "bold": True},
            ]},
            CONDITIONS,
            {"type": "footer", "fields": [
                {"field": "ida", "label": "PO #"},
            ]},
        ],
    },

    415: {  # Receiving Report
        "model": "purchase", "title": "Receiving Report", "paper": "letter",
        "sections": [
            COMPANY_HEADER_COMPACT,
            {"type": "meta_row", "fields": [
                {"field": "ida", "label": "PO #"},
                {"field": "company", "label": "Vendor"},
                {"field": "dt_created", "label": "PO Date", "format": "date"},
                {"field": "status", "label": "Status"},
            ]},
            {"type": "line_items", "show_footer_totals": False, "columns": [
                {"field": "item.ida_item", "label": "Item #", "align": "left", "width": "20%"},
                {"field": "item.description", "label": "Description", "align": "left", "width": "35%"},
                {"field": "quantity.staged", "label": "Ordered", "align": "right", "format": "number"},
                {"field": "quantity.active", "label": "Received", "align": "right", "format": "number"},
                {"field": "cost.unit", "label": "Unit Cost", "align": "right", "format": "currency"},
            ]},
            {"type": "footer", "fields": [
                {"field": "ida", "label": "PO #"},
            ]},
        ],
    },

    # --- CASH ---

    419: {  # Cash Receipt
        "model": "cash", "title": "Payment Receipt", "paper": "letter",
        "sections": [
            COMPANY_HEADER,
            {"type": "address_blocks", "columns": [
                {"title": "Received From", "fields": [
                    {"field": "company.attention", "label": "Attn"},
                    {"field": "company", "label": "Company"},
                    {"field": "company.full_address", "label": "Address"},
                ]},
                {"title": "Payment Info", "fields": [
                    {"field": "ida", "label": "Receipt #"},
                    {"field": "dt_created", "label": "Date", "format": "date"},
                    {"field": "method", "label": "Method"},
                    {"field": "reference_number", "label": "Reference"},
                ]},
            ]},
            {"type": "detail_fields", "fields": [
                {"field": "amount", "label": "Amount Received", "format": "currency"},
            ]},
            {"type": "totals", "left_text": "Thank you for your payment.", "rows": [
                {"field": "amount", "label": "Total Received", "format": "currency", "bold": True},
            ]},
            {"type": "footer", "fields": [
                {"field": "ida", "label": "Receipt #"},
                {"field": "customer", "label": "Customer #"},
            ]},
        ],
    },

    # --- CUSTOMER ---

    409: {  # Statement: statement.* and its table are what aged_receivables.customer_statement serves
        "model": "customer", "title": "Statement", "paper": "letter",
        "sections": [
            COMPANY_HEADER,
            {"type": "address_blocks", "columns": [
                {"title": "Account", "fields": [
                    {"field": "attention", "label": "Attn"},
                    {"field": "company", "label": "Company"},
                    {"field": "address_full", "label": "Address"},
                ]},
                {"title": "Statement Info", "fields": [
                    {"field": "ida", "label": "Account #"},
                    {"field": "statement.balance_due", "label": "Balance Due", "format": "currency"},
                    {"field": "terms", "label": "Terms"},
                ]},
            ]},
            {"type": "data_table", "grand_totals": True, "columns": [
                {"field": "type", "label": "Type", "align": "left", "width": "20%"},
                {"field": "number", "label": "Number", "align": "left", "width": "14%"},
                {"field": "date", "label": "Date", "align": "left", "format": "date", "width": "12%"},
                {"field": "due", "label": "Due", "align": "left", "format": "date", "width": "12%"},
                {"field": "original", "label": "Amount", "align": "right", "format": "currency"},
                {"field": "balance", "label": "Balance", "align": "right", "format": "currency"},
            ]},
            {"type": "totals", "rows": [
                {"field": "statement.future", "label": "Due after 30 Days", "format": "currency"},
                {"field": "statement.current", "label": "Due within 30 Days", "format": "currency"},
                {"field": "statement.period_1", "label": "1-30 Days", "format": "currency"},
                {"field": "statement.period_2", "label": "31-60 Days", "format": "currency"},
                {"field": "statement.period_3", "label": "61+ Days", "format": "currency"},
                {"field": "statement.credits", "label": "Unapplied Payments (- is in your favor)",
                 "format": "currency"},
                {"field": "statement.balance_due", "label": "Total Due", "format": "currency", "bold": True},
            ]},
            {"type": "conditional_text", "source": "statement.comments"},
            {"type": "footer", "fields": [
                {"field": "ida", "label": "Account #"},
                {"field": "company", "label": "Customer"},
            ]},
        ],
    },

    410: {  # Aging Report: its rows are the customers of aged_receivables.aged_receivables_report
        "model": "customer", "title": "Aging Report", "paper": "letter",
        "sections": [
            COMPANY_HEADER_COMPACT,
            {"type": "data_table", "grand_totals": True, "group_by": "attention_rep",
             "group_label": "Rep", "group_subtotals": True, "columns": [
                {"field": "ida", "label": "Account #", "align": "left", "width": "12%"},
                {"field": "company", "label": "Customer", "align": "left", "width": "25%"},
                {"field": "not_due", "label": "Current", "align": "right", "format": "currency"},
                {"field": "aging.period_1", "label": "1-30", "align": "right", "format": "currency"},
                {"field": "aging.period_2", "label": "31-60", "align": "right", "format": "currency"},
                {"field": "aging.period_3", "label": "61+", "align": "right", "format": "currency"},
                {"field": "aged", "label": "Aged", "align": "right", "format": "currency"},
                {"field": "aging.credits", "label": "Unapplied", "align": "right", "format": "currency",
                 "flag": "payments"},
                {"field": "balance_due", "label": "Net", "align": "right", "format": "currency"},
             ], "detail": {"source": "payments", "label": "Payment to apply or correct", "fields": [
                {"field": "type"},
                {"field": "number"},
                {"field": "date", "format": "date"},
                {"field": "original", "label": "Amount", "format": "currency"},
                {"field": "balance", "label": "Unapplied", "format": "currency"},
             ]}},
            {"type": "footer", "fields": [
                {"field": "as_of_date", "label": "Report Date", "format": "date"},
            ]},
        ],
    },

    # --- REQUISITION ---

    417: {  # Requisition
        "model": "requisition", "title": "Requisition", "paper": "letter",
        "sections": [
            COMPANY_HEADER_COMPACT,
            {"type": "meta_row", "fields": [
                {"field": "ida", "label": "Requisition #"},
                {"field": "status", "label": "Status"},
                {"field": "dt_created", "label": "Date", "format": "date"},
            ]},
            {"type": "comments", "source": "comments.public", "label": "Justification"},
            cost_lines(),
            {"type": "signature", "preamble": "Approval:", "blocks": [
                {"label": "Approved By", "lines": ["Signature", "Date"]},
            ]},
            {"type": "footer", "fields": [
                {"field": "ida", "label": "Req #"},
            ]},
        ],
    },

    # --- WORK ORDER ---

    418: {  # Work Order
        "model": "workorder", "title": "Work Order", "paper": "letter",
        "sections": [
            COMPANY_HEADER,
            {"type": "address_blocks", "columns": [
                {"title": "Customer", "fields": [
                    {"field": "attention", "label": "Attn"},
                    {"field": "company", "label": "Company"},
                    {"field": "addresses.bill_to.full_address", "label": "Address"},
                ]},
                {"title": "Work Order Info", "fields": [
                    {"field": "ida", "label": "WO #"},
                    {"field": "status", "label": "Status"},
                    {"field": "dt_created", "label": "Date", "format": "date"},
                    {"field": "priority", "label": "Priority"},
                    {"field": "dt_needed", "label": "Due", "format": "date"},
                ]},
            ]},
            COMMENTS,
            cost_lines(),
            {"type": "totals", "rows": [
                {"field": "totals.total", "label": "Total", "format": "currency", "bold": True},
            ]},
            {"type": "signature", "preamble": "Work completed and accepted:", "blocks": [
                {"label": "Technician", "lines": ["Signature", "Date"]},
                {"label": "Customer", "lines": ["Signature", "Date"]},
            ]},
            {"type": "footer", "fields": [
                {"field": "ida", "label": "WO #"},
                {"field": "customer", "label": "Customer #"},
            ]},
        ],
    },
}

# The notices a Statement closes with: the first rule that matches prints. One an age group, by the days
# the oldest open invoice is late, and none when nothing is past due (Bill, 2026-12-20, Q412). Only an
# account over 90 days late is told its orders will not ship. This is the one place they are worded.
STATEMENT_COMMENTS = [
    {"when": "statement.days_past_due > 90", "style": "bold",
     "text": "FINAL NOTICE: Your account is over 90 days past due. "
             "No further orders will be shipped until we receive payment in full. "
             "Immediate payment is required to avoid collection action."},
    {"when": "statement.days_past_due > 60",
     "text": "Your account is over 60 days past due. Please contact us immediately to arrange payment."},
    {"when": "statement.days_past_due > 30",
     "text": "Your account is over 30 days past due. Please remit payment now."},
    {"when": "statement.days_past_due > 0",
     "text": "Your account is past due. Please remit payment at your earliest convenience."},
    {"default": True, "text": "Thank you for your continued business and prompt payment."},
]

# Map of report_id → extra config keys to set (beyond config.form)
EXTRA_CONFIG = {
    409: {"statement": {"comments": STATEMENT_COMMENTS}},
}


class Command(BaseCommand):
    help = "Seed config.form PrintLayout JSON on Report records"

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Show what would change')
        parser.add_argument('--force', action='store_true', help='Overwrite existing config.form')

    def handle(self, *args, **options):
        dry = options['dry_run']
        force = options['force']
        updated = skipped = missing = 0

        for report_id, layout in REPORT_LAYOUTS.items():
            try:
                report = Report.objects.get(id=report_id)
                config = report.config or {}

                if 'form' in config and not force:
                    skipped += 1
                    self.stdout.write(f'  {report.name}: skipped (has form, use --force)')
                    continue

                section_types = [s['type'] for s in layout['sections']]

                if dry:
                    self.stdout.write(f'  [dry] {report.name}: {len(layout["sections"])} sections — {", ".join(section_types)}')
                else:
                    config['form'] = layout
                    # Merge extra config (e.g. statement.comments dunning messages)
                    if report_id in EXTRA_CONFIG:
                        config.update(EXTRA_CONFIG[report_id])
                    report.config = config
                    report.save(update_fields=['config', 'dt_modified'])
                    self.stdout.write(self.style.SUCCESS(f'  ✓ {report.name}: {len(layout["sections"])} sections'))
                updated += 1

            except Report.DoesNotExist:
                missing += 1
                self.stdout.write(self.style.WARNING(f'  ✗ id={report_id} not found'))
            except Exception as e:
                self.stdout.write(self.style.ERROR(f'  ✗ id={report_id}: {e}'))

        verb = 'would update' if dry else 'updated'
        self.stdout.write(f'\n{verb} {updated}, skipped {skipped}, missing {missing} (of {len(REPORT_LAYOUTS)} reports)')
