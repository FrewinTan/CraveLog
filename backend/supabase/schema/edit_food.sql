-- Run once after schema.sql on an existing project to enable saved-food editing.
begin;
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
