-- Run once as postgres in hosted Supabase AFTER webhook_retry.sql.
-- This runs inside Supabase, so retries continue while the worker host is offline.
create extension if not exists pg_cron with schema pg_catalog;

select cron.schedule('cravelog-webhook-retries', '* * * * *',
 'select public.cravelog_retry_outbox_webhooks();');
