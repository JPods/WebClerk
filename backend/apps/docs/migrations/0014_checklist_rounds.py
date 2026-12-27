from django.contrib.postgres.fields import ArrayField
from django.contrib.postgres.indexes import GinIndex
from django.db import migrations, models


# Checklists asked in rounds, answered by id, signed off (Bill, 2026-12-26, Q695). The set is kept
# as a value, so deleting it does not erase which set an entry came from.

def keep_the_pick(apps, schema_editor):
    QuestionAnswer = apps.get_model('docs', 'QuestionAnswer')
    for row in QuestionAnswer.objects.filter(answer_id__isnull=False).only('pk', 'answer_id'):
        QuestionAnswer.objects.filter(pk=row.pk).update(answer_ids=[row.answer_id])


class Migration(migrations.Migration):

    dependencies = [('docs', '0013_installed_rows_can_be_read')]

    operations = [
        migrations.AlterField('questionanswer', 'document', models.BigIntegerField(
            blank=True, null=True, db_index=True, db_column='document_id',
            help_text='The set (Document) it was asked from')),
        migrations.RenameField('questionanswer', 'document', 'document_id'),
        migrations.AlterField('questionanswer', 'document_id', models.BigIntegerField(
            blank=True, null=True, db_index=True, help_text='The set (Document) it was asked from')),
        migrations.AlterField('questionanswer', 'parent_id', models.BigIntegerField(
            blank=True, null=True, db_index=True, help_text='ID of the parent record')),
        migrations.AlterField('questionanswer', 'question_id', models.IntegerField(
            blank=True, null=True, help_text="The question's id, the same in every set and round")),
        migrations.AddField('questionanswer', 'answer_ids', ArrayField(
            models.IntegerField(), default=list, blank=True, help_text='The standard answers picked')),
        migrations.AddField('questionanswer', 'round', models.IntegerField(
            default=0, help_text='Which asking of the set on this record; 0 when no set asked it')),
        migrations.RunPython(keep_the_pick, migrations.RunPython.noop),
        migrations.RemoveField('questionanswer', 'answer_id'),
        migrations.AddIndex('questionanswer', models.Index(fields=['question_id', 'dt_completed'], name='qa_tally_idx')),
        migrations.AddIndex('questionanswer', GinIndex(fields=['answer_ids'], name='qa_answers_gin')),
        migrations.AddConstraint('questionanswer', models.UniqueConstraint(
            fields=['parent_model', 'parent_id', 'document_id', 'round'],
            condition=models.Q(purpose='signoff'), name='qa_one_signoff_a_round')),
    ]
