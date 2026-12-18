"""A private link to one document, for a person without a login (Bill, 2026-12-17, "Yes").

A table of its own, not a list in Document.config: the public opens these, so a link is found by
its token's hash on an index, an opening is counted in one conditional update, and a cancel
cannot be written back by someone else's save of the document's config.

It is not in MODEL_REGISTRY, so wcapi neither reads nor writes these rows. document~share,
document~shares and document~unshare are the only way to them (services/share_links.py).
"""
from django.db import models


class ShareLink(models.Model):
    document = models.ForeignKey('docs.Document', on_delete=models.CASCADE, related_name='share_links')
    token_hash = models.CharField(max_length=64, unique=True,
                                  help_text="sha256 of the token. The token itself is never stored.")
    made_for = models.CharField(max_length=200, help_text="Who it is for: a name or an email, as typed")
    reason = models.CharField(max_length=500, help_text="Why it was made")
    # Ids as values, as on the Log: a deleted contact never erases who made a link.
    made_by = models.BigIntegerField(help_text="Contact id of the person who made it")
    dt_created = models.BigIntegerField(help_text="UTC epoch ms")
    dt_expires = models.BigIntegerField(help_text="UTC epoch ms; 23:59 company time on its last day")
    max_openings = models.PositiveIntegerField(null=True, blank=True, help_text="Empty = no limit")
    openings = models.PositiveIntegerField(default=0)
    dt_last_opened = models.BigIntegerField(default=0, help_text="UTC epoch ms; 0 = never")
    dt_cancelled = models.BigIntegerField(default=0, help_text="UTC epoch ms; 0 = not cancelled")
    cancelled_by = models.BigIntegerField(null=True, blank=True)

    class Meta:
        db_table = 'document_share_links'

    def __str__(self):
        return f"Share link {self.pk} to document {self.document_id}"

    def state(self, now_ms: int) -> str:
        """active | cancelled | expired | used_up"""
        if self.dt_cancelled:
            return 'cancelled'
        if self.dt_expires <= now_ms:
            return 'expired'
        if self.max_openings is not None and self.openings >= self.max_openings:
            return 'used_up'
        return 'active'
