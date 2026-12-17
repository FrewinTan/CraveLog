"""Producer contracts without a running broker or database."""

import json
from datetime import datetime, timezone
from unittest.mock import Mock
from uuid import UUID

import pytest
from confluent_kafka import KafkaError, KafkaException, Producer

from backend.kafka import producer as module
from backend.kafka.producer import (
    PublishError,
    build_post_ingested,
    create_producer,
    publish_post_ingested,
)

URL = "https://www.instagram.com/p/example/"


def test_build_event_contains_link_only_and_unique_metadata():
    before = datetime.now(timezone.utc)
    event = build_post_ingested("submission-123", URL)
    after = datetime.now(timezone.utc)

    assert set(event) == {
        "event_id", "event_type", "schema_version", "occurred_at",
        "submission_id", "source_url",
    }
    assert event["event_type"] == "post.ingested"
    assert event["schema_version"] == 1
    assert event["submission_id"] == "submission-123"
    assert event["source_url"] == URL
    assert UUID(event["event_id"]).version == 4
    assert before <= datetime.fromisoformat(event["occurred_at"]) <= after
    assert build_post_ingested("submission-123", URL)["event_id"] != event["event_id"]


@pytest.mark.parametrize("submission_id, source_url", [(" ", URL), ("id", ""), (None, URL)])
def test_build_rejects_missing_identity_or_link(submission_id, source_url):
    with pytest.raises(ValueError):
        build_post_ingested(submission_id, source_url)


def test_factory_reads_environment_and_allows_explicit_override(monkeypatch):
    factory = Mock()
    monkeypatch.setattr(module, "Producer", factory)
    monkeypatch.delenv("KAFKA_BOOTSTRAP_SERVERS", raising=False)
    assert create_producer() is factory.return_value
    assert factory.call_args.args[0]["bootstrap.servers"] == "127.0.0.1:9092"

    monkeypatch.setenv("KAFKA_BOOTSTRAP_SERVERS", "broker:9092")
    create_producer()
    assert factory.call_args.args[0]["bootstrap.servers"] == "broker:9092"
    create_producer("other:9092")
    config = factory.call_args.args[0]
    assert config["bootstrap.servers"] == "other:9092"
    assert config["enable.idempotence"] is True
    assert config["acks"] == "all"
    assert config["delivery.timeout.ms"] == 3000


def test_publish_sends_json_with_submission_key_and_waits_for_ack():
    producer = Mock(spec=Producer)
    event = build_post_ingested("submission-123", URL)

    def acknowledge(timeout):
        assert timeout == 3
        producer.produce.call_args.kwargs["on_delivery"](None, Mock())
        return 0

    producer.flush.side_effect = acknowledge
    publish_post_ingested(producer, event)

    producer.produce.assert_called_once()
    args, kwargs = producer.produce.call_args
    assert args == ("post.ingested",)
    assert kwargs["key"] == b"submission-123"
    assert json.loads(kwargs["value"].decode("utf-8")) == event
    producer.flush.assert_called_once_with(3)


@pytest.mark.parametrize("requested, expected", [(0.5, 0.5), (3, 3), (10, 3)])
def test_delivery_wait_can_be_shortened_but_cannot_exceed_three_seconds(requested, expected):
    producer = Mock(spec=Producer)

    def acknowledge(timeout):
        producer.produce.call_args.kwargs["on_delivery"](None, Mock())
        return 0

    producer.flush.side_effect = acknowledge
    publish_post_ingested(producer, build_post_ingested("id", URL), timeout=requested)
    producer.flush.assert_called_once_with(expected)


def test_failed_delivery_is_detected_even_when_flush_returns_zero():
    producer = Mock(spec=Producer)

    def reject(timeout):
        error = KafkaError(KafkaError.TOPIC_AUTHORIZATION_FAILED)
        producer.produce.call_args.kwargs["on_delivery"](error, Mock())
        return 0

    producer.flush.side_effect = reject
    with pytest.raises(PublishError, match="Kafka delivery failed"):
        publish_post_ingested(producer, build_post_ingested("id", URL))


@pytest.mark.parametrize("remaining", [0, 1])
def test_missing_delivery_confirmation_is_not_reported_as_success(remaining):
    producer = Mock(spec=Producer)
    producer.flush.return_value = remaining
    with pytest.raises(TimeoutError, match="may still be delivered"):
        publish_post_ingested(producer, build_post_ingested("id", URL))


@pytest.mark.parametrize("error", [BufferError("queue full"), KafkaException(KafkaError(KafkaError._FAIL))])
def test_enqueue_errors_are_reported_without_flushing(error):
    producer = Mock(spec=Producer)
    producer.produce.side_effect = error
    with pytest.raises(PublishError) as exc:
        publish_post_ingested(producer, build_post_ingested("id", URL))
    assert exc.value.__cause__ is error
    producer.flush.assert_not_called()


def test_invalid_event_or_timeout_is_rejected_before_enqueueing():
    producer = Mock(spec=Producer)
    event = build_post_ingested("id", URL)
    for invalid in [{**event, "submission_id": ""}, {**event, "event_type": "other"}]:
        with pytest.raises(ValueError):
            publish_post_ingested(producer, invalid)
    for timeout in [0, -1, float('nan'), float('inf')]:
        with pytest.raises(ValueError):
            publish_post_ingested(producer, event, timeout=timeout)
    with pytest.raises(TypeError):
        publish_post_ingested(producer, {**event, "extra": object()})
    producer.produce.assert_not_called()
