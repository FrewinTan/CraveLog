# Testing

```sh
npm test
npm run build
```

Launcher tests verify sibling shutdown and spawn failures without starting real servers. TypeScript checks unused locals and parameters as part of the build.

CI also runs the frontend tests, launcher tests and production build. Frontend regressions cover overlapping session checks, delayed favourite responses, damaged guest storage, preservation of legacy favourites during guest reviews and overlapping comment pages. Backend validation tests reject coerced votes, food indices and retry flags, and ensure an oversized extracted price cannot fail otherwise valid food details.

Backend tests mock Supabase HTTP and caption retrieval; they do not create real accounts or send email. They cover source attribution, metadata provenance, extraction evidence, malformed inputs, bounded network errors, per-user token forwarding, submission reuse, review confirmation, and failure/retry handling. No test makes paid model calls.

Account tests cover registration, email confirmation, PKCE callbacks, recovery, access-token refresh, logout, cookie flags, missing configuration, CSRF and safe provider failures. They do not assert live Supabase connectivity.

`backend/supabase/schema/schema.sql`, `backend/supabase/tests/ownership.sql`, `backend/supabase/tests/outbox.sql`, and `backend/supabase/tests/delivery.sql` have also been tested against a disposable local Postgres instance. To repeat in an **empty disposable database**, run `psql "$CRAVELOG_TEST_DATABASE_URL" -v ON_ERROR_STOP=1 -f backend/supabase/tests/bootstrap.sql -f backend/supabase/schema/schema.sql -f backend/supabase/schema/forum.sql -f backend/supabase/tests/ownership.sql -f backend/supabase/tests/outbox.sql -f backend/supabase/tests/delivery.sql -f backend/supabase/tests/extraction.sql -f backend/supabase/tests/publisher.sql -f backend/supabase/tests/forum.sql`. The bootstrap mimics Supabase Auth roles and must not be applied to a hosted project. Tests exercise actual RLS, anonymous access denial, cross-owner writes/parent references, atomic review rollback, saved correction preservation, duplicate aliases, retry and stale request recovery. Outbox tests also inject insert failures to verify that submission creation and retry state changes roll back when event insertion fails. They do not replace a live Supabase/email/AWS smoke test after configuration.

## Continuous integration

Each workflow in `.github/workflows/` runs on every push, pull request and manual trigger:

| Workflow | File | What it runs |
| --- | --- | --- |
| Frontend | `frontend.yml` | Frontend unit tests, launcher tests and the type-checked production build |
| Backend, Kafka and Spark | `backend.yml` | All Python tests with a real Kafka broker and Postgres, including the full pipeline, then the Spark analytics tests |
| Database | `database.yml` | Every schema and SQL test file in order against a disposable Postgres database |
| AWS deployment smoke test | `aws-smoke-test.yml` | Builds the production Compose stack and checks HTTPS, routing, webhook signatures and container privileges |

← [Back to README](../README.md)
