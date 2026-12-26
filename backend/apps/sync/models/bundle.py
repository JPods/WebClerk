from django.db import models

from common.models import BaseModel
from apps.sync.choices import (
    BUNDLE_ALERT_CHOICES,
    BUNDLE_DIRECTION_CHOICES,
    BUNDLE_STATUS_CHOICES,
)
from .connection import Connection  # Relative import


class Bundle(BaseModel):
    #: Empty only on the record of a file this installation loaded itself (see save).
    connection = models.ForeignKey(Connection, on_delete=models.CASCADE, related_name='bundles',
                                   db_column='connection_id', null=True, blank=True)
    direction = models.CharField(max_length=255, choices=BUNDLE_DIRECTION_CHOICES)
    model_name = models.CharField(max_length=100, blank=True, default="", db_index=True)
    # config inherited from CoreModel
    # status — inherited from CoreModel
    dt_processed = models.BigIntegerField(default=0, db_index=True)
    alert = models.CharField(
        max_length=255,
        blank=True,
        null=True,
        choices=BUNDLE_ALERT_CHOICES,
    )
    response = models.JSONField(blank=True, null=True)
    duration = models.BigIntegerField(default=0)
    # payload is DEPRECATED — payloads go to disk via bundle_storage.py.
    # Field kept for migration; new code must not write to it.
    payload = models.JSONField(blank=True, null=True)
    size = models.BigIntegerField(default=0)
    #at the time of the bundle
    maps = models.JSONField(blank=True, null=True)
    encryption = models.JSONField(blank=True, null=True)
    rules = models.JSONField(blank=True, null=True)
    conflicts = models.JSONField(blank=True, null=True)

    class Meta:
        db_table = 'bundles'

    def __str__(self):
        return f"Bundle {self.id} ({self.model_name or 'general'}) for connection {self.connection_id or 'none'}"

    #: What a stored bundle keeps for good: which way it went, the Connection it went over, and
    #: the route it is imported by (config.type: an order, episodes, feedback; none for rows, which
    #: need both approvals). A received bundle's rows are held to that Connection's role and scope
    #: and saved as it (sync/services/bundle_import), so nobody's save turns a received bundle into
    #: one made here, moves it to another Connection, or moves it to a route with no approvals
    #: (review of fix/w13, P3).
    KEPT_ONCE_STORED = (('direction', 'direction'), ('connection', 'connection_id'))

    @property
    def route(self) -> str:
        """The type this bundle was stored as; '' for rows."""
        return str((self.config or {}).get('type') or '')

    def save(self, *args, **kwargs):
        from django.core.exceptions import ValidationError
        from apps.core.services.bundle_import import PURPOSE
        if self.connection_id is None and (self.purpose != PURPOSE or self.direction != 'pull'):
            raise ValidationError({'connection': [f'A bundle goes over a Connection; name it. Only the record of a '
                                                  f'file this installation loaded itself (purpose {PURPOSE}) has none.']})
        written = kwargs.get('update_fields')
        if self.pk and not self._state.adding:
            stored = type(self).objects.filter(pk=self.pk).values('direction', 'connection_id', 'config').first() or {}
            moved = {name: [f'{name} is kept once a bundle is stored (it was {stored[column]!r}). Nobody changes '
                            f'it; receive or make a new bundle instead.']
                     for name, column in self.KEPT_ONCE_STORED
                     if (written is None or name in written or column in written)
                     and column in stored and stored[column] != getattr(self, column)}
            was = str((stored.get('config') or {}).get('type') or '')
            if (written is None or 'config' in written) and 'config' in stored and was != self.route:
                moved['config.type'] = [f'config.type is kept once a bundle is stored (it was {was!r}). Nobody '
                                        f'changes it; receive or make a new bundle instead.']
            if moved:
                raise ValidationError(moved)
        super().save(*args, **kwargs)

    def get_payload(self):
        """Load payload from disk. Falls back to DB field for legacy records."""
        payload_path = (self.config or {}).get("payload_path")
        if payload_path:
            from apps.sync.services.bundle_storage import load_payload_by_path
            return load_payload_by_path(payload_path)
        # Legacy fallback — old records still have payload in DB
        return self.payload

    def save_payload_to_disk(self, payload_data):
        """Write payload to disk and store path in config. Clears DB payload field."""
        from apps.sync.services.bundle_storage import save_payload
        path = save_payload(
            bundle_id=self.pk,
            model_name=self.model_name or "general",
            direction=self.direction or "incoming",
            payload=payload_data,
        )
        config = self.config if isinstance(self.config, dict) else {}
        config["payload_path"] = path
        self.config = config
        self.payload = None
        self.save(update_fields=["config", "payload", "dt_modified", "version"])