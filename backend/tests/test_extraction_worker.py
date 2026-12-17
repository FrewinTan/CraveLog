import asyncio
import json
from unittest.mock import Mock

import httpx
import pytest
from confluent_kafka import Consumer

from backend.kafka import extraction_worker as worker
from backend.kafka.producer import build_post_ingested
from backend.kafka.worker_store import WorkerDatabaseError, WorkerStore
from backend.scraper import CaptionResult, RetrievalError

SID = '11111111-1111-4111-8111-111111111111'
TOKEN = '22222222-2222-4222-8222-222222222222'
URL = 'https://www.instagram.com/p/example/'


def message():
    event = build_post_ingested(SID, URL)
    msg = Mock()
    msg.value.return_value = json.dumps(event).encode()
    msg.key.return_value = SID.encode()
    msg.error.return_value = None
    msg.partition.return_value = 0
    msg.offset.return_value = 1
    return msg


def store():
    db = Mock()
    db.claim.return_value = {'action': 'process', 'claim_token': TOKEN, 'source_url': URL}
    db.finish.return_value = True
    return db


def test_worker_saves_extraction_before_reporting_completion():
    db = store()
    async def retrieve(url):
        assert url == URL
        return CaptionResult('Restaurant: Cafe\nToast — S$5', '<html/>', 'public_page_json')
    assert asyncio.run(worker.process_message(message(), db, retrieve)) is True
    result = db.finish.call_args.kwargs['result']
    assert result['caption'] == 'Restaurant: Cafe\nToast — S$5'
    assert result['candidates'][0]['restaurant'] == 'Cafe'
    assert result['candidates'][0]['dishes'][0]['price'] == '5'
    assert len(result['content_hash']) == 64
    assert db.finish.call_args.args[1] == TOKEN


@pytest.mark.parametrize('action, completed', [('skip', True), ('retry', False)])
def test_cached_completed_or_inflight_events_do_not_fetch_again(action, completed):
    db = store()
    db.claim.return_value = {'action': action}
    async def forbidden(url):
        raise AssertionError('Unnecessary caption fetch')
    assert asyncio.run(worker.process_message(message(), db, forbidden)) is completed
    db.finish.assert_not_called()


def test_extraction_failure_is_saved_on_submission():
    db = store()
    async def retrieve(url):
        raise RetrievalError('post_unavailable', 'The post is unavailable.')
    assert asyncio.run(worker.process_message(message(), db, retrieve)) is True
    assert db.finish.call_args.kwargs == {
        'error_code': 'post_unavailable', 'error_message': 'The post is unavailable.',
    }


def test_database_failure_propagates_instead_of_committing_or_recording_fake_failure():
    db = store()
    db.finish.side_effect = WorkerDatabaseError('offline')
    async def retrieve(url):
        return CaptionResult('Restaurant: Cafe', '', 'public_page_json')
    with pytest.raises(WorkerDatabaseError):
        asyncio.run(worker.process_message(message(), db, retrieve))
    db.finish.assert_called_once()


def test_stale_completion_waits_for_an_authoritative_database_outcome():
    db = store()
    db.finish.return_value = False
    async def retrieve(url):
        return CaptionResult('Restaurant: Cafe', '', 'public_page_json')
    assert asyncio.run(worker.process_message(message(), db, retrieve)) is False


def test_consumer_rewinds_inflight_message_without_committing(monkeypatch):
    consumer = Mock(spec=Consumer)
    msg = message()
    msg.topic.return_value = 'post.ingested'
    consumer.poll.side_effect = [msg, KeyboardInterrupt()]
    async def pending(message, db):
        return False
    monkeypatch.setattr(worker, 'process_message', pending)
    monkeypatch.setattr(worker.time, 'sleep', lambda seconds: None)
    with pytest.raises(KeyboardInterrupt):
        worker.run(consumer, store())
    consumer.commit.assert_not_called()
    position = consumer.seek.call_args.args[0]
    assert (position.topic, position.partition, position.offset) == ('post.ingested', 0, 1)
    consumer.close.assert_called_once()


@pytest.mark.parametrize('bad', ['key', 'json', 'url'])
def test_invalid_event_is_discarded_before_database_or_network_access(bad):
    msg = message()
    if bad == 'key':
        msg.key.return_value = b'wrong'
    elif bad == 'json':
        msg.value.return_value = b'{broken'
    else:
        event = build_post_ingested(SID, 'https://127.0.0.1/private')
        msg.value.return_value = json.dumps(event).encode()
    db = store()
    assert asyncio.run(worker.process_message(msg, db)) is True
    db.claim.assert_not_called()


def test_consumer_commits_only_after_durable_processing(monkeypatch):
    consumer = Mock(spec=Consumer)
    msg = message()
    consumer.poll.side_effect = [msg, KeyboardInterrupt()]
    consumer.commit.return_value = []
    order = []
    async def processed(message, db):
        order.append('saved')
        return True
    monkeypatch.setattr(worker, 'process_message', processed)
    consumer.commit.side_effect = lambda **kwargs: order.append('committed') or []
    with pytest.raises(KeyboardInterrupt):
        worker.run(consumer, store())
    assert order == ['saved', 'committed']
    consumer.commit.assert_called_once_with(message=msg, asynchronous=False)
    consumer.close.assert_called_once()


def test_consumer_does_not_commit_failed_database_write(monkeypatch):
    consumer = Mock(spec=Consumer)
    consumer.poll.return_value = message()
    async def failed(message, db):
        raise WorkerDatabaseError('offline')
    monkeypatch.setattr(worker, 'process_message', failed)
    with pytest.raises(WorkerDatabaseError):
        worker.run(consumer, store())
    consumer.commit.assert_not_called()
    consumer.close.assert_called_once()


def test_worker_credentials_are_server_only_and_http_errors_are_safe():
    seen = []
    def handle(request):
        seen.append(request)
        return httpx.Response(503, text='private details')
    client = httpx.Client(transport=httpx.MockTransport(handle))
    db = WorkerStore('https://project.supabase.test', 'sb_secret_test', client)
    event = worker.IngestedEvent.model_validate(build_post_ingested(SID, URL))
    with pytest.raises(WorkerDatabaseError, match='pending work was not acknowledged') as error:
        db.claim(event)
    assert 'private details' not in str(error.value)
    assert seen[0].headers['apikey'] == 'sb_secret_test'
    assert 'authorization' not in seen[0].headers
    assert json.loads(seen[0].content)['p_version'] == worker.VERSION
    db.close()
    with pytest.raises(ValueError, match='backend-only'):
        WorkerStore('https://project.supabase.test', 'sb_publishable_test')
