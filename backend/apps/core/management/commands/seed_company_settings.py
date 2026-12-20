"""Seed the company profile Setting record.

Creates a Setting with purpose='wc:company_profile' that holds:
  - Company name, address, phone, email, website
  - Logo paths for various uses (letterhead, invoice, email, favicon)
  - Certificate/document paths
  - Tax IDs, registration numbers
  - Default formatting for printed documents

Usage: ./manage.py seed_company_settings
"""
from django.core.management.base import BaseCommand
from apps.core.models.setting import Setting


COMPANY_PROFILE_CONFIG = {
    # How money, numbers and dates are written unless a model's definition or a customer's
    # own formatting says otherwise (core/services/defaults.company_formatting; readme 106).
    "defaults": {"formatting": {"currency": "USD", "locale": "en-US", "date_format": "short", "number_precision": 2}},
    "company": {
        "name": "",
        "legal_name": "",
        "tagline": "",
        "address": {
            "street1": "",
            "street2": "",
            "city": "",
            "state": "",
            "zip": "",
            "country": "US",
        },
        "phone": "",
        "fax": "",
        "email": "",
        "website": "",
        "tax_id": "",
        "registration_number": "",
        "address_ship_to": {
            "street1": "",
            "street2": "",
            "city": "",
            "state": "",
            "zip": "",
            "country": "US",
        },
    },
    "logos": {
        "primary": "",           # main logo — used on letterhead, invoices, reports
        "icon": "",              # square icon — used as favicon, app icon
        "email_banner": "",      # wide banner for email headers
        "watermark": "",         # light/transparent version for document backgrounds
        "dark_theme": "",        # logo variant for dark backgrounds
    },
    "documents": {
        "letterhead_template": "",   # path or Document id for letterhead
        "invoice_template": "",
        "po_template": "",
        "quote_template": "",
        "statement_template": "",
        "packing_slip_template": "",
    },
    "certificates": {
        # paths or Document ids for certificates, licenses, insurance
        # key = purpose, value = path/url/document_id
    },
    "print_defaults": {
        "paper_size": "letter",      # letter, a4
        "margin_top": 1.0,          # inches
        "margin_bottom": 0.75,
        "margin_left": 0.75,
        "margin_right": 0.75,
        "font_family": "Helvetica",
        "font_size": 10,
        "show_logo": True,
        "show_address": True,
        "show_phone": True,
        "show_email": True,
        "show_website": True,
        "show_tax_id": False,
        "footer_text": "",
    },
    "receivables": {
        "default_term": "N30",
        "finance_charge_pct": 0,         # monthly finance charge % (e.g., 1.5)
        "finance_charge_grace_days": 35,
        "finance_charge_term": "DOR",
        "finance_charge_minimum": 1.0,
        "days_between_statements": 30,   # skip customer if statement sent within this window
        "send_by_day": {
            "period_1": 35,              # 30-day overdue: send statement by day 35
            "period_2": 65,              # 60-day overdue: send statement by day 65
            "period_3": 95,              # 90-day overdue: send statement by day 95
        },
        "messages": {
            "period_1": {
                "heading": "Our records show that we have not registered cash for the Invoice(s) listed below",
                "closing": "We would appreciate cash of these items within the next few days.",
            },
            "period_2": {
                "heading": "The following invoices are significantly past due",
                "closing": "Please remit cash immediately or contact us to discuss cash arrangements.",
            },
            "period_3": {
                "heading": "FINAL NOTICE — The following invoices are seriously delinquent",
                "closing": "Immediate cash is required to avoid further collection action.",
            },
        },
        "conditions": {
            "invoice": "",               # additional conditions text for invoice statements
            "purchase": "",              # additional conditions text for PO statements
            "order": "",                 # additional conditions text for order statements
        },
    },
    # Defaults live in each model's own wc:model Setting (readme 106 A; core/services/defaults.py).
    "accounting": {
        "package": "",               # quickbooks, sage, xero, manual
        "export_format": "csv",      # csv, json, quickbooks_iif, tab
        "default_division": "",
        "fiscal_year_end_month": 12,
        "fiscal_year_end_day": 31,
    },
    "paths": {
        "bundles": {
            "unposted": "bundles/unposted/",
            "posted": "bundles/posted/",
        },
    },
    "alice_coaching": {
        "wchq_level": "receive-only",  # none, receive-only, send-only, full
        "manufacturer_reporting": "none",  # none, aggregate_only, full
    },
    # ── Onboarding profile — sent to WCHQ at registration ──────────
    # WCHQ uses this to tailor coaching, select lists, and reports.
    # Users fill this in during setup or later via company settings.
    "onboarding": {
        "contact_name": "",              # primary contact for this installation
        "contact_email": "",             # how WCHQ reaches them
        "contact_role": "",              # owner, admin, bookkeeper, IT, developer
        "industry": "",                  # retail, wholesale, manufacturing, services, nonprofit, government, education, healthcare
        "business_type": "",             # b2b, b2c, both, internal
        "employee_count": "",            # 1-5, 6-25, 26-100, 101-500, 500+
        "what_they_sell": "",            # products, services, both, digital, subscriptions
        "shipping_needs": "",            # none, domestic, international, both, freight
        "inventory_tracking": "",        # none, basic, serial, lot, warehouse
        "current_system": "",            # spreadsheet, quickbooks, sage, other_erp, paper, none
        "data_import_challenges": [],    # contacts, items, transactions, pricing, inventory, gl_history
        "data_import_sources": [],       # csv, excel, quickbooks, sage, other_erp, api, manual
        "data_volume": "",               # small (<1K records), medium (1K-50K), large (50K-500K), enterprise (500K+)
        "what_would_help": [],           # onboarding_guide, import_help, report_templates, api_integration, training, custom_fields
        "goals": [],                     # get_organized, replace_spreadsheets, multi_user, inventory_control, financial_reporting, customer_portal, ecommerce
        "pain_points": [],               # data_entry, finding_info, reports, inventory_accuracy, cash_tracking, multi_location, integrations
        "locale": "en-US",               # language-region for coaching and templates
        "currency": "USD",               # primary currency
        "timezone": "",                  # IANA timezone for scheduling
    },
}


class Command(BaseCommand):
    help = "Seed the company profile Setting record"

    def handle(self, *args, **options):
        setting, created = Setting.authorized_get_or_create(
            purpose='wc:company_profile',
            parent_model='setting',
            defaults={
                'ida': 'company-profile',
                # The bundle's company profile has this uuid, and the bundle merges by uuid: seeded
                # under any other, a fresh install ended with two profiles, the chart's role map
                # on one and the bundle's settings on the other (install rehearsal, 2026-12-12).
                'uuid': 'df4a906e-740e-4964-8a50-5cae6fd9128e',
                'config': COMPANY_PROFILE_CONFIG,
            },
        )

        if created:
            self.stdout.write(self.style.SUCCESS(f"Created company_profile Setting #{setting.id}"))
        else:
            # Merge new keys without overwriting existing values
            config = setting.config or {}
            for section, defaults in COMPANY_PROFILE_CONFIG.items():
                if section not in config:
                    config[section] = defaults
                elif isinstance(defaults, dict) and isinstance(config[section], dict):
                    for key, val in defaults.items():
                        if key not in config[section]:
                            config[section][key] = val
            setting.config = config
            setting.save(update_fields=['config'])
            self.stdout.write(self.style.SUCCESS(f"Updated company_profile Setting #{setting.id} (merged new keys)"))
