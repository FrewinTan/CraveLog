# Spark notebook insights

Signed-in food saves now use this optional analytics flow:

```text
Review/save or edit food → foods + food.saved outbox event (one transaction)
→ webhook wakes publisher → Kafka food.saved → scheduled Spark job
→ private food_analytics summary → GET /api/analytics → Insights tab
```

The job calculates saved food/dish totals and the top five cuisine and restaurant names for each account. Community copies count as saved entries; names are grouped after trimming whitespace, not resolved to canonical restaurant identities. Stars do not enqueue analytics work. Guests remain browser-only and have no server analytics. The Insights tab loads only when opened and never polls.

Kafka events are notifications: Spark resolves their owner IDs in the database and loads a consistent snapshot of that account's current saved food. It therefore counts current entries rather than event deliveries; duplicates, edited food, and repeated runs cannot inflate totals. Revision checks prevent an old result from replacing a newer one, and edits during calculation remain pending. Account deletion cascades to analytics. The API uses the user's JWT/RLS; only workers can read cross-account snapshots or store results.

## Setup on the server

No hosted database changes happen automatically. On the small AWS instance, `deploy/compose.aws-free.yaml` already runs the analytics service continuously in watch mode, so only steps 1, 2 and 5 apply. On the larger instance, follow every step.

1. Apply the updated `backend/supabase/schema/webhook_retry.sql` in Supabase if you use durable webhooks, then apply `backend/supabase/schema/analytics.sql`. For a fresh project, install the core/forum schemas first. This adds the `food.saved` event type, private summary table, food triggers and worker RPCs, and queues one refresh for each existing notebook. Reapplying analytics.sql does not duplicate that backfill. Keep the existing Vault URL/secret and Cron job.
2. Update the main stack using `sudo docker compose up -d --build --wait`. The topic-init service now creates both `post.ingested` and `food.saved`. If updating an existing stack, force the one-shot initializer to run again with `sudo docker compose up -d --force-recreate topic-init`, then restart publisher/extraction. Analytics delivery failures back off and retry without marking saved submissions failed. Ingestion retains its three-second delivery behavior.
3. Build and run Spark once:

   ```bash
   sudo docker compose --profile analytics build analytics
   sudo docker compose --profile analytics run --rm -T analytics
   ```

   Spark 4.0.4 runs locally with one execution thread, a 768 MiB JVM heap and a 2 GiB container ceiling. These are limits, not a guarantee of peak usage; measure with `docker stats`. No Spark master/worker cluster or public UI port is needed. Spark and its Java runtime are in a separate image and are not installed into the API. The first run downloads the version-matched Kafka connector from Maven; subsequent runs reuse the `spark-ivy` volume. The `spark-data` volume retains checkpoints and the single-job lock. Never share one checkpoint between different queries.
4. To run hourly, check that `WorkingDirectory` in `deploy/cravelog-analytics.service` matches your server checkout (default `/home/ubuntu/CraveLog`), then install the timer:

   ```bash
   sudo cp deploy/cravelog-analytics.service deploy/cravelog-analytics.timer /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now cravelog-analytics.timer
   sudo systemctl start cravelog-analytics.service
   sudo journalctl -u cravelog-analytics.service -n 100
   ```

   The timer launches an AvailableNow job, drains the available backlog, then exits. It does not keep a Spark JVM running while idle. A volume lock prevents overlapping manual/scheduled runs. The service requires the main Compose stack to be running; it does not start a second broker. A failed run leaves offsets uncommitted for the next run. The insights Refresh button reads stored results; it does not launch Spark.
5. Sign in, review/save a food, wait for publication, and run the job or wait for the timer. Open **Insights** below My Food in the sidebar. Edits appear after the next job. No service-role key is exposed to the browser.

## Local development

For local development, create the second topic on your development broker:

```bash
docker compose -f backend/kafka/compose.yaml exec -T kafka /opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:9092 --create --if-not-exists --topic food.saved --partitions 1 --replication-factor 1
```

Install `backend/analytics/requirements.txt` into a separate virtual environment with Java 17+, then run `spark-submit --master 'local[1]' --driver-memory 768m --packages org.apache.spark:spark-sql-kafka-0-10_2.13:4.0.4 backend/analytics/job.py` from the repository root. Export the worker environment, `PYTHONPATH` pointing at the repository, and `CRAVELOG_SPARK_CHECKPOINT` to a persistent writable path. These standalone commands do not load `.env` automatically.

## Limits and recovery

The small-server snapshot limit is 10,000 food entries across the accounts touched by one batch (at most 100 notifications). Larger workloads need a partitioned snapshot reader rather than collecting more records into the driver. Run the timer more frequently than Kafka's retention window (seven days locally; managed providers may differ). Offset loss fails explicitly instead of silently skipping records. If checkpoints or retained events are lost, stop the timer, queue fresh notebook notifications as postgres using the query below, choose a fresh checkpoint path via `CRAVELOG_SPARK_CHECKPOINT` in `.env`, and rerun. Keep the old checkpoint as a backup until verified.

```sql
select public.cravelog_enqueue_food_analytics(f)
from (select distinct on (owner_id) * from public.foods order by owner_id,id) f;
```

## Tests

Test optional Spark calculations with `CRAVELOG_SPARK_TESTS=1 python -m pytest backend/tests/test_analytics.py -q -k spark` in the Spark environment. The real database test additionally requires `CRAVELOG_SPARK_DATABASE_URL` pointing to a disposable database named `cravelog_test_*` with all schemas applied. It never uses hosted credentials.

Sources: [Spark Kafka connector](https://spark.apache.org/docs/4.0.4/streaming/structured-streaming-kafka-integration.html), [AvailableNow and checkpoints](https://spark.apache.org/docs/4.0.4/streaming/apis-on-dataframes-and-datasets.html).

← [Back to README](../README.md)
