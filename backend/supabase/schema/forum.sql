-- Forum schema, included by the fresh schema and runnable once after the core schema.
-- Only explicit snapshots are public; private foods/reviews/extractions are never joined on public reads.
begin;
create table public.forum_posts (
 id uuid primary key default gen_random_uuid(),
 owner_id uuid not null references auth.users(id) on delete cascade,
 author_name text not null check (length(author_name) between 1 and 80),
 title text not null check (length(btrim(title)) between 3 and 160),
 body text not null default '' check (length(body) <= 5000),
 collection jsonb not null check (jsonb_typeof(collection) = 'array' and jsonb_array_length(collection) between 1 and 20),
 created_at timestamptz not null default clock_timestamp(),
 deleted_at timestamptz
);
create table public.forum_comments (
 id uuid primary key default gen_random_uuid(),
 post_id uuid not null references public.forum_posts(id) on delete cascade,
 owner_id uuid not null references auth.users(id) on delete cascade,
 author_name text not null check (length(author_name) between 1 and 80),
 body text not null check (length(btrim(body)) between 1 and 3000),
 parent_id uuid,
 created_at timestamptz not null default clock_timestamp(),
 deleted_at timestamptz,
 unique (id, post_id),
 foreign key (parent_id, post_id) references public.forum_comments(id, post_id) on delete set null (parent_id)
);
create table public.forum_votes (
 post_id uuid not null references public.forum_posts(id) on delete cascade,
 owner_id uuid not null references auth.users(id) on delete cascade,
 value smallint not null check (value in (-1, 1)),
 primary key (post_id, owner_id)
);
create index forum_posts_recent on public.forum_posts(created_at desc, id) where deleted_at is null;
create index forum_comments_thread on public.forum_comments(post_id, created_at, id);
create index forum_comments_owner on public.forum_comments(owner_id);
create index forum_posts_owner on public.forum_posts(owner_id);
create index forum_votes_owner on public.forum_votes(owner_id);
alter table public.forum_posts enable row level security;
alter table public.forum_comments enable row level security;
alter table public.forum_votes enable row level security;
-- No direct client table access: RPCs whitelist every public field, including tombstones.
revoke all on public.forum_posts, public.forum_comments, public.forum_votes from public, anon, authenticated;

create function public.cravelog_forum_post(p_id uuid) returns jsonb
language sql stable security definer set search_path = '' as $$
 select jsonb_build_object('id',p.id,'author_id',p.owner_id,'author_name',p.author_name,
  'title',p.title,'body',p.body,'collection',p.collection,'created_at',p.created_at,
  'score',coalesce((select sum(value) from public.forum_votes where post_id=p.id),0),
  'my_vote',coalesce((select value from public.forum_votes where post_id=p.id and owner_id=auth.uid()),0),
  'comment_count',(select count(*) from public.forum_comments where post_id=p.id and deleted_at is null))
 from public.forum_posts p where p.id=p_id and p.deleted_at is null;
$$;
create function public.cravelog_forum_feed(p_sort text default 'new',p_query text default '',p_limit integer default 20,p_offset integer default 0)
returns jsonb language plpgsql stable security definer set search_path = '' as $$
begin
 if p_sort is null or p_query is null or p_limit is null or p_offset is null or p_sort not in ('new','top') or p_limit not between 1 and 50 or p_offset not between 0 and 10000
  or length(p_query)>200 then raise exception using errcode='CL409',message='Invalid forum filter.'; end if;
 return (
  with page as (
   select p.id,p.created_at,coalesce((select sum(value) from public.forum_votes where post_id=p.id),0) score
   from public.forum_posts p where p.deleted_at is null
    and (btrim(p_query)='' or strpos(lower(p.title||' '||p.body||' '||p.collection::text),lower(btrim(p_query)))>0)
   order by case when p_sort='top' then coalesce((select sum(value) from public.forum_votes where post_id=p.id),0) else 0 end desc,
    p.created_at desc,p.id
   limit p_limit+1 offset p_offset
  ), visible as (select * from page order by case when p_sort='top' then score else 0 end desc,created_at desc,id limit p_limit)
  select jsonb_build_object('posts',coalesce((select jsonb_agg(public.cravelog_forum_post(id)
    order by case when p_sort='top' then score else 0 end desc,created_at desc,id) from visible),'[]'::jsonb),
    'has_more',(select count(*)>p_limit from page))
 );
end;
$$;
create function public.cravelog_forum_thread(p_id uuid,p_offset integer default 0,p_limit integer default 50)
returns jsonb language plpgsql stable security definer set search_path = '' as $$
declare post jsonb;
begin
 if p_offset is null or p_limit is null or p_offset not between 0 and 10000 or p_limit not between 1 and 100 then
  raise exception using errcode='CL409',message='Invalid comment page.'; end if;
 post:=public.cravelog_forum_post(p_id);
 if post is null then return null; end if;
 return (with page as (select * from public.forum_comments where post_id=p_id order by created_at,id limit p_limit+1 offset p_offset),
  visible as (select * from page order by created_at,id limit p_limit)
  select jsonb_build_object('post',post,'comments',coalesce((select jsonb_agg(jsonb_build_object(
   'id',id,'post_id',post_id,'parent_id',parent_id,'author_id',case when deleted_at is null then owner_id end,
   'author_name',case when deleted_at is null then author_name else 'Deleted' end,
   'body',case when deleted_at is null then body else '[deleted]' end,'created_at',created_at,
   'is_deleted',deleted_at is not null) order by created_at,id) from visible),'[]'::jsonb),
   'has_more',(select count(*)>p_limit from page)));
end;
$$;
create function public.cravelog_forum_create(p_title text,p_body text,p_food_ids uuid[])
returns jsonb language plpgsql security definer set search_path = '' as $$
declare uid uuid:=auth.uid(); pid uuid; snapshot jsonb; name text;
begin
 if uid is null then raise insufficient_privilege; end if;
 if length(btrim(p_title)) not between 3 and 160 or p_title is null or length(p_body)>5000 or p_body is null
  or p_food_ids is null or cardinality(p_food_ids) not between 1 and 20 then
  raise exception using errcode='CL409',message='Add a title and select 1 to 20 saved food finds.'; end if;
 if (select count(distinct id) from unnest(p_food_ids) id)<>cardinality(p_food_ids)
  or (select count(*) from public.foods where owner_id=uid and id=any(p_food_ids))<>cardinality(p_food_ids) then
  raise exception using errcode='CL409',message='Only your own saved food finds can be shared.'; end if;
 select coalesce(nullif(left(btrim(raw_user_meta_data->>'name'),80),''),'Food lover') into name from auth.users where id=uid;
 select jsonb_agg(jsonb_build_object(
   'restaurant',left(coalesce(f.record->>'restaurant','Food find'),500),
   'location',left(f.record->>'location',500),'cuisine',left(f.record->>'cuisine',500),'source_url',s.source_url,
   'dishes',coalesce((select jsonb_agg(jsonb_build_object('name',left(d->>'name',300),
    'price',left(d->>'price',50),'currency',left(d->>'currency',10)))
    from (select value d from jsonb_array_elements(case when jsonb_typeof(f.record->'dishes')='array'
      then f.record->'dishes' else '[]'::jsonb end) limit 50) items),'[]'::jsonb)) order by selected.ord)
 into snapshot from unnest(p_food_ids) with ordinality selected(id,ord)
 join public.foods f on f.id=selected.id and f.owner_id=uid
 join public.submissions s on s.id=f.submission_id and s.owner_id=uid;
 insert into public.forum_posts(owner_id,author_name,title,body,collection)
  values(uid,coalesce(name,'Food lover'),btrim(p_title),btrim(p_body),snapshot) returning id into pid;
 return public.cravelog_forum_post(pid);
end;
$$;
create function public.cravelog_forum_comment(p_post_id uuid,p_body text,p_parent_id uuid default null)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare uid uuid:=auth.uid(); cid uuid; name text; depth integer;
begin
 if uid is null then raise insufficient_privilege; end if;
 if p_body is null or length(btrim(p_body)) not between 1 and 3000 then
  raise exception using errcode='CL409',message='Write a comment between 1 and 3000 characters.'; end if;
 perform 1 from public.forum_posts where id=p_post_id and deleted_at is null for update;
 if not found then raise exception using errcode='CL404',message='Post not found.'; end if;
 if p_parent_id is not null then
  perform 1 from public.forum_comments where id=p_parent_id and post_id=p_post_id and deleted_at is null;
  if not found then raise exception using errcode='CL404',message='Comment not found.'; end if;
  with recursive parents as (
   select id,parent_id,1 n from public.forum_comments where id=p_parent_id and post_id=p_post_id
   union all select c.id,c.parent_id,p.n+1 from public.forum_comments c join parents p on c.id=p.parent_id where p.n<7
  ) select max(n) into depth from parents;
  if depth>=6 then raise exception using errcode='CL409',message='Reply limit reached. Start a new comment.'; end if;
 end if;
 select coalesce(nullif(left(btrim(raw_user_meta_data->>'name'),80),''),'Food lover') into name from auth.users where id=uid;
 insert into public.forum_comments(post_id,owner_id,author_name,body,parent_id)
  values(p_post_id,uid,coalesce(name,'Food lover'),btrim(p_body),p_parent_id) returning id into cid;
 return (select jsonb_build_object('id',id,'post_id',post_id,'parent_id',parent_id,'author_id',owner_id,
  'author_name',author_name,'body',body,'created_at',created_at,'is_deleted',false) from public.forum_comments where id=cid);
end;
$$;
create function public.cravelog_forum_vote(p_post_id uuid,p_value integer) returns jsonb
language plpgsql security definer set search_path = '' as $$
begin
 if auth.uid() is null then raise insufficient_privilege; end if;
 if p_value is null or p_value not in (-1,0,1) then raise exception using errcode='CL409',message='Invalid vote.'; end if;
 perform 1 from public.forum_posts where id=p_post_id and deleted_at is null for update;
 if not found then raise exception using errcode='CL404',message='Post not found.'; end if;
 if p_value=0 then delete from public.forum_votes where post_id=p_post_id and owner_id=auth.uid();
 else insert into public.forum_votes(post_id,owner_id,value) values(p_post_id,auth.uid(),p_value)
  on conflict(post_id,owner_id) do update set value=excluded.value; end if;
 return public.cravelog_forum_post(p_post_id);
end;
$$;
create function public.cravelog_forum_delete(p_kind text,p_id uuid) returns boolean
language plpgsql security definer set search_path = '' as $$
declare pid uuid;
begin
 if auth.uid() is null then raise insufficient_privilege; end if;
 if p_kind='post' then
  update public.forum_posts set deleted_at=coalesce(deleted_at,clock_timestamp()) where id=p_id and owner_id=auth.uid();
 elsif p_kind='comment' then
  select post_id into pid from public.forum_comments where id=p_id and owner_id=auth.uid();
  if not found then return false; end if;
  perform 1 from public.forum_posts where id=pid for update;
  update public.forum_comments set deleted_at=coalesce(deleted_at,clock_timestamp()) where id=p_id and owner_id=auth.uid();
 else raise exception using errcode='CL409',message='Invalid forum item.';
 end if;
 return found;
end;
$$;
revoke all on function public.cravelog_forum_post(uuid),public.cravelog_forum_feed(text,text,integer,integer),
 public.cravelog_forum_thread(uuid,integer,integer),public.cravelog_forum_create(text,text,uuid[]),
 public.cravelog_forum_comment(uuid,text,uuid),public.cravelog_forum_vote(uuid,integer),
 public.cravelog_forum_delete(text,uuid) from public,anon,authenticated;
grant execute on function public.cravelog_forum_post(uuid),public.cravelog_forum_feed(text,text,integer,integer),
 public.cravelog_forum_thread(uuid,integer,integer) to anon,authenticated;
grant execute on function public.cravelog_forum_create(text,text,uuid[]),public.cravelog_forum_comment(uuid,text,uuid),
 public.cravelog_forum_vote(uuid,integer),public.cravelog_forum_delete(text,uuid) to authenticated;
create or replace function public.cravelog_forum_save(p_post_id uuid, p_food_index integer) returns jsonb
language plpgsql security definer set search_path = '' as $$
declare uid uuid := auth.uid(); post public.forum_posts; snapshot jsonb; food public.foods;
  sid uuid; candidate text; post_key text; next_attempt integer; record jsonb;
begin
  if uid is null then raise insufficient_privilege; end if;
  select * into post from public.forum_posts where id = p_post_id and deleted_at is null for share;
  if not found then raise exception using errcode='CL404',message='Post not found.'; end if;
  if p_food_index is null or p_food_index < 0 or p_food_index >= jsonb_array_length(post.collection) then
    raise exception using errcode='CL409',message='Food not found in collection.';
  end if;
  snapshot := post.collection->p_food_index;
  candidate := 'forum:' || p_post_id::text || ':' || p_food_index::text;
  post_key := regexp_replace(snapshot->>'source_url', '^.*/([^/]+)/$', '\1');
  -- Same owner/source lock as cravelog_begin: no competing attempt numbers.
  perform pg_advisory_xact_lock(hashtextextended(uid::text || ':' || post_key, 0));
  select * into food from public.foods where owner_id=uid and candidate_id=candidate limit 1;
  if food.id is null then
    select id into sid from public.submissions where owner_id=uid and source_key=post_key and status='saved'
      order by attempt_number desc limit 1 for update;
    if sid is null then
      select coalesce(max(attempt_number),0)+1 into next_attempt from public.submissions where owner_id=uid and source_key=post_key;
      insert into public.submissions(owner_id,source_url,status,attempt_number)
        values(uid,snapshot->>'source_url','saved',next_attempt) returning id into sid;
    end if;
    record := jsonb_build_object('id',candidate,'restaurant',snapshot->'restaurant',
      'location',snapshot->'location','cuisine',snapshot->'cuisine','evidence','{}'::jsonb,
      'dishes',coalesce((select jsonb_agg(value || jsonb_build_object('evidence','')) from jsonb_array_elements(snapshot->'dishes')),'[]'::jsonb),
      'reviewed',false,'saved_from_forum',jsonb_build_object('post_id',p_post_id,'food_index',p_food_index,'author_name',post.author_name));
    insert into public.foods(owner_id,submission_id,candidate_id,record)
      values(uid,sid,candidate,record) returning * into food;
  end if;
  return food.record || jsonb_build_object('id',food.id,'candidate_id',food.candidate_id,
    'submission_id',food.submission_id,'saved_at',food.saved_at,
    'source_url',(select source_url from public.submissions where id=food.submission_id and owner_id=uid));
end;
$$;
revoke all on function public.cravelog_forum_save(uuid,integer) from public, anon;
grant execute on function public.cravelog_forum_save(uuid,integer) to authenticated;
-- Keep each review instead of replacing the first review for a submission.
alter table public.reviews drop constraint if exists reviews_submission_id_key;

create or replace function public.cravelog_edit_food(p_id uuid, p_candidate jsonb) returns jsonb
language plpgsql security definer set search_path = '' as $$
declare food public.foods; sid uuid; updated jsonb; source text;
begin
  select submission_id into sid from public.foods where id = p_id and owner_id = auth.uid();
  if not found then raise exception using errcode = 'CL404', message = 'Food not found.'; end if;
  -- Serialize edits with other operations on this submission.
  select source_url into source from public.submissions
    where id = sid and owner_id = auth.uid() for update;
  select * into food from public.foods where id = p_id and owner_id = auth.uid() for update;
  if not found then raise exception using errcode = 'CL404', message = 'Food not found.'; end if;
  if p_candidate is null or jsonb_typeof(p_candidate) is distinct from 'object'
    or p_candidate->>'id' is distinct from food.candidate_id
    or jsonb_typeof(p_candidate->'restaurant') is distinct from 'string'
    or length(btrim(p_candidate->>'restaurant')) not between 1 and 500
    or jsonb_typeof(p_candidate->'dishes') is distinct from 'array' then
    raise exception using errcode = 'CL409', message = 'Invalid food details.';
  end if;
  -- Preserve source evidence and identifiers; only editable fields can change.
  updated := food.record || jsonb_build_object(
    'restaurant', btrim(p_candidate->>'restaurant'),
    'location', p_candidate->'location', 'cuisine', p_candidate->'cuisine',
    'dishes', p_candidate->'dishes', 'reviewed', true);
  if updated is distinct from food.record then
    update public.foods set record = updated where id = p_id and owner_id = auth.uid();
    insert into public.reviews(owner_id, submission_id, extracted, confirmed)
      values (auth.uid(), sid, jsonb_build_array(food.record), jsonb_build_array(updated));
  end if;
  return updated || jsonb_build_object('id', food.id, 'candidate_id', food.candidate_id,
    'submission_id', sid, 'source_url', source, 'saved_at', food.saved_at);
end;
$$;
revoke all on function public.cravelog_edit_food(uuid, jsonb) from public, anon;
grant execute on function public.cravelog_edit_food(uuid, jsonb) to authenticated;

create or replace function public.cravelog_forum_edit(p_post_id uuid,p_title text,p_body text)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare uid uuid:=auth.uid(); pid uuid;
begin
 if uid is null then raise insufficient_privilege; end if;
 if p_title is null or length(btrim(p_title)) not between 3 and 160
  or p_body is null or length(p_body)>5000 then
  raise exception using errcode='CL409',message='Invalid post details.';
 end if;
 update public.forum_posts set title=btrim(p_title),body=btrim(p_body)
  where id=p_post_id and owner_id=uid and deleted_at is null returning id into pid;
 if not found then raise exception using errcode='CL404',message='Post not found.'; end if;
 return public.cravelog_forum_post(pid);
end;
$$;
revoke all on function public.cravelog_forum_edit(uuid,text,text) from public,anon;
grant execute on function public.cravelog_forum_edit(uuid,text,text) to authenticated;

commit;
