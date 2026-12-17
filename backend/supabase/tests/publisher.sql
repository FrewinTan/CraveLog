-- Disposable database only. Background publisher claims span accounts safely.
begin;
insert into auth.users(id) values
 ('11111111-1111-4111-8111-111111111111'),
 ('22222222-2222-4222-8222-222222222222');
set local role authenticated;
select set_config('request.jwt.claim.sub','11111111-1111-4111-8111-111111111111',true);
do $$
declare sid uuid;
begin
 sid := (public.cravelog_begin('https://www.instagram.com/p/queuedpublisher/')->'submission'->>'id')::uuid;
 perform set_config('test.publisher_sid',sid::text,true);
 update public.submissions set updated_at = clock_timestamp() - interval '1 day' where id = sid;
 assert public.cravelog_get(sid)->>'processing_stage' = 'queued';
 begin
  perform public.cravelog_worker_publish_claim();
  raise exception 'User could claim background publication';
 exception when insufficient_privilege then null;
 end;
end $$;
set local role service_role;
do $$
declare event jsonb;
begin
 event := public.cravelog_worker_publish_claim();
 assert event->>'submission_id' = current_setting('test.publisher_sid');
 assert event->>'attempts' = '1' and event->>'published_at' is null;
 assert public.cravelog_worker_publish_claim() is null;
 perform set_config('test.publisher_event',event->>'event_id',true);
 perform set_config('test.publisher_old_token',event->>'claim_token',true);
end $$;
set local role authenticated;
do $$ begin
 assert public.cravelog_get(current_setting('test.publisher_sid')::uuid)->>'processing_stage' = 'sending';
end $$;
-- Simulate a crash after sending but before recording an acknowledgement.
reset role;
update public.outbox_events set claim_until = clock_timestamp() - interval '1 second'
where event_id = current_setting('test.publisher_event')::uuid;
set local role service_role;
do $$
declare event jsonb;
begin
 event := public.cravelog_worker_publish_claim();
 assert event->>'event_id' = current_setting('test.publisher_event');
 assert event->>'attempts' = '2';
 assert event->>'claim_token' <> current_setting('test.publisher_old_token');
 assert not public.cravelog_worker_publish_result((event->>'event_id')::uuid,
  current_setting('test.publisher_old_token')::uuid);
 assert public.cravelog_worker_publish_result((event->>'event_id')::uuid,
  (event->>'claim_token')::uuid, 'delivery_timeout');
 assert public.cravelog_worker_publish_claim() is null;
end $$;
set local role authenticated;
do $$
declare old_id uuid := current_setting('test.publisher_sid')::uuid; result jsonb;
begin
 result := public.cravelog_get(old_id);
 assert result->>'status' = 'failed';
 assert result->>'error_code' = 'delivery_timeout';
 assert result->>'processing_stage' = 'failed';
 assert (select published_at is null from public.outbox_events where submission_id = old_id);
 result := public.cravelog_begin('https://www.instagram.com/p/queuedpublisher/', true, old_id);
 assert result->'submission'->>'id' <> old_id::text;
 assert result->'submission'->>'processing_stage' = 'queued';
 perform set_config('test.publisher_retry',result->'submission'->>'id',true);
end $$;
set local role service_role;
do $$
declare event jsonb;
begin
 event := public.cravelog_worker_publish_claim();
 assert event->>'submission_id' = current_setting('test.publisher_retry');
 assert event->>'event_id' <> current_setting('test.publisher_event');
 assert public.cravelog_worker_publish_result((event->>'event_id')::uuid,(event->>'claim_token')::uuid);
 assert not public.cravelog_worker_publish_result((event->>'event_id')::uuid,(event->>'claim_token')::uuid,'delivery_failed');
end $$;
set local role authenticated;
do $$ begin
 assert public.cravelog_get(current_setting('test.publisher_retry')::uuid)->>'processing_stage' = 'extracting';
 assert public.cravelog_get(current_setting('test.publisher_sid')::uuid)->>'status' = 'failed';
end $$;
select set_config('request.jwt.claim.sub','22222222-2222-4222-8222-222222222222',true);
select public.cravelog_begin('https://www.instagram.com/p/otherpublisher/');
set local role service_role;
do $$
declare event jsonb;
begin
 event := public.cravelog_worker_publish_claim();
 assert event->>'owner_id' = '22222222-2222-4222-8222-222222222222';
 assert public.cravelog_worker_publish_result((event->>'event_id')::uuid,(event->>'claim_token')::uuid);
 assert public.cravelog_worker_publish_claim() is null;
end $$;
set local role anon;
do $$ begin
 begin
  perform public.cravelog_worker_publish_result(current_setting('test.publisher_event')::uuid,
   current_setting('test.publisher_old_token')::uuid);
  raise exception 'Anonymous publication result accepted';
 exception when insufficient_privilege then null;
 end;
end $$;
rollback;
\echo 'Passed: background publication, queue stages, crash recovery, retired submissions and service-only access.'
