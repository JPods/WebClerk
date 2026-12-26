from django.db import models
from common.levels import NEW_RECORD_LEVEL
from common.models import BaseModel


class Currency(BaseModel):
    """Currency catalog entry with optional external provider link.

    Used for listing active currencies and storing metadata needed for
    formatting and conversion.
    """
    # Made by the installer and by seeds, not through the door, which gives this level to what a person
    # makes: at the column's default (0, unpublished) only an admin could read it.
    security_level = models.IntegerField(default=NEW_RECORD_LEVEL, blank=True, db_index=True, help_text="Security level or classification")

    code = models.CharField(max_length=10, unique=True)  # e.g., USD, EUR
    name = models.CharField(max_length=64, blank=True, null=True)
    symbol = models.CharField(max_length=8, blank=True, null=True)
    precision = models.IntegerField(default=2)
    is_active = models.BooleanField(default=True)

    class Meta:
        db_table = 'acct_currencies'
        indexes = [
            models.Index(fields=("code", "is_active"), name="acct_currency_code_active_idx")
        ]

    def __str__(self):
        return f"{self.code} ({self.name or ''})".strip()
