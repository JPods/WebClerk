"""What a communication record does on a verb.

An Email record may be a contact's login address (communications.signals). The door asks the
login rule with its own actor before it writes or deletes one, so every caller of the door is
judged, whether or not anyone is marked as acting.
"""
from __future__ import annotations

from apps.core.services.behaviours import HookContext, ModelBehaviour, register


class EmailBehaviour(ModelBehaviour):
    def before_save(self, ctx: HookContext) -> None:
        from apps.communications.signals import refuse_login_move
        refuse_login_move(ctx.actor, ctx.obj)

    def before_delete(self, ctx: HookContext) -> None:
        from apps.communications.signals import refuse_login_move
        refuse_login_move(ctx.actor, ctx.obj, deleting=True)

    def after_save(self, ctx: HookContext) -> None:
        self._login_left_without(ctx)

    def after_delete(self, ctx: HookContext) -> None:
        self._login_left_without(ctx)

    @staticmethod
    def _login_left_without(ctx: HookContext) -> None:
        """The record was a login's sign-in address and is gone from it. The address passes to no other
        record (Q812), so whoever did it is told, and one Action tells the admins."""
        contact_id = getattr(ctx.obj, '_left_without_address', None)
        if not contact_id:
            return
        from apps.core.services import verbs
        ctx.messages.append(f'Contact #{contact_id} now has no sign-in address and cannot sign in. An admin, a '
                            "superuser or the person must choose one: type it as the contact's email.")
        if verbs.open_admin_actions(refs__no_sign_in_address__contact_id=contact_id).exists():
            return
        verbs.open_admin_action(
            source='login-address', title=f'Contact #{contact_id} has no sign-in address', priority=3,
            description=(f'The sign-in address of contact #{contact_id} was removed. No other address took its place, '
                         'so the person cannot sign in. Check which address is theirs, type it as the '
                         "contact's email, then complete this action."),
            refs={'no_sign_in_address': {'contact_id': contact_id}})


def register_communications() -> None:
    register('email', EmailBehaviour())
