"""Fast contract tests plus opt-in real Spark and PostgreSQL regression tests."""

import json
import os
import subprocess
from unittest.mock import Mock
from uuid import uuid4

import pytest

from backend.analytics import job


def test_saved_food_publishes_to_its_topic_with_food_key():
    from backend.kafka.producer import publish_event
    producer = Mock()
    event = {'event_type': 'food.saved', 'schema_version': 1, 'event_id': str(uuid4()),
             'food_id': str(uuid4()), 'submission_id': str(uuid4()), 'revision': 1}
    def flush(timeout):
        producer.produce.call_args.kwargs['on_delivery'](None, Mock())
        return 0
    producer.flush.side_effect = flush
    publish_event(producer, event)
    assert producer.produce.call_args.args == ('food.saved',)
    assert producer.produce.call_args.kwargs['key'] == event['food_id'].encode()
    assert json.loads(producer.produce.call_args.kwargs['value']) == event
    for bad in [{**event, 'food_id': ''}, {**event, 'event_type': 'untrusted'}]:
        with pytest.raises(ValueError):
            publish_event(producer, bad)


def test_analytics_delivery_uses_generic_publisher_and_persists_failures(monkeypatch):
    from backend.kafka import outbox_publisher
    event = {'payload': {'event_type': 'food.saved'}, 'event_id': str(uuid4())}
    store = Mock()
    store.claim_publication.return_value = event
    send = Mock(side_effect=TimeoutError())
    monkeypatch.setattr(outbox_publisher, 'publish_event', send)
    assert outbox_publisher.publish_one(store, Mock())
    store.publication_result.assert_called_once_with(event, 'delivery_timeout')


def test_watch_waits_30s_and_resets_timer_when_new_events_arrive():
    valid_msg = Mock(error=lambda: None)
    error_msg = Mock(error=lambda: 'broker_error')
    now = [100.0]
    # Startup drain: [None], idle poll(1.0): None, first event arrives at t=100: valid_msg (deadline=130),
    # at t=110 a second valid_msg arrives -> resets deadline to 140,
    # at t=115 an error_msg arrives -> does NOT reset deadline (remaining is 25s),
    # at t=140 poll(25) returns None -> Spark runs once!
    events = [
        (0.0, None),
        (0.0, None),
        (0.0, valid_msg),
        (10.0, valid_msg),
        (5.0, error_msg),
        (25.0, None),
    ]
    steps = iter(events)
    timeouts = []
    watcher = Mock()
    def poll(timeout):
        timeouts.append(timeout)
        try:
            elapsed, item = next(steps)
            now[0] += elapsed
            return item
        except StopIteration:
            raise KeyboardInterrupt
    watcher.poll.side_effect = poll
    runs = []
    with pytest.raises(KeyboardInterrupt):
        job.watch_and_run('spark', 'store', 'checkpoint', watcher=watcher,
                          run_fn=lambda *args: runs.append(args), clock=lambda: now[0])
    # 1 startup drain run + 1 debounced run after valid events settled.
    assert len(runs) == 2
    assert timeouts == [0, 1.0, 1.0, 30.0, 30.0, 25.0, 1.0]


@pytest.fixture(scope='module')
def spark():
    if os.getenv('CRAVELOG_SPARK_TESTS') != '1':
        pytest.skip('Set CRAVELOG_SPARK_TESTS=1; requires optional PySpark and Java 17+')
    from pyspark.sql import SparkSession
    builder = (SparkSession.builder.master('local[1]').appName('CraveLog analytics tests')
               .config('spark.ui.enabled', 'false').config('spark.sql.shuffle.partitions', '1')
               .config('spark.driver.memory', '768m'))
    if os.getenv('CRAVELOG_SPARK_KAFKA_SERVERS'):
        builder = builder.config('spark.jars.packages', 'org.apache.spark:spark-sql-kafka-0-10_2.13:4.0.4')
    if os.getenv('CRAVELOG_SPARK_IVY'):
        builder = builder.config('spark.jars.ivy', os.environ['CRAVELOG_SPARK_IVY'])
    session = builder.getOrCreate()
    session.sparkContext.setLogLevel('ERROR')
    yield session
    session.stop()


def test_spark_counts_current_foods_and_handles_empty_or_missing_details(spark):
    foods = [
        {'restaurant': ' Cafe ', 'cuisine': 'Thai', 'dish_count': 2},
        {'restaurant': 'Cafe', 'cuisine': 'Thai', 'dish_count': 1},
        {'restaurant': None, 'cuisine': ' ', 'dish_count': 0},
    ]
    assert job.summarize(spark, foods) == {
        'saved_foods': 3, 'dishes': 3, 'cuisines': [{'name': 'Thai', 'count': 2}],
        'restaurants': [{'name': 'Cafe', 'count': 2}],
    }
    assert job.summarize(spark, []) == {'saved_foods': 0, 'dishes': 0, 'cuisines': [], 'restaurants': []}


def test_spark_notification_replay_does_not_increment_totals(spark):
    event_id, owner = str(uuid4()), str(uuid4())
    batch = spark.createDataFrame([
        (event_id, 'food.saved', 1), (event_id, 'food.saved', 1),
        ('invalid', 'food.saved', 1), (str(uuid4()), 'post.ingested', 1),
    ], 'event_id string, event_type string, schema_version int')
    store = Mock()
    snapshot = {'owner_id': owner, 'revision': 2,
                'foods': [{'restaurant': 'Edited', 'cuisine': 'Malay', 'dish_count': 1}]}
    store.analytics_snapshot.side_effect = [[snapshot], []]
    job.process_batch(batch, 0, spark, store)
    job.process_batch(batch, 0, spark, store)
    assert store.analytics_snapshot.call_args_list[0].args[0] == [event_id]
    store.analytics_store.assert_called_once_with(owner, 2, {
        'saved_foods': 1, 'dishes': 1, 'cuisines': [{'name': 'Malay', 'count': 1}],
        'restaurants': [{'name': 'Edited', 'count': 1}],
    })


@pytest.mark.skipif(not os.getenv('CRAVELOG_SPARK_DATABASE_URL'), reason='Requires disposable analytics Postgres')
def test_real_spark_to_database_handles_replay_and_edits(spark, monkeypatch, tmp_path):
    import httpx
    from backend.kafka.worker_store import WorkerStore
    url = os.environ['CRAVELOG_SPARK_DATABASE_URL']
    def sql(source):
        container = os.getenv('CRAVELOG_TEST_POSTGRES_CONTAINER')
        command = (['docker', 'exec', '-i', container, 'psql', '-U', 'postgres', '-d', 'cravelog_test_pipeline']
                   if container else ['psql', url])
        result = subprocess.run(command + ['-X', '-qAt', '-v', 'ON_ERROR_STOP=1'],
                                input=source, capture_output=True, text=True, timeout=15, check=True)
        return result.stdout.strip()
    assert sql('select current_database()').startswith('cravelog_test_')
    owner = str(uuid4())
    sql(f"insert into auth.users(id) values ('{owner}');")
    try:
        sql(f"""select set_config('request.jwt.claim.sub','{owner}',false);
         select public.cravelog_begin('https://www.instagram.com/p/sparkintegration/');
         select public.cravelog_ready(id,'caption','html','hash','public_page_json','v1',
          '[{{"id":"one","restaurant":"Original","cuisine":"Thai","dishes":[]}}]') from public.submissions where owner_id='{owner}';
         select public.cravelog_confirm(id,'[{{"id":"one","restaurant":"Original","cuisine":"Thai","dishes":[]}}]') from public.submissions where owner_id='{owner}';""")
        def handle(request):
            name = request.url.path.rsplit('/', 1)[-1]
            assert name in {'cravelog_worker_analytics_snapshot', 'cravelog_worker_analytics_store',
                            'cravelog_worker_publish_claim', 'cravelog_worker_publish_result'}
            body = json.loads(request.content)
            def literal(value):
                if value is None:
                    return 'null'
                text = json.dumps(value) if isinstance(value, dict) else str(value)
                return "'" + text.replace("'", "''") + "'"
            args = ','.join(key + '=>' + ('array[' + ','.join(literal(v)+'::uuid' for v in value) + ']'
                             if key == 'p_event_ids' else literal(value)) for key, value in body.items())
            result = sql(f'begin; set local role service_role; select to_jsonb(public.{name}({args})); commit;')
            return httpx.Response(200, content=(result or 'null').encode(), headers={'Content-Type': 'application/json'})
        with httpx.Client(transport=httpx.MockTransport(handle)) as http:
            store = WorkerStore('https://project.supabase.test','sb_secret_test',http)
            def batch():
                ids = json.loads(sql(f"select jsonb_agg(event_id) from public.outbox_events where owner_id='{owner}' and event_type='food.saved';"))
                return spark.createDataFrame([(eid,'food.saved',1) for eid in ids], 'event_id string,event_type string,schema_version int')
            servers = os.getenv('CRAVELOG_SPARK_KAFKA_SERVERS')
            admin, topic = None, None
            try:
                if servers:
                    from confluent_kafka.admin import AdminClient, NewTopic
                    from backend.kafka.producer import create_producer
                    from backend.kafka.outbox_publisher import publish_one
                    admin = AdminClient({'bootstrap.servers': servers})
                    topic = 'test.spark.' + uuid4().hex
                    admin.create_topics([NewTopic(topic, num_partitions=1, replication_factor=1)])[topic].result(15)
                    monkeypatch.setattr(job, 'TOPIC', topic)
                    monkeypatch.setenv('KAFKA_BOOTSTRAP_SERVERS', servers)
                    producer = create_producer(servers)
                    # Let a fresh test broker initialize its idempotent-producer coordinator.
                    producer.produce(topic, value=b'{}')
                    assert producer.flush(15) == 0
                    class IsolatedProducer:
                        def produce(self, requested, **kwargs):
                            assert requested == 'food.saved'
                            producer.produce(topic, **kwargs)
                        def flush(self, timeout):
                            return producer.flush(timeout)
                    def execute():
                        while publish_one(store, IsolatedProducer()):
                            pass
                        job.run(spark, store, tmp_path/'checkpoint')
                else:
                    def execute():
                        job.process_batch(batch(), 0, spark, store)
                execute()
                execute()
                assert sql(f"select summary->>'saved_foods' from public.food_analytics where owner_id='{owner}'") == '1'
                sql(f"select set_config('request.jwt.claim.sub','{owner}',false); select public.cravelog_edit_food(id,'{{\"id\":\"one\",\"restaurant\":\"Edited\",\"cuisine\":\"Malay\",\"dishes\":[]}}') from public.foods where owner_id='{owner}';")
                execute()
                summary = json.loads(sql(f"select summary from public.food_analytics where owner_id='{owner}'"))
                assert summary['saved_foods'] == 1
                assert summary['cuisines'] == [{'name':'Malay','count':1}]
                assert summary['restaurants'] == [{'name':'Edited','count':1}]
            finally:
                if admin is not None and topic is not None:
                    admin.delete_topics([topic])[topic].result(15)
    finally:
        sql(f"delete from auth.users where id='{owner}';")


def test_spark_available_now_resumes_checkpoint_without_recounting_files(spark, tmp_path):
    folder = tmp_path / 'events'
    folder.mkdir()
    checkpoint = tmp_path / 'checkpoint'
    event = {'event_id': str(uuid4()), 'event_type': 'food.saved', 'schema_version': 1}
    (folder/'first.json').write_text(json.dumps(event)+'\n')
    store = Mock()
    snapshot = {'owner_id': str(uuid4()), 'revision': 1,
                'foods': [{'restaurant':'Cafe','cuisine':'Thai','dish_count':1}]}
    store.analytics_snapshot.return_value = [snapshot]
    def run():
        events = spark.readStream.schema('event_id string,event_type string,schema_version int').json(str(folder))
        job.process_stream(events, spark, store, checkpoint)
    run()
    assert store.analytics_store.call_count == 1
    run()
    assert store.analytics_store.call_count == 1
    assert (checkpoint/'offsets'/'0').exists()
