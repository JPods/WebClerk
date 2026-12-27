"""A received episode does not rewrite a reviewed one and leave it approved (bundle door review B8).

Only the instance that made an episode updates it, and text that changed goes back to raw."""
import uuid

import pytest

from apps.ai_assistant.models import Episode
from apps.sync.services.episode_bundle import ingest_episodes

pytestmark = pytest.mark.django_db
MAKER = uuid.uuid4()


def _approved(source_instance=MAKER):
    return Episode.objects.create(episode_id='EP-zz-b8', title='As reviewed', narrative='as reviewed',
                                  principle='as reviewed', source_instance=source_instance,
                                  review_status='approved', dt_created=1000, dt_modified=1000)


def _sent(**kw):
    return {'episode_id': 'EP-zz-b8', 'title': 'Theirs', 'narrative': 'theirs', 'principle': 'theirs',
            'dt_created': 9_999_999_999_999, 'source_instance': str(MAKER), **kw}


def test_changed_text_from_its_maker_is_reviewed_again():
    episode = _approved()
    assert ingest_episodes([_sent()])['updated'] == 1
    episode.refresh_from_db()
    assert episode.title == 'Theirs' and episode.review_status == 'raw'


def test_the_same_text_stays_approved():
    episode = _approved()
    ingest_episodes([_sent(title='As reviewed', narrative='as reviewed', principle='as reviewed', recall_count=5)])
    episode.refresh_from_db()
    assert episode.review_status == 'approved' and episode.recall_count == 5


@pytest.mark.parametrize('sender', [str(uuid.uuid4()), None])
def test_another_instance_does_not_update_it(sender):
    episode = _approved()
    assert ingest_episodes([_sent(source_instance=sender)]) == {'created': 0, 'updated': 0, 'skipped': 1}
    episode.refresh_from_db()
    assert episode.title == 'As reviewed' and episode.review_status == 'approved'


def test_an_episode_made_here_is_not_updated_by_a_sender():
    episode = _approved(source_instance=None)
    assert ingest_episodes([_sent()])['skipped'] == 1
    episode.refresh_from_db()
    assert episode.title == 'As reviewed' and episode.review_status == 'approved'
