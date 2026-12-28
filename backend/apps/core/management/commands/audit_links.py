"""Compare every refs.links copy with its original (apps/core/services/links_sync.audit).

    manage.py audit_links                    # report: checked, drifted, missing, legacy keys, dead copies
    manage.py audit_links --model project    # one holder model
    manage.py audit_links --apply --backup FILE            # repair drift; normalize legacy keys that are recoverable
                                             # (others kept, listed); clear dead copies and stale names

Saves announce their changes to Alice's stack; imports and SQL do not, and this is what finds them.
"drifting again" lists a field that drifted after a repair: a writer outside the door.
"""
from django.core.management.base import BaseCommand
from apps.core.services import named_backup


class Command(BaseCommand):
    help = 'Report (and with --apply repair) refs.links copies that differ from their originals.'

    def add_arguments(self, parser):
        parser.add_argument('--model', default=None, help='Only this holder model (model_name)')
        named_backup.add_arguments(parser)

    def handle(self, *args, **opts):
        apply = named_backup.asked_to_apply(self, opts)
        from apps.core.services import links_sync
        r = links_sync.audit(apply=apply, holder=opts['model'])
        t = r['totals']
        self.stdout.write(f"checked {t['checked']}, drifted {t['drifted']}, repaired {t['repaired']}, "
                          f"original missing {t['original_missing']}, legacy keys {t['legacy_keys']} "
                          f"(dropped {t['legacy_dropped']}, kept {t['legacy_kept_unrecoverable']}), "
                          f"dead copies {t['dead_copies']}, undeclared keys {t['undeclared']}, cleared {t['cleared']}, "
                          f"removed {t['removed']}, unresolved {t['unresolved_buckets']}, ids not numbers {t['ids_not_numbers']}")
        apply_says = 'normalized by --apply' if r['legacy_policy'] == 'normalize' else 'left alone'
        for title, part in (('drifted', 'drifted'), ('repaired', 'repaired'), ('original missing (removed by --apply)' if r['missing_policy'] == 'remove' else 'original missing', 'original_missing'),
                            ('links removed: their record no longer exists', 'removed'),
                            ('buckets whose model cannot be resolved (never pruned)', 'unresolved_buckets'),
                            ('ids that are not numbers (never pruned)', 'ids_not_numbers'),
                            (f'legacy keys ({apply_says} where recoverable)', 'legacy_keys'),
                            ('elements normalized', 'normalized'), ('legacy keys dropped (recoverable)', 'legacy_dropped'),
                            ('legacy keys KEPT: not recoverable from the original', 'legacy_kept_unrecoverable'),
                            ('dead copies (cleared by --apply)', 'dead_copies'),
                            ('keys in buckets that declare no copy (name/ida cleared by --apply)', 'undeclared'),
                            ('cleared', 'cleared')):
            if r[part]:
                self.stdout.write(f'\n{title}:')
                for key, n in r[part].items():
                    self.stdout.write(f'  {key}: {n}')
        if r['drifting_again']:
            self.stdout.write('\ndrifting again after a repair (a writer outside the door):')
            for key in r['drifting_again']:
                self.stdout.write(f'  {key}')
        if not apply:
            self.stdout.write('\nNothing written. Run with --apply --backup <file> to repair.')
