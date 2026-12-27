from django.db import models
from django.db.models import F
from common.models import BaseModel
from django.utils import timezone
from django.contrib.postgres.search import SearchVector, SearchVectorField
from django.contrib.postgres.fields import ArrayField
from django.contrib.postgres.indexes import GinIndex

# The purpose of question_answer record is to store a question
# and the user's answer for inspections, checklists,
# howto, etc... A checklist's questions are stored in a Document record
# (purpose 'checklist'). Document provides body
# (the WHY), description, and refs for standards cross-references.
# Its health is stored in .metadata.health,
# its history is in .metadata.history


class QuestionAnswer(BaseModel):
    """A question and its answer.

    Two purposes (Bill, 2026-12-04: "We can assign purpose ... the way qa work before it was
    static. That will work for when users are inspecting devices ... But we can also leave a
    question incomplete"):

    - ``checklist``: a question from a template, answered while inspecting or working a record.
    - ``question``: one person or agent asks another. It has who asked (``asked_by``), who it is
      put to (``put_to``) and an ``importance`` (3 high, 2 medium, 1 low). The record's fields
      hold the question and the final answer. What led to the answer is one object,
      ``config.background`` (Bill, 2026-12-04: "an object in .metadata or .config to provide
      background on the final answer"): each person's best guess, written before the answer and
      scored against it after. It may stay open with no answer. It is written ``Q<id>``. Work it needs is a linked Action
      (question_answer~to_action), not the question itself.

    The original description, for checklists:

    Question/Answer instance captured for inspections, checklists, how-to flows.

    Question templates live in Document records with purpose
    'checklist'. Questions are stored in Document.config.questions[].
    Document provides body (the WHY narrative), description (summary),
    and refs (cross-references to specs and standards).

    This model stores the resolved question text and the user's answer along with
    sequencing and access / security metadata.
    Health stored in metadata.health; history in metadata.history.
    """

    question = models.TextField(blank=True, null=True)
    #: As long as the person needs (500 characters until 2026-12-04).
    answer = models.TextField(blank=True, null=True)
    #: Who asked: {"id": contact id, "email", "dt": epoch ms}. Stamped at the save door.
    asked_by = models.JSONField(blank=True, null=True, help_text="Who asked: contact id, email, dt")
    #: Who it is put to: [{id, ida, attention, ...}], the shape of an Action's assigned_to.
    #: Empty: anyone who may change the record may answer.
    put_to = models.JSONField(default=list, blank=True, help_text="Who the question is put to")
    importance = models.IntegerField(default=0, db_index=True, help_text="3 high, 2 medium, 1 low, 0 not rated")
    #: The set it was asked from (a Document, docs/services/checklists.py). A value, not a foreign
    #: key: deleting the set must not erase which set an entry came from.
    document_id = models.BigIntegerField(blank=True, null=True, db_index=True, help_text="The set (Document) it was asked from")
    question_id = models.IntegerField(blank=True, null=True, help_text="The question's id, the same in every set and round")
    answer_ids = ArrayField(models.IntegerField(), default=list, blank=True, help_text="The standard answers picked")
    round = models.IntegerField(default=0, help_text="Which asking of the set on this record; 0 when no set asked it")

    # Parent record linkage (e.g., order, project, etc.)
    parent_model = models.CharField(max_length=100, blank=True, null=True, db_index=True,
                                   help_text="Model name of the parent record (e.g., 'order', 'customer')")
    parent_id = models.BigIntegerField(blank=True, null=True, db_index=True,
                                    help_text="ID of the parent record")

    # Denormalized snapshot of who answered: {"id": <contact_id>, "attention": <contact_attention>}
    answered_by = models.JSONField(
        blank=True,
        null=True,
        help_text="Stores contact.id and contact.attention of who answered"
    )

    # status inherited from BaseModel
    sequence = models.IntegerField(default=0, db_index=True)
    count_accessed = models.IntegerField(default=0)
    search_vector = SearchVectorField(null=True, editable=False)

    class Meta:
        db_table = 'qas'
        indexes = [
            GinIndex(fields=["search_vector"], name="qa_search_gin"),
            models.Index(fields=["status"], name="qa_status_idx"),
            models.Index(fields=["purpose", "status", "importance"], name="qa_open_idx"),
            models.Index(fields=["parent_model", "parent_id"], name="qa_parent_idx"),
            models.Index(fields=["question_id", "dt_completed"], name="qa_tally_idx"),
            GinIndex(fields=["answer_ids"], name="qa_answers_gin"),
        ]
        constraints = [
            models.UniqueConstraint(fields=["parent_model", "parent_id", "document_id", "round"],
                                    condition=models.Q(purpose="signoff"), name="qa_one_signoff_a_round"),
        ]

    def __str__(self):
        return self.question or f"QuestionAnswer {self.id}"

    # --- helpers ---------------------------------------------------------
    def set_answered_by(self, contact):
        """Populate answered_by from a Contact instance.
        
        Args:
            contact: A Contact model instance or dict with 'id' and 'attention' keys.
        """
        if contact is None:
            self.answered_by = None
        elif isinstance(contact, dict):
            self.answered_by = {
                'id': contact.get('id'),
                'attention': contact.get('attention'),
            }
        else:
            self.answered_by = {
                'id': contact.id,
                'attention': getattr(contact, 'attention', None),
            }

    def increment_access(self, by: int = 1, update_history: bool = True):
        if not self.pk:
            return
        type(self).objects.filter(pk=self.pk).update(count_accessed=F('count_accessed') + by)
        self.count_accessed += by
        if update_history:
            now_ms = int(timezone.now().timestamp() * 1000)
            meta = self.metadata or {}
            hist = meta.setdefault('history', {})
            hist['accessed'] = {'dt': now_ms, 'contact_id': 0}
            type(self).objects.filter(pk=self.pk).update(metadata=meta)

    def rebuild_search_vector(self, commit: bool = True):
        if not self.pk:
            return
        qs = type(self).objects.filter(pk=self.pk)
        qs.update(search_vector=SearchVector('question', 'answer'))
        if commit:
            refreshed = qs.values('search_vector').first()
            if refreshed:
                self.search_vector = refreshed['search_vector']  # type: ignore[assignment]

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        self.rebuild_search_vector(commit=False)
