# Local setup

## Start locally

Use Node.js 22.12+ (24 recommended) and Python 3.11+.

```sh
npm install
python3 -m venv backend/.venv
backend/.venv/bin/python -m pip install -r backend/requirements.txt
cp -n deploy/aws.env.example .env
# Fill in SUPABASE_URL and SUPABASE_PUBLISHABLE_KEY in .env (see setup below).
npm run dev
```

Open http://127.0.0.1:5173. The root command starts Vite and FastAPI on port 8000. For signed-in background processing, start Kafka and use `npm run dev:all` to also start the outbox publisher and extraction consumer. For local development without a reachable webhook, set `CRAVELOG_PUBLISHER_MODE=poll` in the root `.env`; production webhook setup is in [deployment.md](deployment.md#supabase-outbox-webhook-with-durable-retries). Stop both with Ctrl+C. Restart this command after backend changes. The API documentation is at http://127.0.0.1:8000/docs.

The backend and worker launch commands share environment loading and process cleanup. `npm run dev` reads the root `.env` and starts both services. To run services separately, use `npm run dev:backend` (which also reads the root `.env`) and `npm run dev:frontend` in another terminal. Start only one backend on port 8000. Running `npm run dev` from `frontend/` starts only the website. Vite proxies `/api` to the backend; keep the API running when using `npm run preview` too.

## Supabase setup and placeholders

Create the root `.env`, which is ignored by Git, using `deploy/aws.env.example` as a template. Local development uses the defaults below; `CRAVELOG_DOMAIN` is only needed for deployment.

| Variable | Value to enter |
| --- | --- |
| `SUPABASE_URL` | Replace `https://YOUR_PROJECT_REF.supabase.co` with your project URL. |
| `SUPABASE_PUBLISHABLE_KEY` | Replace `sb_publishable_YOUR_PUBLISHABLE_KEY` with the project's publishable key. A legacy anon key also works. Never use a service-role or secret key. |
| `SUPABASE_WORKER_KEY` | Backend-only `sb_secret_...` key for `npm run dev:worker`; never use a `VITE_` variable or put this in browser code. |
| `KAFKA_BOOTSTRAP_SERVERS` | Kafka broker addresses for signed-in submissions; defaults to `127.0.0.1:9092` for the local Compose broker. |
| `CRAVELOG_SITE_URL` | Keep `http://127.0.0.1:5173` locally. In production, use your exact HTTPS origin, such as `https://food.example.com`. |

1. Create a Supabase project. Find its URL and publishable key in the project's Connect dialog or API settings.
2. Run `backend/supabase/schema/schema.sql` once in a fresh project's SQL Editor. Then run `backend/supabase/schema/forum.sql` once to add community posts, comments and votes. The schemas create the food tables, event outbox, forum, ownership policies and transactional functions; they do not import any previous data. If these tables and functions already exist, do not rerun it.
3. Under **Authentication → URL Configuration**, set the Site URL to your production origin. Allow the exact callback URLs for each environment: `http://127.0.0.1:5173/`, `http://127.0.0.1:5173/?reset=1`, and the corresponding two HTTPS production URLs. Do not allow arbitrary production callback domains.
4. Keep email confirmations enabled. For real users, configure custom SMTP in Supabase; its default email service is restricted and unsuitable for public sign-ups. Set Supabase's minimum password length to at least 12 so direct Auth API calls follow the same requirement as the app.
5. Restart `npm run dev`. Create and confirm your Supabase account. Open confirmation and recovery links in the browser where you requested them (PKCE).

The app does not create or configure your Supabase project automatically. Until valid credentials are configured, account actions return an explicit configuration error. A successful sign-up appears under **Authentication → Users**, including while email confirmation is pending. Supabase Auth does not require the food-table schema to create users; saving and browsing food records does. Supabase manages authentication and its Auth rate limits; use its production Auth settings for email, abuse controls and session lifetimes. Basic account settings are available; social sign-in is not implemented.

## Background workers

To run the Kafka publisher and extraction worker locally, see [Kafka extraction worker](architecture.md#kafka-extraction-worker). The Spark insights job is covered in [analytics.md](analytics.md).

## Backend logs

Application messages at INFO level and above are written to `logs/backend.log` in the project root and the terminal. Exceptions include their tracebacks. Timestamps use UTC (`Z`). Log files rotate at 5 MiB with three backups (`backend.log.1` through `backend.log.3`), and the default log directory is ignored by Git. Set `CRAVELOG_LOG_DIR` to choose another directory. Uvicorn access logs continue to use its terminal logging configuration. Restart the backend after changing the logging setup.

In Docker, the API writes the same log files to the `api-logs` volume. Captions, passwords, session tokens and refresh tokens are not intentionally included in application log messages.

← [Back to README](../README.md)
