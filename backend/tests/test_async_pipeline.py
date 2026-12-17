"""Opt-in full pipeline: real disposable Postgres + Kafka, fixture Instagram caption.

The HTTP transport stands in for PostgREST/auth only; every RPC executes the
actual schema function as its actual database role. No hosted account is used.
"""

import asyncio
import json
import os
import re
import subprocess
import time
from uuid import uuid4

import httpx
import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from backend.app import app
from backend.kafka.extraction_worker import create_consumer, process_message
from backend.kafka.outbox_publisher import publish_one
from backend.kafka.producer import create_producer
from backend.kafka.worker_store import WorkerStore
from backend.scraper import CaptionResult
from backend.supabase.auth import current_user
from backend.supabase.supabase_client import Settings, Supabase
from backend.tests.test_kafka import kafka_command


def database(sql):
    container = os.getenv('CRAVELOG_TEST_POSTGRES_CONTAINER')
    if container:
        command = ['docker', 'exec', '-i', container, 'psql', '-U', 'postgres', '-d', 'cravelog_test_pipeline']
    else:
        command = ['psql', os.environ['CRAVELOG_PIPELINE_DATABASE_URL']]
    return subprocess.run(command + ['-X', '-q', '-A', '-t', '-v', 'ON_ERROR_STOP=1'],
                          input=sql, text=True, capture_output=True, timeout=20, check=True).stdout.strip()


def literal(value):
    if value is None:
        return 'null'
    if isinstance(value, bool):
        return 'true' if value else 'false'
    text = json.dumps(value) if isinstance(value, (dict, list)) else str(value)
    return "'" + text.replace("'", "''") + "'"


@pytest.mark.skipif(os.getenv('CRAVELOG_PIPELINE_TESTS') != '1', reason='Requires disposable Postgres and Kafka')
def test_complete_background_pipeline_cache_and_user_retry(monkeypatch, tmp_path):
    assert database('select current_database();').startswith('cravelog_test_'), 'Use an isolated test database'
    monkeypatch.setenv('CRAVELOG_LOG_DIR', str(tmp_path / 'logs'))
    monkeypatch.setenv('KAFKA_BOOTSTRAP_SERVERS', '127.0.0.1:9092')
    monkeypatch.setenv('KAFKA_EXTRACTION_GROUP', f'test-pipeline-{uuid4().hex}')
    topic = f'test.pipeline.{uuid4().hex}'
    users = [str(uuid4()), str(uuid4())]
    session = {'user': users[0]}
    source = f'https://www.instagram.com/p/{uuid4().hex}/'

    def http(request):
        name = request.url.path.rsplit('/', 1)[-1]
        assert re.fullmatch(r'cravelog_[a-z_]+', name)
        body = json.loads(request.content)
        role = ('service_role' if request.headers.get('apikey') == 'sb_secret_test'
                else 'authenticated' if request.headers.get('Authorization') else 'anon')
        def argument(key, value):
            if key == 'p_food_ids':
                return 'array[' + ','.join(f'{literal(uid)}::uuid' for uid in value) + ']'
            return literal(value)
        args = ', '.join(f'{key} => {argument(key, value)}' for key, value in body.items())
        assert all(re.fullmatch(r'p_[a-z_]+', key) for key in body)
        sql = (f"begin; set local standard_conforming_strings = on; set local role {role}; "
               f"set local request.jwt.claim.sub = {literal(session['user'] if role != 'anon' else '')}; "
               f"select to_jsonb(public.{name}({args})); commit;")
        result = database(sql)
        return httpx.Response(200, content=(result or 'null').encode(), headers={'Content-Type': 'application/json'})

    def user(request: Request):
        request.state.access_token = 'test-token'
        return {'id': session['user'], 'name': 'Test', 'email': 'test@example.com', 'created_at': 'before'}

    producer = create_producer('127.0.0.1:9092')
    consumer = None
    store = WorkerStore('https://project.supabase.test', 'sb_secret_test',
                        httpx.Client(transport=httpx.MockTransport(http)))

    class IsolatedProducer:
        def produce(self, requested, **kwargs):
            assert requested == 'post.ingested'
            producer.produce(topic, **kwargs)

        def flush(self, timeout):
            return producer.flush(timeout)

    class OfflineProducer:
        def produce(self, *args, **kwargs):
            raise BufferError('fixture broker unavailable')

    async def caption(url):
        return CaptionResult('Restaurant: Pipeline Cafe\nToast — S$5', '<html/>', 'public_page_json')

    def extract(retrieve=caption):
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            message = consumer.poll(1)
            if message is None:
                continue
            assert message.error() is None
            assert asyncio.run(process_message(message, store, retrieve)) is True
            assert all(partition.error is None for partition in consumer.commit(message=message, asynchronous=False))
            return
        pytest.fail('Timed out waiting for the pipeline event')

    database('insert into auth.users(id) values ' + ','.join(f'({literal(uid)})' for uid in users) + ';')
    kafka_command('kafka-topics.sh', '--create', '--topic', topic, '--partitions', '1', '--replication-factor', '1')
    try:
        consumer = create_consumer()
        consumer.subscribe([topic])
        with TestClient(app, headers={'X-CraveLog-Request': '1'}) as client:
            app.state.supabase.http.close()
            app.state.supabase = Supabase(
                Settings('https://project.supabase.test', 'sb_publishable_test', 'http://127.0.0.1:5173', False),
                httpx.Client(transport=httpx.MockTransport(http)))
            app.dependency_overrides[current_user] = user
            queued = client.post('/api/submissions', json={'url': source})
            assert queued.status_code == 202
            sid = queued.json()['id']
            assert queued.json()['processing_stage'] == 'queued'
            assert publish_one(store, IsolatedProducer()) is True
            assert client.get(f'/api/submissions/{sid}').json()['processing_stage'] == 'extracting'
            extract()
            reviewed = client.get(f'/api/submissions/{sid}').json()
            assert reviewed['status'] == 'review' and reviewed['candidates'][0]['restaurant'] == 'Pipeline Cafe'
            corrections = reviewed['candidates']
            corrections[0]['restaurant'] = 'My correction'
            assert client.post(f'/api/submissions/{sid}/confirm', json={'candidates': corrections}).json()['status'] == 'saved'
            saved_food = client.get('/api/foods').json()[0]
            assert saved_food['restaurant'] == 'My correction'
            shared = client.post('/api/forum/posts', json={'title': 'My weekend collection', 'body': 'A fixture collection', 'food_ids': [saved_food['id']]})
            assert shared.status_code == 201
            post_id = shared.json()['id']
            assert shared.json()['collection'][0]['restaurant'] == 'My correction'
            assert 'evidence' not in shared.text and 'raw_html' not in shared.text

            session['user'] = users[1]
            assert client.get(f'/api/submissions/{sid}').status_code == 404
            public_post = client.get(f'/api/forum/posts/{post_id}')
            assert public_post.status_code == 200
            assert public_post.json()['post']['collection'][0]['restaurant'] == 'My correction'
            assert client.post(f'/api/forum/posts/{post_id}/vote', json={'value': 1}).json()['score'] == 1
            comment = client.post(f'/api/forum/posts/{post_id}/comments', json={'body': 'What would you order?'})
            assert comment.status_code == 201
            assert client.get(f'/api/forum/posts/{post_id}').json()['comments'][0]['body'] == 'What would you order?'
            cached_id = client.post('/api/submissions', json={'url': source}).json()['id']
            assert publish_one(store, IsolatedProducer()) is True
            async def forbidden(url):
                raise AssertionError('A cache hit fetched Instagram again')
            extract(forbidden)
            cached = client.get(f'/api/submissions/{cached_id}').json()
            assert cached['status'] == 'review'
            assert cached['candidates'][0]['restaurant'] == 'Pipeline Cafe'
            assert client.get('/api/foods').json() == []

            failed_url = f'https://www.instagram.com/p/{uuid4().hex}/'
            failed_id = client.post('/api/submissions', json={'url': failed_url}).json()['id']
            assert publish_one(store, OfflineProducer()) is True
            failed = client.get(f'/api/submissions/{failed_id}').json()
            assert failed['status'] == 'failed' and failed['error_code'] == 'delivery_failed'
            retried = client.post('/api/submissions', json={'url': failed_url, 'retry': True, 'retry_of': failed_id})
            retry_id = retried.json()['id']
            assert retry_id != failed_id and retried.status_code == 202
            assert client.get(f'/api/submissions/{failed_id}').json()['status'] == 'failed'
            assert publish_one(store, IsolatedProducer()) is True
            extract()
            assert client.get(f'/api/submissions/{retry_id}').json()['status'] == 'review'
            assert publish_one(store, IsolatedProducer()) is False
    finally:
        app.dependency_overrides.pop(current_user, None)
        if consumer is not None:
            consumer.close()
        producer.flush(3)
        store.close()
        kafka_command('kafka-topics.sh', '--delete', '--topic', topic, check=False)
        database('delete from auth.users where id in (' + ','.join(literal(uid) for uid in users) + ');')
