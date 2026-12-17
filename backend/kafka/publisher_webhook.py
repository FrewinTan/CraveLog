"""Authenticated Supabase notifications wake one durable outbox publisher.

Run on the worker host behind HTTPS, separately from the website's FastAPI app.
The webhook never publishes its request body; database claims remain authoritative.
"""

import asyncio
from contextlib import asynccontextmanager
import hmac
import json
import logging
import os
import threading
import time
from typing import Literal
from uuid import UUID

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from .outbox_publisher import publish_one
from .producer import TOPICS, create_producer
from .worker_store import WorkerStore

logger = logging.getLogger(__name__)
MAX_BODY_BYTES = 65536


class OutboxRecord(BaseModel):
    model_config = ConfigDict(extra='ignore')
    event_id: UUID
    event_type: Literal['post.ingested', 'food.saved']
    published_at: None = None


class OutboxInsert(BaseModel):
    model_config = ConfigDict(extra='ignore')
    type: Literal['INSERT']
    table: Literal['outbox_events']
    schema_name: Literal['public'] = Field(alias='schema')
    record: OutboxRecord


class Publisher:
    def __init__(self, store, producer):
        self.store, self.producer = store, producer
        self.wakeup = threading.Event()
        self.stopping = threading.Event()
        self.thread = threading.Thread(target=self.run, name='outbox-publisher', daemon=True)

    def start(self):
        self.thread.start()

    def notify(self):
        # Notifications coalesce instead of creating one task or connection per request.
        self.wakeup.set()

    def stop(self):
        self.stopping.set()
        self.wakeup.set()

    def run(self):
        # Drain at startup too: notifications received during downtime need no replay.
        while not self.stopping.is_set():
            try:
                while not self.stopping.is_set() and publish_one(self.store, self.producer):
                    pass
            except Exception:
                # Keep unacknowledged work durable; leases can be reclaimed later.
                logger.exception('Outbox drain failed; waiting for another webhook or restart')
            if self.stopping.is_set():
                break
            self.wakeup.wait()
            # Clear BEFORE draining, so an insert during the drain stays signalled.
            self.wakeup.clear()

    def close(self):
        self.stop()
        self.thread.join()
        try:
            self.producer.flush(3)
        finally:
            self.store.close()


def create_publisher():
    store = WorkerStore.from_env()
    try:
        producer = create_producer()
        metadata = producer.list_topics(timeout=10)
        for name in TOPICS:
            topic = metadata.topics.get(name)
            if topic is None or topic.error:
                raise RuntimeError(f'Kafka topic {name} is not ready. Start Kafka and create the topics first.')
        return Publisher(store, producer)
    except BaseException:
        store.close()
        raise


def create_app(publisher_factory=create_publisher):
    @asynccontextmanager
    async def lifespan(app):
        secret = os.getenv('CRAVELOG_WEBHOOK_SECRET', '')
        if len(secret) < 32 or not secret.isascii() or secret.strip() != secret:
            raise ValueError('Set CRAVELOG_WEBHOOK_SECRET to a private random ASCII token of at least 32 characters.')
        app.state.webhook_secret = secret.encode('ascii')
        publisher = publisher_factory()
        app.state.publisher = publisher
        publisher.start()
        try:
            yield
        finally:
            await asyncio.to_thread(publisher.close)

    app = FastAPI(title='CraveLog publisher webhook', lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)

    @app.get('/health')
    def health(request: Request):
        if not request.app.state.publisher.thread.is_alive():
            raise HTTPException(503, 'Publisher unavailable.')
        return {'status': 'ok'}

    @app.post('/webhooks/outbox', status_code=202)
    async def outbox(request: Request):
        timestamp = request.headers.get('X-CraveLog-Webhook-Timestamp', '')
        signature = request.headers.get('X-CraveLog-Webhook-Signature', '')
        signed = ('X-CraveLog-Webhook-Timestamp' in request.headers
                  or 'X-CraveLog-Webhook-Signature' in request.headers)
        if signed:
            if (not timestamp.isascii() or not timestamp.isdecimal() or len(timestamp) > 12
                    or abs(time.time() - int(timestamp)) > 300 or len(signature) != 64):
                raise HTTPException(403, 'Invalid webhook credentials.')
        else:
            # Compatibility with manually configured Supabase Database Webhooks.
            provided = request.headers.get('X-CraveLog-Webhook-Secret', '').encode('utf-8')
            if not hmac.compare_digest(provided, request.app.state.webhook_secret):
                raise HTTPException(403, 'Invalid webhook credentials.')
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > MAX_BODY_BYTES:
                raise HTTPException(413, 'Webhook payload is too large.')
            body.extend(chunk)
        if signed:
            expected = hmac.new(request.app.state.webhook_secret,
                                timestamp.encode('ascii') + b'.' + bytes(body), 'sha256').hexdigest()
            if not hmac.compare_digest(expected.encode('ascii'), signature.encode('utf-8')):
                raise HTTPException(403, 'Invalid webhook credentials.')
        try:
            OutboxInsert.model_validate(json.loads(body))
        except (ValueError, RecursionError):
            raise HTTPException(422, 'Expected an unpublished public.outbox_events INSERT notification.') from None
        publisher = request.app.state.publisher
        if not publisher.thread.is_alive():
            raise HTTPException(503, 'Publisher unavailable.')
        publisher.notify()
        return {'accepted': True}

    return app


app = create_app()
