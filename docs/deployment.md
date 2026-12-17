# Deployment

## Deploy on AWS EC2

The root `compose.yaml` runs the built React website, FastAPI, Kafka, the outbox publisher and the extraction worker on one Ubuntu EC2 instance. Caddy serves the site over HTTPS. Supabase remains the managed database and Auth service, so no database container is needed. This is a single-broker deployment, not a highly available cluster.

Choose one of two sizes:

| Instance | Memory | Compose files | Spark insights |
| --- | --- | --- | --- |
| Small, e.g. `t3.micro` | 1 GB + 4 GB swap | `compose.yaml` + `deploy/compose.aws-free.yaml` | Runs continuously in watch mode with a 384 MiB driver |
| Larger, e.g. `m7i-flex.large` | 8 GB | `compose.yaml` | Runs hourly from a systemd timer ([analytics.md](analytics.md)) |

The small option fits within free-tier instance types, but relies on swap and lower memory limits, so expect it to be slow under load. Check which instance types your AWS plan covers, and note that AWS bills public IPv4 addresses separately from the instance.

1. **Launch the instance.** Use an Ubuntu 24.04 LTS AMI and a 30 GB gp3 root volume. In the security group, allow inbound **80** and **443** from anywhere and **22** from your IP only. Do not open 8000, 8010, 9092 or 9093. Attach an Elastic IP so the address survives restarts, and point an A record for your domain or subdomain at it.
2. **Prepare the host.** SSH in, clone the repository, then run the bootstrap script. It adds a 4 GB swap file (skipped if one exists) and installs Docker Engine with the Compose plugin:

   ```bash
   git clone <your-repo-url> CraveLog && cd CraveLog
   bash deploy/aws-free-setup.sh
   ```

3. **Configure secrets.** Create `.env` from `deploy/aws.env.example`. Enter the real Supabase values, your hostname **without `https://`**, and a fresh webhook secret from `openssl rand -hex 32`. Run `chmod 600 .env`. Never commit this file.
4. **Prepare Supabase.** For a fresh project, apply `backend/supabase/schema/schema.sql`, then `forum.sql`, then `analytics.sql`. Existing projects apply only the feature updates they lack; never rerun the fresh schemas on existing tables.
5. **Start the stack** from the repository root:

   ```bash
   # Small instance
   sudo docker compose -f compose.yaml -f deploy/compose.aws-free.yaml up -d --build --wait
   # Larger instance
   sudo docker compose up -d --build --wait

   sudo docker compose ps
   ```

   Caddy serves the built frontend, proxies `/api/*` to FastAPI and `/webhooks/outbox` to the publisher, and obtains HTTPS certificates for your hostname. Kafka and the Python services are private to the Compose network. The one-shot `topic-init` creates the `post.ingested` and `food.saved` topics; seeing it exit with code 0 is normal. The publisher checks Kafka and topic readiness before claiming database work, including after restarts.
6. **Configure Supabase Auth.** Set the Site URL to `https://YOUR_HOSTNAME` and allow the exact callbacks `https://YOUR_HOSTNAME/` and `https://YOUR_HOSTNAME/?reset=1`. Set up custom SMTP for public sign-up emails and a minimum password length of 12. The API uses HTTPS-only cookies.
7. **Configure webhook retries** as described in the next section, using **`https://YOUR_HOSTNAME/webhooks/outbox`** as the receiver URL. The API receives only the publishable key; the worker key is passed only to the publisher, extraction and analytics containers.
8. **Verify** `/api/health`, sign-up, confirmation, password recovery, one link through review and save, food edits, favourites and forum actions. `/api/health` only checks liveness; it does not confirm that Supabase or Instagram is reachable. Instagram may reject requests from cloud IP addresses, which appears as a caption-retrieval failure.

Resource bounds on the larger instance: one API process (at most 16 concurrent connections/tasks), one publisher thread and one serial extraction consumer. Kafka's JVM heap is capped at 512 MiB inside a 2 GiB container; the API and extraction containers each have 512 MiB limits, publisher 384 MiB and web 128 MiB. `deploy/compose.aws-free.yaml` lowers these for a 1 GB instance (Kafka 640 MiB with a 256 MiB heap, API and extraction 256 MiB, publisher 192 MiB, web 96 MiB, analytics 768 MiB). These are ceilings, not measured usage. Runtime images omit pytest and Node. Kafka prefetch is limited to approximately 1 MiB of queued message data; the frontend checks pending status every five seconds, pauses while hidden, and refreshes immediately when visible again. Idle publishers do not query Supabase.

Kafka data, API logs and Caddy certificates use persistent named volumes. Kafka retains data for up to seven days and approximately 1 GiB **per partition**, with 32 MiB segments; capacity limits can retire older events, so monitor lag and disk usage. Container logs rotate at 10 MiB with two files; API logs keep their 5 MiB/four-file rotation. Keep Supabase backups and consider EBS snapshots of the instance. Do not use `docker compose down -v` on production: it removes persisted volumes.

Updates and diagnostics (add `-f compose.yaml -f deploy/compose.aws-free.yaml` on the small instance):

```bash
git pull
sudo docker compose up -d --build --wait
sudo docker compose logs --tail=100 publisher extraction api
sudo docker stats --no-stream
```

Use the root Compose file only for deployment; `backend/kafka/compose.yaml` is the localhost broker for development.

To verify the stack in disposable containers locally (Docker required):

```bash
CRAVELOG_DOCKER_TESTS=1 backend/.venv/bin/python -m pytest backend/tests/test_aws_deployment.py -q
```

This test uses fake credentials, unique volumes and random localhost ports; it does not use the real root `.env` or modify hosted Supabase. It checks HTTPS/static serving, API routing, signed webhook routing, private ports, unprivileged API execution and exclusion of test packages from runtime images. It tests the base `compose.yaml`; a passing run is not a completed AWS deployment. The `AWS deployment smoke test` workflow runs it on every push.

Sources: [Amazon EC2 security groups](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ec2-security-groups.html), [Elastic IP addresses](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/elastic-ip-addresses-eip.html), [Docker startup dependencies](https://docs.docker.com/compose/how-tos/startup-order), [Caddy automatic HTTPS](https://caddyserver.com/docs/automatic-https).

## Supabase outbox webhook with durable retries

The publisher defaults to **webhook mode**. A receiver on the worker host wakes a single publisher thread; it does not poll while idle. Supabase stores retry state and schedules notification redelivery, so retrying still works when the worker server is offline. The website/API never needs a Kafka connection.

1. Deploy the receiver behind HTTPS. Set `CRAVELOG_PUBLISHER_MODE=webhook` and `CRAVELOG_WEBHOOK_SECRET` in the worker environment. Generate a private secret with `python3 -c "import secrets; print(secrets.token_hex(32))"`. The receiver defaults to `127.0.0.1:8010`, overridable with `CRAVELOG_PUBLISHER_HOST` and `CRAVELOG_PUBLISHER_PORT`. Forward the public path `/webhooks/outbox` to `http://127.0.0.1:8010/webhooks/outbox`, preserving body bytes and headers. Only HTTPS port 443 needs inbound access; ports 8010 and 9092 remain private. Supabase cannot reach your server's localhost address directly.
2. In hosted Supabase enable **pg_net**, **pgcrypto** (in the `extensions` schema), **Vault**, and **Cron / pg_cron**. Store these two secrets using Vault's Dashboard interface:

   | Vault name | Value |
   | --- | --- |
   | `cravelog_publisher_webhook_url` | Full HTTPS URL, e.g. `https://publisher.example.com/webhooks/outbox` |
   | `cravelog_publisher_webhook_secret` | Exactly the same random secret as the worker's `CRAVELOG_WEBHOOK_SECRET` |

3. Disable/delete the old manually created **Database Webhook on outbox INSERT**, if any. The retry script installs its own INSERT trigger; using both sends redundant notifications. If you previously placed the secret directly in queued HTTP headers, choose a new secret for both Vault and the worker during this switch.
4. Run `backend/supabase/schema/webhook_retry.sql` once as the project owner in SQL Editor, followed by `backend/supabase/schema/webhook_retry_schedule.sql`. These preserve existing records, create a private `outbox_webhook_deliveries` ledger, install an INSERT trigger and register the `cravelog-webhook-retries` job. **Do not run `tests/webhook_bootstrap.sql` on hosted Supabase**; it only provides fake HTTP/Vault services for local tests.
5. Restart the publisher (`npm run dev:publisher` locally, or `sudo docker compose restart publisher` on the server) and submit a link while signed in. The first HTTP notification is queued immediately in the submission transaction and sent asynchronously after commit. The endpoint returns HTTP 202 for a validated wake-up. `published_at` still records actual Kafka acknowledgement.

Failed or timed-out notifications retry with **1, 2, 4, 8, 16, then 30-minute** delays, capped at 30 minutes. Retries keep the same event ID and do not create a new submission or outbox event. Supabase Cron checks due delivery records once a minute; actual dispatch may be up to about a minute later than a due timestamp. This is a small database-side scheduler, not publisher recovery polling or a constant stream of HTTP requests. When the ledger has no due entries, it sends nothing. Missed HTTP responses are given a two-minute grace period before retrying. An HTTP 202 records receipt but does not retire delivery: retries stop only after Kafka publication is confirmed or the submission stops fetching. This prevents a publisher error after HTTP acceptance from leaving work stuck.

The dispatcher processes at most 100 due records per invocation and uses row locks with `SKIP LOCKED`, so overlapping cron runs do not send the same scheduled attempt concurrently. Pending events are backfilled into the ledger on install. Missing configuration or HTTP-enqueue errors stay pending without undoing saved submissions. After configuring or correcting Vault secrets, run `select public.cravelog_retry_outbox_webhooks();` in SQL Editor to dispatch due work immediately.

Notifications are signed with HMAC-SHA256 using a timestamp and the exact JSON body. The receiver rejects altered signatures and timestamps more than five minutes old. The signing secret stays in Vault/the worker environment; it is not placed in pg_net's queued request headers. Only the event ID and fixed envelope fields are sent, with no owner ID, source URL or caption. Request bodies are limited to 64 KiB. The receiver retains compatibility with the old `X-CraveLog-Webhook-Secret` header for manually configured webhooks, but the retry dispatcher uses signed headers instead.

Duplicate notifications only wake the publisher to claim actual saved database events. Existing publication leases prevent simultaneous claims, and `published_at` prevents publishing acknowledged events again. There remains an unavoidable cross-system crash window: Kafka may accept a message before its acknowledgement is saved in Postgres. Reclaiming that event can redeliver the same event ID; consumer claims and saved extraction state make repeated delivery safe. This provides at-least-once delivery with idempotent processing, not an exactly-once promise across Kafka and Postgres.

The publisher itself drains only at startup and on notifications, including after database errors. Reapply `webhook_retry.sql` when upgrading from the old HTTP-only completion logic; it reopens only still-unpublished, fetching deliveries that were previously marked delivered. A successful 202 acknowledges receipt of the notification, not completion of extraction. Receiver/process supervision, the durable outbox, and startup draining remain necessary. Frontend status polling is unchanged. For local development without Supabase retries or a reachable HTTPS receiver, explicitly set `CRAVELOG_PUBLISHER_MODE=poll`; that fallback waits 1, 2, then 5 seconds between empty checks and resets after work.

Owner-only inspection in SQL Editor:

```sql
select event_id, attempts, next_attempt_at, completed_at, outcome, last_status, last_error
from public.outbox_webhook_deliveries
order by next_attempt_at;
```

Sources: [Supabase pg_net](https://supabase.com/docs/guides/database/extensions/pg_net), [Supabase Cron](https://supabase.com/docs/guides/cron), [Vault](https://supabase.com/docs/guides/database/vault), [queued-header visibility](https://supabase.com/kb/troubleshooting/database-roles-can-read-request-headers-queued-by-pg_net-ad6357).

← [Back to README](../README.md)
