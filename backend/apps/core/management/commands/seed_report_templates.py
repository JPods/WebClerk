"""Seed Report model records for the 25 standard report templates.

Each Report record carries:
  - name, description, category, target_model
  - the built-in template is derived from the name (render_report._resolve_template_key)

Usage: ./manage.py seed_report_templates
"""
from django.core.management.base import BaseCommand
from apps.core.models.report import Report


REPORTS = [
    # ── Customer-Facing ──
    {
        'name': 'Invoice',
        'description': 'Customer invoice with line items, totals, and terms',
        'category': 'customer-facing',
        'target_model': 'invoice',
    },
    {
        'name': 'Quote / Quote',
        'description': 'Customer quote with line items — no AR impact',
        'category': 'customer-facing',
        'target_model': 'quote',
    },
    {
        'name': 'Order Confirmation',
        'description': 'Customer order confirmation with expected ship date',
        'category': 'customer-facing',
        'target_model': 'order',
    },
    {
        'name': 'Credit Memo',
        'description': 'Credit note / reversal document with reason',
        'category': 'customer-facing',
        'target_model': 'invoice',
    },
    {
        'name': 'Packing Slip',
        'description': 'Shipment packing list — items and quantities, no prices',
        'category': 'customer-facing',
        'target_model': 'invoice',
    },
    {
        'name': 'Return Receipt',
        'description': 'RMA / return receipt — what was received back',
        'category': 'customer-facing',
        'target_model': 'receipt',
    },

    # ── Internal Operations ──
    {
        'name': 'Pick List',
        'description': 'Warehouse pick list for order fulfillment',
        'category': 'operations',
        'target_model': 'order',
    },
    {
        'name': 'Purchase Order',
        'description': 'PO sent to vendor — items, quantities, costs',
        'category': 'operations',
        'target_model': 'purchase',
    },
    {
        'name': 'Work Order',
        'description': 'Work order / job ticket for production or service',
        'category': 'operations',
        'target_model': 'workorder',
    },
    {
        'name': 'BOM Expansion',
        'description': 'Bill of Materials tree — indented components with costs',
        'category': 'operations',
        'target_model': 'item',
    },
    {
        'name': 'Inventory Count Sheet',
        'description': 'Physical count sheet — blind (no expected qty) or with expected',
        'category': 'operations',
        'target_model': 'inventory_layer',
    },
    {
        'name': 'Serial History',
        'description': 'Serial number lifecycle — all state changes',
        'category': 'operations',
        'target_model': 'serial',
    },
    {
        'name': 'Receiving Report',
        'description': 'Goods received — PO match and variance',
        'category': 'operations',
        'target_model': 'receipt',
    },
    {
        'name': 'Requisition',
        'description': 'Internal purchase request — before PO approval',
        'category': 'operations',
        'target_model': 'requisition',
    },

    # ── Financial / Accounting ──
    {
        'name': 'Tax Report',
        'description': 'Sales tax collected by jurisdiction for filing',
        'category': 'accounting',
        'target_model': 'tax_jurisdiction',
    },
    {
        'name': 'AR Aging',
        'description': 'Accounts receivable aging by customer',
        'category': 'accounting',
        'target_model': 'contact',
    },
    {
        'name': 'AP Aging',
        'description': 'Accounts payable aging by vendor',
        'category': 'accounting',
        'target_model': 'contact',
    },
    {
        'name': 'Cash Receipts Journal',
        'description': 'Cash received for a period',
        'category': 'accounting',
        'target_model': 'cash',
    },
    {
        'name': 'Sales Journal',
        'description': 'Revenue posted by period',
        'category': 'accounting',
        'target_model': 'gl_journal',
    },
    {
        'name': 'Purchase Journal',
        'description': 'AP posted by period',
        'category': 'accounting',
        'target_model': 'gl_journal',
    },

    # ── Sales Analysis ──
    {
        'name': 'Sales by Customer',
        'description': 'Revenue, margin, and order count by customer for a period',
        'category': 'sales-analysis',
        'target_model': 'contact',
    },
    {
        'name': 'Sales by Item',
        'description': 'Qty sold, revenue, margin, and velocity by item',
        'category': 'sales-analysis',
        'target_model': 'item',
    },
    {
        'name': 'Sales by Salesperson',
        'description': 'Revenue, margin, and commission by salesperson/rep',
        'category': 'sales-analysis',
        'target_model': 'contact',
    },
    {
        'name': 'Margin Velocity',
        'description': 'Stars, dead capital, and volume drivers — the velocity report',
        'category': 'sales-analysis',
        'target_model': 'item',
    },
    {
        'name': 'Customer Profitability',
        'description': 'Revenue, COGS, margin, and days-to-pay by customer',
        'category': 'sales-analysis',
        'target_model': 'contact',
    },
]


class Command(BaseCommand):
    help = "Seed 25 standard report templates into the Report model"

    def handle(self, *args, **options):
        created = 0
        updated = 0
        for spec in REPORTS:
            ida = f"rpt-{spec['name'].lower().replace(' ', '-').replace('/', '-')}"
            report, was_created = Report.objects.get_or_create(
                ida=ida,
                defaults={
                    'name': spec['name'],
                    'description': spec['description'],
                    'target_model': spec.get('target_model', ''),
                    'category': spec.get('category', ''),
                },
            )
            if was_created:
                created += 1
                self.stdout.write(f"  Created: {spec['name']}")
            else:
                report.description = spec['description']
                report.category = spec.get('category', report.category)
                report.save(update_fields=['description', 'category'])
                updated += 1

        self.stdout.write(self.style.SUCCESS(
            f"Done. {created} created, {updated} updated. Total: {len(REPORTS)} reports."
        ))
