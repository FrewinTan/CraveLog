-- Disposable database only. All rows and failure-injection objects roll back.
begin;
insert into auth.users(id) values
  ('11111111-1111-4111-8111-111111111111'),
  ('22222222-2222-4222-8222-222222222222');
create function pg_temp.reject_test_outbox() returns trigger language plpgsql as $$
begin
  if current_setting('test.reject_outbox', true) = 'on' then
    raise check_violation using message = 'Injected outbox failure';
  end if;
  return new;
end;
$$;
create trigger reject_test_outbox before insert on public.outbox_events
  for each row execute function pg_temp.reject_test_outbox();
set local role authenticated;
select set_config('request.jwt.claim.sub', '11111111-1111-4111-8111-111111111111', true);

do $$
declare result jsonb; first_id uuid; second_id uuid; original public.outbox_events; retried public.outbox_events;
begin
  result := public.cravelog_begin('https://www.instagram.com/reel/outbox123/');
  first_id := (result->'submission'->>'id')::uuid;
  perform set_config('test.outbox_submission', first_id::text, true);
  assert result->>'should_fetch' = 'true';
  assert result->'submission'->>'status' = 'fetching';
  assert result->'submission'->>'caption' is null;
  assert result->'submission'->>'attempt_number' = '1';
  select * into strict original from public.outbox_events where submission_id = first_id;
  assert original.payload = jsonb_build_object(
    'event_id', original.event_id, 'event_type', 'post.ingested', 'schema_version', 1,
    'submission_id', first_id, 'source_url', 'https://www.instagram.com/reel/outbox123/',
    'occurred_at', original.created_at);
  assert original.published_at is null and original.attempts = 0;
  assert original.last_error is null;
  result := public.cravelog_begin('https://www.instagram.com/p/outbox123/');
  assert result->>'should_fetch' = 'false';
  assert (select count(*) from public.submissions) = 1;
  assert (select count(*) from public.outbox_events) = 1;

  perform public.cravelog_fail(first_id, 'blocked', 'Try again.');
  result := public.cravelog_begin('https://www.instagram.com/p/outbox123/', true, first_id);
  second_id := (result->'submission'->>'id')::uuid;
  assert second_id <> first_id;
  assert result->'submission'->>'retry_of' = first_id::text;
  assert result->'submission'->>'attempt_number' = '2';
  assert result->'submission'->>'status' = 'fetching';
  assert public.cravelog_get(first_id)->>'status' = 'failed';
  select * into strict retried from public.outbox_events where submission_id = second_id;
  assert retried.event_id <> original.event_id;
  assert retried.payload->>'submission_id' = second_id::text;
  assert retried.payload->>'source_url' = original.payload->>'source_url';
  assert (select to_jsonb(e) from public.outbox_events e where event_id = original.event_id) = to_jsonb(original);
  -- Failed parent submissions can never have their pending event claimed again.
  assert public.cravelog_claim_delivery(first_id) is null;

  -- Repeated clicks for the same parent return its child, not another attempt.
  result := public.cravelog_begin('https://www.instagram.com/p/outbox123/', true, first_id);
  assert result->'submission'->>'id' = second_id::text;
  assert result->>'should_fetch' = 'false';
  assert (select count(*) from public.submissions) = 2;
  assert (select count(*) from public.outbox_events) = 2;
  result := public.cravelog_begin('https://www.instagram.com/p/outbox123/');
  assert result->'submission'->>'id' = second_id::text;
  assert result->>'should_fetch' = 'false';

  -- Failed outbox insertion rolls back both a new submission and a retry child.
  perform set_config('test.reject_outbox', 'on', true);
  begin
    perform public.cravelog_begin('https://www.instagram.com/p/atomicnew/');
    raise exception 'Injected failure did not stop new submission';
  exception when check_violation then null;
  end;
  assert not exists (select 1 from public.submissions where source_key = 'atomicnew');
  perform public.cravelog_fail(second_id, 'blocked', 'Still blocked.');
  begin
    perform public.cravelog_begin('https://www.instagram.com/p/outbox123/', true, second_id);
    raise exception 'Injected failure did not stop retry child';
  exception when check_violation then null;
  end;
  assert public.cravelog_get(second_id)->>'status' = 'failed';
  assert not exists (select 1 from public.submissions where retry_of = second_id);
  assert (select count(*) from public.outbox_events) = 2;
  perform set_config('test.reject_outbox', 'off', true);
  begin
    update public.outbox_events set published_at = clock_timestamp();
    raise exception 'Account client directly acknowledged delivery';
  exception when insufficient_privilege then null;
  end;
end;
$$;

select set_config('request.jwt.claim.sub', '22222222-2222-4222-8222-222222222222', true);
do $$
declare first_id uuid := current_setting('test.outbox_submission')::uuid;
        eid uuid := gen_random_uuid(); sid uuid; payload jsonb;
begin
  assert (select count(*) from public.outbox_events) = 0;
  payload := jsonb_build_object(
    'event_id', eid, 'event_type', 'post.ingested', 'schema_version', 1,
    'submission_id', first_id, 'source_url', 'https://www.instagram.com/p/outbox123/',
    'occurred_at', clock_timestamp());
  begin
    insert into public.outbox_events(event_id, owner_id, submission_id, event_type, payload)
      values (eid, '11111111-1111-4111-8111-111111111111', first_id, 'post.ingested', payload);
    raise exception 'Forged outbox owner accepted';
  exception when insufficient_privilege then null;
  end;
  begin
    insert into public.outbox_events(event_id, submission_id, event_type, payload)
      values (eid, first_id, 'post.ingested', payload);
    raise exception 'Cross-account submission reference accepted';
  exception when foreign_key_violation then null;
  end;
  begin
    perform public.cravelog_begin('https://www.instagram.com/p/outbox123/', true, first_id);
    raise exception 'Cross-account retry accepted';
  exception when sqlstate 'CL404' then null;
  end;
  sid := (public.cravelog_begin('https://www.instagram.com/p/ownoutbox/')->'submission'->>'id')::uuid;
  begin
    insert into public.outbox_events(submission_id, event_type, payload)
      values (sid, 'post.ingested', '{}');
    raise exception 'Malformed envelope accepted';
  exception when check_violation then null;
  end;
end;
$$;
set local role anon;
select set_config('request.jwt.claim.sub', '', true);
do $$ begin
  begin
    perform * from public.outbox_events;
    raise exception 'Anonymous outbox read succeeded';
  exception when insufficient_privilege then null;
  end;
end $$;
rollback;
\echo 'Passed: new retry submissions/events, duplicate retry protection, atomic rollback and ownership.'
