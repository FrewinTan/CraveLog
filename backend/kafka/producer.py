"""Build and publish link-only ingestion events.

Publishing is synchronous and waits for this event's delivery report. Call it
from a script or worker thread, rather than directly on FastAPI's event loop.
No connection is created until create_producer() is called.
"""

import json
import math
import os
from datetime import datetime, timezone
from uuid import uuid4

from confluent_kafka import KafkaException, Producer

TOPIC = "post.ingested"
TOPICS = (TOPIC, "food.saved")
DELIVERY_TIMEOUT_SECONDS = 3.0


class PublishError(RuntimeError):
    """Kafka rejected an event or the local producer could not enqueue it."""


def _required_text(value, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value


def create_producer(bootstrap_servers: str | None = None) -> Producer:
    """Create a reusable client for the local broker or configured servers."""
    servers = bootstrap_servers or os.getenv(
        "KAFKA_BOOTSTRAP_SERVERS", "127.0.0.1:9092"
    )
    return Producer({
        "bootstrap.servers": _required_text(servers, "bootstrap_servers"),
        "client.id": "cravelog-ingestion",
        "enable.idempotence": True,
        "acks": "all",
        "delivery.timeout.ms": int(DELIVERY_TIMEOUT_SECONDS * 1000),
    })


def build_post_ingested(submission_id: str, source_url: str) -> dict:
    """Build an event after the submission's validated URL has been saved.

    Reuse this dictionary when retrying publication so its event_id stays the
    same. Consumers still need duplicate handling: producer idempotence does
    not deduplicate separate application calls or database writes.
    """
    return {
        "event_id": str(uuid4()),
        "event_type": TOPIC,
        "schema_version": 1,
        "occurred_at": datetime.now(timezone.utc).isoformat(),
        "submission_id": _required_text(submission_id, "submission_id"),
        "source_url": _required_text(source_url, "source_url"),
    }


def publish_post_ingested(
    producer: Producer, event: dict, *, timeout: float = DELIVERY_TIMEOUT_SECONDS
) -> None:
    if event.get('event_type') != TOPIC:
        raise ValueError('Expected a post.ingested event')
    publish_event(producer, event, timeout=timeout)


def publish_event(
    producer: Producer, event: dict, *, timeout: float = DELIVERY_TIMEOUT_SECONDS
) -> None:
    """Publish an event and return only after its successful delivery report.

    Raises PublishError on queue or delivery failure and TimeoutError if
    delivery has not been confirmed before the timeout. A timed-out message
    may still reach Kafka; a timeout does not cancel the queued message.
    Callers can request a shorter wait, but never longer than three seconds.
    """
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be finite and greater than zero")
    timeout = min(timeout, DELIVERY_TIMEOUT_SECONDS)
    topic = event.get('event_type')
    if topic not in TOPICS or event.get("schema_version") != 1:
        raise ValueError("Unsupported event type or schema version")
    key_field = 'food_id' if topic == 'food.saved' else 'submission_id'
    key = _required_text(event.get(key_field), key_field)

    # Serialize before enqueueing so invalid JSON data fails without a send.
    payload = json.dumps(event, ensure_ascii=False, allow_nan=False).encode("utf-8")
    delivered = False
    delivery_error = None

    def on_delivery(error, message):
        nonlocal delivered, delivery_error
        delivered = error is None
        delivery_error = error

    try:
        producer.produce(
            topic,
            key=key.encode("utf-8"),
            value=payload,
            on_delivery=on_delivery,
        )
        # flush also services delivery callbacks; an empty queue alone does
        # not prove success because permanently failed messages leave it too.
        remaining = producer.flush(timeout)
    except (BufferError, KafkaException) as exc:
        raise PublishError(f"Could not publish {topic}: {exc}") from exc

    if delivery_error is not None:
        raise PublishError(f"Kafka delivery failed for {topic}: {delivery_error}")
    if not delivered:
        raise TimeoutError(
            f"Delivery of {topic} was not confirmed within {timeout}s "
            f"({remaining} messages still queued). The event may still be delivered."
        )
