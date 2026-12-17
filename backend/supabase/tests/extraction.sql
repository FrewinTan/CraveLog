-- Disposable database only; all rows roll back. Worker RPCs are service-role-only.
begin;
insert into auth.users(id) values
 ('11111111-1111-4111-8111-111111111111'),
 ('22222222-2222-4222-8222-222222222222'),
 ('33333333-3333-4333-8333-333333333333');
set local role authenticated;
select set_config('request.jwt.claim.sub', '11111111-1111-4111-8111-111111111111', true);
do $$
declare sid uuid; claim jsonb;
begin
 sid := (public.cravelog_begin('https://www.instagram.com/p/shared/')->'submission'->>'id')::uuid;
 perform set_config('test.extract_sid', sid::text, true);
 claim := public.cravelog_claim_delivery(sid);
 perform set_config('test.extract_event', claim->>'event_id', true);
 -- Publication and extraction claims must be separate operations.
 begin
  perform public.cravelog_worker_claim((claim->>'event_id')::uuid, sid,
   'https://www.instagram.com/p/shared/', 'caption-rules-v1');
  raise exception 'User could call backend worker RPC';
 exception when insufficient_privilege then null;
 end;
 perform public.cravelog_delivery_result((claim->>'event_id')::uuid, (claim->>'claim_token')::uuid);
 -- A queued event must not become a fake timeout just because no worker ran yet.
 update public.submissions set updated_at = clock_timestamp() - interval '5 minutes' where id = sid;
 assert public.cravelog_get(sid)->>'status' = 'fetching';
end $$;
set local role service_role;
do $$
declare sid uuid := current_setting('test.extract_sid')::uuid;
 eid uuid := current_setting('test.extract_event')::uuid; claim jsonb; result jsonb;
begin
 assert public.cravelog_worker_claim(eid,sid,'https://www.instagram.com/p/wrong/','caption-rules-v1')->>'action' = 'skip';
 claim := public.cravelog_worker_claim(eid,sid,'https://www.instagram.com/p/shared/','caption-rules-v1');
 assert claim->>'action' = 'process';
 assert public.cravelog_worker_claim(eid,sid,'https://www.instagram.com/p/shared/','caption-rules-v1')->>'action' = 'retry';
 result := '{"caption":"Restaurant: Original","raw_html":"<html/>","content_hash":"hash","retrieval_method":"public_page_json","extraction_version":"caption-rules-v1","candidates":[{"id":"candidate-1","restaurant":"Original","location":null,"cuisine":null,"dishes":[],"evidence":{"restaurant":"Restaurant: Original"}}]}';
 assert public.cravelog_worker_finish(eid,sid,(claim->>'claim_token')::uuid,result);
 assert not public.cravelog_worker_finish(eid,sid,(claim->>'claim_token')::uuid,result);
 assert public.cravelog_worker_claim(eid,sid,'https://www.instagram.com/p/shared/','caption-rules-v1')->>'action' = 'skip';
end $$;
set local role authenticated;
do $$
declare sid uuid := current_setting('test.extract_sid')::uuid; result jsonb;
begin
 result := public.cravelog_get(sid);
 assert result->>'status' = 'review';
 assert result->>'caption' = 'Restaurant: Original';
 assert not (result ? 'raw_html');
 assert not (result ? 'extraction_claim_token');
 assert (select count(*) from public.extracted_data) = 1;
 assert (select submission_id = sid and source_url = 'https://www.instagram.com/p/shared/' from public.extracted_data);
 perform set_config('test.extract_time', (select extracted_at::text from public.extracted_data), true);
 perform public.cravelog_confirm(sid,'[{"id":"candidate-1","restaurant":"User correction","dishes":[]}]');
 assert public.cravelog_foods()->0->>'restaurant' = 'User correction';
 assert (select candidates->0->>'restaurant' from public.extracted_data) = 'Original';
 assert (select extracted->0->>'restaurant' from public.reviews) = 'Original';
 assert (select confirmed->0->>'restaurant' from public.reviews) = 'User correction';
end $$;

-- A second user gets the machine cache, never the first user's corrections.
select set_config('request.jwt.claim.sub', '22222222-2222-4222-8222-222222222222', true);
do $$
declare sid uuid; claim jsonb;
begin
 assert (select count(*) from public.extracted_data) = 0;
 sid := (public.cravelog_begin('https://www.instagram.com/p/shared/')->'submission'->>'id')::uuid;
 perform set_config('test.extract_sid2', sid::text, true);
 claim := public.cravelog_claim_delivery(sid);
 perform set_config('test.extract_event2', claim->>'event_id', true);
 perform public.cravelog_delivery_result((claim->>'event_id')::uuid,(claim->>'claim_token')::uuid);
end $$;
set local role service_role;
do $$ begin
 assert public.cravelog_worker_claim(current_setting('test.extract_event2')::uuid,
 current_setting('test.extract_sid2')::uuid,'https://www.instagram.com/p/shared/','caption-rules-v1')->>'reason' = 'cached';
end $$;
set local role authenticated;
do $$ begin
 assert public.cravelog_get(current_setting('test.extract_sid2')::uuid)->>'status' = 'review';
 assert (select count(*) from public.extracted_data) = 1;
 assert (select candidates->0->>'restaurant' from public.extracted_data) = 'Original';
 assert (select extracted_at = current_setting('test.extract_time')::timestamptz from public.extracted_data);
 assert public.cravelog_foods() = '[]'::jsonb;
 assert (select count(*) from public.reviews) = 0;
end $$;

-- Expired cache must not be extended merely by copying it to another owner.
reset role;
update public.extracted_data set extracted_at = clock_timestamp() - interval '2 days';
set local role authenticated;
select set_config('request.jwt.claim.sub', '33333333-3333-4333-8333-333333333333', true);
do $$
declare sid uuid; claim jsonb;
begin
 sid := (public.cravelog_begin('https://www.instagram.com/p/shared/')->'submission'->>'id')::uuid;
 perform set_config('test.extract_sid3',sid::text,true);
 claim := public.cravelog_claim_delivery(sid);
 perform set_config('test.extract_event3',claim->>'event_id',true);
 perform public.cravelog_delivery_result((claim->>'event_id')::uuid,(claim->>'claim_token')::uuid);
end $$;
set local role service_role;
do $$
declare sid uuid := current_setting('test.extract_sid3')::uuid;
 eid uuid := current_setting('test.extract_event3')::uuid; claim jsonb;
begin
 claim := public.cravelog_worker_claim(eid,sid,'https://www.instagram.com/p/shared/','caption-rules-v1');
 assert claim->>'action' = 'process';
 assert public.cravelog_worker_finish(eid,sid,(claim->>'claim_token')::uuid,null,'post_unavailable','Post unavailable.');
end $$;
set local role authenticated;
do $$ begin
 assert public.cravelog_get(current_setting('test.extract_sid3')::uuid)->>'status' = 'failed';
 assert (select count(*) from public.extracted_data) = 0;
 assert (select published_at is not null and last_error is null from public.outbox_events);
end $$;
-- User-provided compatibility results must never seed the shared machine cache.
set local role authenticated;
do $$
declare sid uuid; other_id uuid;
begin
 sid := (public.cravelog_begin('https://www.instagram.com/p/untrustedcache/')->'submission'->>'id')::uuid;
 perform public.cravelog_ready(sid,'Restaurant: Forged','', 'hash','public_page_json','caption-rules-v1',
  '[{"id":"candidate-1","restaurant":"Forged","evidence":{},"dishes":[]}]');
 assert (select not cache_eligible from public.extracted_data where submission_id = sid);
 other_id := (public.cravelog_begin('https://www.instagram.com/p/forgedcache/')->'submission'->>'id')::uuid;
 begin
  insert into public.extracted_data(submission_id, owner_id, source_url, caption, content_hash,
    retrieval_method, extraction_version, candidates, cache_eligible)
  values (other_id,auth.uid(),'https://www.instagram.com/p/forgedcache/','Fake','hash','fake','caption-rules-v1','[]',true);
  raise exception 'Client seeded trusted cache';
 exception when insufficient_privilege then null;
 end;
end $$;
select set_config('request.jwt.claim.sub', '22222222-2222-4222-8222-222222222222', true);
do $$
declare sid uuid; claim jsonb;
begin
 sid := (public.cravelog_begin('https://www.instagram.com/p/untrustedcache/')->'submission'->>'id')::uuid;
 claim := public.cravelog_claim_delivery(sid);
 perform public.cravelog_delivery_result((claim->>'event_id')::uuid,(claim->>'claim_token')::uuid);
 perform set_config('test.untrusted_sid',sid::text,true);
 perform set_config('test.untrusted_event',claim->>'event_id',true);
end $$;
set local role service_role;
do $$ begin
 assert public.cravelog_worker_claim(current_setting('test.untrusted_event')::uuid,
  current_setting('test.untrusted_sid')::uuid,'https://www.instagram.com/p/untrustedcache/','caption-rules-v1')->>'action' = 'process';
end $$;
rollback;
\echo 'Passed: separate extraction storage, submission/URL linking, replay safety, cache reuse, review isolation and expiry.'
