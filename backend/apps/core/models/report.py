from django.db import models
from common.levels import NEW_RECORD_LEVEL
from common.models import BaseModel


# Output type choices — what the report/form produces
REPORT_OUTPUT_CHOICES = (
    ("print", "Print / PDF"),
    ("screen", "Screen form"),
    ("email", "Email (SMTP)"),
    ("api", "POST to external endpoint"),
    ("json", "Return structured JSON"),
    ("export", "CSV / Excel download"),
    ("label", "Label / barcode print"),
    ("merge", "Word / spreadsheet merge"),
)

# Editor type choices — which content editor the frontend renders
REPORT_EDITOR_CHOICES = (
    ("plain", "Plain text"),
    ("markdown", "Markdown"),
    ("html", "HTML (rich text)"),
)

# Category choices — grouping for the report/form menu
REPORT_CATEGORY_CHOICES = (
    ("form", "Form"),
    ("report", "Report"),
    ("statement", "Statement"),
    ("list", "List"),
    ("summary", "Summary"),
    ("letter", "Letter / Email"),
    ("label", "Label"),
    ("export", "Export"),
    ("function", "Function"),
    ("utility", "Utility"),
    ("dashboard", "Dashboard widget"),
)


class Report(BaseModel):
    """Report / print definition — one record per report per model.

    Stored in the ``reports`` table. Synced from canonical definitions in
    ``common/sync_wcreact/reports.py`` via ``python manage.py sync_reports``.

    Fields inherited from BaseModel:
        security_level (int) — 0 = unrestricted, higher = more restricted
        is_active (bool)     — soft-enable/disable
    """
    # Made by the installer and by seeds, not through the door, which gives this level to what a person
    # makes: at the column's default (0, unpublished) only an admin could read it.
    security_level = models.IntegerField(default=NEW_RECORD_LEVEL, blank=True, db_index=True, help_text="Security level or classification")

    name = models.CharField(max_length=255, blank=True, null=True)
    description = models.CharField(max_length=500, blank=True, null=True)
    target_model = models.CharField(
        max_length=255, blank=True, null=True, db_index=True,
        help_text="Canonical model key (e.g. 'customer', 'order')",
    )
    record_id = models.CharField(
        max_length=255, blank=True, null=True, db_index=True,
        help_text="Optional: tie to a specific record",
    )
    output_type = models.CharField(
        max_length=30, blank=True, null=True,
        choices=REPORT_OUTPUT_CHOICES, default="print",
        help_text="What the report produces (print, email, api, json, export, label)",
    )
    category = models.CharField(
        max_length=30, blank=True, null=True,
        choices=REPORT_CATEGORY_CHOICES, default="report",
        help_text="Menu grouping (report, statement, list, summary, etc.)",
    )
    role_required = models.CharField(
        max_length=120, blank=True, null=True,
        help_text="Role required to see/run this report (blank = all users)",
    )
    sort_order = models.IntegerField(
        default=0,
        help_text="Display order within the model's report menu",
    )
    explanation = models.TextField(
        blank=True, default='',
        help_text="What this report does, what config holds, how it relates to its model — human-readable",
    )
    paths = models.JSONField(
        default=dict, blank=True,
        help_text="Pointers to supporting files: schema, page, template, print definition",
    )
    config = models.JSONField(
        default=dict,
        help_text="Extended config: endpoint_url, template, parameters, etc.",
    )
    editor_type = models.CharField(
        max_length=20, blank=True, null=True,
        choices=REPORT_EDITOR_CHOICES, default="plain",
        help_text="Which editor the frontend renders for the content field",
    )
    content = models.TextField(
        blank=True, default="",
        help_text="Report body content — interpreted according to editor_type (plain, markdown, or HTML)",
    )
    # Hooks are the only executable surface in WebClerk, so writing them is
    # narrower than writing a report. The caller proves a superuser asked for it:
    #   report._hooks_authorized = True   (a superuser is saving config.hooks)
    _hooks_authorized = False

    class Meta:
        db_table = 'reports'
        ordering = ['target_model', 'sort_order', 'name']

    def __str__(self):
        return f"{self.name or 'Report'} ({self.target_model}) [{self.output_type}]"

    def save(self, *args, **kwargs):
        """Gate config.hooks: superuser only, declared point only, and any edit
        drops Athena clearance until WCHQ confirms the new payload."""
        from django.core.exceptions import ValidationError
        from apps.core.services.report_hooks import hook_hash, validate_hooks

        hooks = (self.config or {}).get('hooks')
        previous = None
        if self.pk:
            previous = (Report.objects.filter(pk=self.pk)
                        .values_list('config', flat=True).first()) or {}
            previous = previous.get('hooks') if isinstance(previous, dict) else None

        changed = (hooks or None) != (previous or None)
        if hooks and changed:
            if not self._hooks_authorized:
                raise ValidationError(
                    'Report.config.hooks may only be written by a superuser. '
                    'Set record._hooks_authorized = True before save().'
                )
            problems = validate_hooks(hooks)
            if problems:
                raise ValidationError({'config.hooks': problems})

            # Clearance covers one exact payload. A new payload is uncleared.
            athena = dict(hooks.get('athena') or {})
            if athena.get('hash') != hook_hash(hooks):
                athena.update({'cleared': False, 'token': '', 'hash': ''})
                athena.setdefault('required', True)
                hooks['athena'] = athena
                self.config = {**(self.config or {}), 'hooks': hooks}

        self._refuse_taken_slot(hooks)
        result = super().save(*args, **kwargs)
        self._hooks_authorized = False
        return result

    def _refuse_taken_slot(self, hooks) -> None:
        """One report per hook slot (Bill, 2026-09-24). A user who needs more chains from
        the report already in the slot with ``run_report``. Alice polices repeats: the
        refusal is logged under [HOOK_SLOT] with the report that tried."""
        from django.core.exceptions import ValidationError
        import re
        point = (hooks or {}).get('point') if isinstance(hooks, dict) else None
        # A verb slot is <model>~<verb>_pre / _post. A report's own points
        # (invoice~report_after) are shared by the reports that run there.
        if not point or not self.is_active or not re.fullmatch(r'\w+~\w+_(pre|post)', point):
            return
        holder = (Report.objects.filter(is_active=True, config__hooks__point=point)
                  .exclude(pk=self.pk).order_by('pk').first())
        if holder is None:
            return
        import logging
        logging.getLogger('console').warning(
            '[HOOK_SLOT] %s refused: slot %s is held by %s', self.ida or self.name, point,
            holder.ida)
        raise ValidationError({'config.hooks.point': (
            f"The hook slot {point} is already filled by report {holder.ida}. A slot takes "
            f"one active report: make {holder.ida} inactive before saving this one, or add "
            f"these rules to {holder.ida}, or have it call this report with run_report.")})
