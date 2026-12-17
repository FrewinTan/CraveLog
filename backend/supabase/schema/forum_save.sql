-- Existing projects: run after core schema.sql and forum.sql in SQL Editor.
-- Saves copy only the public snapshot; source records remain private.
begin;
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

commit;
