"""What the door does for an ai_message (Bill, 2026-12-18, Q315)."""
from apps.core.services.behaviours import HookContext, ModelBehaviour, register


class AiMessageBehaviour(ModelBehaviour):
    """An employee's message is their own: the sender is the login, whatever the body says, and it is
    one of the kinds the Help dialog sends. Which rows and fields they reach is the ai_message
    Setting's (access.STAFF_MESSAGE_ACCESS)."""

    EMPLOYEE_KINDS = ('', 'feedback', 'help-lookup', 'question')

    def before_save(self, ctx: HookContext) -> None:
        from apps.core.services.access import MESSAGE_STAFF_ROLES
        from apps.core.services.door import Refused
        if ctx.actor.role not in MESSAGE_STAFF_ROLES:
            return
        if (ctx.obj.kind or '') not in self.EMPLOYEE_KINDS:
            raise Refused(403, 'message_kind', f'Your role sends feedback and questions, not a {ctx.obj.kind}.',
                          {'kind': ctx.obj.kind})
        ctx.obj.sender = 'user'
        ctx.obj.sender_contact_id = ctx.actor.user_id


def register_all() -> None:
    register('ai_message', AiMessageBehaviour())
