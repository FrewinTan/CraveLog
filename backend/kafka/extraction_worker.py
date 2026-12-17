"""Consume post.ingested and durably save extraction before committing offsets."""

import asyncio
import hashlib
import logging
import os
import signal
import time
from datetime import datetime
from typing import Literal
from uuid import UUID

from confluent_kafka import Consumer, KafkaException, TopicPartition
from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

from backend.extraction import VERSION, extract_caption
from backend.scraper import RetrievalError, canonicalize_url, retrieve_caption
from .worker_store import WorkerStore

logger = logging.getLogger(__name__)
TOPIC = 'post.ingested'


class IngestedEvent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    event_id: UUID
    event_type: Literal['post.ingested']
    schema_version: Literal[1]
    occurred_at: datetime
    submission_id: UUID
    source_url: str

    @field_validator('source_url')
    @classmethod
    def canonical_url(cls, value):
        try:
            canonical = canonicalize_url(value)
        except RetrievalError:
            raise ValueError('Invalid Instagram post URL') from None
        if canonical != value:
            raise ValueError('Expected a canonical Instagram post URL')
        return canonical


def create_consumer():
    return Consumer({
        'bootstrap.servers': os.getenv('KAFKA_BOOTSTRAP_SERVERS', '127.0.0.1:9092'),
        'group.id': os.getenv('KAFKA_EXTRACTION_GROUP', 'cravelog-extraction-v1'),
        'enable.auto.commit': False,
        'enable.auto.offset.store': False,
        'auto.offset.reset': 'earliest',
        'max.poll.interval.ms': 300000,
        'queued.max.messages.kbytes': 1024,
        'fetch.max.bytes': 1048576,
    })


async def process_message(message, store, retrieve=None):
    """Return False only when publication/another extraction is still in flight.

    Database errors propagate: the loop stops without committing this message.
    Malformed/unknown events are discarded without fetching untrusted URLs.
    """
    try:
        value = message.value()
        if not value or len(value) > 65536:
            raise ValueError('Invalid event size')
        event = IngestedEvent.model_validate_json(value)
        if message.key() != str(event.submission_id).encode('utf-8'):
            raise ValueError('Key does not match submission')
    except (ValidationError, ValueError, TypeError):
        logger.warning('Discarded invalid ingestion event at partition %s offset %s',
                       message.partition(), message.offset())
        return True
    claim = store.claim(event)
    if claim['action'] == 'skip':
        return True
    if claim['action'] == 'retry':
        return False
    token = str(UUID(claim['claim_token']))
    if claim.get('source_url') != event.source_url:
        raise ValueError('Database claim does not match event URL')
    try:
        caption = await asyncio.wait_for((retrieve or retrieve_caption)(event.source_url), timeout=45)
        result = {
            'caption': caption.caption, 'raw_html': caption.raw_html,
            'content_hash': hashlib.sha256(caption.caption.encode('utf-8')).hexdigest(),
            'retrieval_method': caption.method, 'extraction_version': VERSION,
            'candidates': [c.model_dump(mode='json') for c in extract_caption(caption.caption)],
        }
    except RetrievalError as exc:
        return store.finish(event, token, error_code=exc.code, error_message=exc.message)
    except TimeoutError:
        return store.finish(event, token, error_code='processing_timeout',
                     error_message='Caption processing took too long. Please retry this post.')
    except Exception as exc:
        logger.warning('Extraction failed for submission %s (%s)', event.submission_id, type(exc).__name__)
        return store.finish(event, token, error_code='processing_failed',
                     error_message='Caption processing failed. Please retry this post.')
    else:
        return store.finish(event, token, result=result)


def run(consumer, store, topic=TOPIC):
    waiting_for = None
    waiting_since = 0.0
    try:
        consumer.subscribe([topic])
        while True:
            message = consumer.poll(1.0)
            if message is None:
                continue
            if message.error():
                raise KafkaException(message.error())
            position = (message.topic(), message.partition(), message.offset())
            if not asyncio.run(process_message(message, store)):
                if waiting_for != position:
                    waiting_for, waiting_since = position, time.monotonic()
                if time.monotonic() - waiting_since > 150:
                    raise RuntimeError('Extraction claim unavailable; offset remains uncommitted. Restart the worker to resume.')
                consumer.seek(TopicPartition(*position))
                time.sleep(1)
                continue
            waiting_for = None
            committed = consumer.commit(message=message, asynchronous=False)
            for partition in committed or []:
                if partition.error:
                    raise KafkaException(partition.error)
    finally:
        consumer.close()


def main():
    logging.basicConfig(level=logging.INFO)
    def stop(signum, frame):
        raise KeyboardInterrupt()
    signal.signal(signal.SIGTERM, stop)
    store = WorkerStore.from_env()
    try:
        try:
            run(create_consumer(), store)
        except KeyboardInterrupt:
            pass
    finally:
        store.close()


if __name__ == '__main__':
    main()
