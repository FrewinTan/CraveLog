-- Disposable database only: public snapshot copies, idempotency, and isolation.
begin;
insert into auth.users(id,raw_user_meta_data) values
 ('11111111-1111-4111-8111-111111111111','{"name":"Alice"}'),
 ('22222222-2222-4222-8222-222222222222','{"name":"Bob"}');
set local role authenticated;
select set_config('request.jwt.claim.sub','11111111-1111-4111-8111-111111111111',true);
do $$
declare sid uuid; fid uuid; post jsonb;
begin
 sid:=(public.cravelog_begin('https://www.instagram.com/p/forumcopy/')->'submission'->>'id')::uuid;
 perform public.cravelog_ready(sid,'private caption','private html','hash','public_page_json','v1',
  '[{"id":"candidate","restaurant":"Alice cafe","location":"1 Food Road","cuisine":"Cafe","evidence":{"restaurant":"private evidence"},"dishes":[{"name":"Tea","price":"4.50","currency":"SGD","evidence":"private evidence"}]}]');
 perform public.cravelog_confirm(sid,
  '[{"id":"candidate","restaurant":"Alice cafe","location":"1 Food Road","cuisine":"Cafe","dishes":[{"name":"Tea","price":"4.50","currency":"SGD"}]}]');
 select id into fid from public.foods where submission_id=sid;
 post:=public.cravelog_forum_create('Alice collection','Public message',array[fid]);
 perform set_config('test.copy_post',post->>'id',true);
 perform public.cravelog_forum_save((post->>'id')::uuid,0);
 assert (select count(*) from public.submissions)=1; -- Reuse an existing saved source record.
 assert (select count(*) from public.foods)=2;
 assert (select count(*) from public.outbox_events)=1; -- Only the original ingestion event.
 assert (select count(*) from public.reviews)=1; -- Saving is not a new review.

end $$;
set local role anon;
select set_config('request.jwt.claim.sub','',true);
do $$ begin
 begin
  perform public.cravelog_forum_save(current_setting('test.copy_post')::uuid,0);
  raise exception 'Anonymous saved food';
 exception when insufficient_privilege then null; end;
end $$;
set local role authenticated;
select set_config('request.jwt.claim.sub','22222222-2222-4222-8222-222222222222',true);
do $$
declare saved jsonb; again jsonb; pid uuid:=current_setting('test.copy_post')::uuid;
begin
 saved:=public.cravelog_forum_save(pid,0);
 perform set_config('test.copy_food',saved->>'id',true);
 assert saved->>'restaurant'='Alice cafe';
 assert saved->>'source_url'='https://www.instagram.com/p/forumcopy/';
 assert saved->'saved_from_forum'->>'post_id'=pid::text;
 assert saved->'saved_from_forum'->>'author_name'='Alice';
 assert saved->>'reviewed'='false';
 assert saved->'evidence'='{}'::jsonb;
 assert saved->'dishes'->0->>'evidence'='';
 assert not(saved::text like '%private%');
 assert (select count(*) from public.foods)=1;
 assert (select count(*) from public.submissions where status='saved')=1;
 assert (select count(*) from public.outbox_events)=0;
 assert (select count(*) from public.extracted_data)=0;
 assert (select count(*) from public.reviews)=0;
 again:=public.cravelog_forum_save(pid,0);
 assert saved->>'id'=again->>'id';
 assert (select count(*) from public.foods)=1;
 perform public.cravelog_edit_food((saved->>'id')::uuid, jsonb_build_object(
  'id',saved->>'candidate_id','restaurant','Bob private edit','dishes',saved->'dishes'));
 again:=public.cravelog_forum_save(pid,0);
 assert again->>'restaurant'='Bob private edit'; -- Re-saving never overwrites the user's copy.
 assert again->>'reviewed'='true';
 assert (select count(*) from public.reviews)=1;
 assert (select extracted->0->>'restaurant' from public.reviews)='Alice cafe';
 assert (select confirmed->0->>'restaurant' from public.reviews)='Bob private edit';
 assert public.cravelog_forum_post(pid)->'collection'->0->>'restaurant'='Alice cafe';
 begin
  perform public.cravelog_forum_save(pid,1);
  raise exception 'Invalid food index accepted';
 exception when sqlstate 'CL409' then null; end;
end $$;
select set_config('request.jwt.claim.sub','11111111-1111-4111-8111-111111111111',true);
do $$ begin
 assert public.cravelog_foods()->0->>'restaurant'='Alice cafe';
 assert public.cravelog_forum_delete('post',current_setting('test.copy_post')::uuid);
end $$;
select set_config('request.jwt.claim.sub','22222222-2222-4222-8222-222222222222',true);
do $$ begin
 assert (select count(*) from public.foods)=1; -- Deleting the public post keeps saved copies.
 assert public.cravelog_foods()->0->>'restaurant'='Bob private edit';
 begin
  perform public.cravelog_forum_save(current_setting('test.copy_post')::uuid,0);
  raise exception 'Deleted post saved';
 exception when sqlstate 'CL404' then null; end;
end $$;
rollback;
