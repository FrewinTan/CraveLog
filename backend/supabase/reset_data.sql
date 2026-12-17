-- DESTRUCTIVE: deletes all CraveLog records and ALL Supabase Auth users.
-- Run manually in the correct project's SQL Editor as postgres.
-- Stop the API/workers first. Export any data you want to keep before running.
-- Tables, policies, functions, Vault secrets and the retry schedule are preserved.
begin;
set local lock_timeout = '5s';
set local statement_timeout = '60s';

do $$
declare tables text;
begin
 if to_regclass('public.submissions') is null then
  raise exception 'CraveLog submissions table not found. Check the selected project.';
 end if;
 -- Include optional forum/webhook tables only when installed. No broad CASCADE.
 select string_agg(to_regclass(name)::text, ', ') into tables
 from unnest(array[
  'public.submissions', 'public.outbox_events', 'public.extracted_data',
  'public.foods', 'public.reviews', 'public.forum_posts',
  'public.forum_comments', 'public.forum_votes', 'public.outbox_webhook_deliveries',
  'public.food_analytics'
 ]) as names(name)
 where to_regclass(name) is not null;
 execute 'truncate table ' || tables;
end $$;

-- Auth's foreign keys remove associated identities and sessions.
-- Storage-owned files must be removed through Supabase Storage before deleting users.
delete from auth.users;
commit;
