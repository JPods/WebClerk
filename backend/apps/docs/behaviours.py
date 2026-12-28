"""What a Document does at the save door: it carries the customer its parent belongs to.

The portal reads refs.links.customer to show a customer their own documents (Bill,
2026-11-29); services/document_owner.py says whose a parent is. The upload view, which writes
outside the door, stamps through the same function.
"""
from apps.core.services.behaviours import HookContext, ModelBehaviour, register


class DocumentBehaviour(ModelBehaviour):

    def before_save(self, ctx: HookContext) -> None:
        from apps.docs.services import document_owner
        document_owner.stamp(ctx.obj)
        from apps.docs.services import checklists
        checklists.on_document_save(ctx)          # a checklist's questions and answers get their ids

    def after_delete(self, ctx: HookContext) -> None:
        """The file goes once the record is gone for good, whichever way it was deleted: a file removed first
        left a record pointing at nothing when the delete then failed (defect B-1)."""
        from django.db import transaction
        from apps.docs.views.upload_view import document_file, remove_file
        full_path = document_file(ctx.obj)
        if full_path:
            transaction.on_commit(lambda: remove_file(full_path))


class QuestionAnswerBehaviour(ModelBehaviour):
    """A question one person asks another (purpose 'question'): who asked is stamped, it starts
    open, and its guesses are added only by the command, so a guess cannot be rewritten once the
    answer is known. It belongs to the record it was asked in by parent_model, parent_id."""
    GENERIC_PARENT = ('parent_model', 'parent_id')

    #: What a save may carry on an entry of a signed round: its address, version and comments.
    SAVE_KEYS_WHEN_SIGNED = frozenset({'id', 'uuid', 'version', 'model_name', 'comments'})
    #: What only ask_set and answer write on an entry a set asked.
    BY_COMMAND = ('purpose', 'question', 'answer', 'answered_by', 'status', 'dt_completed',
                  'parent_model', 'parent_id', 'sequence')

    def rows_visible_to(self, actor, rows):
        """A rep reads the checklists of the quotes and orders they are the rep on, and no other (Q744)."""
        if actor.role != 'rep':
            return rows
        from django.db.models import Q
        from apps.core.services.access import REP_SELLS
        from apps.core.services.verbs import changeable
        from apps.docs.services.checklists import COMMANDS
        theirs = Q(pk__in=[])
        for kind in sorted(REP_SELLS):
            theirs |= Q(parent_model=kind, parent_id__in=changeable(actor, kind, COMMANDS[0]).order_by().values('pk'))
        return rows.filter(theirs)

    def hook(self, moment: str, ctx: HookContext) -> None:
        """A signed round stays as it was signed, whatever the verb (checklists.py)."""
        if moment == 'before' and ctx.obj is not None and ctx.obj.pk:
            from apps.docs.services import checklists
            stored = type(ctx.obj).objects.filter(pk=ctx.obj.pk).first()
            only_comments = ctx.verb == 'save' and not (
                {k.split('.')[0] for k in ctx.data if not k.startswith('_')} - self.SAVE_KEYS_WHEN_SIGNED)
            if stored is not None and not only_comments and ctx.verb not in ('get', 'comment'):
                checklists.refuse_if_signed(stored)
        super().hook(moment, ctx)

    def before_save(self, ctx: HookContext) -> None:
        from apps.core.services.door import Refused
        obj = ctx.obj
        if ctx.actor.role == 'rep':              # their right to make one is for ask_set and sign_off to use
            raise Refused(403, 'create_not_permitted', 'A rep asks a checklist on a quote or order (ask_set) and '
                          'answers it; your role writes no other question.', {'command': 'ask_set'})
        if obj.purpose == 'signoff' and ctx.was.get('purpose') != 'signoff':
            raise Refused(400, 'signoff_by_command',
                          'A signoff is made with sign_off on the record, not by a save.', {'command': 'sign_off'})
        if obj.round:
            changed = sorted(set(ctx.changed) & set(self.BY_COMMAND))
            if changed:
                raise Refused(400, 'answer_by_command',
                              'A checklist entry is answered with question_answer~answer, which records who '
                              'answered and when.', {'command': 'answer', 'fields': changed})
        elif ctx.actor.is_guarded:
            # Who answered is the login that saved the answer, never what the payload says.
            if 'answer' not in ctx.changed:
                obj.answered_by = ctx.was.get('answered_by')
            elif ctx.actor.user_id and (obj.answer or '').strip():
                from apps.docs.services.question_commands import stamp
                obj.answered_by = stamp(ctx.actor.user)
            else:
                obj.answered_by = None
        if obj.purpose != 'question':
            return
        sent = (ctx.data or {}).get('config')
        if isinstance(sent, dict) and 'background' in sent and ctx.actor.kind in ('user', 'staff'):
            # config.background is the commands' to write. A save that sends it back unchanged is
            # a form returning what it read; one that changes it is refused.
            stored = (type(obj).objects.filter(pk=obj.pk).values_list('config', flat=True).first() or {}
                      ) if obj.pk else {}
            if (sent.get('background') or None) != ((stored or {}).get('background') or None):
                raise Refused(400, 'background_by_command',
                              'A guess is added with question_answer~guess and scored with '
                              'question_answer~score. It is not changed by a save.', {'command': 'guess'})
        if not obj.asked_by and ctx.actor.kind in ('user', 'staff') and ctx.actor.user_id:
            from apps.docs.services.question_commands import stamp
            obj.asked_by = stamp(ctx.actor.user)
        if not obj.status:
            obj.status = 'open'


def register_docs() -> None:
    register('document', DocumentBehaviour())
    register('question_answer', QuestionAnswerBehaviour())
