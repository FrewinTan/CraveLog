import json
from unittest.mock import Mock
from uuid import uuid4

import pytest
from confluent_kafka import Producer

from backend.kafka import outbox_publisher as publisher
from backend.kafka.producer import PublishError, build_post_ingested
from backend.kafka.worker_store import WorkerDatabaseError


def claimed():
    payload = build_post_ingested(str(uuid4()), 'https://www.instagram.com/p/example/')
    return {'event_id': payload['event_id'], 'claim_token': str(uuid4()), 'payload': payload}


def test_idle_publisher_does_not_send():
    store, producer = Mock(), Mock(spec=Producer)
    store.claim_publication.return_value = None
    assert publisher.publish_one(store, producer) is False
    producer.produce.assert_not_called()
    store.publication_result.assert_not_called()


def test_publication_ack_is_saved_only_after_broker_delivery():
    store, producer = Mock(), Mock(spec=Producer)
    event = claimed()
    store.claim_publication.return_value = event
    order = []
    def flush(timeout):
        assert timeout == 3
        order.append('broker_ack')
        producer.produce.call_args.kwargs['on_delivery'](None, Mock())
        return 0
    producer.flush.side_effect = flush
    store.publication_result.side_effect = lambda *args: order.append('database_ack')
    assert publisher.publish_one(store, producer) is True
    store.publication_result.assert_called_once_with(event)
    assert order == ['broker_ack', 'database_ack']
    assert json.loads(producer.produce.call_args.kwargs['value']) == event['payload']


@pytest.mark.parametrize('error, code', [(TimeoutError(), 'delivery_timeout'), (PublishError('broker'), 'delivery_failed')])
def test_delivery_failure_is_persisted_for_frontend_polling(monkeypatch, error, code):
    store = Mock()
    event = claimed()
    store.claim_publication.return_value = event
    send = Mock(side_effect=error)
    monkeypatch.setattr(publisher, 'publish_post_ingested', send)
    assert publisher.publish_one(store, Mock()) is True
    store.publication_result.assert_called_once_with(event, code)
    assert send.call_args.args[1] is event['payload']


def test_failed_database_ack_leaves_claim_for_crash_recovery(monkeypatch):
    store = Mock()
    event = claimed()
    store.claim_publication.return_value = event
    store.publication_result.side_effect = WorkerDatabaseError('offline')
    monkeypatch.setattr(publisher, 'publish_post_ingested', Mock())
    with pytest.raises(WorkerDatabaseError):
        publisher.publish_one(store, Mock())
    # Do not relabel an acknowledgement-storage failure as failed Kafka delivery.
    store.publication_result.assert_called_once_with(event)


def test_recovered_claim_reuses_stored_event_identity(monkeypatch):
    store = Mock()
    first = claimed()
    second = {**first, 'claim_token': str(uuid4())}
    store.claim_publication.side_effect = [first, second]
    send = Mock()
    monkeypatch.setattr(publisher, 'publish_post_ingested', send)
    publisher.publish_one(store, Mock())
    publisher.publish_one(store, Mock())
    assert send.call_args_list[0].args[1] == send.call_args_list[1].args[1]


def test_poll_fallback_backs_off_only_when_idle_and_resets_after_work(monkeypatch):
    results = iter([False, False, False, False, True, True, False])
    sleeps = []
    def publish(*args):
        try:
            return next(results)
        except StopIteration:
            raise KeyboardInterrupt
    monkeypatch.setattr(publisher, 'publish_one', publish)
    monkeypatch.setattr(publisher.time, 'sleep', sleeps.append)
    with pytest.raises(KeyboardInterrupt):
        publisher.run(Mock(), Mock())
    assert sleeps == [1, 2, 5, 5, 1]


def test_default_entry_point_runs_webhook_receiver(monkeypatch):
    import uvicorn
    run = Mock()
    monkeypatch.delenv('CRAVELOG_PUBLISHER_MODE', raising=False)
    monkeypatch.delenv('CRAVELOG_PUBLISHER_HOST', raising=False)
    monkeypatch.delenv('CRAVELOG_PUBLISHER_PORT', raising=False)
    monkeypatch.setattr(uvicorn, 'run', run)
    publisher.main()
    run.assert_called_once_with('backend.kafka.publisher_webhook:app', host='127.0.0.1', port=8010)
