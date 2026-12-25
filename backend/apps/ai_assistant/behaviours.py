"""What the door does for an ai_message (Bill, 2026-12-18, Q315) and for an alice_observation that is a
proposed correction (Bill, 2026-12-25, Q640)."""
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


class AliceObservationBehaviour(ModelBehaviour):
    """A proposed correction (category correction) is made by the nightly job and decided by
    alice_observation~confirm or ~refuse (services/data_cleanup.py). No save makes one, rewrites what it
    proposes or sets its decision, and none is deleted: a decision edited in a list beside other edits is
    not a person confirming a row. Every other observation saves as before, but takes none of the four
    decision statuses."""

    def rows_visible_to(self, actor, rows):
        """A proposal copies a customer's phone or address into the row, so only the roles that read every
        field of every record are served one (data_cleanup.READING_ROLES). Everyone else's list, filter,
        search and ordering never touch them: a field list cannot do that, since a role granted `config`
        whole would be handed the values and any role could probe them with a filter."""
        from apps.ai_assistant.services.data_cleanup import CATEGORY, READING_ROLES
        return rows if actor.role in READING_ROLES else rows.exclude(category=CATEGORY)

    def before_save(self, ctx: HookContext) -> None:
        from apps.ai_assistant.services.data_cleanup import CATEGORY, STATUSES
        from apps.core.services.door import Refused
        if ctx.actor.kind == 'system':
            return                              # the job: our own code, proposing
        if CATEGORY in (ctx.was.get('category'), ctx.obj.category):
            raise Refused(409, 'correction_is_decided_by_command',
                          'Nothing was saved: a proposed correction is not edited. Confirm it or refuse it '
                          '(alice_observation~confirm, alice_observation~refuse); the nightly cleanup makes them.',
                          {'id': ctx.obj.pk, 'commands': ['confirm', 'refuse']})
        if 'status' in ctx.changed and ctx.obj.status in STATUSES:
            raise Refused(400, 'status_is_a_decision',
                          f"Nothing was saved: '{ctx.obj.status}' is the decision on a proposed correction, "
                          'written when one is confirmed or refused.', {'status': ctx.obj.status})

    def before_delete(self, ctx: HookContext) -> None:
        from apps.ai_assistant.services.data_cleanup import CATEGORY
        from apps.core.services.door import Refused
        if ctx.obj.category == CATEGORY and ctx.actor.kind != 'system':
            raise Refused(409, 'correction_is_kept',
                          'A correction is kept: a refused one is what stops the same change being proposed '
                          'again, and a confirmed one says who changed the record.', {'id': ctx.obj.pk})


def register_all() -> None:
    register('ai_message', AiMessageBehaviour())
    register('alice_observation', AliceObservationBehaviour())
