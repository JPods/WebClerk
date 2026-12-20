"""A document's lines are as visible as the document: they carry its security_level.

Bill, 2026-09-23: a new record starts where its creator can see it. A line is read inside its
document and in the lists of its own kind, so the two must agree: a new line takes its document's
level (BaseLineCore.save), and a change to the document's level takes its lines along in the same
save, up or down (here).

Employees may set one line's level on purpose. Such a line keeps the stricter of its own level and
its document's. Nothing records that a level was set on purpose: a line whose level equals its
document's follows it, so a document raised to or past a line's own level (or set to 0) and then
lowered brings that line down with it. Accepted 2026-12-20.
"""
from django.db import transaction
from django.db.models import Q


def stricter(a: int, b: int) -> int:
    """The level fewer people see: 0 is admin only, above it the higher."""
    return min(a, b) if not (a and b) else max(a, b)


class LinesFollowLevel:
    """Mixin for a document header. Place before BaseModel."""

    def save(self, *args, **kwargs):
        fields = kwargs.get('update_fields')
        if self._state.adding or (fields is not None and 'security_level' not in fields):
            return super().save(*args, **kwargs)
        with transaction.atomic():      # the document and its lines, or neither
            was = type(self).objects.filter(pk=self.pk).values_list('security_level', flat=True).first()
            result = super().save(*args, **kwargs)
            now = int(self.security_level)
            if was is not None and was != now:
                follow = Q() if now == 0 else Q(security_level=was) | Q(security_level__gt=0, security_level__lt=now)
                self.lines.filter(follow).update(security_level=now)
        return result
