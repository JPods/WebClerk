"""Merge campaigns into one and close others (Bill, 2026-11-28: "merge and clean up").

    manage.py merge_campaigns "trade show=trade_show" "web=website" --close fable-assessor
    manage.py merge_campaigns ... --apply

Without --apply it prints, per merge, how many records of each model hold the old name, and which
campaigns it would close; it writes nothing. With --apply each merge moves those records to the new
name (campaigns.rewrite_value: a system write, version bumped, one audit Log row per model), removes
the old campaign and counts the new one again; each --close takes a campaign off the source_name
list, its records keeping the value.
"""
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = 'Merge campaigns (from=to) and close campaigns; dry run unless --apply.'

    def add_arguments(self, parser):
        parser.add_argument('merges', nargs='*', help='from=to, the from campaign joins the to campaign')
        parser.add_argument('--close', nargs='*', default=[], help='campaigns to take off the list')
        parser.add_argument('--apply', action='store_true', help='Write; without it, only report.')

    def handle(self, *args, **opts):
        from apps.support.models import Campaign
        from apps.support.services import campaigns
        pairs = []
        for raw in opts['merges']:
            old, sep, new = raw.partition('=')
            if not sep or not old.strip() or not new.strip():
                raise CommandError(f"'{raw}': a merge is from=to")
            pairs.append((old.strip(), new.strip()))
        names = {n for pair in pairs for n in pair} | set(opts['close'])
        missing = sorted(n for n in names if not Campaign.objects.filter(name=n).exists())
        if missing:
            raise CommandError(f"No campaign named: {', '.join(missing)}")

        for old, new in pairs:
            held = campaigns.holding(old)
            counts = ', '.join(f'{m} {n}' for m, n in sorted(held.items())) or 'no records'
            if opts['apply']:
                moved = campaigns.merge(old, new)
                self.stdout.write(f"merged '{old}' into '{new}': {sum(moved.values())} records ({counts})")
            else:
                self.stdout.write(f"would merge '{old}' into '{new}': {sum(held.values())} records ({counts})")
        for name in opts['close']:
            held = campaigns.holding(name)
            keep = ', '.join(f'{m} {n}' for m, n in sorted(held.items())) or 'no records'
            if opts['apply']:
                done = campaigns.close(name)
                self.stdout.write(f"{'closed' if done else 'already closed'} '{name}' (records keep it: {keep})")
            else:
                self.stdout.write(f"would close '{name}' (records keep it: {keep})")
        if not opts['apply']:
            self.stdout.write('Nothing written. Run with --apply to write.')
