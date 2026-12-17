import threading
from unittest.mock import Mock
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from backend.kafka import publisher_webhook as webhook

SECRET = 'test-only-webhook-token-' + 'x' * 32
HEADER = {'X-CraveLog-Webhook-Secret': SECRET}


def notification(**changes):
    return {'type': 'INSERT', 'schema': 'public', 'table': 'outbox_events',
            'record': {'event_id': str(uuid4()), 'event_type': 'post.ingested',
                       'published_at': None, **changes}, 'old_record': None}


@pytest.fixture
def receiver(monkeypatch):
    monkeypatch.setenv('CRAVELOG_WEBHOOK_SECRET', SECRET)
    publisher = Mock()
    publisher.thread.is_alive.return_value = True
    with TestClient(webhook.create_app(lambda: publisher)) as client:
        yield client, publisher
    publisher.close.assert_called_once()


def test_webhook_validates_secret_and_payload_before_waking_publisher(receiver):
    client, publisher = receiver
    for headers in [{}, {'X-CraveLog-Webhook-Secret': 'wrong'}]:
        response = client.post('/webhooks/outbox', headers=headers, json=notification())
        assert response.status_code == 403
        assert SECRET not in response.text
    publisher.notify.assert_not_called()
    for payload in [[], None, {}, {**notification(), 'type': 'UPDATE'},
                    {**notification(), 'table': 'foods'}, {**notification(), 'schema': 'private'},
                    notification(event_id='invalid'), notification(event_type='post.extracted'),
                    notification(published_at='2026-12-09T00:00:00Z')]:
        assert client.post('/webhooks/outbox', headers=HEADER, json=payload).status_code == 422
    publisher.notify.assert_not_called()
    assert client.post('/webhooks/outbox', headers=HEADER, content=b'{broken').status_code == 422
    assert client.post('/webhooks/outbox', headers=HEADER, content=b'x' * 65537).status_code == 413
    assert client.post('/webhooks/outbox', headers=HEADER, content=b'[' * 2000 + b']' * 2000).status_code == 422
    publisher.notify.assert_not_called()


def test_webhook_accepts_duplicate_hints_without_publishing_request_contents(receiver):
    client, publisher = receiver
    body = notification(payload={'source_url': 'https://untrusted.invalid/not-used'})
    for _ in range(2):
        response = client.post('/webhooks/outbox', headers=HEADER, json=body)
        assert response.status_code == 202 and response.json() == {'accepted': True}
    assert publisher.notify.call_count == 2
    assert all(not call.args and not call.kwargs for call in publisher.notify.call_args_list)
    publisher.store.assert_not_called()
    publisher.producer.assert_not_called()
    assert client.get('/health').status_code == 200
    publisher.thread.is_alive.return_value = False
    assert client.get('/health').status_code == 503
    assert client.post('/webhooks/outbox', headers=HEADER, json=body).status_code == 503


def test_missing_or_weak_secret_fails_before_creating_database_or_kafka_connections(monkeypatch):
    for secret in ['', 'short', ' ' + SECRET, 'é' * 40]:
        monkeypatch.setenv('CRAVELOG_WEBHOOK_SECRET', secret)
        factory = Mock()
        with pytest.raises(ValueError, match='CRAVELOG_WEBHOOK_SECRET'):
            with TestClient(webhook.create_app(factory)):
                pass
        factory.assert_not_called()


def test_publisher_drains_at_startup_then_sleeps_until_a_notification(monkeypatch):
    drained, awakened = threading.Event(), threading.Event()
    calls = []
    outcomes = iter([True, True, False, True, False])
    def publish(store, producer):
        calls.append((store, producer))
        result = next(outcomes)
        if len(calls) == 3:
            drained.set()
        if len(calls) == 5:
            awakened.set()
        return result
    monkeypatch.setattr(webhook, 'publish_one', publish)
    store, producer = Mock(), Mock()
    publisher = webhook.Publisher(store, producer)
    publisher.start()
    try:
        assert drained.wait(2)
        assert not awakened.wait(.03)
        assert len(calls) == 3
        publisher.notify()
        assert awakened.wait(2)
        assert len(calls) == 5
    finally:
        publisher.close()
    assert not publisher.thread.is_alive()
    store.close.assert_called_once()
    producer.flush.assert_called_once_with(3)


def test_notification_during_empty_check_is_not_lost(monkeypatch):
    rechecked = threading.Event()
    calls = []
    def publish(store, producer):
        calls.append(None)
        if len(calls) == 1:
            publisher.notify()
        else:
            rechecked.set()
        return False
    monkeypatch.setattr(webhook, 'publish_one', publish)
    publisher = webhook.Publisher(Mock(), Mock())
    publisher.start()
    try:
        assert rechecked.wait(2)
    finally:
        publisher.close()


def test_database_error_waits_without_a_timer_until_another_notification(monkeypatch):
    waiting, retried = threading.Event(), threading.Event()
    calls, timeouts = [], []
    def publish(store, producer):
        calls.append(None)
        if len(calls) == 1:
            raise RuntimeError('database unavailable')
        retried.set()
        return False
    monkeypatch.setattr(webhook, 'publish_one', publish)
    publisher = webhook.Publisher(Mock(), Mock())
    original_wait = publisher.wakeup.wait
    def wait(timeout=None):
        timeouts.append(timeout)
        waiting.set()
        return original_wait(timeout)
    monkeypatch.setattr(publisher.wakeup, 'wait', wait)
    publisher.start()
    try:
        assert waiting.wait(2)
        assert timeouts == [None]  # No scheduled recovery, even after a database error.
        assert not retried.wait(.03)
        assert publisher.thread.is_alive()
        publisher.notify()
        assert retried.wait(2)
    finally:
        publisher.close()
    assert all(timeout is None for timeout in timeouts)


def test_real_receiver_and_publisher_publish_the_database_event_only_once(monkeypatch):
    from backend.tests.test_outbox_publisher import claimed
    monkeypatch.setenv('CRAVELOG_WEBHOOK_SECRET', SECRET)
    checked, sent = threading.Event(), threading.Event()
    pending = []
    lock = threading.Lock()
    event = claimed()
    def claim():
        with lock:
            result = pending.pop(0) if pending else None
        checked.set()
        return result
    store, producer = Mock(), Mock()
    store.claim_publication.side_effect = claim
    store.publication_result.side_effect = lambda *args: sent.set()
    def flush(timeout):
        if producer.produce.called:
            producer.produce.call_args.kwargs['on_delivery'](None, Mock())
        return 0
    producer.flush.side_effect = flush
    publisher = webhook.Publisher(store, producer)
    with TestClient(webhook.create_app(lambda: publisher)) as client:
        assert checked.wait(2)
        with lock:
            pending.append(event)
        body = notification(payload={'submission_id': 'not-the-database-value'})
        for _ in range(2):
            assert client.post('/webhooks/outbox', headers=HEADER, json=body).status_code == 202
        assert sent.wait(2)
    producer.produce.assert_called_once()
    import json
    assert json.loads(producer.produce.call_args.kwargs['value']) == event['payload']
    store.publication_result.assert_called_once_with(event)


def signed_request(body, timestamp):
    import hmac
    return {
        'Content-Type': 'application/json',
        'X-CraveLog-Webhook-Timestamp': str(timestamp),
        'X-CraveLog-Webhook-Signature': hmac.new(SECRET.encode(), str(timestamp).encode() + b'.' + body, 'sha256').hexdigest(),
    }


def test_signed_retry_notifications_are_verified_against_exact_body_and_time(receiver, monkeypatch):
    import json
    client, publisher = receiver
    monkeypatch.setattr(webhook.time, 'time', lambda: 1800000000)
    body = json.dumps(notification()).encode()
    headers = signed_request(body, 1800000000)
    assert client.post('/webhooks/outbox', headers=headers, content=body).status_code == 202
    assert publisher.notify.call_count == 1
    # An old signature cannot be replayed indefinitely, nor reused with a different body.
    for stamp in [1799999699, 1800000301]:
        assert client.post('/webhooks/outbox', headers=signed_request(body, stamp), content=body).status_code == 403
    assert client.post('/webhooks/outbox', headers=headers, content=body + b' ').status_code == 403
    assert client.post('/webhooks/outbox', headers={**headers, 'X-CraveLog-Webhook-Signature': 'x' * 64}, content=body).status_code == 403
    assert client.post('/webhooks/outbox', headers={**headers, 'X-CraveLog-Webhook-Timestamp': 'NaN'}, content=body).status_code == 403
    assert client.post('/webhooks/outbox', headers={**HEADER, 'X-CraveLog-Webhook-Signature': ''}, content=body).status_code == 403
    assert publisher.notify.call_count == 1


def test_publisher_waits_for_kafka_metadata_before_claiming_database_work(monkeypatch):
    store, producer = Mock(), Mock()
    monkeypatch.setattr(webhook.WorkerStore, 'from_env', lambda: store)
    monkeypatch.setattr(webhook, 'create_producer', lambda: producer)
    producer.list_topics.return_value.topics = {}
    with pytest.raises(RuntimeError, match='not ready'):
        webhook.create_publisher()
    store.claim_publication.assert_not_called()
    store.close.assert_called_once()
    topic = Mock(error=None)
    producer.list_topics.return_value.topics = {'post.ingested': topic, 'food.saved': topic}
    publisher = webhook.create_publisher()
    assert publisher.store is store
    producer.list_topics.assert_called_with(timeout=10)
    store.claim_publication.assert_not_called()


def test_saved_food_notification_wakes_the_same_publisher(receiver):
    client, publisher = receiver
    assert client.post('/webhooks/outbox', json=notification(event_type='food.saved'), headers=HEADER).status_code == 202
    publisher.notify.assert_called_once()
