"""
seed_freshstart — Build a complete fresh WC3 database from scratch.

Usage:
    python manage.py seed_freshstart

Runs all seed commands in order to populate a new database with
system configuration data: settings, reports, GL accounts, terms,
DataBrowser layouts, RBAC, search presets, and Alice coaching.

After running, the database is ready for a new company to start
entering their own contacts, items, and transactions.

Prerequisites: migrations must be applied first (manage.py migrate).
"""
from django.core.management.base import BaseCommand, CommandError
from django.core.management import call_command


SEED_SEQUENCE = [
    # Terms first: the model definitions list them, and on an empty database that step failed.
    ('seed_terms',              {}),

    # Foundation — model definitions (replaces field_access + schema_map)
    ('seed_model_definitions',  {'yes': True}),   # --force here is the person's yes
    ('seed_company_settings',   {}),

    # Data — GL
    ('install_chart',           {}),

    # UI — reports, DataBrowser, search, layouts
    ('seed_reports',            {}),
    ('seed_databrowser',        {}),
    ('seed_column_widths',      {}),
    ('seed_search_presets',     {}),
    ('seed_alice_layouts',      {}),

    # QA templates
    ('seed_qa_templates',       {}),

    # Connections — agent channels, deploy targets
    ('seed_connections',        {}),

    # Operational
    ('seed_coaching',           {}),
    ('seed_wchq_settings',     {}),
    ('seed_collaborate_settings', {}),

    # Model-specific overrides
    ('seed_serial_settings',    {}),  # serial-specific actions/behaviors
    ('seed_status_guards',      {}),  # transaction status transitions + journalized locks
    ('seed_receivables_layouts', {}),  # aged receivables report + customer statement print layouts

    # GL defaults into items/orgs/cash methods
    ('seed_gl_defaults',        {}),

    # Documents — system docs, report templates, print layouts
    ('seed_wc3_commerce_docs',  {}),
    ('seed_wc3_operations_docs', {}),
    ('seed_wc3_system_docs',    {}),
    ('seed_report_templates',   {}),
    ('seed_template_reports',   {}),
    ('seed_print_layouts',      {}),

    # DBSR explanations + health manifest (must run after all other seeds)
    ('seed_dbsr_explanations',  {}),
    ('seed_dbsr_document',      {}),
]


class Command(BaseCommand):
    help = 'Seed a fresh WC3 database with all system configuration data'

    def add_arguments(self, parser):
        parser.add_argument('--force', action='store_true',
                            help='Pass --force to each seed command that supports it')

    def handle(self, *args, **options):
        force = options.get('force', False)
        self.stdout.write(self.style.MIGRATE_HEADING('seed_freshstart — seeding all system data'))

        for cmd_name, kwargs in SEED_SEQUENCE:
            self.stdout.write(f'\n  Running {cmd_name}...')
            cmd_kwargs = dict(kwargs)
            if force and 'force' in _options(cmd_name):
                cmd_kwargs['force'] = True
            try:
                call_command(cmd_name, **cmd_kwargs, stdout=self.stdout)
            except Exception as e:
                # Fail fast: a step that failed leaves a database that only looks seeded, and the
                # installer went on to say "installed" (the command exited 0; w4 report, 2026-12-25).
                raise CommandError(f'seed_freshstart stopped: {cmd_name} failed: {e}') from e

        self.stdout.write(self.style.SUCCESS('\nseed_freshstart complete'))


def _options(cmd_name: str) -> set:
    """The option names a command takes."""
    from django.core.management import get_commands, load_command_class
    command = load_command_class(get_commands()[cmd_name], cmd_name)
    return {action.dest for action in command.create_parser('manage.py', cmd_name)._actions}
