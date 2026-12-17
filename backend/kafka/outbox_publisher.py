"""Publish durable ingestion events independently of FastAPI requests."""

import logging
import os
import signal
import time

from .producer import create_producer, publish_event, publish_post_ingested
from .worker_store import WorkerStore

logger = logging.getLogger(__name__)


def publish_one(store, producer):
    """Claim one due event, publish its stored payload, then persist the result.

    Database failures propagate. The lease will expire and another publisher
    can resend the same event ID if acknowledgement could not be recorded.
    Confirmed delivery failure marks the submission failed for a user retry.
    """
    event = store.claim_publication()
    if event is None:
        return False
    try:
        send = publish_post_ingested if event['payload']['event_type'] == 'post.ingested' else publish_event
        send(producer, event['payload'])
    except Exception as exc:
        code = 'delivery_timeout' if isinstance(exc, TimeoutError) else 'delivery_failed'
        logger.warning('Publication failed for event %s (%s)', event['event_id'], type(exc).__name__)
        store.publication_result(event, code)
    else:
        store.publication_result(event)
        logger.info('Publication acknowledged for event %s', event['event_id'])
    return True


def run(store, producer):
    """Optional polling mode for local development without a reachable webhook."""
    waits = (1, 2, 5)
    idle = 0
    while True:
        if publish_one(store, producer):
            idle = 0
        else:
            time.sleep(waits[idle])
            idle = min(idle + 1, len(waits) - 1)


def main():
    logging.basicConfig(level=logging.INFO)
    mode = os.getenv('CRAVELOG_PUBLISHER_MODE', 'webhook')
    if mode == 'webhook':
        import uvicorn

        uvicorn.run('backend.kafka.publisher_webhook:app',
                    host=os.getenv('CRAVELOG_PUBLISHER_HOST', '127.0.0.1'),
                    port=int(os.getenv('CRAVELOG_PUBLISHER_PORT', '8010')))
        return
    if mode != 'poll':
        raise ValueError('CRAVELOG_PUBLISHER_MODE must be webhook or poll.')
    def stop(signum, frame):
        raise KeyboardInterrupt()
    signal.signal(signal.SIGTERM, stop)
    store = WorkerStore.from_env()
    producer = None
    try:
        producer = create_producer()
        try:
            run(store, producer)
        except KeyboardInterrupt:
            pass
    finally:
        if producer is not None:
            producer.flush(3)
        store.close()


if __name__ == '__main__':
    main()
