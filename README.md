# CraveLog

Paste an Instagram post or Reel link, retrieve its public caption, review the suggested food details, and save them to **My Food**. Caption extraction is the current focus; images and video are not downloaded or analysed.

## Start locally

Use Node.js 22.12+ (24 recommended) and Python 3.11+.

```sh
npm install
python3 -m venv backend/.venv
backend/.venv/bin/python -m pip install -r backend/requirements.txt
cp -n deploy/oracle.env.example .env
# Fill in SUPABASE_URL and SUPABASE_PUBLISHABLE_KEY in .env (see setup below).
npm run dev
```

Open http://127.0.0.1:5173. The root command starts Vite and FastAPI on port 8000. For signed-in background processing, start Kafka and use `npm run dev:all` to also start the outbox publisher and extraction consumer. For local development without a reachable webhook, set `CRAVELOG_PUBLISHER_MODE=poll` in the root `.env`; production webhook setup is below. Stop both with Ctrl+C. Restart this command after backend changes. The API documentation is at http://127.0.0.1:8000/docs.

The backend and worker launch commands share environment loading and process cleanup. `npm run dev` reads the root `.env` and starts both services. To run services separately, use `npm run dev:backend` (which also reads the root `.env`) and `npm run dev:frontend` in another terminal. Start only one backend on port 8000. Running `npm run dev` from `frontend/` starts only the website. Vite proxies `/api` to the backend; keep the API running when using `npm run preview` too.

## Supabase setup and placeholders

Create the root `.env`, which is ignored by Git, using `deploy/oracle.env.example` as a template. Local development uses the defaults below; the Oracle hostname is only needed for deployment.

| Variable | Value to enter |
| --- | --- |
| `SUPABASE_URL` | Replace `https://YOUR_PROJECT_REF.supabase.co` with your project URL. |
| `SUPABASE_PUBLISHABLE_KEY` | Replace `sb_publishable_YOUR_PUBLISHABLE_KEY` with the project's publishable key. A legacy anon key also works. Never use a service-role or secret key. |
| `SUPABASE_WORKER_KEY` | Backend-only `sb_secret_...` key for `npm run dev:worker`; never use a `VITE_` variable or put this in browser code. |
| `KAFKA_BOOTSTRAP_SERVERS` | Kafka broker addresses for signed-in submissions; defaults to `127.0.0.1:9092` for the local Compose broker. |
| `CRAVELOG_SITE_URL` | Keep `http://127.0.0.1:5173` locally. On Vercel, use your exact HTTPS origin, such as `https://your-app.vercel.app`. |

1. Create a Supabase project. Find its URL and publishable key in the project's Connect dialog or API settings.
2. Run `backend/supabase/schema/schema.sql` once in a fresh project's SQL Editor. Then run `backend/supabase/schema/forum.sql` once to add community posts, comments and votes. The schemas create the food tables, event outbox, forum, ownership policies and transactional functions; they do not import any previous data. If these tables and functions already exist, do not rerun it.
3. Under **Authentication → URL Configuration**, set the Site URL to your production origin. Allow the exact callback URLs for each environment: `http://127.0.0.1:5173/`, `http://127.0.0.1:5173/?reset=1`, and the corresponding two HTTPS production URLs. Do not allow arbitrary production callback domains.
4. Keep email confirmations enabled. For real users, configure custom SMTP in Supabase; its default email service is restricted and unsuitable for public sign-ups. Set Supabase's minimum password length to at least 12 so direct Auth API calls follow the same requirement as the app.
5. Restart `npm run dev`. Create and confirm your Supabase account. Open confirmation and recovery links in the browser where you requested them (PKCE).

The app does not create or configure your Supabase project automatically. Until valid credentials are configured, account actions return an explicit configuration error. A successful sign-up appears under **Authentication → Users**, including while email confirmation is pending. Supabase Auth does not require the food-table schema to create users; saving and browsing food records does. Supabase manages authentication and its Auth rate limits; use its production Auth settings for email, abuse controls and session lifetimes. Basic account settings are available; social sign-in is not implemented.

## Deploy everything on Oracle Always Free

The root `compose.yaml` runs the built React website, FastAPI, Kafka, publisher and extraction worker on one Linux ARM64 or AMD64 server. Supabase remains the managed database/Auth service. **No Vercel account, host Python installation, Node process, separate worker services, or database container is needed on the VM.** The older Vercel configuration remains optional.

Use an Always Free-eligible **Ampere A1 Ubuntu VM with 2 OCPUs and 8 GB RAM**, plus a 50 GB boot disk as a starting configuration for small traffic. This is within the current documented 2 OCPU / 12 GB total free compute allowance; check the console's Always Free label and the rest of your account's usage. Free capacity is not guaranteed and idle VMs may be reclaimed. This is a single-broker deployment, not a highly available cluster.

1. Install [Docker Engine and its Compose plugin on Ubuntu](https://docs.docker.com/engine/install/ubuntu/), and ensure Docker starts on boot. Point an A record for a domain/subdomain you control at the VM's public IP. Allow inbound **80/443** in Oracle's network rules and the VM firewall; restrict SSH access to your IP. Do not expose 8000, 8010, 9092 or 9093.
2. Clone/upload the project onto the new VM. Create `.env` from `deploy/oracle.env.example`, enter the real Supabase values, hostname **without `https://`**, and a fresh webhook secret from `openssl rand -hex 32`. Keep `.env` private (`chmod 600 .env`). Do not overwrite an existing environment file without preserving its values.
3. For a fresh Supabase project, apply `backend/supabase/schema/schema.sql`, then `backend/supabase/schema/forum.sql`. Existing projects use only the applicable feature updates; never rerun the fresh schemas on existing tables.
4. Start the stack from the repository root:

   ```bash
   docker compose up -d --build --wait
   docker compose ps
   ```

   Caddy serves the built frontend, proxies `/api/*` to FastAPI and `/webhooks/outbox` to the publisher, and obtains HTTPS certificates for your hostname. Kafka and the Python services are private to the Compose network. The one-shot `topic-init` creates `post.ingested` automatically. Seeing it exit with code 0 is normal. The publisher checks Kafka/topic readiness before claiming database work, including after VM restarts.
5. Set Supabase Auth's Site URL to `https://YOUR_HOSTNAME` and allow the exact callbacks `https://YOUR_HOSTNAME/` and `https://YOUR_HOSTNAME/?reset=1`. Set up custom SMTP for public signup emails and a minimum password length of 12. The API uses HTTPS-only cookies.
6. Configure the signed Supabase webhook retries in the next section, using **`https://YOUR_HOSTNAME/webhooks/outbox`** as the receiver URL. The API receives only the publishable key; the worker key is passed only to publisher/extraction containers.
7. Verify `/api/health`, signup, confirmation, password recovery, one link through review/save, food edits, favourites, and forum actions. `/api/health` is only liveness; it does not establish that Supabase or Instagram is reachable. Instagram may reject datacenter requests, which should appear as a caption-retrieval failure.

Resource bounds: one API process (at most 16 concurrent connections/tasks), one publisher thread and one serial extraction consumer. Kafka's JVM heap is capped at 512 MiB inside a 2 GiB container; the API and extraction containers each have 512 MiB limits, publisher 384 MiB and web 128 MiB. These are ceilings, not measured reservations or guaranteed production usage. Runtime images omit pytest and Node. Kafka prefetch is limited to approximately 1 MiB of queued message data; the frontend checks pending status every five seconds, pauses while hidden, and refreshes immediately when visible again. Idle publishers do not query Supabase.

Kafka data, API logs and Caddy certificates use persistent named volumes. Kafka retains data for up to seven days and approximately 1 GiB **per partition**, with 32 MiB segments; capacity limits can retire older events, so monitor lag and disk usage. Container logs rotate at 10 MiB with two files; API logs retain the existing 5 MiB/four-file rotation. Back up volumes and keep Supabase backups. Do not use `docker compose down -v` on production: it removes persisted volumes.

Updates and diagnostics:

```bash
git pull
docker compose up -d --build --wait
docker compose logs --tail=100 publisher extraction api
docker stats --no-stream
```

If you previously ran Kafka/publisher/extraction through the development commands or systemd, stop those old instances before switching this **server** to Compose, so they do not process the same outbox concurrently. Existing host-based Kafka data is not migrated into the new Compose volume; back it up and plan that move before switching a live system. Use the root Compose file only for deployment; `backend/kafka/compose.yaml` remains the localhost broker for development.

To verify the actual stack in disposable containers locally (Docker required):

```bash
CRAVELOG_DOCKER_TESTS=1 backend/.venv/bin/python -m pytest backend/tests/test_oracle_deployment.py -q
```

This test uses fake credentials, unique volumes and random localhost ports; it does not use the real root `.env` or modify hosted Supabase. It checks HTTPS/static serving, API routing, signed webhook routing, private ports, unprivileged API execution and exclusion of test packages from runtime images. A successful local ARM64 test is compatibility evidence, not a completed Oracle cloud deployment.

For optional Vercel deployment, import the repository root using `vercel.json`, Node 22 and Python 3.13. Set `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, and the HTTPS `CRAVELOG_SITE_URL`; redeploy after environment changes. Keep Kafka and workers on a separate host and configure the webhook to that host. Do not run both this API and a production Vite dev server on Oracle.

Sources: [Oracle free resources](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm), [Docker startup dependencies](https://docs.docker.com/compose/how-tos/startup-order), [Caddy automatic HTTPS](https://caddyserver.com/docs/automatic-https).

## Spark notebook insights

Signed-in food saves now use this optional analytics flow:

```text
Review/save or edit food → foods + food.saved outbox event (one transaction)
→ webhook wakes publisher → Kafka food.saved → scheduled Spark job
→ private food_analytics summary → GET /api/analytics → Insights tab
```

The job calculates saved food/dish totals and the top five cuisine and restaurant names for each account. Community copies count as saved entries; names are grouped after trimming whitespace, not resolved to canonical restaurant identities. Stars do not enqueue analytics work. Guests remain browser-only and have no server analytics. The Insights tab loads only when opened and never polls.

Kafka events are notifications: Spark resolves their owner IDs in the database and loads a consistent snapshot of that account's current saved food. It therefore counts current entries rather than event deliveries; duplicates, edited food, and repeated runs cannot inflate totals. Revision checks prevent an old result from replacing a newer one, and edits during calculation remain pending. Account deletion cascades to analytics. The API uses the user's JWT/RLS; only workers can read cross-account snapshots or store results.

Setup on Oracle (no hosted database changes happen automatically):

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

For local development, create the second topic on your development broker:

```bash
docker compose -f backend/kafka/compose.yaml exec -T kafka /opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:9092 --create --if-not-exists --topic food.saved --partitions 1 --replication-factor 1
```

Install `backend/analytics/requirements.txt` into a separate virtual environment with Java 17+, then run `spark-submit --master 'local[1]' --driver-memory 768m --packages org.apache.spark:spark-sql-kafka-0-10_2.13:4.0.4 backend/analytics/job.py` from the repository root. Export the worker environment, `PYTHONPATH` pointing at the repository, and `CRAVELOG_SPARK_CHECKPOINT` to a persistent writable path. These standalone commands do not load `.env` automatically.

The small-server snapshot limit is 10,000 food entries across the accounts touched by one batch (at most 100 notifications). Larger workloads need a partitioned snapshot reader rather than collecting more records into the driver. Run the timer more frequently than Kafka's retention window (seven days locally; managed providers may differ). Offset loss fails explicitly instead of silently skipping records. If checkpoints or retained events are lost, stop the timer, queue fresh notebook notifications as postgres using the query below, choose a fresh checkpoint path via `CRAVELOG_SPARK_CHECKPOINT` in `.env`, and rerun. Keep the old checkpoint as a backup until verified.

```sql
select public.cravelog_enqueue_food_analytics(f)
from (select distinct on (owner_id) * from public.foods order by owner_id,id) f;
```

Test optional Spark calculations with `CRAVELOG_SPARK_TESTS=1 python -m pytest backend/tests/test_analytics.py -q -k spark` in the Spark environment. The real database test additionally requires `CRAVELOG_SPARK_DATABASE_URL` pointing to a disposable database named `cravelog_test_*` with all schemas applied. It never uses hosted credentials.

Sources: [Spark Kafka connector](https://spark.apache.org/docs/4.0.4/streaming/structured-streaming-kafka-integration.html), [AvailableNow and checkpoints](https://spark.apache.org/docs/4.0.4/streaming/apis-on-dataframes-and-datasets.html).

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
5. Restart the publisher (`npm run dev:publisher` locally, or `docker compose restart publisher` on Oracle) and submit a link while signed in. The first HTTP notification is queued immediately in the submission transaction and sent asynchronously after commit. The endpoint returns HTTP 202 for a validated wake-up. `published_at` still records actual Kafka acknowledgement.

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

## Current flow

The main workspace is public. Guests can browse every view and paste a link without signing in. **Get food details** offers sign-in, account creation, or **Continue as guest**, with a warning about browser-only storage. Guest caption processing uses `/api/guest/submissions` without a session or database writes; reviewed food and submission records are saved only in this browser’s local storage. Clearing browser data can erase them, and they do not sync to other devices or transfer into an account. If browser storage is unavailable or full, a warning explains that records will be lost on refresh. Sign in before processing to save new records to your account. The account dialog preserves the pasted link when opened or dismissed. Supabase handles sign-up, email confirmation, sign-in and password recovery. Each account has its own submissions and My Food collection. The account name and email appear in the sidebar; **Sign out** is available in the header, including on mobile. HttpOnly session cookies last seven days and rotate when access tokens expire; Supabase's configured session limits also apply. Sign-out clears the cookies and revokes the current Supabase refresh session. Already-issued access JWTs can remain valid until they expire.

1. Submit one `/p/` or `/reel/` link. The API validates and canonicalizes it, strips tracking parameters, and creates a persistent submission.
2. Make one bounded, unauthenticated request for the public page. Parse source-bound caption JSON; if only caption metadata is available, preserve that method and label it as a possible excerpt in the review screen. No login, cookies, private APIs, redirect following or challenge bypass.
3. Suggest explicitly labelled restaurant/address/cuisine fields, location-pin restaurant names, street addresses, dishes in labelled recommendation lists, and item-price lines. This is a conservative **rule-based extractor**, not an LLM. Unrecognized prose remains available in the original caption for manual review. Null values remain unknown; `$` alone does not identify a currency. Review conflicts against the source before saving.
4. Edit the candidates and dish details alongside the caption; remove unwanted candidates. Enter a restaurant name for each retained option, then choose **Save to My Food**.
5. Browse confirmed options in My Food, search by restaurant/dish/location, filter by cuisine, and revisit the Instagram source.

Duplicate links return the latest submission attempt within the user's collection, including `/p/` and `/reel/` aliases. Failures have explicit errors and a Retry button. A user retry creates a new submission and event, linked through `retry_of`, while preserving the failed attempt. Repeated requests targeting the same failed attempt return the same child attempt instead of creating duplicates. Duplicate confirmation is idempotent and cannot overwrite previously accepted corrections through the confirmation API. Submissions lets users reopen outstanding reviews after a reload. Expired extraction leases become retryable failures when their owner next reads submissions. Queued submissions survive worker downtime, and expired publication leases can be reclaimed by another publisher.

## Storage and scope

Once configured, the app stores URL/status records in `submissions`, immutable machine captions/HTML/candidates in `extracted_data`, confirmed options in `foods`, and before/after history in `reviews` in **Supabase Postgres**. Passwords belong to **Supabase Auth**; CraveLog no longer stores or hashes passwords itself. Access and refresh tokens are held in HttpOnly, SameSite cookies, with Secure enforced for HTTPS and Vercel. No tokens are exposed to frontend JavaScript or localStorage. Credentials necessarily pass through the same-origin API to Supabase over HTTPS; they are not logged or retained by CraveLog.

The backend validates sessions with Supabase Auth and forwards each user's access token to the Data API. All app tables have row-level security on `owner_id = auth.uid()`. Food/review foreign keys also include the owner ID to prevent linking another account's submission. Submission and review functions use `SECURITY INVOKER`. Owner-scoped delivery functions and service-role-only worker functions use `SECURITY DEFINER` with an empty search path and explicit owner checks to claim an event and record its delivery result. Account clients cannot directly update outbox delivery columns, but may call these RPCs for their own submissions. Authenticated users can access their own rows through the Supabase API; these records are not a tamper-proof audit trail against their owner. Anonymous table and function access is revoked. The web API uses the publishable key plus user sessions. The separate extraction worker uses a backend-only Supabase secret key through service-role-only extraction RPCs.

API writes require the `X-CraveLog-Request: 1` header for cross-site request protection; cross-origin API access is not enabled. Password validation responses omit rejected input. New passwords require 12–128 characters in the app. Provider/database errors return safe messages without SQL, source data or tokens.

A public post is not guaranteed to be readable. Login requirements, removed/private posts, platform limits, response size, timeouts and unsupported payloads result in actionable failures rather than invented records. An extraction run uses retrieved caption text only; it does not claim to understand the Reel video. Text rules require review and have not been evaluated against the PRD accuracy targets.

## Layout

```text
.github/agents/data-engineering.agent.md   Project scope and pipeline guidance
backend/
  app.py                                FastAPI routes and processing flow
  scraper.py                            Public caption retrieval and validation
  extraction.py                         Versioned text rules and evidence
  models.py                             Validated review contracts
  repository.py                         User-scoped Supabase database RPC client
  supabase/
    auth.py                             Supabase accounts and HttpOnly cookie sessions
    supabase_client.py                  Auth/Data API requests and configuration
    session_cache.py                    Bounded cache of verified user details
    schema/                             Fresh schemas and existing-project feature updates
    tests/                              Executable Postgres isolation/transaction tests
  requirements.txt                      Pinned Python environment
  tests/
    __init__.py                         Python package marker
    test_accounts.py                    Supabase Auth/session contracts
    test_pipeline.py                    API, extraction, replay and failure tests
frontend/
  src/App.tsx                           Workspace navigation, intake and My Food
  src/Review.tsx                        Shared extraction review form
  src/FoodEditor.tsx                    Saved-food editing through the shared form
  src/Forum.tsx                         Community feed, posts and discussion
  src/SettingsPage.tsx                  Account display name and settings
  src/FilterSelect.tsx                  Shared accessible dropdown
  src/AccountGate.tsx                   Sign-in, registration and session restoration
  src/lib/api.ts                        Typed API client and actionable errors
  src/lib/intake.ts                     Client-side URL canonicalization
  tests/intake.test.ts                   URL contract tests
scripts/runtime.mjs                     Shared environment and child-process lifecycle
scripts/dev.mjs                         Start the API, frontend and optional workers
scripts/worker.mjs                      Start background workers
scripts/tests/                          Launcher shutdown and spawn-error checks
api/index.py                            Vercel API entry point
vercel.json                             Frontend build and API routing
deploy/oracle.env.example                Deployment environment template
package.json                            npm workspace and root commands
package-lock.json                       One shared frontend dependency lock
```

The backend `.venv/`, `node_modules/`, Vite caches and build output are generated and ignored. Install Python dependencies into the project virtual environment, not system Python.

## Check the implementation

```sh
npm test
npm run build
```

Launcher tests verify sibling shutdown and spawn failures without starting real servers. TypeScript checks unused locals and parameters as part of the build.

CI also runs the frontend tests, launcher tests and production build. Frontend regressions cover overlapping session checks, delayed favourite responses, damaged guest storage, preservation of legacy favourites during guest reviews and overlapping comment pages. Backend validation tests reject coerced votes, food indices and retry flags, and ensure an oversized extracted price cannot fail otherwise valid food details.

Backend tests mock Supabase HTTP and caption retrieval; they do not create real accounts or send email. They cover source attribution, metadata provenance, extraction evidence, malformed inputs, bounded network errors, per-user token forwarding, submission reuse, review confirmation, and failure/retry handling. No test makes paid model calls.

Account tests cover registration, email confirmation, PKCE callbacks, recovery, access-token refresh, logout, cookie flags, missing configuration, CSRF and safe provider failures. They do not assert live Supabase connectivity.

`backend/supabase/schema/schema.sql`, `backend/supabase/tests/ownership.sql`, `backend/supabase/tests/outbox.sql`, and `backend/supabase/tests/delivery.sql` have also been tested against a disposable local Postgres instance. To repeat in an **empty disposable database**, run `psql "$CRAVELOG_TEST_DATABASE_URL" -v ON_ERROR_STOP=1 -f backend/supabase/tests/bootstrap.sql -f backend/supabase/schema/schema.sql -f backend/supabase/schema/forum.sql -f backend/supabase/tests/ownership.sql -f backend/supabase/tests/outbox.sql -f backend/supabase/tests/delivery.sql -f backend/supabase/tests/extraction.sql -f backend/supabase/tests/publisher.sql -f backend/supabase/tests/forum.sql`. The bootstrap mimics Supabase Auth roles and must not be applied to a hosted project. Tests exercise actual RLS, anonymous access denial, cross-owner writes/parent references, atomic review rollback, saved correction preservation, duplicate aliases, retry and stale request recovery. Outbox tests also inject insert failures to verify that submission creation and retry state changes roll back when event insertion fails. They do not replace a live Supabase/email/Vercel smoke test after configuration.

## Transactional event outbox

The fresh schema stores each processing attempt in `submissions` and its link-only `post.ingested` event in `outbox_events`, written in one transaction by `cravelog_begin()`. Each explicit user retry of a failed attempt creates a new submission ID and event ID. The old submission stays failed. `retry_of` links the new record to the old one, and `attempt_number` orders attempts. A repeated retry request with the same parent returns its existing child. Saved or currently processing attempts do not start another attempt.

Outbox events have no failed status. Extraction errors belong to the submission. `created_at` and the payload's `occurred_at` describe event creation; `published_at` remains null until Kafka confirms successful delivery and the result is persisted. A later extraction failure does not erase that publication timestamp or become an outbox delivery error. `last_error` records delivery errors only. An unpublished event for a failed historical submission is retained for history and cannot be claimed again.

For signed-in users, FastAPI saves the submission and event and returns HTTP 202 immediately after the database transaction, with no Kafka call in the request. The outbox publisher drains due events at startup and on authenticated webhook notifications, with no periodic recovery check. It claims across accounts with row locks and `SKIP LOCKED`, publishes the persisted payload, and records the outcome. The producer's three-second timeout includes its internal Kafka retries; this does not limit authentication, database requests, or caption extraction. A delivery failure updates the saved submission with `delivery_failed` or `delivery_timeout`; frontend polling shows the message and **Retry sending**. A timeout does not prove that Kafka never received the event. The UI keeps a processing indicator visible until an attempt completes or fails.

Claim tokens and 30-second recovery leases prevent overlapping background publication of the same event and stop stale results from changing another delivery attempt. An expired lease can be reclaimed only while its submission is still fetching. Claim attempts reuse that event; the user's Retry action creates a new submission/event instead. Row-level security and composite owner foreign keys isolate accounts. Delivery RPCs check ownership before updating the outbox.

After confirmed publication is recorded, the Kafka consumer retrieves the caption, extracts details, saves `extracted_data`, and changes the submission to review. Frontend polling displays queued, sending, and processing stages until the result or a failure is available. Both publication and extraction run independently of FastAPI. Queue waiting is separate from the three-second delivery-attempt budget; the API does not wait for either. Guest submissions continue browser-only processing without Kafka or Supabase outbox writes, and guest retries preserve previous failed records in browser history. These are fresh-schema changes only; no existing Supabase database has been changed and no migration is included.

## Kafka extraction worker

Signed-in flow: save submission and event → return HTTP 202 → background publisher → `post.ingested` → extraction consumer → `extracted_data` → frontend review. Guests continue browser-only processing without shared caching or worker database access.

Set `SUPABASE_URL`, `SUPABASE_WORKER_KEY`, and optionally `KAFKA_BOOTSTRAP_SERVERS` in the ignored root `.env`. The worker requires a Supabase secret key (`sb_secret_...`), which maps to `service_role` and must stay in a trusted backend environment. Never send it to the browser or include it in Kafka messages. The existing `SUPABASE_PUBLISHABLE_KEY` remains the web API's account/session key. See [Supabase API keys](https://supabase.com/docs/guides/getting-started/api-keys).

With the updated fresh schema applied and the root `.env` configured, start Kafka and the complete development stack:

```sh
docker compose -f backend/kafka/compose.yaml up -d
bash backend/kafka/create-topic-post-ingested.sh
npm run dev:all
```

`dev:all` starts Vite, FastAPI, the outbox publisher, and the extraction consumer, and stops them together with Ctrl+C. It requires `SUPABASE_WORKER_KEY` before starting. Alternatively, use `npm run dev` for the web/API and `npm run dev:workers` in a second terminal. Individual commands are `npm run dev:publisher` and `npm run dev:worker`.

Worker commands load the root `.env` and run `backend.kafka.outbox_publisher` and/or `backend.kafka.extraction_worker`. Stop with Ctrl+C. On deployment, run this long-lived process on a worker host with network access to Kafka and Supabase; Vercel request handlers do not host the consumer loop. `KAFKA_EXTRACTION_GROUP` defaults to `cravelog-extraction-v1`.

`extracted_data.submission_id` identifies the submission attempt; its `source_url` is copied from the stored submission and indexed for cache lookup. Results for multiple users stay in separate owner-scoped rows. The service-role worker may reuse trusted machine output for the same canonical source URL and extractor version for 24 hours. It preserves the original extraction timestamp, so reuse does not extend freshness indefinitely. User reviews never modify this cache. Client-created compatibility results cannot be marked cache-eligible or reused for other users.

The worker validates event schema/key/URL against the saved outbox record before retrieval. Claims prevent concurrent extraction of the same attempt; a URL/version lock and active-source check coordinate cache misses across users. Completed or failed historical submissions are skipped on replay. Database failures stop the worker without committing the event; restart it after restoring access. Retrieval failures are durably saved on the submission before committing. Offsets are committed synchronously after durable outcomes, with automatic commits disabled. If the API is still persisting publication or another extraction holds a claim, the message is retried for up to 150 seconds before stopping without committing. A crashed worker's extraction lease expires after two minutes.

Tests include real Kafka Python producer/consumer round trips, mock-worker failure and commit ordering tests, and real Postgres schema/cache/RLS/review tests. An opt-in complete-pipeline test executes the real SQL RPCs and Kafka publication/consumption through the FastAPI endpoints, with test authentication/PostgREST transports and an Instagram fixture caption. It verifies review/save, account isolation, shared cache reuse, and new retry attempts. No live Instagram request or hosted Supabase account is used. CI runs Kafka, backend, SQL, and the complete-pipeline test against disposable services. No hosted Supabase project has been modified, and no migration is supplied.

## Community forum

Open **Community** in the sidebar (or `/#/forum`). Everyone can read collections and discussions without signing in. Signed-in users can share 1–20 selected entries from My Food, post comments and threaded replies, vote up/down, and remove their own posts or comments. **My Food → Share a collection** opens the composer. Newest/Top sorting, title/body/collection search, pagination, and discussion permalinks are supported.

Run `backend/supabase/schema/forum.sql` once after the core schema to enable the forum in an existing project. This is the schema for new feature tables/functions; it does not recreate the existing food tables or import data. The code has not changed a hosted Supabase database or published any real user content.

Publishing creates a curated public snapshot of the selected reviewed finds: restaurant, location, cuisine, dishes/prices, and Instagram source. The preview shows these selected finds before publishing. Raw captions, evidence excerpts, private review history, email addresses, and the rest of the notebook are not included. Snapshots stay unchanged if the private notebook later changes. Author display names are copied from account metadata; missing names use “Food lover,” never email addresses.

`forum_posts`, `forum_comments`, and `forum_votes` have RLS enabled and no direct anonymous/authenticated table grants. Public read RPCs return whitelisted fields. Write RPCs require `auth.uid()`, select food IDs only from the caller’s notebook, and check ownership before removal. A reply must belong to the same post, with at most six comment levels. Each user has one vote per post; clicking a selected vote removes it. Comments are soft-deleted into placeholders so existing replies remain visible; removed posts disappear from public reads. Text is rendered as text, with no raw HTML rendering.

API tests cover public reads, authenticated mutations, invalid selections and CSRF. SQL tests verify snapshot privacy, account isolation, vote replacement, pagination, threaded replies and deletion. Frontend tests cover discussion links and reply ordering. CI runs forum schema and database checks alongside the existing pipeline suite.

## Next learning stages

Supabase supplies the Postgres store and transactional outbox writes; background outbox publication, the extraction consumer, and frontend delivery errors are implemented. The PRD's full learning release still requires `post.extracted`/`post.failed` publication, Spark Structured Streaming validation with checkpoints and idempotent staging writes, SQL curated models, and replay/recovery measurements. Choose an LLM provider before adding model-based caption extraction; keep credentials server-side. Add image and video extraction later, with evidence and review for each media type.

Implementation references: [FastAPI](https://fastapi.tiangolo.com/tutorial/first-steps/), [HTTPX timeouts](https://www.python-httpx.org/advanced/timeouts/), [Vite](https://vite.dev/guide/), [Supabase Auth](https://supabase.com/docs/guides/auth/passwords), [Supabase RLS](https://supabase.com/docs/guides/database/postgres/row-level-security), [Vercel FastAPI](https://vercel.com/docs/frameworks/backend/fastapi).

## Backend logs

Application messages at INFO level and above are written to `logs/backend.log` in the project root and the terminal. Exceptions include their tracebacks. Timestamps use UTC (`Z`). Log files rotate at 5 MiB with three backups (`backend.log.1` through `backend.log.3`), and the default log directory is ignored by Git. Set `CRAVELOG_LOG_DIR` to choose another directory. Uvicorn access logs continue to use its terminal logging configuration. Restart the backend after changing the logging setup.

On Vercel, application logs go to the console only; the app does not write local log files. Captions, passwords, session tokens and refresh tokens are not intentionally included in application log messages.

### Edit saved foods

In My Food, choose **Edit** on a food card to update the restaurant, location, cuisine, dishes, prices or currencies, then **Save changes**. Cancel discards the form. Account edits update the existing food and append a before/after review in the same transaction; the original machine extraction and previously published forum snapshots remain unchanged. Guest edits are saved in browser storage only.

For an existing database, run `backend/supabase/schema/edit_food.sql` in Supabase SQL Editor once, then restart the backend. Fresh databases include this function in `schema.sql`. The update removes the one-review-per-submission limit so every edit can keep its own history. It preserves existing rows.

### Session verification and voting responsiveness

The API reuses Supabase-verified public user details for up to 30 seconds per access token, capped by the JWT expiry. Public forum reads avoid this extra lookup: they send the access token directly to PostgREST, which verifies the JWT before running the public RPC. A rejected token triggers normal Auth refresh, with anonymous fallback only for invalid sessions. Private writes and account routes retain their Auth checks. This bounded in-memory cache belongs to each backend process; it is populated only from successful Auth responses, uses hashed token keys and is cleared for the session on logout. A different token must be verified separately. Supabase still validates the original JWT on every Data API/RLS request. User metadata or external account-state changes may take up to 30 seconds to be reflected by the API's cached user lookup.

Forum votes update immediately in the UI. One request per post runs at a time; rapid clicks are combined into the latest choice. The buttons stay usable while saving, other posts remain independent, and a failed request restores the last confirmed vote with an error.

### Save community food and profile settings

The community's **Share a collection** button uses the same discussion icon as My Food. In a post's collection, choose **Save to My Food** on an individual find. Guests are prompted to sign in. A signed-in save copies only the public snapshot into the viewer's own `foods`, with an owned saved submission linking its Instagram source. It never reads the author's private extraction or review history, and never enqueues Kafka work. Repeat saves of the same post/find reuse the existing copy without overwriting private edits. Deleting the public post does not remove other users' saved copies.

Copied foods display **Saved from community**. Their first personal edit creates a before/after review and marks them reviewed; the immutable public snapshot remains unchanged. Saves preserve provenance in `foods.record.saved_from_forum` rather than adding a cross-account foreign key.

For an existing project, run `backend/supabase/schema/forum_save.sql` in Supabase SQL Editor, then restart the backend. This also supplies the current food-edit function; it preserves existing rows. Fresh installs already include the feature in `forum.sql`. Do not rerun the full schemas on an existing database.

Click the profile at the bottom of the sidebar to open **Settings** (`/#/settings`). You can see your permanent username, private email address and sign out. On mobile, use the settings icon in navigation. Usernames are chosen at signup and cannot be changed. Previously published content keeps its original attribution. Guests see the browser-storage explanation and a sign-in action. The API rejects username edits.

### Edit community posts

Authors can choose **Edit post** in a post's three-dot menu, in the feed or discussion, to edit its title and description in place. Save persists the changes; Cancel discards the draft. Editing preserves the published food snapshot, author attribution, creation time, votes, comments and other users' saved copies. Collection membership is fixed after publication so existing saved-food references stay valid. The authenticated API accepts only post text, and the database enforces author ownership and rejects edits to removed posts.

Existing projects: run `backend/supabase/schema/forum_edit.sql` in Supabase SQL Editor. Fresh installations include the edit function in `forum.sql`.

The Community component retains its viewer-scoped feed across workspace tab changes, reusing it for up to 30 seconds. It revalidates when stale and supports manual refresh. Opening a known post displays its public details immediately while comments load; overlapping reads of the same page are deduplicated. Feed state is discarded when the signed-in account changes. These optimizations require no database schema update.

### Favourite foods

Use the star beside Edit on a saved food to add or remove a favourite, then select **Favourites** to see starred foods. Changes appear immediately; failed saves restore the last confirmed choice. Favourites require an account and persist privately in `foods.record.favorite`. Guests can see the star; clicking it opens the sign-in/sign-up modal without changing the food. Favouriting creates no review or Kafka event, survives food edits, and is excluded from public collections and community copies.

Existing projects: run `backend/supabase/schema/favorite_food.sql` once in Supabase SQL Editor. Fresh installations include the function in `schema.sql`; do not rerun the full schema on an existing project.

### Permanent usernames

Signup explains that usernames are public and permanent. Settings displays the username read-only. Existing projects: run `backend/supabase/schema/immutable_username.sql` once in Supabase SQL Editor to prevent username changes through direct Auth requests as well. Current account names are preserved; unrelated metadata and password updates remain allowed. Fresh installations include this guard in `schema.sql`.
