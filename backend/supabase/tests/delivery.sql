-- Disposable database only; all test rows roll back.
begin;
insert into auth.users(id) values
  ('11111111-1111-4111-8111-111111111111'),
  ('22222222-2222-4222-8222-222222222222');
set local role authenticated;
select set_config('request.jwt.claim.sub', '11111111-1111-4111-8111-111111111111', true);
do $$
declare result jsonb; first_id uuid; second_id uuid; third_id uuid;
        first_claim jsonb; second_claim jsonb; third_claim jsonb; confirmed_at timestamptz;
begin
  first_id := (public.cravelog_begin('https://www.instagram.com/p/delivery123/')->'submission'->>'id')::uuid;
  first_claim := public.cravelog_claim_delivery(first_id);
  assert first_claim->>'attempts' = '1';
  assert first_claim->>'published_at' is null;
  assert public.cravelog_claim_delivery(first_id) is null;
  perform set_config('test.delivery_original', first_id::text, true);
  result := public.cravelog_delivery_result(
    (first_claim->>'event_id')::uuid, (first_claim->>'claim_token')::uuid, 'delivery_timeout');
  assert result->>'status' = 'failed';
  assert result->>'error_code' = 'delivery_timeout';
  assert result->>'error' like '%3 seconds%';
  assert (select published_at is null and last_error is not null from public.outbox_events where submission_id = first_id);
  assert public.cravelog_claim_delivery(first_id) is null;

  -- A user retry creates both a new submission and new event.
  result := public.cravelog_begin('https://www.instagram.com/p/delivery123/', true, first_id);
  second_id := (result->'submission'->>'id')::uuid;
  second_claim := public.cravelog_claim_delivery(second_id);
  assert second_id <> first_id;
  assert second_claim->>'event_id' <> first_claim->>'event_id';
  assert second_claim->>'published_at' is null;
  assert second_claim->>'attempts' = '1';
  assert public.cravelog_get(first_id)->>'status' = 'failed';
  result := public.cravelog_delivery_result(
    (first_claim->>'event_id')::uuid, (first_claim->>'claim_token')::uuid);
  assert result->>'delivery_recorded' = 'false';
  assert (select published_at is null from public.outbox_events where submission_id = first_id);

  -- Only confirmed publication sets published_at; creation did not set it.
  result := public.cravelog_delivery_result(
    (second_claim->>'event_id')::uuid, (second_claim->>'claim_token')::uuid);
  assert result->>'delivery_recorded' = 'true';
  assert result->>'status' = 'fetching';
  select published_at into confirmed_at from public.outbox_events where submission_id = second_id;
  assert confirmed_at is not null;
  assert confirmed_at >= (second_claim->>'created_at')::timestamptz;
  result := public.cravelog_delivery_result(
    (second_claim->>'event_id')::uuid, (second_claim->>'claim_token')::uuid, 'delivery_failed');
  assert result->>'delivery_recorded' = 'false';
  assert result->>'status' = 'fetching';

  -- Extraction failure belongs to the submission, not the event's delivery.
  perform public.cravelog_fail(second_id, 'post_unavailable', 'Caption could not be read.');
  assert (select published_at = confirmed_at and last_error is null from public.outbox_events where submission_id = second_id);
  result := public.cravelog_begin('https://www.instagram.com/p/delivery123/', true, second_id);
  third_id := (result->'submission'->>'id')::uuid;
  assert third_id <> second_id;
  assert public.cravelog_get(second_id)->>'status' = 'failed';
  third_claim := public.cravelog_claim_delivery(third_id);
  perform set_config('test.delivery_submission', third_id::text, true);
  perform set_config('test.delivery_event', third_claim->>'event_id', true);
  perform set_config('test.delivery_old_claim', third_claim->>'claim_token', true);
end;
$$;

-- Simulate a crashed request's lease expiring without sleeping.
reset role;
update public.outbox_events set claim_until = clock_timestamp() - interval '1 second'
where event_id = current_setting('test.delivery_event')::uuid;
set local role authenticated;
do $$
declare sid uuid := current_setting('test.delivery_submission')::uuid; claimed jsonb; result jsonb;
begin
  claimed := public.cravelog_claim_delivery(sid);
  assert claimed->>'attempts' = '2';
  assert claimed->>'claim_token' <> current_setting('test.delivery_old_claim');
  result := public.cravelog_delivery_result(
    (claimed->>'event_id')::uuid, current_setting('test.delivery_old_claim')::uuid, 'delivery_failed');
  assert result->>'delivery_recorded' = 'false';
  assert public.cravelog_get(sid)->>'status' = 'fetching';
  result := public.cravelog_delivery_result(
    (claimed->>'event_id')::uuid, (claimed->>'claim_token')::uuid, 'delivery_failed');
  assert result->>'status' = 'failed';
  assert (select published_at is null from public.outbox_events where event_id = (claimed->>'event_id')::uuid);
  begin
    perform public.cravelog_delivery_result(
      (claimed->>'event_id')::uuid, (claimed->>'claim_token')::uuid, 'invalid');
    raise exception 'Invalid result code accepted';
  exception when sqlstate 'CL409' then null;
  end;
end;
$$;
select set_config('request.jwt.claim.sub', '22222222-2222-4222-8222-222222222222', true);
do $$ begin
  assert public.cravelog_claim_delivery(current_setting('test.delivery_submission')::uuid) is null;
  assert public.cravelog_delivery_result(
    current_setting('test.delivery_event')::uuid, current_setting('test.delivery_old_claim')::uuid) is null;
end $$;
set local role anon;
select set_config('request.jwt.claim.sub', '', true);
do $$ begin
  begin
    perform public.cravelog_claim_delivery(current_setting('test.delivery_submission')::uuid);
    raise exception 'Anonymous claim allowed';
  exception when insufficient_privilege then null;
  end;
  begin
    perform public.cravelog_delivery_result(
      current_setting('test.delivery_event')::uuid, current_setting('test.delivery_old_claim')::uuid);
    raise exception 'Anonymous delivery result allowed';
  exception when insufficient_privilege then null;
  end;
end $$;
rollback;
\echo 'Passed: publication timestamps, new retry attempts, stale callbacks, lease recovery and owner isolation.'
