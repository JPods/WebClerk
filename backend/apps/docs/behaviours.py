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


def register_docs() -> None:
    register('document', DocumentBehaviour())
