-- Fresh Supabase database setup: run once in the Supabase SQL Editor.
-- No passwords or application sessions live in public tables.
begin;

create table public.submissions (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  source_url text not null check (source_url ~ '^https://www[.]instagram[.]com/(p|reel)/[A-Za-z0-9_-]+/$'),
  source_key text generated always as (regexp_replace(source_url, '^.*/([^/]+)/$', '\1')) stored,
  status text not null check (status in ('fetching', 'review', 'saved', 'failed')),
  extraction_claim_token uuid,
  extraction_claim_until timestamptz,
  error_code text, error text,
  created_at timestamptz not null default clock_timestamp(),
  updated_at timestamptz not null default clock_timestamp(),
  retry_of uuid,
  attempt_number integer not null default 1 check (attempt_number > 0),
  foreign key (retry_of, owner_id) references public.submissions(id, owner_id),
  unique (retry_of),
  unique (owner_id, source_key, attempt_number),
  unique (id, owner_id)
);

-- Event delivery is tracked independently from the submission's extraction status.
-- The publisher will send payload unchanged and set published_at only after Kafka acknowledges it.
create table public.outbox_events (
  event_id uuid primary key default gen_random_uuid(),
  owner_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  submission_id uuid not null,
  event_type text not null check (event_type in ('post.ingested', 'post.extracted', 'post.failed')),
  payload jsonb not null check (jsonb_typeof(payload) = 'object'),
  created_at timestamptz not null default clock_timestamp(),
  published_at timestamptz,
  attempts integer not null default 0 check (attempts >= 0),
  next_attempt_at timestamptz not null default clock_timestamp(),
  last_error text,
  claim_token uuid,
  claim_until timestamptz,
  unique (event_id, submission_id, owner_id),
  foreign key (submission_id, owner_id) references public.submissions(id, owner_id) on delete cascade,
  -- The persisted envelope must identify the same event and submission as this row.
  check (payload @> jsonb_build_object(
    'event_id', event_id, 'event_type', event_type,
    'schema_version', 1, 'submission_id', submission_id)),
  check (jsonb_typeof(payload->'source_url') is not distinct from 'string'),
  check (jsonb_typeof(payload->'occurred_at') is not distinct from 'string')
);

-- One immutable machine extraction per submission attempt. source_url is
-- retained for cache lookup; submission_id identifies the exact user attempt.
create table public.extracted_data (
  id uuid primary key default gen_random_uuid(),
  submission_id uuid not null unique,
  owner_id uuid not null default auth.uid(),
  source_url text not null check (source_url ~ '^https://www[.]instagram[.]com/(p|reel)/[A-Za-z0-9_-]+/$'),
  cache_eligible boolean not null default false,
  ingestion_event_id uuid unique,
  caption text not null,
  raw_html text,
  content_hash text not null,
  retrieval_method text not null,
  extraction_version text not null,
  candidates jsonb not null check (jsonb_typeof(candidates) = 'array'),
  extracted_at timestamptz not null default clock_timestamp(),
  foreign key (submission_id, owner_id)
    references public.submissions(id, owner_id) on delete cascade,
  foreign key (ingestion_event_id, submission_id, owner_id)
    references public.outbox_events(event_id, submission_id, owner_id)
);

create table public.foods (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  submission_id uuid not null,
  candidate_id text not null,
  record jsonb not null,
  saved_at timestamptz not null default clock_timestamp(),
  foreign key (submission_id, owner_id) references public.submissions(id, owner_id) on delete cascade,
  unique (submission_id, candidate_id)
);

create table public.reviews (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  submission_id uuid not null,
  extracted jsonb not null,
  confirmed jsonb not null,
  reviewed_at timestamptz not null default clock_timestamp(),
  foreign key (submission_id, owner_id) references public.submissions(id, owner_id) on delete cascade
);

create index extracted_data_owner on public.extracted_data(owner_id);
create index extracted_data_cache on public.extracted_data(source_url, extraction_version, extracted_at desc)
  where cache_eligible;
create index submissions_owner_updated on public.submissions(owner_id, updated_at desc);
create index outbox_events_owner on public.outbox_events(owner_id);
create index outbox_events_submission_owner on public.outbox_events(submission_id, owner_id);
create index outbox_events_pending on public.outbox_events(next_attempt_at, created_at)
  where published_at is null;
create unique index outbox_events_one_pending_ingestion on public.outbox_events(submission_id, owner_id)
  where event_type = 'post.ingested' and published_at is null;
create index foods_owner_saved on public.foods(owner_id, saved_at desc);
create index foods_submission_owner on public.foods(submission_id, owner_id);
create index reviews_owner on public.reviews(owner_id);

alter table public.submissions enable row level security;
alter table public.extracted_data enable row level security;
alter table public.outbox_events enable row level security;
alter table public.foods enable row level security;
alter table public.reviews enable row level security;

create policy extracted_data_own on public.extracted_data for all to authenticated
  using ((select auth.uid()) = owner_id)
  with check ((select auth.uid()) = owner_id and not cache_eligible);
create policy submissions_own on public.submissions for all to authenticated
  using ((select auth.uid()) = owner_id) with check ((select auth.uid()) = owner_id);
create policy outbox_events_read_own on public.outbox_events for select to authenticated
  using ((select auth.uid()) = owner_id);
create policy outbox_events_insert_own on public.outbox_events for insert to authenticated
  with check ((select auth.uid()) = owner_id);
create policy foods_own on public.foods for all to authenticated
  using ((select auth.uid()) = owner_id) with check ((select auth.uid()) = owner_id);
create policy reviews_own on public.reviews for all to authenticated
  using ((select auth.uid()) = owner_id) with check ((select auth.uid()) = owner_id);

revoke all on public.submissions, public.extracted_data, public.outbox_events, public.foods, public.reviews from public, anon, authenticated;
grant select, insert, update on public.submissions to authenticated;
grant select, insert on public.extracted_data to authenticated;
-- Users can enqueue and inspect their own events, but cannot acknowledge delivery.
-- Delivery updates go through the owner-scoped claim/result functions below.
grant select, insert on public.outbox_events to authenticated;
grant select, insert on public.foods, public.reviews to authenticated;

-- Most functions run as the calling user. The delivery RPCs below explicitly
-- check ownership while allowing tightly scoped outbox updates.
create function public.cravelog_recover() returns void
language sql security invoker set search_path = '' as $$
  update public.submissions s
  set status = 'failed', error_code = 'interrupted',
      error = 'Processing was interrupted. Retry this post.', updated_at = clock_timestamp()
  where s.owner_id = auth.uid() and s.status = 'fetching'
    and s.extraction_claim_token is not null and s.extraction_claim_until < clock_timestamp();
$$;

-- Preserve the frontend's existing response shape while storing extraction separately.
create function public.cravelog_submission_record(p_id uuid) returns jsonb
language sql stable security invoker set search_path = '' as $$
  select (to_jsonb(s) - 'source_key' - 'extraction_claim_token' - 'extraction_claim_until')
    || jsonb_build_object('caption', e.caption, 'candidates', coalesce(e.candidates, '[]'::jsonb),
      'retrieval_method', e.retrieval_method, 'content_hash', e.content_hash,
      'extraction_version', e.extraction_version, 'extraction_id', e.id,
      'processing_stage', case
        when s.status <> 'fetching' then s.status
        when exists (select 1 from public.outbox_events o where o.submission_id = s.id
          and o.owner_id = s.owner_id and o.event_type = 'post.ingested' and o.published_at is not null) then 'extracting'
        when exists (select 1 from public.outbox_events o where o.submission_id = s.id
          and o.owner_id = s.owner_id and o.claim_token is not null and o.claim_until > clock_timestamp()) then 'sending'
        else 'queued' end)
  from public.submissions s left join public.extracted_data e on e.submission_id = s.id and e.owner_id = s.owner_id
  where s.id = p_id and s.owner_id = auth.uid();
$$;

create function public.cravelog_get(p_id uuid) returns jsonb
language plpgsql security invoker set search_path = '' as $$
begin
  perform public.cravelog_recover();
  return public.cravelog_submission_record(p_id);
end;
$$;

create function public.cravelog_submissions() returns jsonb
language plpgsql security invoker set search_path = '' as $$
begin
  perform public.cravelog_recover();
  return (select coalesce(jsonb_agg(public.cravelog_submission_record(s.id) order by s.updated_at desc), '[]'::jsonb)
          from public.submissions s where s.owner_id = auth.uid());
end;
$$;

create function public.cravelog_begin(
  p_url text, p_retry boolean default false, p_retry_of uuid default null
) returns jsonb
language plpgsql security invoker set search_path = '' as $$
declare item public.submissions; parent public.submissions; should_fetch boolean := false;
        new_event_id uuid; event_time timestamptz; post_key text; next_attempt integer;
begin
  if auth.uid() is null then raise insufficient_privilege; end if;
  if p_retry_of is not null and not p_retry then
    raise exception using errcode = 'CL409', message = 'Retry requires a failed submission.';
  end if;
  post_key := regexp_replace(p_url, '^.*/([^/]+)/$', '\1');
  -- Serialize creation for this owner's post, including duplicate retry requests.
  perform pg_advisory_xact_lock(hashtextextended(auth.uid()::text || ':' || post_key, 0));
  perform public.cravelog_recover();
  if p_retry_of is not null then
    select * into parent from public.submissions
      where id = p_retry_of and owner_id = auth.uid() and source_key = post_key for update;
    if not found then raise exception using errcode = 'CL404', message = 'Post not found.'; end if;
    select * into item from public.submissions where retry_of = parent.id and owner_id = auth.uid();
    if found then
      return jsonb_build_object('submission', public.cravelog_submission_record(item.id), 'should_fetch', false);
    end if;
    item := parent;
  else
    select * into item from public.submissions
      where owner_id = auth.uid() and source_key = post_key order by attempt_number desc limit 1 for update;
  end if;
  if item.id is null then
    insert into public.submissions(owner_id, source_url, status)
      values (auth.uid(), p_url, 'fetching') returning * into item;
    should_fetch := true;
  elsif p_retry and item.status = 'failed' then
    parent := item;
    select coalesce(max(attempt_number), 0) + 1 into next_attempt
      from public.submissions where owner_id = auth.uid() and source_key = post_key;
    insert into public.submissions(owner_id, source_url, status, retry_of, attempt_number)
      values (auth.uid(), parent.source_url, 'fetching', parent.id, next_attempt) returning * into item;
    should_fetch := true;
  end if;
  if should_fetch then
    new_event_id := gen_random_uuid();
    event_time := clock_timestamp();
    insert into public.outbox_events(
      event_id, owner_id, submission_id, event_type, payload, created_at, next_attempt_at
    ) values (
      new_event_id, auth.uid(), item.id, 'post.ingested',
      jsonb_build_object(
        'event_id', new_event_id, 'event_type', 'post.ingested', 'schema_version', 1,
        'occurred_at', event_time, 'submission_id', item.id, 'source_url', item.source_url
      ), event_time, event_time
    );
  end if;
  return jsonb_build_object('submission', public.cravelog_submission_record(item.id), 'should_fetch', should_fetch);
end;
$$;

-- Owner-scoped compatibility RPC, also used by database review tests.
create function public.cravelog_ready(p_id uuid, p_caption text, p_raw_html text,
  p_content_hash text, p_method text, p_version text, p_candidates jsonb) returns jsonb
language plpgsql security invoker set search_path = '' as $$
declare item public.submissions;
begin
  select * into item from public.submissions
    where id = p_id and owner_id = auth.uid() and status = 'fetching' for update;
  if found then
    insert into public.extracted_data(submission_id, owner_id, source_url, caption, raw_html,
      content_hash, retrieval_method, extraction_version, candidates)
    values (p_id, auth.uid(), item.source_url, p_caption, p_raw_html, p_content_hash, p_method, p_version, p_candidates)
    on conflict (submission_id) do nothing;
    update public.submissions set status = 'review', error = null, error_code = null,
      extraction_claim_token = null, extraction_claim_until = null, updated_at = clock_timestamp()
      where id = p_id and owner_id = auth.uid();
  end if;
  return public.cravelog_get(p_id);
end;
$$;

create function public.cravelog_fail(p_id uuid, p_code text, p_message text) returns jsonb
language plpgsql security invoker set search_path = '' as $$
begin
  update public.submissions set status = 'failed', error_code = p_code,
    error = p_message, updated_at = clock_timestamp()
  where id = p_id and owner_id = auth.uid() and status = 'fetching';
  return public.cravelog_get(p_id);
end;
$$;

-- These two functions alone can update outbox delivery fields. They explicitly
-- check ownership because SECURITY DEFINER bypasses the table's RLS policies.
create function public.cravelog_claim_delivery(p_id uuid) returns jsonb
language plpgsql security definer set search_path = '' as $$
declare item public.outbox_events;
begin
  if auth.uid() is null then raise insufficient_privilege; end if;
  perform 1 from public.submissions
    where id = p_id and owner_id = auth.uid() and status = 'fetching' for update;
  if not found then return null; end if;
  select * into item from public.outbox_events
    where submission_id = p_id and owner_id = auth.uid()
      and event_type = 'post.ingested' and published_at is null
      and (claim_until is null or claim_until < clock_timestamp())
    for update;
  if not found then return null; end if;
  update public.outbox_events set attempts = attempts + 1,
    claim_token = gen_random_uuid(), claim_until = clock_timestamp() + interval '30 seconds'
    where event_id = item.event_id returning * into item;
  return to_jsonb(item);
end;
$$;

create function public.cravelog_delivery_result(
  p_event_id uuid, p_claim_token uuid, p_error_code text default null
) returns jsonb
language plpgsql security definer set search_path = '' as $$
declare sid uuid; item public.outbox_events; message text; submission_status text;
begin
  if auth.uid() is null then raise insufficient_privilege; end if;
  if p_error_code is not null and p_error_code not in ('delivery_failed', 'delivery_timeout') then
    raise exception using errcode = 'CL409', message = 'Invalid delivery result.';
  end if;
  select submission_id into sid from public.outbox_events
    where event_id = p_event_id and owner_id = auth.uid();
  if not found then return null; end if;
  select status into submission_status from public.submissions where id = sid and owner_id = auth.uid() for update;
  select * into item from public.outbox_events
    where event_id = p_event_id and owner_id = auth.uid() for update;
  -- An old or repeated callback must not overwrite a newer attempt.
  if item.claim_token is distinct from p_claim_token or item.claim_token is null
    or item.published_at is not null or submission_status <> 'fetching' then
    return public.cravelog_get(sid) || jsonb_build_object('delivery_recorded', false);
  end if;
  if p_error_code is null then
    update public.outbox_events set published_at = clock_timestamp(), last_error = null,
      claim_token = null, claim_until = null where event_id = p_event_id;
  else
    message := case p_error_code
      when 'delivery_timeout' then 'We couldn’t confirm delivery within 3 seconds. Your link is saved. Retry sending to check again.'
      else 'We couldn’t send your post for processing. Your link is saved. Please retry sending.' end;
    update public.outbox_events set last_error = message,
      next_attempt_at = clock_timestamp() + interval '3 seconds',
      claim_token = null, claim_until = null where event_id = p_event_id;
    update public.submissions set status = 'failed', error_code = p_error_code,
      error = message, updated_at = clock_timestamp()
      where id = sid and owner_id = auth.uid() and status = 'fetching';
  end if;
  return public.cravelog_get(sid) || jsonb_build_object('delivery_recorded', true);
end;
$$;

-- Confirmation, foods and review history commit together. Row locking makes retries idempotent.
create function public.cravelog_confirm(p_id uuid, p_candidates jsonb) returns jsonb
language plpgsql security invoker set search_path = '' as $$
declare item public.submissions; extraction public.extracted_data; candidate jsonb; original jsonb; record jsonb;
        confirmed jsonb := '[]'::jsonb; seen text[] := array[]::text[];
begin
  select * into item from public.submissions where id = p_id and owner_id = auth.uid() for update;
  if not found then raise exception using errcode = 'CL404', message = 'Post not found.'; end if;
  if item.status = 'saved' then return public.cravelog_submission_record(item.id); end if;
  select * into extraction from public.extracted_data where submission_id = p_id and owner_id = auth.uid();
  if extraction.id is null then raise exception using errcode = 'CL409', message = 'Extraction not found.'; end if;
  if item.status <> 'review' or p_candidates is null or jsonb_typeof(p_candidates) <> 'array' then
    raise exception using errcode = 'CL409', message = 'Invalid review.';
  end if;
  if jsonb_array_length(p_candidates) not between 1 and 30 then
    raise exception using errcode = 'CL409', message = 'Invalid review.';
  end if;
  for candidate in select value from jsonb_array_elements(p_candidates) loop
    select value into original from jsonb_array_elements(extraction.candidates)
      where value->>'id' = candidate->>'id';
    if original is null or candidate->>'id' = any(seen)
      or jsonb_typeof(candidate->'restaurant') is distinct from 'string'
      or length(btrim(candidate->>'restaurant')) not between 1 and 500 then
      raise exception using errcode = 'CL409', message = 'Invalid review.';
    end if;
    seen := array_append(seen, candidate->>'id');
    record := candidate || jsonb_build_object('restaurant', btrim(candidate->>'restaurant'),
      'evidence', coalesce(original->'evidence', '{}'::jsonb), 'reviewed', true);
    confirmed := confirmed || jsonb_build_array(record);
    insert into public.foods(owner_id, submission_id, candidate_id, record)
      values (auth.uid(), p_id, candidate->>'id', record);
  end loop;
  insert into public.reviews(owner_id, submission_id, extracted, confirmed)
    values (auth.uid(), p_id, extraction.candidates, confirmed);
  update public.submissions set status = 'saved', updated_at = clock_timestamp()
    where id = p_id and owner_id = auth.uid();
  return public.cravelog_get(p_id);
end;
$$;

create function public.cravelog_foods() returns jsonb
language sql stable security invoker set search_path = '' as $$
  select coalesce(jsonb_agg(f.record || jsonb_build_object(
    'id', f.id, 'candidate_id', f.candidate_id, 'submission_id', f.submission_id,
    'source_url', s.source_url, 'saved_at', f.saved_at) order by f.saved_at desc), '[]'::jsonb)
  from public.foods f join public.submissions s on s.id = f.submission_id and s.owner_id = f.owner_id
  where f.owner_id = auth.uid();
$$;

-- Backend-only publisher RPCs use the same lock order as the owner-scoped
-- delivery RPCs: submission first, then outbox event. Workers skip locked jobs.
create function public.cravelog_worker_publish_claim() returns jsonb
language plpgsql security definer set search_path = '' as $$
declare sid uuid; eid uuid; item public.outbox_events;
begin
  select s.id, e.event_id into sid, eid from public.submissions s join public.outbox_events e
    on e.submission_id = s.id and e.owner_id = s.owner_id
  where (e.event_type = 'food.saved' or (e.event_type = 'post.ingested' and s.status = 'fetching'))
    and e.published_at is null
    and e.next_attempt_at <= clock_timestamp()
    and (e.claim_until is null or e.claim_until < clock_timestamp())
  order by e.created_at, e.event_id limit 1 for update of s skip locked;
  if not found then return null; end if;
  select * into item from public.outbox_events
    where event_id = eid and submission_id = sid and event_type in ('post.ingested', 'food.saved') and published_at is null
      and next_attempt_at <= clock_timestamp()
      and (claim_until is null or claim_until < clock_timestamp()) for update;
  -- Recheck after locking: another transaction may have claimed the event after the candidate snapshot.
  if not found then return null; end if;
  update public.outbox_events set attempts = attempts + 1, claim_token = gen_random_uuid(),
    claim_until = clock_timestamp() + interval '30 seconds'
    where event_id = item.event_id returning * into item;
  return to_jsonb(item);
end;
$$;

create function public.cravelog_worker_publish_result(
  p_event_id uuid, p_claim_token uuid, p_error_code text default null
) returns boolean language plpgsql security definer set search_path = '' as $$
declare event public.outbox_events; item public.submissions; message text;
begin
  if p_error_code is not null and p_error_code not in ('delivery_failed', 'delivery_timeout') then
    raise exception using errcode = 'CL409', message = 'Invalid delivery result.';
  end if;
  select * into event from public.outbox_events where event_id = p_event_id;
  if not found then return false; end if;
  select * into item from public.submissions where id = event.submission_id for update;
  select * into event from public.outbox_events where event_id = p_event_id for update;
  if (event.event_type = 'post.ingested' and item.status <> 'fetching')
    or event.published_at is not null or event.claim_token is null
    or event.claim_token is distinct from p_claim_token then return false; end if;
  if p_error_code is null then
    update public.outbox_events set published_at = clock_timestamp(), last_error = null,
      claim_token = null, claim_until = null where event_id = event.event_id;
  elsif event.event_type = 'food.saved' then
    -- Analytics delivery can retry without changing the user's saved food/submission.
    update public.outbox_events set last_error = p_error_code, claim_token = null, claim_until = null,
      next_attempt_at = clock_timestamp() + make_interval(secs => least(1800, power(2, least(attempts, 10)) * 5)::integer)
      where event_id = event.event_id;
  else
    message := case p_error_code
      when 'delivery_timeout' then 'We couldn’t confirm delivery within 3 seconds. Your link is saved. Retry sending to start another attempt.'
      else 'We couldn’t send your post for processing. Your link is saved. Please retry sending.' end;
    update public.outbox_events set last_error = message, claim_token = null, claim_until = null
      where event_id = event.event_id;
    update public.submissions set status = 'failed', error_code = p_error_code, error = message,
      updated_at = clock_timestamp() where id = item.id;
  end if;
  return true;
end;
$$;
revoke all on function public.cravelog_worker_publish_claim(),
  public.cravelog_worker_publish_result(uuid, uuid, text) from public, anon, authenticated;
grant execute on function public.cravelog_worker_publish_claim(),
  public.cravelog_worker_publish_result(uuid, uuid, text) to service_role;

-- Backend-only extraction RPCs. The worker uses a server-only Supabase secret
-- key (service_role); user sessions cannot claim or finish another user's work.
create function public.cravelog_worker_claim(p_event_id uuid, p_submission_id uuid, p_source_url text, p_version text)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare item public.submissions; event public.outbox_events; token uuid; cached public.extracted_data;
begin
  select * into item from public.submissions where id = p_submission_id for update;
  if not found then return jsonb_build_object('action', 'skip'); end if;
  select * into event from public.outbox_events where event_id = p_event_id
    and submission_id = item.id and owner_id = item.owner_id and event_type = 'post.ingested';
  if not found or item.source_url <> p_source_url or event.payload->>'source_url' <> item.source_url then
    return jsonb_build_object('action', 'skip');
  end if;
  if item.status <> 'fetching' or exists (select 1 from public.extracted_data where submission_id = item.id) then
    return jsonb_build_object('action', 'skip');
  end if;
  -- Kafka can deliver before the API has persisted the producer acknowledgement.
  if event.published_at is null or (item.extraction_claim_token is not null
    and item.extraction_claim_until > clock_timestamp()) then
    return jsonb_build_object('action', 'retry');
  end if;
  -- Serialize cache decisions across users/workers for this public source URL.
  perform pg_advisory_xact_lock(hashtextextended('extraction:' || item.source_url || ':' || p_version, 0));
  select * into cached from public.extracted_data
    where source_url = item.source_url and extraction_version = p_version and cache_eligible
      and extracted_at > clock_timestamp() - interval '24 hours'
    order by extracted_at desc limit 1;
  if found then
    insert into public.extracted_data(submission_id, owner_id, source_url, ingestion_event_id,
      caption, raw_html, content_hash, retrieval_method, extraction_version, candidates, extracted_at, cache_eligible)
    values (item.id, item.owner_id, item.source_url, p_event_id, cached.caption, cached.raw_html,
      cached.content_hash, cached.retrieval_method, cached.extraction_version, cached.candidates,
      cached.extracted_at, true);
    update public.submissions set status = 'review', error = null, error_code = null,
      extraction_claim_token = null, extraction_claim_until = null, updated_at = clock_timestamp()
      where id = item.id;
    return jsonb_build_object('action', 'skip', 'reason', 'cached');
  end if;
  if exists (select 1 from public.submissions where id <> item.id and source_url = item.source_url
    and status = 'fetching' and extraction_claim_token is not null and extraction_claim_until > clock_timestamp()) then
    return jsonb_build_object('action', 'retry');
  end if;
  token := gen_random_uuid();
  update public.submissions set extraction_claim_token = token,
    extraction_claim_until = clock_timestamp() + interval '2 minutes', updated_at = clock_timestamp()
    where id = item.id;
  return jsonb_build_object('action', 'process', 'claim_token', token, 'source_url', item.source_url);
end;
$$;

create function public.cravelog_worker_finish(
  p_event_id uuid, p_submission_id uuid, p_claim_token uuid,
  p_result jsonb default null, p_error_code text default null, p_error_message text default null
) returns boolean language plpgsql security definer set search_path = '' as $$
declare item public.submissions;
begin
  select * into item from public.submissions where id = p_submission_id for update;
  if not found or item.status <> 'fetching' or item.extraction_claim_token is distinct from p_claim_token
    or item.extraction_claim_token is null then return false; end if;
  if not exists (select 1 from public.outbox_events where event_id = p_event_id
    and submission_id = item.id and owner_id = item.owner_id and event_type = 'post.ingested'
    and published_at is not null) then return false; end if;
  if p_error_code is not null then
    update public.submissions set status = 'failed', error_code = left(p_error_code, 100),
      error = left(coalesce(p_error_message, 'Processing failed. Please retry this post.'), 2000),
      extraction_claim_token = null, extraction_claim_until = null, updated_at = clock_timestamp()
      where id = item.id;
    return true;
  end if;
  if p_result is null or jsonb_typeof(p_result->'candidates') is distinct from 'array' then
    raise exception using errcode = 'CL409', message = 'Invalid extraction result.';
  end if;
  insert into public.extracted_data(submission_id, owner_id, source_url, ingestion_event_id,
    caption, raw_html, content_hash, retrieval_method, extraction_version, candidates, cache_eligible)
  values (item.id, item.owner_id, item.source_url, p_event_id,
    p_result->>'caption', p_result->>'raw_html', p_result->>'content_hash',
    p_result->>'retrieval_method', p_result->>'extraction_version', p_result->'candidates', true)
  on conflict (submission_id) do nothing;
  update public.submissions set status = 'review', error_code = null, error = null,
    extraction_claim_token = null, extraction_claim_until = null, updated_at = clock_timestamp()
    where id = item.id;
  return true;
end;
$$;
revoke all on function public.cravelog_worker_claim(uuid, uuid, text, text),
  public.cravelog_worker_finish(uuid, uuid, uuid, jsonb, text, text) from public, anon, authenticated;
grant execute on function public.cravelog_worker_claim(uuid, uuid, text, text),
  public.cravelog_worker_finish(uuid, uuid, uuid, jsonb, text, text) to service_role;

-- Supabase's defaults can grant PUBLIC execute. Restrict every app function explicitly.
revoke all on function public.cravelog_recover(), public.cravelog_get(uuid), public.cravelog_submission_record(uuid),
  public.cravelog_submissions(), public.cravelog_begin(text, boolean, uuid),
  public.cravelog_ready(uuid, text, text, text, text, text, jsonb),
  public.cravelog_fail(uuid, text, text), public.cravelog_confirm(uuid, jsonb),
  public.cravelog_claim_delivery(uuid), public.cravelog_delivery_result(uuid, uuid, text),
  public.cravelog_foods() from public, anon;
grant execute on function public.cravelog_recover(), public.cravelog_get(uuid), public.cravelog_submission_record(uuid),
  public.cravelog_submissions(), public.cravelog_begin(text, boolean, uuid),
  public.cravelog_ready(uuid, text, text, text, text, text, jsonb),
  public.cravelog_fail(uuid, text, text), public.cravelog_confirm(uuid, jsonb),
  public.cravelog_claim_delivery(uuid), public.cravelog_delivery_result(uuid, uuid, text),
  public.cravelog_foods() to authenticated;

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

create or replace function public.cravelog_favorite_food(p_id uuid,p_favorite boolean) returns jsonb
language plpgsql security definer set search_path = '' as $$
declare fid uuid;
begin
 if auth.uid() is null then raise insufficient_privilege; end if;
 if p_favorite is null then raise exception using errcode='CL409',message='Choose a favourite value.'; end if;
 update public.foods set record=jsonb_set(record,'{favorite}',to_jsonb(p_favorite),true)
  where id=p_id and owner_id=auth.uid() returning id into fid;
 if not found then raise exception using errcode='CL404',message='Food not found.'; end if;
 return jsonb_build_object('id',fid,'favorite',p_favorite);
end;
$$;
revoke all on function public.cravelog_favorite_food(uuid,boolean) from public,anon;
grant execute on function public.cravelog_favorite_food(uuid,boolean) to authenticated;

create or replace function public.cravelog_keep_username() returns trigger
language plpgsql set search_path = '' as $$
begin
 if (new.raw_user_meta_data->>'name') is distinct from (old.raw_user_meta_data->>'name') then
  raise exception using errcode='23514',message='Your username is permanent and cannot be changed.';
 end if;
 return new;
end;
$$;
revoke all on function public.cravelog_keep_username() from public,anon,authenticated;
drop trigger if exists cravelog_keep_username on auth.users;
create trigger cravelog_keep_username before update of raw_user_meta_data on auth.users
 for each row execute function public.cravelog_keep_username();

commit;
