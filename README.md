# CraveLog

**Turn Instagram food posts into a searchable food notebook.**

Paste a link to an Instagram post or Reel. CraveLog reads the public caption, suggests the restaurant, location, cuisine, dishes and prices, and lets you check them before saving to **My Food**. You can then search your finds, see insights about what you save, and share collections with the community.

![My Food notebook](docs/images/my-food.png)

## Features

- **Caption extraction.** A rule-based extractor suggests restaurant, location, cuisine, dishes and prices from a post's caption. Each suggestion shows the caption text it came from.
- **Review before saving.** You edit or remove suggestions next to the original caption, so nothing is saved without your check.
- **My Food notebook.** Search by restaurant, dish or place, filter by cuisine, star favourites and edit saved entries. Every edit keeps its own history.
- **Insights.** A Spark job summarises each notebook: number of finds, dishes logged and top cuisines.
- **Community.** Share collections from your notebook, vote, comment in threads, and save other people's finds to your own notebook.
- **Guest mode.** You can try the app without an account; guest data stays in the browser.

| Review suggestions against the caption | Community collections |
| --- | --- |
| ![Review screen](docs/images/review.png) | ![Community feed](docs/images/community.png) |

![Insights](docs/images/insights.png)

<sub>Screenshots use made-up sample data.</sub>

## Architecture

```mermaid
flowchart LR
  B[React app] -->|/api| A[FastAPI]
  A -->|submission + outbox event<br/>in one transaction| D[(Supabase<br/>Postgres + Auth)]
  D -->|signed webhook,<br/>retried by pg_cron| P[Outbox publisher]
  P --> K[[Kafka]]
  K -->|post.ingested| W[Extraction worker]
  W -->|public caption| I((Instagram))
  W -->|suggested details| D
  K -->|food.saved| S[Spark job]
  S -->|notebook summary| D
```

1. When a signed-in user submits a link, the API saves the submission and a `post.ingested` event in a single database transaction, then returns straight away. It never calls Kafka during the request.
2. A Supabase trigger sends a signed webhook to the **outbox publisher**, which publishes waiting events to Kafka. Failed webhooks are retried by a database scheduler with backoff.
3. The **extraction worker** consumes the event, fetches the public caption, extracts details and saves them for review. The frontend shows progress until the suggestions are ready.
4. Saving or editing food emits `food.saved`. A scheduled **Spark Structured Streaming** job reads those events and recalculates each affected notebook's summary.

## Engineering highlights

- **Transactional outbox.** Database writes and events can't drift apart. An event exists only if its submission was committed, and it stays queued while Kafka or the workers are down.
- **At-least-once delivery, idempotent processing.** Claim tokens, leases and `SELECT … FOR UPDATE SKIP LOCKED` stop events from being processed twice at the same time. Kafka offsets are committed manually, only after results are saved, so a duplicate delivery never creates duplicate records.
- **Push, not polling.** The publisher sleeps until a webhook wakes it. Webhooks are signed with HMAC-SHA256 with a timestamp check, and carry only an event ID.
- **Data isolation in the database.** Row-level security on every table, foreign keys that include the owner ID, and `SECURITY DEFINER` functions with explicit ownership checks keep each account's data separate, even if the API has a bug.
- **Secure sessions.** Auth tokens live in HttpOnly, SameSite cookies, never in JavaScript. Write requests need a custom header to block cross-site requests.
- **Analytics that can't double-count.** Spark treats events as notifications and recalculates from a consistent snapshot of the account's food. Repeated or duplicate events give the same totals, and revision checks stop older results from overwriting newer ones.
- **Runs on one small server.** Docker Compose runs Caddy (automatic HTTPS), FastAPI, Kafka and the workers, each with a memory limit. A lighter override fits a 1 GB AWS free-tier instance.

## Tech stack

| Area | Tools |
| --- | --- |
| Frontend | React 19, TypeScript, Vite |
| Backend | Python, FastAPI, HTTPX, Pydantic |
| Data and auth | Supabase (Postgres, Auth, row-level security, pg_net, pg_cron, Vault) |
| Streaming | Apache Kafka (KRaft), confluent-kafka |
| Analytics | Apache Spark 4 Structured Streaming (PySpark) |
| Infrastructure | Docker Compose, Caddy, GitHub Actions, AWS EC2 |

## Getting started

You need Node.js 22.12+, Python 3.11+ and a Supabase project.

```sh
npm install
python3 -m venv backend/.venv
backend/.venv/bin/python -m pip install -r backend/requirements.txt
cp -n deploy/aws.env.example .env   # then add your Supabase URL and publishable key
npm run dev
```

Open http://127.0.0.1:5173. This starts the website and API. To run the full pipeline, start Kafka with `docker compose -f backend/kafka/compose.yaml up -d` and run `npm run dev:all`.

See [docs/setup.md](docs/setup.md) for Supabase setup and every environment variable.

## Testing

```sh
npm test        # frontend, backend and launcher tests
npm run build   # type-check and production build
```

Backend tests mock Supabase and Instagram. Optional suites use real Kafka, a disposable Postgres database, Spark or Docker. CI runs four GitHub Actions workflows on every push: frontend, backend with Kafka and Spark, database, and an AWS deployment smoke test that builds the production Docker stack. See [docs/testing.md](docs/testing.md).

## Project structure

```text
frontend/          React app (src/) and frontend tests
backend/
  app.py           FastAPI routes
  scraper.py       Public caption retrieval
  extraction.py    Rule-based caption extraction
  kafka/           Outbox publisher, webhook receiver, extraction worker
  analytics/       Spark insights job
  supabase/        Auth client, SQL schemas and database tests
  tests/           Python test suites
deploy/            Dockerfiles, Caddyfile, AWS setup script and overrides, env template, systemd timer
scripts/           Dev launchers for the API, frontend and workers
docs/              Detailed documentation
```

## Documentation

| Guide | Covers |
| --- | --- |
| [Setup](docs/setup.md) | Running locally, Supabase configuration, logs |
| [Architecture](docs/architecture.md) | Submission flow, storage and security, outbox, Kafka worker |
| [Deployment](docs/deployment.md) | AWS EC2 with Docker Compose, signed webhook retries |
| [Analytics](docs/analytics.md) | Spark insights job, scheduling and recovery |
| [Features](docs/features.md) | Community, editing, favourites, usernames |
| [Testing](docs/testing.md) | Test suites and database tests |

## Roadmap

- Publish `post.extracted` and `post.failed` events, and validate them with Spark.
- Optional LLM-based extraction, with credentials kept server-side.
- Extraction from images and video, with evidence and review for each.
