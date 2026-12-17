-- Disposable database only: personal favourites, history, ownership, and public snapshots.
begin;
insert into auth.users(id,raw_user_meta_data) values
 ('11111111-1111-4111-8111-111111111111','{"name":"Alice"}'),
 ('22222222-2222-4222-8222-222222222222','{"name":"Bob"}');
set local role authenticated;
select set_config('request.jwt.claim.sub','11111111-1111-4111-8111-111111111111',true);
do $$
declare sid uuid; fid uuid; saved jsonb; post jsonb;
begin
 sid:=(public.cravelog_begin('https://www.instagram.com/p/favoritefood/')->'submission'->>'id')::uuid;
 perform public.cravelog_ready(sid,'caption','html','hash','public_page_json','v1',
  '[{"id":"candidate","restaurant":"Cafe","dishes":[]}]');
 perform public.cravelog_confirm(sid,'[{"id":"candidate","restaurant":"Cafe","dishes":[]}]');
 select id into fid from public.foods where submission_id=sid;
 perform set_config('test.favorite_food',fid::text,true);
 assert not coalesce((public.cravelog_foods()->0->>'favorite')::boolean,false);
 saved:=public.cravelog_favorite_food(fid,true);
 assert saved->>'id'=fid::text and saved->>'favorite'='true';
 assert public.cravelog_foods()->0->>'favorite'='true';
 perform public.cravelog_favorite_food(fid,true); -- Retrying is idempotent.
 assert (select count(*) from public.foods)=1;
 assert (select count(*) from public.reviews)=1;
 assert (select count(*) from public.outbox_events)=1;
 perform public.cravelog_edit_food(fid,'{"id":"candidate","restaurant":"Edited cafe","dishes":[]}');
 assert public.cravelog_foods()->0->>'favorite'='true';
 assert (select count(*) from public.reviews)=2;
 post:=public.cravelog_forum_create('Favourite cafe','',array[fid]);
 perform set_config('test.favorite_post',post->>'id',true);
 assert not ((post->'collection'->0) ? 'favorite'); -- This flag is private.
 begin
  perform public.cravelog_favorite_food(fid,null);
  raise exception 'Null favourite accepted';
 exception when sqlstate 'CL409' then null; end;
end $$;
select set_config('request.jwt.claim.sub','22222222-2222-4222-8222-222222222222',true);
do $$
declare saved jsonb;
begin
 begin
  perform public.cravelog_favorite_food(current_setting('test.favorite_food')::uuid,false);
  raise exception 'Another account changed a favourite';
 exception when sqlstate 'CL404' then null; end;
 saved:=public.cravelog_forum_save(current_setting('test.favorite_post')::uuid,0);
 assert not coalesce((saved->>'favorite')::boolean,false); -- Copies do not inherit favourites.
 perform public.cravelog_favorite_food((saved->>'id')::uuid,true);
 perform public.cravelog_favorite_food((saved->>'id')::uuid,false);
 assert public.cravelog_foods()->0->>'favorite'='false';
 assert public.cravelog_foods()->0->'saved_from_forum'->>'post_id'=current_setting('test.favorite_post');
 assert (select count(*) from public.reviews)=0;
end $$;
select set_config('request.jwt.claim.sub','11111111-1111-4111-8111-111111111111',true);
do $$ begin
 assert public.cravelog_foods()->0->>'favorite'='true';
 perform public.cravelog_favorite_food(current_setting('test.favorite_food')::uuid,false);
 assert public.cravelog_foods()->0->>'favorite'='false';
 assert public.cravelog_foods()->0->>'restaurant'='Edited cafe';
end $$;
set local role anon;
select set_config('request.jwt.claim.sub','',true);
do $$ begin
 begin
  perform public.cravelog_favorite_food(current_setting('test.favorite_food')::uuid,true);
  raise exception 'Anonymous favourite accepted';
 exception when insufficient_privilege then null; end;
end $$;
rollback;
