-- Disposable database only: authors can change text without changing saved collections/discussions.
begin;
insert into auth.users(id,raw_user_meta_data) values
 ('11111111-1111-4111-8111-111111111111','{"name":"Alice"}'),
 ('22222222-2222-4222-8222-222222222222','{"name":"Bob"}');
set local role authenticated;
select set_config('request.jwt.claim.sub','11111111-1111-4111-8111-111111111111',true);
do $$
declare sid uuid; fid uuid; post jsonb;
begin
 sid:=(public.cravelog_begin('https://www.instagram.com/p/forumedit/')->'submission'->>'id')::uuid;
 perform public.cravelog_ready(sid,'private caption','private html','hash','public_page_json','v1',
  '[{"id":"candidate","restaurant":"Original cafe","dishes":[]}]');
 perform public.cravelog_confirm(sid,'[{"id":"candidate","restaurant":"Reviewed cafe","dishes":[]}]');
 select id into fid from public.foods where submission_id=sid;
 post:=public.cravelog_forum_create('Original title','Original body',array[fid]);
 perform set_config('test.edit_post',post->>'id',true);
 perform set_config('test.edit_collection',(post->'collection')::text,true);
 perform set_config('test.edit_created',post->>'created_at',true);
end $$;
select set_config('request.jwt.claim.sub','22222222-2222-4222-8222-222222222222',true);
do $$
declare pid uuid:=current_setting('test.edit_post')::uuid;
begin
 perform public.cravelog_forum_vote(pid,1);
 perform public.cravelog_forum_comment(pid,'Keep this comment.');
 begin
  perform public.cravelog_forum_edit(pid,'Stolen title','Stolen body');
  raise exception 'Non-author edited a post';
 exception when sqlstate 'CL404' then null; end;
 assert public.cravelog_forum_post(pid)->>'title'='Original title';
end $$;
select set_config('request.jwt.claim.sub','11111111-1111-4111-8111-111111111111',true);
do $$
declare pid uuid:=current_setting('test.edit_post')::uuid; updated jsonb;
begin
 updated:=public.cravelog_forum_edit(pid,'  Updated title  ','Updated body');
 assert updated->>'title'='Updated title';
 assert updated->>'body'='Updated body';
 assert updated->>'author_name'='Alice';
 assert updated->'collection'=current_setting('test.edit_collection')::jsonb;
 assert updated->>'created_at'=current_setting('test.edit_created');
 assert updated->>'score'='1';
 assert updated->>'comment_count'='1';
 assert public.cravelog_foods()->0->>'restaurant'='Reviewed cafe';
 begin
  perform public.cravelog_forum_edit(pid,'  ','Invalid');
  raise exception 'Blank title accepted';
 exception when sqlstate 'CL409' then null; end;
 perform public.cravelog_forum_delete('post',pid);
 begin
  perform public.cravelog_forum_edit(pid,'Restore deleted','No');
  raise exception 'Edited a deleted post';
 exception when sqlstate 'CL404' then null; end;
end $$;
set local role anon;
select set_config('request.jwt.claim.sub','',true);
do $$ begin
 begin
  perform public.cravelog_forum_edit(current_setting('test.edit_post')::uuid,'Anonymous edit','No');
  raise exception 'Anonymous edit accepted';
 exception when insufficient_privilege then null; end;
end $$;
rollback;
