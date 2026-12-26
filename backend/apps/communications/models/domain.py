# path: apps/communications/models/domain.py
from django.db import models

from common.models import BaseModel
from apps.communications.choices import DOMAIN_STATUS_CHOICES, DOMAIN_TYPE_CHOICES

class Domain(BaseModel):
    # FK to Contact — each contact owns their own domain records.
    # Duplicate values across contacts are fine (same domain, separate records).
    contact = models.ForeignKey(
        'core.Contact', on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='domains',
        help_text="Owning contact"
    )
    
    path = models.CharField(max_length=255, blank=True, db_index=True, help_text="URL or handle (indexed)")
    attention = models.CharField(max_length=100, blank=True, help_text="The contact's attention, copied here for lists")
    type = models.CharField(max_length=50, blank=True, choices=DOMAIN_TYPE_CHOICES, default="", db_index=True)
    # status — inherited from CoreModel
    sequence = models.PositiveIntegerField(default=0, db_index=True, help_text="Custom ordering value")
    count_accessed = models.PositiveIntegerField(default=0, help_text="Access counter")

    # all metadata changes inside common/models/BaseModel.py

    class Meta:
        db_table = 'domains'
        indexes = [
            models.Index(fields=['contact']),
            models.Index(fields=['path']),
            models.Index(fields=['type', 'status']),
        ]
        
    def save(self, *args, **kwargs):
        from apps.communications.services.attention import take_attention, take_level
        take_attention(self, kwargs)
        take_level(self)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.path}, {self.type}"

    # lightweight helpers
    def increment_access(self, by: int = 1, save: bool = True):
        self.count_accessed = (self.count_accessed or 0) + by
        if save:
            self.save(update_fields=['count_accessed', 'dt_modified', 'version'])
        return self.count_accessed
    
    def queue_verification(self, connection_name: str | None = None) -> None:
        try:
            from apps.communications.tasks import validate_domain_basic
            validate_domain_basic(self.pk)
        except Exception:
            pass
    