-- Disposable database only. Run after analytics.sql and the webhook test fixture.
begin;
insert into auth.users(id) values
 ('11111111-1111-4111-8111-111111111111'),('22222222-2222-4222-8222-222222222222');
set local role authenticated;
select set_config('request.jwt.claim.sub','11111111-1111-4111-8111-111111111111',true);
do $$ declare sid uuid; fid uuid; n integer; begin
 sid:=(public.cravelog_begin('https://www.instagram.com/p/analyticsfood/')->'submission'->>'id')::uuid;
 perform public.cravelog_ready(sid,'caption','html','hash','public_page_json','v1',
  '[{"id":"one","restaurant":"Cafe","cuisine":"Thai","dishes":[]}]');
 perform public.cravelog_confirm(sid,'[{"id":"one","restaurant":"Cafe","cuisine":"Thai","dishes":[]}]');
 select id into fid from public.foods where submission_id=sid;
 perform set_config('test.analytics_food',fid::text,true);
 perform set_config('test.analytics_sid',sid::text,true);
 assert (select requested_revision=1 from public.food_analytics);
 assert (select count(*)=1 from public.outbox_events where event_type='food.saved');
 assert public.cravelog_analytics()->>'pending'='true';
 perform public.cravelog_favorite_food(fid,true);
 assert (select count(*)=1 from public.outbox_events where event_type='food.saved');
 perform public.cravelog_edit_food(fid,'{"id":"one","restaurant":"Edited Cafe","cuisine":"Malay","dishes":[]}');
 assert (select requested_revision=2 from public.food_analytics);
 assert (select count(*)=2 from public.outbox_events where event_type='food.saved');
 select count(*) into n from public.outbox_events;
 begin
  insert into public.foods(owner_id,submission_id,candidate_id,record)
   values(auth.uid(),sid,'rolledback','{"restaurant":"Rollback","dishes":[]}');
  raise exception using errcode='CL409',message='Rollback fixture';
 exception when sqlstate 'CL409' then null; end;
 assert (select count(*)=n from public.outbox_events);
 assert (select requested_revision=2 from public.food_analytics);
 begin
  perform public.cravelog_worker_analytics_snapshot(array[]::uuid[]);
  raise exception 'Owner could execute analytics worker RPC';
 exception when insufficient_privilege then null; end;
 begin
  update public.food_analytics set processed_revision=2;
  raise exception 'Owner could write analytics';
 exception when insufficient_privilege then null; end;
end $$;
select set_config('request.jwt.claim.sub','22222222-2222-4222-8222-222222222222',true);
do $$ begin
 assert public.cravelog_analytics()->'summary'->>'saved_foods'='0';
 assert not exists(select 1 from public.food_analytics);
end $$;
reset role;
-- Worker publication errors must not turn an already-saved submission into failed.
set local role service_role;
do $$ declare event jsonb; snapshots jsonb; summary jsonb; begin
 event:=public.cravelog_worker_publish_claim();
 assert event->>'event_type'='food.saved';
 perform set_config('test.analytics_event',event->>'event_id',true);
 assert public.cravelog_worker_publish_result((event->>'event_id')::uuid,(event->>'claim_token')::uuid,'delivery_failed');
 snapshots:=public.cravelog_worker_analytics_snapshot(array[(event->>'event_id')::uuid]);
 assert jsonb_array_length(snapshots)=1;
 assert snapshots->0->>'revision'='2';
 assert snapshots->0->'foods'->0->>'restaurant'='Edited Cafe';
 assert public.cravelog_worker_analytics_snapshot(array[gen_random_uuid()])='[]'::jsonb;
 summary:='{"saved_foods":1,"dishes":0,"cuisines":[{"name":"Malay","count":1}],"restaurants":[{"name":"Edited Cafe","count":1}]}';
 assert public.cravelog_worker_analytics_store('11111111-1111-4111-8111-111111111111',1,summary);
 assert public.cravelog_worker_analytics_store('11111111-1111-4111-8111-111111111111',2,summary);
 assert not public.cravelog_worker_analytics_store('11111111-1111-4111-8111-111111111111',1,summary);
 assert not public.cravelog_worker_analytics_store('11111111-1111-4111-8111-111111111111',2,summary);
 assert public.cravelog_worker_analytics_snapshot(array[(event->>'event_id')::uuid])='[]'::jsonb;
end $$;
reset role;
do $$ begin
 assert (select status='saved' from public.submissions where id=current_setting('test.analytics_sid')::uuid);
 assert (select next_attempt_at>clock_timestamp() and published_at is null from public.outbox_events where event_id=current_setting('test.analytics_event')::uuid);
 -- Complete both due analytics deliveries. Original ingestion is inactive after review.
 update public.outbox_events set next_attempt_at=clock_timestamp()-interval '1 second' where event_type='food.saved';
end $$;
set local role service_role;
do $$ declare event jsonb; begin
 for i in 1..2 loop
  event:=public.cravelog_worker_publish_claim();
  assert event->>'event_type'='food.saved';
  assert public.cravelog_worker_publish_result((event->>'event_id')::uuid,(event->>'claim_token')::uuid);
 end loop;
 assert public.cravelog_worker_publish_claim() is null;
end $$;
reset role;
-- Webhook notification and acknowledgement retirement also work for saved submissions.
do $$ begin
 assert (select count(*)=2 from public.outbox_webhook_deliveries d join public.outbox_events e using(event_id) where e.event_type='food.saved');
 update public.outbox_webhook_deliveries set next_attempt_at=clock_timestamp()-interval '1 second';
 perform public.cravelog_retry_outbox_webhooks();
 assert not exists(select 1 from public.outbox_webhook_deliveries where completed_at is null);
end $$;
set local role authenticated;
select set_config('request.jwt.claim.sub','11111111-1111-4111-8111-111111111111',true);
do $$ begin
 assert public.cravelog_analytics()->>'pending'='false';
 assert public.cravelog_analytics()->'summary'->>'saved_foods'='1';
 -- A food copied from the community follows the same transactional trigger.
 perform set_config('test.analytics_post',public.cravelog_forum_create('Shared find','',array[current_setting('test.analytics_food')::uuid])->>'id',true);
end $$;
select set_config('request.jwt.claim.sub','22222222-2222-4222-8222-222222222222',true);
select public.cravelog_forum_save(current_setting('test.analytics_post')::uuid,0);
do $$ begin assert public.cravelog_analytics()->>'pending'='true'; end $$;
set local role anon;
select set_config('request.jwt.claim.sub','',true);
do $$ begin
 begin
  perform public.cravelog_analytics();
  raise exception 'Anonymous analytics allowed';
 exception when insufficient_privilege then null; end;
end $$;
reset role;
delete from auth.users where id='11111111-1111-4111-8111-111111111111';
do $$ begin
 assert not exists(select 1 from public.food_analytics where owner_id='11111111-1111-4111-8111-111111111111');
 assert public.cravelog_worker_analytics_snapshot(array[current_setting('test.analytics_event')::uuid])='[]'::jsonb;
 assert (select count(*)=1 from public.food_analytics);
end $$;
rollback;
