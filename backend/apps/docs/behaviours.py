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


class QuestionAnswerBehaviour(ModelBehaviour):
    """A question one person asks another (purpose 'question'): who asked is stamped, it starts
    open, and its guesses are added only by the command, so a guess cannot be rewritten once the
    answer is known."""

    def before_save(self, ctx: HookContext) -> None:
        from apps.core.services.door import Refused
        obj = ctx.obj
        if obj.purpose != 'question':
            return
        if 'guesses' in (ctx.data or {}) and ctx.actor.kind in ('user', 'staff'):
            raise Refused(400, 'guesses_by_command',
                          'A guess is added with question_answer~guess and is not changed afterwards.',
                          {'command': 'guess'})
        if not obj.asked_by and ctx.actor.kind in ('user', 'staff') and ctx.actor.user_id:
            from apps.docs.services.question_commands import stamp
            obj.asked_by = stamp(ctx.actor.user)
        if not obj.status:
            obj.status = 'open'


def register_docs() -> None:
    register('document', DocumentBehaviour())
    register('question_answer', QuestionAnswerBehaviour())
