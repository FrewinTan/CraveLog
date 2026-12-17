import json
import os
import subprocess
import asyncio
import time
from unittest.mock import Mock
from pathlib import Path
from uuid import uuid4

import pytest

from backend.kafka.extraction_worker import create_consumer, process_message
from backend.kafka.producer import build_post_ingested, create_producer, publish_post_ingested
from backend.scraper import CaptionResult

COMPOSE = Path(__file__).resolve().parents[1] / "kafka" / "compose.yaml"


def kafka_command(tool, *args, input_text=None, check=True):
    return subprocess.run(
        [
            "docker",
            "compose",
            "-f",
            str(COMPOSE),
            "exec",
            "-T",
            "kafka",
            f"/opt/kafka/bin/{tool}",
            "--bootstrap-server",
            "localhost:9092",
            *args,
        ],
        input=input_text,
        text=True,
        capture_output=True,
        timeout=15,
        check=check,
    )


@pytest.mark.skipif(
    os.getenv("CRAVELOG_KAFKA_TESTS") != "1",
    reason="Requires a running local Kafka broker",
)
def test_event_can_be_published_and_consumed():
    topic = f"test.post.ingested.{uuid4().hex}"

    event = {
        "event_id": str(uuid4()),
        "event_type": "post.ingested",
        "schema_version": 1,
        "submission_id": "test-submission-001",
        "source_url": "https://www.instagram.com/p/example/",
    }

    # Arrange: create an isolated topic for this test.
    kafka_command(
        "kafka-topics.sh",
        "--create",
        "--topic",
        topic,
        "--partitions",
        "1",
        "--replication-factor",
        "1",
    )

    try:
        # Act: publish one JSON event.
        kafka_command(
            "kafka-console-producer.sh",
            "--topic",
            topic,
            input_text=json.dumps(event) + "\n",
        )

        # Read exactly one event, including events sent before startup.
        received = kafka_command(
            "kafka-console-consumer.sh",
            "--topic",
            topic,
            "--from-beginning",
            "--max-messages",
            "1",
            "--timeout-ms",
            "10000",
        )

        # Assert: the received event matches what we sent.
        assert json.loads(received.stdout.strip()) == event

    finally:
        # Delete only the temporary topic created by this test.
        kafka_command(
            "kafka-topics.sh",
            "--delete",
            "--topic",
            topic,
            check=False,
        )


@pytest.mark.skipif(os.getenv('CRAVELOG_KAFKA_TESTS') != '1', reason='Requires local Kafka')
def test_python_publication_and_extraction_round_trip(monkeypatch):
    topic = f'test.extraction.{uuid4().hex}'
    monkeypatch.setenv('KAFKA_BOOTSTRAP_SERVERS', '127.0.0.1:9092')
    monkeypatch.setenv('KAFKA_EXTRACTION_GROUP', f'test-extraction-{uuid4().hex}')
    kafka_command('kafka-topics.sh', '--create', '--topic', topic, '--partitions', '1', '--replication-factor', '1')
    consumer = None
    producer = create_producer()

    class IsolatedTopic:
        # Exercise the production serializer/ack handling without writing test
        # records into the application's actual ingestion topic.
        def produce(self, requested_topic, **kwargs):
            assert requested_topic == 'post.ingested'
            producer.produce(topic, **kwargs)

        def flush(self, timeout):
            return producer.flush(timeout)

    try:
        event = build_post_ingested(str(uuid4()), 'https://www.instagram.com/p/testcaption/')
        publish_post_ingested(IsolatedTopic(), event)
        consumer = create_consumer()
        consumer.subscribe([topic])
        deadline = time.monotonic() + 20
        received = None
        while time.monotonic() < deadline:
            received = consumer.poll(1)
            if received is not None:
                assert received.error() is None
                break
        assert received is not None, 'Python consumer did not receive the published event'
        db = Mock()
        db.claim.return_value = {'action': 'process', 'claim_token': str(uuid4()), 'source_url': event['source_url']}
        db.finish.return_value = True
        async def caption(url):
            return CaptionResult('Restaurant: Kafka Cafe\nToast — S$5', '', 'public_page_json')
        assert asyncio.run(process_message(received, db, caption)) is True
        assert db.finish.call_args.kwargs['result']['candidates'][0]['restaurant'] == 'Kafka Cafe'
        committed = consumer.commit(message=received, asynchronous=False)
        assert all(partition.error is None for partition in committed)
    finally:
        if consumer is not None:
            consumer.close()
        producer.flush(3)
        kafka_command('kafka-topics.sh', '--delete', '--topic', topic, check=False)
