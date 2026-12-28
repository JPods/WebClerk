"""
seed_tax_jurisdictions — Seed US state sales tax rates.

Usage:
    python manage.py seed_tax_jurisdictions
    python manage.py seed_tax_jurisdictions --force   # overwrite existing rates

Creates TaxJurisdiction records for all 50 US states + DC.
Rates are general state-level rates as of 2026. Local/city rates vary.
Idempotent: skips states that already exist unless --force.
"""
from django.core.management.base import BaseCommand
from apps.accounts.models.tax_jurisdiction import TaxJurisdiction


def _payable() -> str:
    """The chart's sales-tax-payable account (company GL role map), never a literal."""
    from apps.accounts.services.chart import role_account
    return role_account('sales_tax_payable', used_by='seed_tax_jurisdictions', required=False) or ''


def _payable() -> str:
    """The chart's sales-tax-payable account (company GL role map), never a literal."""
    from apps.accounts.services.chart import role_account
    return role_account('sales_tax_payable', used_by='seed_tax_jurisdictions', required=False) or ''


# US state sales tax rates, in percent (general state-level, 2026)
# States with 0.0 have no state sales tax.
# Local jurisdictions (city/county) are NOT included — users add those.
US_STATES = [
    ('AL', 'Alabama',              4.0,   True),
    ('AK', 'Alaska',               0.0,    False),
    ('AZ', 'Arizona',              5.6,  False),
    ('AR', 'Arkansas',             6.5,  True),
    ('CA', 'California',           7.25, False),
    ('CO', 'Colorado',             2.9,  False),
    ('CT', 'Connecticut',          6.35, True),
    ('DE', 'Delaware',             0.0,    False),
    ('FL', 'Florida',              6.0,   False),
    ('GA', 'Georgia',              4.0,   True),
    ('HI', 'Hawaii',               4.0,   True),
    ('ID', 'Idaho',                6.0,   False),
    ('IL', 'Illinois',             6.25, False),
    ('IN', 'Indiana',              7.0,   False),
    ('IA', 'Iowa',                 6.0,   False),
    ('KS', 'Kansas',               6.5,  True),
    ('KY', 'Kentucky',             6.0,   False),
    ('LA', 'Louisiana',            4.45, False),
    ('ME', 'Maine',                5.5,  False),
    ('MD', 'Maryland',             6.0,   False),
    ('MA', 'Massachusetts',        6.25, False),
    ('MI', 'Michigan',             6.0,   False),
    ('MN', 'Minnesota',            6.875,True),
    ('MS', 'Mississippi',          7.0,   True),
    ('MO', 'Missouri',             4.225,False),
    ('MT', 'Montana',              0.0,    False),
    ('NE', 'Nebraska',             5.5,  True),
    ('NV', 'Nevada',               6.85, False),
    ('NH', 'New Hampshire',        0.0,    False),
    ('NJ', 'New Jersey',           6.625,True),
    ('NM', 'New Mexico',           5.125,True),
    ('NY', 'New York',             4.0,   True),
    ('NC', 'North Carolina',       4.75, True),
    ('ND', 'North Dakota',         5.0,   True),
    ('OH', 'Ohio',                 5.75, True),
    ('OK', 'Oklahoma',             4.5,  False),
    ('OR', 'Oregon',               0.0,    False),
    ('PA', 'Pennsylvania',         6.0,   True),
    ('RI', 'Rhode Island',         7.0,   False),
    ('SC', 'South Carolina',       6.0,   False),
    ('SD', 'South Dakota',         4.2,  True),
    ('TN', 'Tennessee',            7.0,   True),
    ('TX', 'Texas',                6.25, True),
    ('UT', 'Utah',                 4.85, True),
    ('VT', 'Vermont',              6.0,   True),
    ('VA', 'Virginia',             4.3,  False),
    ('WA', 'Washington',           6.5,  True),
    ('WV', 'West Virginia',        6.0,   True),
    ('WI', 'Wisconsin',            5.0,   True),
    ('WY', 'Wyoming',              4.0,   False),
    ('DC', 'District of Columbia', 6.0,   True),
]


class Command(BaseCommand):
    help = 'Seed US state sales tax jurisdictions'

    def add_arguments(self, parser):
        parser.add_argument('--force', action='store_true',
                            help='Overwrite existing jurisdiction rates')

    def handle(self, *args, **options):
        force = options['force']
        created = 0
        updated = 0
        skipped = 0

        for code, name, rate, tax_shipping in US_STATES:
            jurisdiction_id = f'US_{code}'
            tax_name = f'{name} Sales Tax' if rate > 0 else f'{name} (No Sales Tax)'

            existing = TaxJurisdiction.objects.filter(
                tax_jurisdiction=jurisdiction_id
            ).first()

            if existing and not force:
                skipped += 1
                continue

            if existing and force:
                existing.tax_name = tax_name
                existing.tax_rate_sales = rate
                existing.tax_rate_cost = 0.0
                existing.tax_rate_on_shipping = rate if tax_shipping else 0.0
                existing.is_active = rate > 0
                existing.save(update_fields=[
                    'tax_name', 'tax_rate_sales', 'tax_rate_cost',
                    'tax_rate_on_shipping', 'is_active',
                ])
                updated += 1
            else:
                TaxJurisdiction.objects.create(
                    tax_jurisdiction=jurisdiction_id,
                    tax_name=tax_name,
                    tax_rate_sales=rate,
                    tax_rate_cost=0.0,
                    tax_rate_on_shipping=rate if tax_shipping else 0.0,
                    is_active=rate > 0,
                    gl_account_payable=_payable(),
                )
                created += 1

        # Demo rate (Bill, 2026-09-19): 8% sales tax, twice the test_4% shipping rate,
        # so a doubling error shows at a glance. Shipping is not taxed here (easy math).
        TaxJurisdiction.objects.update_or_create(
            tax_jurisdiction='test_8%',
            defaults=dict(tax_name='Sales Tax 8%', tax_rate_sales=8.0, tax_rate_cost=0.0,
                          tax_rate_on_shipping=0.0, is_active=True,
                          gl_account_payable=_payable()),
        )

        self.stdout.write(self.style.SUCCESS(
            f'Tax jurisdictions: {created} created, {updated} updated, {skipped} skipped (+ test_8%)'
        ))
