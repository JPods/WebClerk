"""
load_demo_data — Import a demo bundle (sample data + Settings) into this database.

Usage:
    python manage.py load_demo_data                          # from demo-bundle.json
    python manage.py load_demo_data --input /tmp/db.json     # custom path
    python manage.py load_demo_data --dry-run                # load, report, and undo it all
    python manage.py load_demo_data --data-only              # skip settings, load data only
    python manage.py load_demo_data --settings-only          # load settings only, skip data

Runs only on data declared demo, training or dev: mark_data_set says so first (add_owner does both).

The bundle is one pack_demo_bundle wrote. Its records keep their ids, so every id in them stays
true: the ids must be free here. The whole load stands or none of it: the data, the settings and
the document numbers are one transaction.

Every data record is tagged with the bundle's own tag (refs.demo_source) so remove_demo_data can
take the dataset out again. Settings, terms, accounts, reports and carrier templates are system
infrastructure: never tagged, never removed.
"""
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.core.services import data_set, package_manifest
from apps.core.services.access import NEW_RECORD_LEVEL


def _settle_line_levels(Model, uuids):
    """bulk_create skips the line's save, and a bundle packed before 2026-12-20 holds lines at 0: the
    loaded lines take their document's level here. Other models: nothing to do."""
    from apps.transactions.models.base_line_model import BaseLineCore
    if issubclass(Model, BaseLineCore):
        from apps.transactions.services.line_level import give_document_level
        give_document_level(Model.objects.filter(uuid__in=uuids))


def _refuse(wrong, why='Nothing loaded.'):
    """One CommandError that names all that is wrong (first 20)."""
    if wrong:
        more = f' (and {len(wrong) - 20} more)' if len(wrong) > 20 else ''
        raise CommandError(f'{why} ' + '; '.join(wrong[:20]) + more)


#: From wherever the command is run (add_owner calls it too).
SHIPPED = Path(__file__).resolve().parents[4] / 'demo-bundle.json'


class Command(BaseCommand):
    help = 'Load a demo bundle (sample data + Settings) into the database'

    def add_arguments(self, parser):
        parser.add_argument('--input', type=str, default=str(SHIPPED),
                            help='Input file path (default: the demo-bundle.json shipped in backend/)')
        parser.add_argument('--dry-run', action='store_true',
                            help='Load the data, report it, and undo it all')
        parser.add_argument('--data-only', action='store_true', help='Skip settings, load data only')
        parser.add_argument('--settings-only', action='store_true', help='Load settings only, skip data')

    def handle(self, *args, **options):
        from apps.core.services.bundle_authority import AuthorityRefused, refuse_authority
        from apps.core.services.cache import cache_service
        from apps.core.services.demo_bundle import OPERATIONS_BUNDLE_MODELS
        from apps.core.services.row_refusals import RowsRefused, refuse_rows, refuse_undeclared

        data_set.require_disposable('load sample records and settings')
        input_path = Path(options['input'])
        try:
            bundle = package_manifest.read(input_path)
        except package_manifest.PackageRefused as e:
            raise CommandError(f'Nothing loaded. {e}') from e

        if not isinstance(bundle, dict):
            raise CommandError('Nothing loaded. The file is not a bundle of pack_demo_bundle --all.')
        data = {} if options['settings_only'] else bundle.get('data') or {}
        settings = [] if options['data_only'] else bundle.get('settings') or []
        demo_source = bundle.get('demo_source_tag')
        if not options['settings_only']:
            self._refuse_another_kind_of_file(bundle, data, demo_source)
        self.stdout.write(f"\nBundle: {bundle.get('source', '?')}")
        self.stdout.write(f"Exported: {bundle.get('dt_exported', '?')}")
        self.stdout.write(f"Demo source tag: {demo_source}")
        try:
            with transaction.atomic():
                try:
                    if not isinstance(settings, list) or not all(isinstance(row, dict) for row in settings):
                        raise RowsRefused(['its settings are not a list of records'])
                    refuse_authority(settings=settings)
                    refuse_rows(data, OPERATIONS_BUNDLE_MODELS, keeps_ids=True)
                    refuse_undeclared(self._rows_to_write(data))
                except (RowsRefused, AuthorityRefused) as e:
                    raise CommandError(f'Nothing loaded. {e}') from e
                here = self._refuse_a_half_loaded_bundle(data)
                if here:
                    self.stdout.write(f"\nAll {here} records are already here: nothing loaded, no setting either "
                                      f"(--settings-only loads the settings alone)")
                    return
                if data:
                    self._refuse_books_beside_books(data)
                    before = self._out_of_balance()
                    self._load(data, demo_source, options['dry_run'])
                if not options['data_only']:
                    self._load_settings(settings, options['dry_run'])
                if data:
                    self._number_after(data)
                    _refuse([message for key, message in self._out_of_balance().items() if key not in before],
                            'Nothing loaded. The books do not balance with it:')
                if options['dry_run']:
                    transaction.set_rollback(True)
        finally:
            cache_service.cache.clear()          # what was read before the end may have been undone

    # ── what is refused before anything is written ─────────────────────────
    @staticmethod
    def _refuse_another_kind_of_file(bundle, data, demo_source):
        """One route, for the files pack_demo_bundle --all writes: every record with its id and uuid,
        and the dataset with the tag it goes by."""
        from apps.core.services.demo_bundle import DEMO_BUNDLE_MODELS, OPERATIONS_BUNDLE_MODELS
        if bundle.get('mode') != 'preserve_ids':
            raise CommandError('Nothing loaded. The file is not a bundle of pack_demo_bundle --all (its mode is '
                               f'{bundle.get("mode")!r}, not "preserve_ids"): pack it again.')
        if not isinstance(data, dict) or not all(isinstance(rows, list) and all(isinstance(row, dict) for row in rows)
                                                 for rows in data.values()):
            raise CommandError('Nothing loaded. Its data is not lists of records by model: {"core.Contact": [{…}, …]}.')
        labels = bundle.get('models') or list(data)
        _refuse([f'{label}: no bundle carries this model' for label in labels if label not in OPERATIONS_BUNDLE_MODELS]
                + [f"{label}: in data but not in the bundle's list of models" for label in data if label not in labels])
        _refuse([f"{label} {row.get('id')}: a record carries its id and its uuid" for label, rows in data.items()
                 for row in rows if type(row.get('id')) is not int or not row.get('uuid')])
        if not isinstance(demo_source, str) or not demo_source.strip():
            raise CommandError('Nothing loaded. The bundle names no demo_source_tag, so it could never be removed.')
        beyond = [label for label in data if data[label] and label not in DEMO_BUNDLE_MODELS]
        if demo_source == 'demo-baseline' and beyond:
            raise CommandError(f"Nothing loaded. demo-baseline is the sample company's tag, and this file holds "
                               f"{', '.join(beyond)}: pack it with a tag of its own (--demo-source).")

    @staticmethod
    def _what_this_installation_lacks(Model, rows):
        """(the rows to load, {the file's id: this database's id}) of an infrastructure model.

        install.sh gives a new database its terms, chart, reports and carrier templates, and the
        documents name them by ida, so a row whose ida is here already is this installation's own to
        keep. A row it lacks is loaded, under another number where its own is taken."""
        here = {str(u): pk for pk, u in Model.objects.values_list('pk', 'uuid')}
        named = {ida.lower(): pk for pk, ida in Model.objects.exclude(ida__isnull=True).exclude(ida='')
                 .order_by('-pk').values_list('pk', 'ida')}
        taken = set(here.values())
        free = max([*taken, *(row['id'] for row in rows)], default=0) + 1
        lacking, ids = [], {}
        for row in rows:
            known = here.get(str(row.get('uuid'))) or named.get(str(row.get('ida') or '').lower())
            if known is None:
                known = row['id']
                if known in taken:
                    known, free = free, free + 1
                lacking.append({**row, 'id': known})
            ids[row['id']] = known
        return lacking, ids

    @classmethod
    def _rows_to_write(cls, data):
        """The file's rows without the infrastructure this installation has: those are kept as they are here."""
        from django.apps import apps
        from apps.core.services.demo_bundle import INFRASTRUCTURE_MODELS
        return {label: cls._what_this_installation_lacks(apps.get_model(label), rows)[0]
                if label in INFRASTRUCTURE_MODELS else rows for label, rows in data.items()}

    @staticmethod
    def _refuse_a_half_loaded_bundle(data):
        """How many of the bundle's records are here: all of them (nothing to do), or 0. Some means a
        person has deleted or added to them since; filling the gaps would undo that, and the ledger
        with it. Infrastructure (terms, accounts, reports) is not counted: an installation has its own."""
        from django.apps import apps
        from apps.core.services.demo_bundle import INFRASTRUCTURE_MODELS
        here, missing = 0, []
        for label, rows in data.items():
            if label in INFRASTRUCTURE_MODELS:
                continue
            uuids = {str(row['uuid']): row['id'] for row in rows}
            found = {str(u) for u in apps.get_model(label).objects.filter(uuid__in=list(uuids)).values_list('uuid', flat=True)}
            here += len(found)
            missing += [f'{label} {pk}' for key, pk in uuids.items() if key not in found]
        if here and missing:
            more = f' and {len(missing) - 10} more' if len(missing) > 10 else ''
            raise CommandError(
                f"Nothing loaded. {here} of this bundle's records are here and {len(missing)} are not: "
                f"{', '.join(missing[:10])}{more}. Remove the dataset (remove_demo_data --source <its tag>), "
                f"then load it whole.")
        return here

    @staticmethod
    def _refuse_books_beside_books(data):
        """A dataset's journal is a company's books. Beside entries of this company's own, its receivables
        and cash would be the two together in every report, and in what is sent to the accountant."""
        from apps.accounts.models import GlJournal
        own = GlJournal.objects.count() if data.get('accounts.GlJournal') else 0
        if own:
            raise CommandError(f'Nothing loaded. This company has {own} journal entries of its own, and the file holds '
                               f"another's: load it into a database with none.")

    @staticmethod
    def _out_of_balance():
        """{what is out: how it reads}, by the one checker."""
        from apps.core.services.balance_checker import check_balances
        return {(f['check'], f['model'], f['record_id'], f.get('field'), round(f['gap'], 2) if 'gap' in f else f['message']):
                f['message'] for f in check_balances()['findings']}

    # ── writing ────────────────────────────────────────────────────────────
    @staticmethod
    def _echo_ledgers(loaded):
        """The ledger rows and balances of the documents just loaded, made from them by the functions
        a save uses, document by document: another record of the same org is not touched."""
        from django.core.management.base import CommandError
        from apps.accounts.services.chart import UndefinedAccountError
        from apps.accounts.services.ledger_balance import update_org_balances, write_cash_ledger
        from apps.accounts.services.terms_ledger import apply_terms_for_invoice, apply_terms_for_payable
        from apps.orgs.models import OrgBase
        from apps.transactions.models import Cash, Invoice, Receipt

        orgs, refused = set(), []
        for Model, echo in ((Invoice, lambda d: apply_terms_for_invoice(d, replace=True)),
                            (Receipt, apply_terms_for_payable), (Cash, write_cash_ledger)):
            for document in Model.objects.filter(pk__in=loaded.get(Model, [])).order_by('pk'):
                try:
                    echo(document)
                except ValueError as e:                      # terms that name no Term
                    refused.append(f'{Model.__name__} {document.pk}: {e}')
                except UndefinedAccountError as e:           # the same for every document: say it once
                    raise CommandError(f'Nothing loaded: this database has no posting roles yet. Fill it first '
                                       f'(unpack_init_bundle), then load. {e}') from e
                orgs |= {getattr(document, 'customer_id', None), getattr(document, 'vendor_id', None)}
                if Model is Cash and document.invoice_id and not document.customer_id:
                    orgs.add(document.invoice.customer_id)
        if refused:
            more = f' (and {len(refused) - 20} more)' if len(refused) > 20 else ''
            raise CommandError('Nothing loaded: no ledger can be made. ' + '; '.join(refused[:20]) + more)
        for org in OrgBase.objects.filter(pk__in=orgs - {None}).order_by('pk'):
            update_org_balances(org)

    def _load_settings(self, records, dry_run):
        if dry_run:
            self.stdout.write(f"\nSettings: {len(records)} would be imported")
            return
        from apps.core.services import bundle_import
        result = bundle_import.run('settings', {'settings': records}, source='demo bundle', load='settings')
        self.stdout.write(f"\nSettings: {result['created']} created, {result['updated']} updated")
        _refuse(result['errors'], f"Nothing loaded. {len(result['errors'])} of its settings are refused:")

    @staticmethod
    def _number_after(data):
        """The next number of each document type comes after the highest the bundle brought."""
        from django.apps import apps
        from common.ida import DOCUMENT_SEQUENCES, number_after
        number_after({DOCUMENT_SEQUENCES[name]: [row.get('ida') for row in rows] for label, rows in data.items()
                      if (name := apps.get_model(label)._meta.model_name) in DOCUMENT_SEQUENCES})

    def _load(self, data, demo_source, dry_run):
        """The rows with their own ids; of infrastructure, those this installation lacks."""
        from django.apps import apps
        from django.core.management.color import no_style
        from django.db import connection
        from apps.core.services import bundle_references
        from apps.core.services.demo_bundle import INFRASTRUCTURE_MODELS, OPERATIONS_BUNDLE_MODELS, tag_column
        from apps.support.services import campaigns

        verb = 'would load' if dry_run else 'loaded'
        ours = {}                            # infrastructure label → {the file's id: this database's id}
        loaded = {}                          # Model → the ids this load wrote
        for label in OPERATIONS_BUNDLE_MODELS:                       # parents first, whatever the file's order
            rows = data.get(label) or []
            if not rows:
                continue
            Model, sent = apps.get_model(label), len(rows)
            columns = {f.attname for f in Model._meta.concrete_fields}
            if label in INFRASTRUCTURE_MODELS:
                rows, ours[label] = self._what_this_installation_lacks(Model, rows)
            objs = []
            for row in rows:
                for ref in bundle_references.references(label, row):
                    if ref.label in ours:
                        ref.put(ours[ref.label][int(ref.value)])
                values = dict(row)
                if label not in INFRASTRUCTURE_MODELS:
                    if 'security_level' in columns:
                        values.setdefault('security_level', NEW_RECORD_LEVEL)
                    tag = tag_column(Model)
                    values[tag] = {**(values.get(tag) or {}), 'demo_source': demo_source}
                objs.append(Model(**values))
            Model.objects.bulk_create(objs, batch_size=500)
            _settle_line_levels(Model, [obj.uuid for obj in objs])
            loaded[Model] = [obj.pk for obj in objs]
            self.stdout.write(f"  {label}: {len(objs)} {verb}, {sent - len(objs)} already present")
        if not dry_run:                      # a sequence moved is not moved back
            with connection.cursor() as cursor:
                for sql in connection.ops.sequence_reset_sql(no_style(), list(loaded)):
                    cursor.execute(sql)
        self._echo_ledgers(loaded)
        # The records came in outside the door: every source_name they hold gets its
        # campaign (Bill, 2026-11-28: the active campaigns are the source_name list).
        made = campaigns.cover_stored_values()
        self.stdout.write(f"Campaigns: {len(made)} made for source_name values the data holds")
        total = sum(len(ids) for ids in loaded.values())
        self.stdout.write(self.style.SUCCESS(f"\nData: {total} records {verb} (ids preserved)"))
