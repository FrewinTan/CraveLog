-- Disposable database only. Tests public snapshots and authenticated discussion ownership.
begin;
insert into auth.users(id,raw_user_meta_data) values
 ('11111111-1111-4111-8111-111111111111','{"name":"Alice","email":"private@example.com"}'),
 ('22222222-2222-4222-8222-222222222222','{"name":"Bob"}');
set local role authenticated;
select set_config('request.jwt.claim.sub','11111111-1111-4111-8111-111111111111',true);
do $$
declare sid uuid; fid uuid; post jsonb; comment jsonb;
begin
 sid:=(public.cravelog_begin('https://www.instagram.com/p/forumalice/')->'submission'->>'id')::uuid;
 perform public.cravelog_ready(sid,'private original caption','private raw html','hash','public_page_json','v1',
  '[{"id":"candidate","restaurant":"Original","location":"1 Food Road","cuisine":"Cafe","evidence":{"restaurant":"private evidence"},"dishes":[{"name":"Toast","price":"5.00","currency":"SGD","evidence":"private dish evidence"}]}]');
 perform public.cravelog_confirm(sid,
  '[{"id":"candidate","restaurant":"Alice correction","location":"1 Food Road","cuisine":"Cafe","dishes":[{"name":"Toast","price":"5.00","currency":"SGD","evidence":"private dish evidence"}]}]');
 select id into fid from public.foods where submission_id=sid;
 perform set_config('test.forum_food',fid::text,true);
 post:=public.cravelog_forum_create('Weekend favourites','Try the toast.',array[fid]);
 perform set_config('test.forum_post',post->>'id',true);
 assert post->>'author_name'='Alice';
 assert post->'collection'->0->>'restaurant'='Alice correction';
 assert post->'collection'->0->>'source_url'='https://www.instagram.com/p/forumalice/';
 assert post->'collection'->0->'dishes'->0->>'price'='5.00';
 assert not(post::text like '%private%');
 assert not(post::text like '%evidence%');
 begin
  perform public.cravelog_forum_create('Duplicate finds','',array[fid,fid]);
  raise exception 'Duplicate selections accepted';
 exception when sqlstate 'CL409' then null;
 end;
 comment:=public.cravelog_forum_comment((post->>'id')::uuid,'My favourite brunch spot.');
 perform set_config('test.forum_comment',comment->>'id',true);
end $$;

-- Publishing a snapshot does not expose future private notebook changes.
reset role;
update public.foods set record=jsonb_set(record,'{restaurant}','"Later private change"') where id=current_setting('test.forum_food')::uuid;
set local role anon;
select set_config('request.jwt.claim.sub','',true);
do $$
declare post jsonb; thread jsonb;
begin
 post:=public.cravelog_forum_post(current_setting('test.forum_post')::uuid);
 assert post->'collection'->0->>'restaurant'='Alice correction';
 assert post->>'my_vote'='0';
 assert jsonb_array_length(public.cravelog_forum_feed()->'posts')=1;
 assert jsonb_array_length(public.cravelog_forum_feed('new','Alice correction')->'posts')=1;
 thread:=public.cravelog_forum_thread((post->>'id')::uuid);
 assert jsonb_array_length(thread->'comments')=1;
 begin
  perform * from public.foods;
  raise exception 'Anonymous private notebook read allowed';
 exception when insufficient_privilege then null;
 end;
 begin
  perform * from public.forum_posts;
  raise exception 'Anonymous raw forum table read allowed';
 exception when insufficient_privilege then null;
 end;
 begin
  perform public.cravelog_forum_vote((post->>'id')::uuid,1);
  raise exception 'Anonymous vote allowed';
 exception when insufficient_privilege then null;
 end;
 begin
  perform public.cravelog_forum_feed('new','',null,0);
  raise exception 'Unbounded null pagination allowed';
 exception when sqlstate 'CL409' then null;
 end;
end $$;
set local role authenticated;
select set_config('request.jwt.claim.sub','22222222-2222-4222-8222-222222222222',true);
do $$
declare pid uuid:=current_setting('test.forum_post')::uuid; sid uuid; fid uuid; post jsonb; reply jsonb;
begin
 begin
  perform public.cravelog_forum_create('Stolen collection','',array[current_setting('test.forum_food')::uuid]);
  raise exception 'Other user food published';
 exception when sqlstate 'CL409' then null;
 end;
 assert public.cravelog_forum_vote(pid,1)->>'score'='1';
 assert public.cravelog_forum_vote(pid,1)->>'score'='1';
 assert public.cravelog_forum_vote(pid,-1)->>'score'='-1';
 assert public.cravelog_forum_vote(pid,0)->>'score'='0';
 perform public.cravelog_forum_vote(pid,1);
 reply:=public.cravelog_forum_comment(pid,'How is the coffee?',current_setting('test.forum_comment')::uuid);
 perform set_config('test.forum_reply',reply->>'id',true);
 assert reply->>'parent_id'=current_setting('test.forum_comment');
 assert not public.cravelog_forum_delete('post',pid);
 assert not public.cravelog_forum_delete('comment',current_setting('test.forum_comment')::uuid);
 sid:=(public.cravelog_begin('https://www.instagram.com/p/forumbob/')->'submission'->>'id')::uuid;
 perform public.cravelog_ready(sid,'Restaurant: Bob Cafe','','hash','public_page_json','v1',
 '[{"id":"candidate","restaurant":"Bob Cafe","evidence":{},"dishes":[]}]');
 perform public.cravelog_confirm(sid,'[{"id":"candidate","restaurant":"Bob Cafe","dishes":[]}]');
 select id into fid from public.foods where submission_id=sid;
 post:=public.cravelog_forum_create('Another collection','Coffee places',array[fid]);
 perform set_config('test.forum_post2',post->>'id',true);
 assert public.cravelog_forum_feed('new')->'posts'->0->>'id'=post->>'id';
 assert public.cravelog_forum_feed('top')->'posts'->0->>'id'=pid::text;
 begin
  perform public.cravelog_forum_comment((post->>'id')::uuid,'Wrong thread',current_setting('test.forum_comment')::uuid);
  raise exception 'Cross-post reply allowed';
 exception when sqlstate 'CL404' then null;
 end;
 assert jsonb_array_length(public.cravelog_forum_feed('new','',1,0)->'posts')=1;
 assert public.cravelog_forum_feed('new','',1,0)->>'has_more'='true';
 assert public.cravelog_forum_feed('new','',1,1)->>'has_more'='false';
end $$;
select set_config('request.jwt.claim.sub','11111111-1111-4111-8111-111111111111',true);
do $$
declare pid uuid:=current_setting('test.forum_post')::uuid; thread jsonb;
begin
 perform public.cravelog_forum_vote(pid,1);
 assert public.cravelog_forum_post(pid)->>'score'='2';
 assert public.cravelog_forum_delete('comment',current_setting('test.forum_comment')::uuid);
 thread:=public.cravelog_forum_thread(pid);
 assert thread->'comments'->0->>'body'='[deleted]';
 assert thread->'comments'->0->>'author_name'='Deleted';
 assert thread->'comments'->1->>'body'='How is the coffee?';
 assert thread->'post'->>'comment_count'='1';
end $$;
set local role anon;
select set_config('request.jwt.claim.sub','',true);
do $$
declare thread jsonb:=public.cravelog_forum_thread(current_setting('test.forum_post')::uuid);
begin
 assert not(thread::text like '%My favourite brunch spot%');
 assert thread->'post'->>'my_vote'='0';
end $$;
set local role authenticated;
select set_config('request.jwt.claim.sub','11111111-1111-4111-8111-111111111111',true);
select public.cravelog_forum_delete('post',current_setting('test.forum_post')::uuid);
set local role anon;
select set_config('request.jwt.claim.sub','',true);
do $$ begin
 assert public.cravelog_forum_thread(current_setting('test.forum_post')::uuid) is null;
 assert jsonb_array_length(public.cravelog_forum_feed()->'posts')=1;
end $$;
-- Account deletion must not fail because another user replied to its comment.
set local role authenticated;
select set_config('request.jwt.claim.sub','11111111-1111-4111-8111-111111111111',true);
do $$
declare comment jsonb;
begin
 comment:=public.cravelog_forum_comment(current_setting('test.forum_post2')::uuid,'Comment before account removal');
 perform set_config('test.forum_removed_parent',comment->>'id',true);
end $$;
select set_config('request.jwt.claim.sub','22222222-2222-4222-8222-222222222222',true);
select public.cravelog_forum_comment(current_setting('test.forum_post2')::uuid,'Reply survives account removal',current_setting('test.forum_removed_parent')::uuid);
reset role;
delete from auth.users where id='11111111-1111-4111-8111-111111111111';
set local role anon;
select set_config('request.jwt.claim.sub','',true);
do $$
declare thread jsonb:=public.cravelog_forum_thread(current_setting('test.forum_post2')::uuid);
begin
 assert thread->'comments'->0->>'body'='Reply survives account removal';
 assert thread->'comments'->0->>'parent_id' is null;
end $$;
rollback;
\echo 'Passed: public collection snapshots, private notebook isolation, replies, votes, pagination and author-only removal.'
