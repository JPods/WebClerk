"""
RBAC Permissions API Views.

Endpoints for retrieving user permissions and role information.
"""
from __future__ import annotations
from apps.core.services.door import Actor

from typing import Any, Dict

from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.constants.model_registry import MODEL_REGISTRY
from apps.core.services.role_filter import (
    build_user_context,
    get_user_filter_config,
    can_create,
    can_delete,
    get_allowed_fields,
)


def _only_purposes(scope) -> list:
    """The purposes a role's scope holds it to (a rep's documents: checklists), so a screen can say what an
    empty list leaves out. Empty when the scope names none."""
    scope = scope or {}
    return [scope["purpose"]] if scope.get("purpose") else list(scope.get("purpose__in") or [])


class UserPermissionsView(APIView):
    """
    Get current user's effective permissions.
    
    Returns role information and per-model access controls: for every registered model whether the
    role views, edits, creates and deletes it, so a screen asks only for what it can be given; and for
    FIELD_MODELS, whose screens ask field by field, the leaves too.
    
    GET /wcapi/permissions/
    Response:
    {
        "roles": ["user_sales", "user_production"],
        "org_ids": {
            "customer": [],
            "vendor": [],
            "manufacturer": [],
            "employee": [1]
        },
        "contact_id": 42,
        "is_superuser": false,
        "models": {
            "order": {
                "view": true,
                "view_fields": ["id", "ida", "totals.total", ...],   # leaves
                "edit": true,
                "edit_fields": ["status", ...],                      # leaves
                "create": true,
                "delete": false
            },
            "document": {..., "purposes": ["checklist"]},            # only where the role reads some purposes alone
            ...
        }
    }
    """
    
    permission_classes = [IsAuthenticated]
    
    # Models sent with their leaves: the lists are long (about 23 KB a model for an admin).
    FIELD_MODELS = [
        # Transactions
        "order", "invoice", "quote", "purchase", "workorder", "receipt", "requisition",
        # Orgs
        "customer", "vendor", "manufacturer",
        # Core
        "contact", "action", "document", "question_answer",
        # Products
        "item", "category",
    ]

    @staticmethod
    def _comment_text(fields):
        """The leaves that hold what a comment says, one a channel (comments.process.mgs)."""
        return [f for f in fields if f.startswith('comments.') and f.endswith('.mgs')]
    
    def get(self, request, *args, **kwargs):
        user = request.user
        actor = Actor.from_request(request)
        
        # Build user context
        context = actor.context()
        
        # Build per-model permissions
        models_perms: Dict[str, Dict[str, Any]] = {}
        
        for model_name in MODEL_REGISTRY:
            config = get_user_filter_config(actor, model_name) or {}
            view_fields = get_allowed_fields(actor, model_name, mode="view")
            edit_fields = get_allowed_fields(actor, model_name, mode="edit")
            models_perms[model_name] = {
                "view": bool(view_fields),
                "edit": bool(edit_fields),
                "create": bool(config.get("create")),
                "delete": bool(config.get("delete")),
            }
            purposes = _only_purposes(config.get("scope"))
            if purposes:
                models_perms[model_name]["purposes"] = purposes
            if model_name in self.FIELD_MODELS:
                models_perms[model_name].update(view_fields=view_fields, edit_fields=edit_fields)
            else:
                # Every model has a Comments panel, which shows the channels the role reads. Told nothing, it showed an
                # empty frame for a log, a project, a cash (live walk 2027-01-01).
                models_perms[model_name].update(view_fields=self._comment_text(view_fields),
                                                edit_fields=self._comment_text(edit_fields))

        response_data = {
            "user_id": context.get("user_id"),
            "roles": context.get("roles", []),
            "org_ids": context.get("org_ids", {}),
            "contact_id": context.get("contact_id"),
            "is_superuser": context.get("is_superuser", False),
            "models": models_perms,
        }
        
        return Response(response_data, status=status.HTTP_200_OK)


class ModelPermissionsView(APIView):
    """
    Get permissions for a specific model.
    
    GET /wcapi/permissions/<model_name>/
    Response:
    {
        "model": "order",
        "view": true,
        "view_fields": ["id", "ida", ...],
        "edit": true,
        "edit_fields": ["status", "notes"],
        "create": true,
        "delete": false,
        "query_filters": {...}
    }
    """
    
    permission_classes = [IsAuthenticated]
    
    def get(self, request, model_name=None, *args, **kwargs):
        if not model_name:
            return Response(
                {"detail": "model_name required"},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        user = request.user
        actor = Actor.from_request(request)
        config = get_user_filter_config(actor, model_name)
        
        if not config:
            return Response({
                "model": model_name,
                "view": False,
                "view_fields": [],
                "edit": False,
                "edit_fields": [],
                "create": False,
                "delete": False,
                "query_filters": {},
            }, status=status.HTTP_200_OK)
        
        view_fields = get_allowed_fields(actor, model_name, mode="view")
        edit_fields = get_allowed_fields(actor, model_name, mode="edit")
        return Response({
            "model": model_name,
            "view": bool(view_fields),
            "view_fields": view_fields,
            "edit": bool(edit_fields),
            "edit_fields": edit_fields,
            "create": bool(config.get("create")),
            "delete": bool(config.get("delete")),
            "query_filters": config.get("scope") or {},
        }, status=status.HTTP_200_OK)
