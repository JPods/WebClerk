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


def register_communications() -> None:
    register('email', EmailBehaviour())
