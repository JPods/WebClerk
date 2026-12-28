"""The accounting models' code hooks."""
from __future__ import annotations

from apps.core.services.behaviours import HookContext, ModelBehaviour, register


class GlJournalBehaviour(ModelBehaviour):
    """A GL row is the echo of the record it was posted from, and is posted the moment it is
    written. Journalize writes the rows and unjournalize writes their reversals, both past the
    door; so do a manual entry and its reversal (services/manual_entry.py). The door makes, changes and deletes none, for anyone (Bill, 2026-09-22: no values edited
    once journalized; the ledger is rebuilt from its record, never edited alone). A row typed here
    would also be one side of an entry, which leaves the books out of balance."""

    def hook(self, moment: str, ctx: HookContext) -> None:
        if moment == 'before' and ctx.verb in ('save', 'delete'):
            from apps.core.services.door import Refused
            row = ctx.obj
            manual = (row.source_model or '').startswith('manual')
            source = f'{row.source_model} {row.source_id}' if row.source_model and row.source_id else 'its record'
            raise Refused(409, 'gl_row_is_posted',
                          (f'GL entry {row.ida or row.pk} is posted, and no save or delete changes it. To correct it, '
                           + ('reverse it with a reason (Workflow > Reverse entry) and post it again as it should be.' if manual
                              else f'unjournalize {source} with a reason, correct that record, and journalize it again.'))
                          if ctx.is_update or ctx.verb == 'delete' else
                          ('A GL row is written only when its record is journalized. Enter the invoice, cash, receipt '
                           'or workorder, and journalize it. An adjusting entry is posted from an account of the chart, with Workflow > Journal entry.'),
                          {'id': row.pk, 'source_model': row.source_model, 'source_id': row.source_id})
        super().hook(moment, ctx)


def register_accounts() -> None:
    register('gl_journal', GlJournalBehaviour())
