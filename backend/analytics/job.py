"""Consume food.saved notifications, calculate private notebook statistics, then exit."""

import fcntl
import logging
import os
from pathlib import Path
import time
from uuid import UUID

from backend.kafka.worker_store import WorkerStore

logger = logging.getLogger(__name__)
TOPIC = 'food.saved'
BATCH_DELAY_SECONDS = 30


def summarize(spark, foods):
    from pyspark.sql import functions as F

    frame = spark.createDataFrame(foods, 'restaurant string, cuisine string, dish_count long').cache()
    try:
        totals = frame.agg(F.count('*').alias('saved_foods'), F.sum('dish_count').alias('dishes')).first()

        def top(column):
            return [row.asDict() for row in (
                frame.select(F.trim(F.col(column)).alias('name'))
                .where(F.col('name').isNotNull() & (F.col('name') != ''))
                .groupBy('name').count().orderBy(F.desc('count'), 'name').limit(5).collect()
            )]

        return {'saved_foods': totals.saved_foods, 'dishes': totals.dishes or 0,
                'cuisines': top('cuisine'), 'restaurants': top('restaurant')}
    finally:
        frame.unpersist()


def process_batch(batch, batch_id, spark, store):
    # Bound requests; only UUIDs reach Postgres. Kafka does not supply account IDs or food data.
    ids = batch.where("event_type = 'food.saved' AND schema_version = 1").select('event_id').distinct()
    pending = []

    def save():
        for snapshot in store.analytics_snapshot(pending):
            summary = summarize(spark, snapshot['foods'])
            store.analytics_store(snapshot['owner_id'], snapshot['revision'], summary)

    for row in ids.toLocalIterator():
        try:
            pending.append(str(UUID(row.event_id)))
        except (ValueError, TypeError, AttributeError):
            logger.warning('Skipped malformed analytics event ID')
            continue
        if len(pending) == 100:
            save()
            pending.clear()
    if pending:
        save()


def run(spark, store, checkpoint):
    from pyspark.sql import functions as F

    stream = (spark.readStream.format('kafka')
              .option('kafka.bootstrap.servers', os.getenv('KAFKA_BOOTSTRAP_SERVERS', '127.0.0.1:9092'))
              .option('subscribe', TOPIC).option('startingOffsets', 'earliest')
              .option('maxOffsetsPerTrigger', 100).option('kafka.fetch.max.bytes', 1048576).load())
    events = stream.select(F.from_json(F.col('value').cast('string'),
                           'event_id string, event_type string, schema_version int').alias('event')).select('event.*')
    process_stream(events, spark, store, checkpoint)


def process_stream(events, spark, store, checkpoint):
    query = (events.writeStream.foreachBatch(lambda batch, number: process_batch(batch, number, spark, store))
             .option('checkpointLocation', str(checkpoint)).trigger(availableNow=True).start())
    query.awaitTermination()


def _default_checkpoint() -> Path:
    configured = os.getenv('CRAVELOG_SPARK_CHECKPOINT')
    if configured:
        return Path(configured)
    data_dir = Path('/data')
    if data_dir.is_dir() and os.access(data_dir, os.W_OK):
        return data_dir / 'checkpoint'
    return Path(__file__).resolve().parents[2] / 'logs' / 'spark-checkpoint'


def _create_watcher():
    from confluent_kafka import Consumer, OFFSET_END, TopicPartition

    consumer = Consumer({
        'bootstrap.servers': os.getenv('KAFKA_BOOTSTRAP_SERVERS', '127.0.0.1:9092'),
        'group.id': os.getenv('KAFKA_ANALYTICS_WATCH_GROUP', 'cravelog-analytics-watch-v1'),
        'enable.auto.commit': False,
    })
    consumer.assign([TopicPartition(TOPIC, 0, OFFSET_END)])
    return consumer


def _drain_watcher(consumer):
    while True:
        msg = consumer.poll(0)
        if msg is None:
            break


def watch_and_run(spark, store, checkpoint, *, watcher=None, delay=None, run_fn=run, clock=time.monotonic):
    """Drain at startup, then debounce food.saved events with a 30s reset timer before running Spark."""
    wait_seconds = max(0.0, float(BATCH_DELAY_SECONDS if delay is None else delay))
    own_watcher = watcher is None
    consumer = _create_watcher() if own_watcher else watcher
    try:
        # Process any events that arrived while offline, then clear the watcher's pre-run buffer.
        run_fn(spark, store, checkpoint)
        _drain_watcher(consumer)
        while True:
            msg = consumer.poll(1.0)
            if msg is None or msg.error():
                continue
            logger.info('food.saved received; waiting %gs of quiet time before running Spark', wait_seconds)
            deadline = clock() + wait_seconds
            while True:
                remaining = deadline - clock()
                if remaining <= 0:
                    break
                next_msg = consumer.poll(remaining)
                if next_msg is None:
                    break
                if not next_msg.error():
                    deadline = clock() + wait_seconds
                    logger.info('New food.saved received; resetting %gs timer', wait_seconds)
            run_fn(spark, store, checkpoint)
    finally:
        if own_watcher:
            consumer.close()


def main(argv=None):
    import signal
    import sys
    import pyspark
    from pyspark.sql import SparkSession

    args = sys.argv[1:] if argv is None else argv
    watch = '--watch' in args
    logging.basicConfig(level=logging.INFO)
    def stop(signum, frame):
        raise KeyboardInterrupt()
    signal.signal(signal.SIGTERM, stop)
    checkpoint = _default_checkpoint()
    checkpoint.parent.mkdir(parents=True, exist_ok=True)
    # One scheduled run per checkpoint volume, including manually launched runs.
    with (checkpoint.parent / 'analytics.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            logger.info('Analytics is already running; skipped this invocation')
            return
        store = WorkerStore.from_env()
        spark = None
        try:
            builder = (SparkSession.builder.appName('CraveLog analytics')
                       .config('spark.sql.shuffle.partitions', '1').config('spark.ui.enabled', 'false')
                       .config('spark.sql.session.timeZone', 'UTC'))
            submit_args = os.getenv('PYSPARK_SUBMIT_ARGS', '')
            if '--packages' not in submit_args:
                builder = (builder.master('local[1]')
                           .config('spark.driver.memory', '768m')
                           .config('spark.jars.packages',
                                   f'org.apache.spark:spark-sql-kafka-0-10_2.13:{pyspark.__version__}'))
            spark = builder.getOrCreate()
            try:
                if watch:
                    delay = float(os.getenv('CRAVELOG_SPARK_BATCH_DELAY_SECONDS', str(BATCH_DELAY_SECONDS)))
                    watch_and_run(spark, store, checkpoint, delay=delay)
                else:
                    run(spark, store, checkpoint)
            except KeyboardInterrupt:
                pass
        finally:
            if spark is not None:
                spark.stop()
            store.close()


if __name__ == '__main__':
    main()
