"""What sync's models do when they are saved at the door."""
from __future__ import annotations

from apps.core.services.behaviours import ModelBehaviour, register


class ConnectionBehaviour(ModelBehaviour):
    """Setting a Connection's status to active at the screen is a person saying this database uses it,
    so it becomes this database's. On a restored copy that is how one is put to use: set its own
    address and login, then make it active. Any other save leaves the owner as it was: renaming a Connection on a
    copy does not open it."""

    def before_save(self, ctx) -> None:
        conn = ctx.obj
        if 'status' in ctx.changed and conn.status == 'active':
            conn.own()

    def after_save(self, ctx) -> None:
        """The model takes the keys off when a save changes where they are sent (Connection.save); the person
        is told."""
        removed = ctx.obj.keys_removed
        if removed:
            sync = " The sync key is set at the server: manage.py sync_setup connect." if 'sync_key' in removed else ''
            ctx.messages.append(f"This Connection's address or service changed, so the keys kept on it "
                                f"({', '.join(removed)}) were removed. Enter them again: Workflow > Keys.{sync}")


def register_sync() -> None:
    register('connection', ConnectionBehaviour())
