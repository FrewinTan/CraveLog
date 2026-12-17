-- Run after schema.sql in a disposable Postgres database. All test rows roll back.
begin;
insert into auth.users(id) values
  ('11111111-1111-4111-8111-111111111111'),
  ('22222222-2222-4222-8222-222222222222');
set local role authenticated;
select set_config('request.jwt.claim.sub', '11111111-1111-4111-8111-111111111111', true);

do $$
declare first jsonb; again jsonb; sid uuid; result jsonb;
begin
  first := public.cravelog_begin('https://www.instagram.com/reel/food123/');
  sid := (first->'submission'->>'id')::uuid;
  perform set_config('test.first_submission', sid::text, true);
  assert first->>'should_fetch' = 'true';
  assert not (first->'submission' ? 'raw_html');
  again := public.cravelog_begin('https://www.instagram.com/p/food123/');
  assert again->>'should_fetch' = 'false';
  assert again->'submission'->>'id' = sid::text;
  assert jsonb_array_length(public.cravelog_submissions()) = 1;

  result := public.cravelog_ready(sid, 'Restaurant: Original', 'private raw source', 'hash', 'public_page_json', 'v1',
    '[{"id":"candidate","restaurant":"Original","evidence":{"restaurant":"Restaurant: Original"},"dishes":[]}]');
  assert result->>'status' = 'review';
  assert not (result ? 'raw_html');
  assert public.cravelog_fail(sid, 'bad', 'should not overwrite')->>'status' = 'review';

  -- A bad second candidate must roll back the first insert and every other write.
  begin
    perform public.cravelog_confirm(sid,
      '[{"id":"candidate","restaurant":"Reviewed"},{"id":"foreign-candidate","restaurant":"Invalid"}]');
    raise exception 'Invalid confirmation unexpectedly succeeded';
  exception when sqlstate 'CL409' then null;
  end;
  assert (select count(*) from public.foods) = 0;
  assert (select count(*) from public.reviews) = 0;
  assert public.cravelog_get(sid)->>'status' = 'review';

  result := public.cravelog_confirm(sid,
    '[{"id":"candidate","restaurant":"  Reviewed  ","evidence":{"restaurant":"forged evidence"},"dishes":[]}]');
  assert result->>'status' = 'saved';
  perform public.cravelog_confirm(sid, '[{"id":"candidate","restaurant":"Wrong later correction"}]');
  assert (select count(*) from public.reviews) = 1;
  assert (select count(*) from public.foods) = 1;
  assert public.cravelog_foods()->0->>'restaurant' = 'Reviewed';
  assert public.cravelog_foods()->0->'evidence'->>'restaurant' = 'Restaurant: Original';
  assert (select extracted->0->>'restaurant' from public.reviews) = 'Original';
  assert (select confirmed->0->>'restaurant' from public.reviews) = 'Reviewed';
  assert public.cravelog_begin('https://www.instagram.com/p/food123/', true)->>'should_fetch' = 'false';
end;
$$;

select set_config('request.jwt.claim.sub', '22222222-2222-4222-8222-222222222222', true);
do $$
declare first_id uuid := current_setting('test.first_submission')::uuid; second jsonb; second_id uuid; stale_id uuid;
begin
  assert public.cravelog_get(first_id) is null;
  assert public.cravelog_submissions() = '[]'::jsonb;
  assert public.cravelog_foods() = '[]'::jsonb;
  -- Test the actual tables too, rather than relying on RPC WHERE clauses.
  assert (select count(*) from public.submissions) = 0;
  assert (select count(*) from public.foods) = 0;
  assert (select count(*) from public.reviews) = 0;
  assert public.cravelog_fail(first_id, 'bad', 'not yours') is null;
  assert public.cravelog_ready(first_id, 'bad', 'bad', 'bad', 'bad', 'bad', '[]') is null;
  begin
    perform public.cravelog_confirm(first_id, '[{"id":"candidate","restaurant":"Not yours"}]');
    raise exception 'Cross-account confirmation succeeded';
  exception when sqlstate 'CL404' then null;
  end;
  begin
    insert into public.submissions(owner_id,source_url,status)
      values ('11111111-1111-4111-8111-111111111111','https://www.instagram.com/p/forged/','fetching');
    raise exception 'Forged owner insert succeeded';
  exception when insufficient_privilege then null;
  end;
  begin
    insert into public.foods(submission_id,candidate_id,record) values (first_id,'forged','{}');
    raise exception 'Cross-account parent reference succeeded';
  exception when foreign_key_violation then null;
  end;

  second := public.cravelog_begin('https://www.instagram.com/p/food123/');
  second_id := (second->'submission'->>'id')::uuid;
  assert second_id <> first_id;
  assert second->>'should_fetch' = 'true';
  assert public.cravelog_fail(second_id, 'rate_limited', 'Please wait.')->>'status' = 'failed';
  assert public.cravelog_begin('https://www.instagram.com/reel/food123/')->>'should_fetch' = 'false';
  assert public.cravelog_begin('https://www.instagram.com/reel/food123/',true,second_id)->>'should_fetch' = 'true';
  assert public.cravelog_get(second_id)->>'status' = 'failed';

  stale_id := (public.cravelog_begin('https://www.instagram.com/p/stale/')->'submission'->>'id')::uuid;
  update public.submissions set updated_at = clock_timestamp() - interval '3 minutes' where id = stale_id;
  assert public.cravelog_get(stale_id)->>'status' = 'fetching';
  assert public.cravelog_get(stale_id)->>'processing_stage' = 'queued';
  begin
    update public.submissions set owner_id = '11111111-1111-4111-8111-111111111111' where id = second_id;
    raise exception 'Changing ownership succeeded';
  exception when insufficient_privilege then null;
  end;
end;
$$;

select set_config('request.jwt.claim.sub', '11111111-1111-4111-8111-111111111111', true);
do $$ begin
  assert public.cravelog_foods()->0->>'restaurant' = 'Reviewed';
  assert jsonb_array_length(public.cravelog_submissions()) = 1;
end $$;

set local role anon;
select set_config('request.jwt.claim.sub', '', true);
do $$ begin
  begin
    perform public.cravelog_submissions();
    raise exception 'Anonymous RPC succeeded';
  exception when insufficient_privilege then null;
  end;
  begin
    perform * from public.submissions;
    raise exception 'Anonymous table read succeeded';
  exception when insufficient_privilege then null;
  end;
end $$;
rollback;
\echo 'Passed: account isolation, RLS, spoofed ownership, atomic review, idempotency, retry and stale recovery.'
