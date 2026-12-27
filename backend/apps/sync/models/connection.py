import uuid
from django.db import models
from rest_framework.exceptions import APIException

from common.models import BaseModel
from apps.core.services.access import CONNECTION_ROLES
from apps.sync.choices import (
    CONNECTION_STATUS_CHOICES,
    CONNECTION_TYPE_CHOICES,
)

# Mapping Tables
# Store relationships between local IDs and remote IDs (or UUIDs) for synchronization.
# Example: local_id, remote_id, uuid, source_system, sync_status.
# 2. Audit Logs
# Track every exchange, including timestamps, user, action, and status.
# Useful for troubleshooting and compliance.
# 3. Change Tracking
# Store hashes or version numbers for records to detect changes and avoid unnecessary updates.
# 4. Conflict Resolution
# Add fields or tables to record and resolve data conflicts (e.g., last updated, source of truth).
# 5. Status/Sync Flags
# Fields like synced, pending_sync, failed_sync, last_synced_at to manage and monitor sync status.
# 6. Transformation Rules
# Store rules or scripts for transforming data between formats (e.g., field mapping, type conversion).
# 7. Error Handling
# Tables or logs for failed exchanges, including error messages and retry logic.
# 8. Batch/Job Management
# Track batches of exchanges, job status, and results for bulk operations.
# 9. Metadata
# Store metadata about each exchange (e.g., source, destination, schema version, API version).
# 10. Encryption/Integrity
# Store checksums, signatures, or encryption keys for sensitive data exchanges.
# 11. Webhook/Event Log
# Log events or triggers for real-time updates and notifications.


CONNECTION_ROLE_CHOICES = [(r, r) for r in CONNECTION_ROLES]
SCOPE_KEYS = ('customer', 'vendor', 'manufacturer', 'employee', 'rep')


#: The config leaves that say where a Connection's keys are sent, and to whose service.
KEYS_ARE_SENT_BY = ('channel', 'endpoint', 'callback_endpoint', 'port', 'provider', 'carrier_code')


class KeysNotChecked(APIException):
    status_code = 503
    default_detail = 'This WebClerk cannot check keys at the moment.'


def validate_connection_scope(scope) -> None:
    """A scope names org types and lists integer ids — nothing else rides in it."""
    from django.core.exceptions import ValidationError
    if not isinstance(scope, dict):
        raise ValidationError({'scope': 'scope is an object of org type → [ids]'})
    for key, ids in scope.items():
        if key not in SCOPE_KEYS:
            raise ValidationError({'scope': f'unknown scope key {key!r}; one of {SCOPE_KEYS}'})
        if not isinstance(ids, list) or not all(isinstance(i, int) and not isinstance(i, bool)
                                                for i in ids):
            raise ValidationError({'scope': f'scope.{key} is a list of integer ids'})


class Connection(BaseModel):
    name = models.CharField(max_length=255)
    type = models.CharField(max_length=255, choices=CONNECTION_TYPE_CHOICES)
    # config inherited from CoreModel
        #endpoints = models.JSONField(blank=True, null=True)
        #schedule = models.JSONField(blank=True, null=True)
        #path = models.JSONField(blank=True, null=True)
        #direction = models.CharField(max_length=255, blank=True)
        #path_completed = models.CharField(max_length=255, blank=True, null=True)
        #path_working = models.CharField(max_length=255, blank=True, null=True)
        #key = models.CharField(max_length=255, blank=True, null=True)
        #pin = models.CharField(max_length=255, blank=True, null=True)
    # status — inherited from CoreModel
    scripts = models.JSONField(blank=True, null=True)
    relationships = models.JSONField(blank=True, null=True)
    action = models.CharField(max_length=255, blank=True)
    #rules and paths for converting between datasets
    maps = models.JSONField(blank=True, null=True)
    encryption = models.JSONField(blank=True, null=True)
    rules = models.JSONField(blank=True, null=True)
    conflicts = models.JSONField(blank=True, null=True)
    changes = models.JSONField(blank=True, null=True)
    # Authority, not data (Bill, 2026-09-23): a Connection is a pipe that holds one role in
    # code plus the ids it speaks for. The door guards a sync actor by these exactly as it
    # guards a login by its role and org ids. No role = sees and writes nothing; an inactive
    # Connection holds no role. Only staff may write Connections (STAFF_ONLY_MODELS).
    role = models.CharField(max_length=30, blank=True, default='', choices=CONNECTION_ROLE_CHOICES,
                            help_text='The role this Connection acts as (access.CONNECTION_ROLES)')
    scope = models.JSONField(default=dict, blank=True,
                             help_text='Ids this Connection speaks for, e.g. {"vendor": [12]}')

    # Which database uses this Connection (common/this_database.py). A restored copy holds the
    # original's, so it uses none of them until a person says so. Written here at creation, by
    # ConnectionBehaviour when a person makes one active, and by manage.py claim_connections; never by
    # a migration, which would run on a copy too, and never from a payload (save.SERVER_KEPT_LEAVES).
    owned_by = models.CharField(max_length=160, blank=True, default='', db_default='', editable=False,
                                help_text='The database that uses this Connection: installation id / database name')

    class Meta:
        db_table = 'connections'

    def own(self) -> None:
        """This database uses the Connection from now on. The caller saves."""
        from common import this_database
        try:
            self.owned_by = this_database.identity()
        except this_database.NoIdentity:
            self.owned_by = ''           # refused when used, and says what is missing (require_own)

    #: The names of the keys the last save took off, when it changed where they would be sent.
    keys_removed: tuple = ()

    def _sent_to(self) -> tuple:
        """What decides whom this Connection's keys are sent to."""
        config = self.config if isinstance(self.config, dict) else {}
        return (self.type or '', *(str(config.get(leaf) or '') for leaf in KEYS_ARE_SENT_BY))

    def _loses_tls(self, after) -> bool:
        """A password kept for an encrypted mail login is not then sent over an open one (config.use_tls; unset
        is on, common/mail_backend.py)."""
        before, after = ((c.config if isinstance(c.config, dict) else {}).get('use_tls', True) for c in (self, after))
        return bool(before) and not after

    def _keys_stay_with_their_address(self, update_fields):
        """A key was entered for one address. A save that changes the address takes the keys off, whoever
        saves: they are entered again for the new one, in a save after this one. Returns the columns to write."""
        if update_fields is not None and not {'type', 'config'} & set(update_fields):
            return update_fields
        stored = type(self).objects.select_for_update().filter(pk=self.pk).first()
        if stored is None or (stored._sent_to() == self._sent_to() and not stored._loses_tls(self)):
            return update_fields
        from apps.sync.services import connection_keys
        removed = connection_keys.remove_all(stored)
        self.encryption = stored.encryption
        if removed:
            from apps.core.models.log import Log
            self.keys_removed = tuple(removed)
            Log.write('audit', 'connection_keys_removed', model_name='connection', record_id=self.pk,
                      name=f'{self.name}: its keys were removed, because its address or service changed',
                      details={'keys': removed})
        return None if update_fields is None else {*update_fields, 'encryption'}

    def save(self, *args, **kwargs):
        # Fail fast: a malformed grant is refused at the door, never stored and read loosely.
        from django.core.exceptions import ValidationError
        from django.db import transaction
        from apps.sync.services import connection_keys
        if self._state.adding:
            self.own()                   # made here, whoever makes it: a screen, a seed, Alice
        if self.role and self.role not in CONNECTION_ROLES:
            raise ValidationError({'role': f'{self.role!r} is not a Connection role; one of {CONNECTION_ROLES}'})
        validate_connection_scope(self.scope if self.scope is not None else {})
        readable = connection_keys.not_encrypted(self.encryption)
        if readable:
            raise ValidationError({'encryption': f'{", ".join(readable)}: a key is kept with '
                                                 f'connections.set_credentials, which encrypts it.'})
        with transaction.atomic():
            if not self._state.adding:
                kwargs['update_fields'] = self._keys_stay_with_their_address(kwargs.get('update_fields'))
            super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name or 'Connection'} ({self.id})"

    # The shared bundle key is one of the Connection's keys (services/connection_keys.py). It was in
    # config.key, which the API returned (import plan §17.5).
    @property
    def sync_key(self) -> str:
        from apps.sync.services import connection_keys
        return connection_keys.read(self, 'sync_key')

    def set_sync_key(self, key: str) -> None:
        from apps.sync.services import connection_keys
        connection_keys.write(self, {'sync_key': key})

    @classmethod
    def by_sync_key(cls, key: str):
        """The active Connection of this database holding this key (constant-time compare), or
        None. A restored copy holds the original's Connections and their keys: it answers no
        partner over them until a person says they are this database's (connections.require_own;
        L7c-005). When the keys kept here do not open, the partner is answered 503, not "invalid key"."""
        from apps.sync.services.connection_keys import KeysUnavailable, matching
        from apps.sync.services.connections import ConnectionNotOwned, require_own
        if not key:
            return None
        try:
            found = matching(cls.objects.filter(status='active', is_active=True), 'sync_key', key)
            return require_own(found) if found else None
        except KeysUnavailable:          # the reason is in the log: it is this server's to correct
            raise KeysNotChecked()
        except ConnectionNotOwned:
            return None
