from django.db import models
from django.db.models import F
from common.models import BaseModel
from django.utils import timezone
from django.contrib.postgres.search import SearchVector, SearchVectorField
from django.contrib.postgres.indexes import GinIndex
from apps.docs.choices import DOCUMENT_CONFIDENTIALITY_CHOICES
# this table provides a path to documents
# example use is to link line items in orders, quotes, etc.
# with one document that passes on specs, paths, comments, and other details

# If you need a model for the "paths" table, define it as a Django model below.
# Remove raw SQL statements from Python files; use Django ORM and migrations instead.

# Example: Add additional fields to the Document model if needed
class Document(BaseModel):
    """Document / file metadata.

    Adjustments implemented:
      - Added increment_access() helper (atomic F() update).
      - Added is_active for soft delete distinct from BaseModel flags.
      - Consolidated publish + security concept: security_level gate; higher role level required.
      - copyright moved into config.copyright (DocumentCopyright schema).
      - Added GIN-based full-text search vector over name/description/body.
    - Added indexes on security_level, status, name.
    """

    # A document's body is its whole text and cannot be sent in parts: the per-save limit of one
    # field (common.models.MAX_SAVE_FIELD_SIZE) does not apply to it; the request limit does.
    # The verb map (manage.py verb_map --write-document) passed 15,000 bytes at integration.
    json_cap_overrides = {'body': None}

    target_model = models.CharField(
        max_length=255, blank=True, null=True, db_index=True,
        help_text="Model this document is linked to (e.g. 'invoice', 'item', 'contact')",
    )
    record_id = models.BigIntegerField(
        blank=True, null=True, db_index=True,
        help_text="PK of the linked record in target_model's table",
    )
    name = models.CharField(max_length=255, blank=True, null=True, db_index=True)
    slug = models.SlugField(max_length=255, blank=True, null=True, unique=True, help_text="Stable slug (for readmes / API consumption)")
    # status inherited from BaseModel (max_length=100)
    # Its list is the definition's config.selectlists.status (the shipped bundles), the one source.
    description = models.CharField(max_length=255, blank=True, null=True)
    body = models.TextField(blank=True, null=True)
    config = models.JSONField(blank=True, null=True)
    
    confidential = models.CharField(
        max_length=255,
        blank=True,
        null=True,
        choices=DOCUMENT_CONFIDENTIALITY_CHOICES,
    )
    count_accessed = models.IntegerField(default=0)
    retention_period = models.IntegerField(blank=True, null=True)
    sequence = models.IntegerField(blank=True, null=True)
    size_bytes = models.IntegerField(blank=True, null=True)
    mime_type = models.CharField(max_length=255, blank=True, null=True)
    path = models.JSONField(blank=True, null=True)
    checksum = models.CharField(max_length=255, blank=True, null=True)
    search_vector = SearchVectorField(null=True, editable=False)

    class Meta:
        db_table = 'documents'
        indexes = [
            GinIndex(fields=["search_vector"], name="doc_search_gin"),
            models.Index(fields=["target_model", "record_id"], name="doc_model_record_idx"),
            models.Index(fields=["status"], name="doc_status_idx"),
            models.Index(fields=["name"], name="doc_name_idx"),
        ]

    def __str__(self):
        return self.name or f"Document {self.id}"

    # --- helpers ---------------------------------------------------------
    #: Served with the record, from the server, so the browser never guesses whether a file can be
    #: opened (Bill, 2026-11-29: "They need to see they were successful, but not be able to pull back
    #: a harmful document"). Shown to any role that may view the record's id.
    COMPUTED_FIELDS = ['review_state', 'downloadable']
    COMPUTED_FROM = {'review_state': 'id', 'downloadable': 'id'}

    #: config.quarantine.status -> what a person is told.
    REVIEW_STATES = {'pending': 'waiting_for_check', 'sanitized': 'waiting_for_review',
                     'failed': 'refused', 'rejected': 'refused', 'cleared': 'cleared'}

    @property
    def review_state(self) -> str:
        """cleared | waiting_for_review | waiting_for_check | refused; cleared for a document that
        never went through quarantine (written before it, or not an upload)."""
        q = (self.config or {}).get('quarantine') if isinstance(self.config, dict) else None
        if not q:
            # Written before quarantine: a stored file waits for Athena's pass; a link to someone
            # else's file is never served; a text record has no file (the lead, 2026-11-29).
            from apps.docs.services.document_stamp import FILE, file_kind
            kind = file_kind(self)
            return 'waiting_for_review' if kind == FILE else kind
        return self.REVIEW_STATES.get(q.get('status'), 'waiting_for_check')

    @property
    def downloadable(self) -> bool:
        from apps.docs.services.document_sanitizer import is_downloadable
        return is_downloadable(self)

    def increment_access(self, by: int = 1, update_history: bool = True, contact_id: int = 0):
        """Atomically increment access counter and optionally stamp metadata.history.accessed
        with when and by whom (the download counts here; upload_view.log_download)."""
        if not self.pk:
            return
        type(self).objects.filter(pk=self.pk).update(count_accessed=F('count_accessed') + by)
        self.count_accessed += by
        if update_history:
            now_ms = int(timezone.now().timestamp() * 1000)
            meta = self.metadata or {}
            hist = meta.setdefault('history', {})
            hist['accessed'] = {'dt': now_ms, 'contact_id': contact_id}
            type(self).objects.filter(pk=self.pk).update(metadata=meta)

    def rebuild_search_vector(self, commit: bool = True):
        if not self.pk:
            return
        qs = type(self).objects.filter(pk=self.pk)
        qs.update(search_vector=SearchVector('name', 'description', 'body'))
        if commit:
            refreshed = qs.values('search_vector').first()
            if refreshed:
                self.search_vector = refreshed['search_vector']  # type: ignore[assignment]

    def save(self, *args, **kwargs):
        # derive size if body present
        if self.body and not self.size_bytes:
            self.size_bytes = len(self.body.encode('utf-8'))
        # ensure slug if missing and name present (non-destructive)
        if not self.slug and self.name:
            from django.utils.text import slugify
            base = slugify(self.name)[:240] or None
            if base:
                candidate = base
                # handle potential collisions (rare for readmes)
                i = 2
                while type(self).objects.filter(slug=candidate).exclude(pk=self.pk or 0).exists():
                    suffix = f"-{i}"
                    candidate = (base[: 240 - len(suffix)] + suffix)
                    i += 1
                self.slug = candidate
        super().save(*args, **kwargs)
        self.rebuild_search_vector(commit=False)




# Next actions
# Add a data migration or management command to rebuild search_vector for future bulk updates.
# Add model tests (increment_access, search_vector update, size_bytes derivation).
# Consider enforcing allowed range for security_level and retention_period.