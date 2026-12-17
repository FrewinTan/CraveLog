-- Optional hosted-Supabase feature. Enable pg_net and Vault first; run once as postgres.
-- Secrets: cravelog_publisher_webhook_url and cravelog_publisher_webhook_secret in Vault.
-- Install webhook_retry_schedule.sql afterwards. Do not also install a Dashboard INSERT webhook.
begin;
create schema if not exists extensions;
create extension if not exists pgcrypto with schema extensions;

do $$ begin
 if to_regclass('vault.decrypted_secrets') is null or to_regclass('net._http_response') is null then
  raise exception 'Enable Supabase Vault and pg_net before installing webhook retries.';
 end if;
 if to_regprocedure('extensions.hmac(bytea,bytea,text)') is null then
  raise exception 'Enable pgcrypto in the extensions schema before installing webhook retries.';
 end if;
end $$;

-- Retain lock order and recheck the exact event lease for concurrent publisher notifications.
create or replace function public.cravelog_worker_publish_claim() returns jsonb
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

create table if not exists public.outbox_webhook_deliveries (
 event_id uuid primary key references public.outbox_events(event_id) on delete cascade,
 attempts integer not null default 0 check (attempts >= 0),
 next_attempt_at timestamptz not null default clock_timestamp(),
 request_id bigint,
 requested_at timestamptz,
 completed_at timestamptz,
 outcome text check (outcome in ('delivered','published','inactive')),
 last_status integer,
 last_error text,
 check ((completed_at is null) = (outcome is null))
);
alter table public.outbox_webhook_deliveries enable row level security;
revoke all on public.outbox_webhook_deliveries from public, anon, authenticated, service_role;
create index if not exists outbox_webhook_due on public.outbox_webhook_deliveries(next_attempt_at, event_id)
 where completed_at is null;

create or replace function public.cravelog_webhook_retry_delay(p_attempt integer) returns interval
language sql immutable set search_path = '' as $$
 select make_interval(secs => least(1800, 60 * power(2, least(5, greatest(0, coalesce(p_attempt,1)-1))))::double precision);
$$;

create or replace function public.cravelog_retry_outbox_webhooks(p_event_id uuid default null) returns integer
language plpgsql security definer set search_path = '' as $$
declare job public.outbox_webhook_deliveries; event public.outbox_events;
 response record; submission_status text; endpoint text; secret text;
 payload jsonb; stamp text; signature text; rid bigint; sent integer := 0;
 due timestamptz; failure text;
begin
 -- Only this private indexed retry ledger is scanned. No idle HTTP requests are made.
 for job in select * from public.outbox_webhook_deliveries
  where completed_at is null and next_attempt_at <= clock_timestamp()
    and (p_event_id is null or event_id = p_event_id)
  order by next_attempt_at, event_id limit 100 for update skip locked
 loop
  select * into event from public.outbox_events where event_id = job.event_id;
  select status into submission_status from public.submissions where id = event.submission_id;
  if event.published_at is not null
    or (event.event_type <> 'food.saved' and submission_status is distinct from 'fetching') then
   update public.outbox_webhook_deliveries set completed_at=clock_timestamp(),
    outcome=case when event.published_at is not null then 'published' else 'inactive' end,
    last_error=null where event_id=job.event_id;
   continue;
  end if;

  if job.request_id is not null then
   select status_code, timed_out, error_msg into response from net._http_response where id=job.request_id;
   if found then
    -- HTTP receipt is not Kafka acknowledgement. Keep a pending wake-up until publication
    -- is recorded, including when the publisher fails after returning 202.
    failure := case when response.status_code between 200 and 299
                      and not coalesce(response.timed_out,false) and response.error_msg is null
                    then 'awaiting_publication'
                    when coalesce(response.timed_out,false) then 'timeout'
                    when response.error_msg is not null then 'network_error' else 'http_error' end;
    update public.outbox_webhook_deliveries set last_status=response.status_code where event_id=job.event_id;
   elsif job.requested_at > clock_timestamp() - interval '2 minutes' then
    -- pg_net may still be queued. Never overlap normal in-flight attempts.
    update public.outbox_webhook_deliveries set next_attempt_at=job.requested_at+interval '2 minutes'
     where event_id=job.event_id;
    continue;
   else
    failure := 'response_missing';
   end if;
   due := greatest(clock_timestamp(), job.requested_at + public.cravelog_webhook_retry_delay(job.attempts));
   update public.outbox_webhook_deliveries set request_id=null, next_attempt_at=due, last_error=failure
    where event_id=job.event_id;
   if due > clock_timestamp() then continue; end if;
  end if;

  if endpoint is null then
   select decrypted_secret into endpoint from vault.decrypted_secrets where name='cravelog_publisher_webhook_url' limit 1;
   select decrypted_secret into secret from vault.decrypted_secrets where name='cravelog_publisher_webhook_secret' limit 1;
  end if;
  if endpoint is null or endpoint !~ '^https://[A-Za-z0-9.-]+(:[0-9]+)?/webhooks/outbox$'
    or secret is null or length(secret)<32 or octet_length(secret)<>length(secret) or btrim(secret)<>secret then
   update public.outbox_webhook_deliveries set last_error='not_configured',
    next_attempt_at=clock_timestamp()+interval '1 minute' where event_id=job.event_id;
   continue;
  end if;

  -- Minimal notification: no user's URL, owner ID, or private source data in pg_net.
  payload := jsonb_build_object('type','INSERT','schema','public','table','outbox_events',
   'record',jsonb_build_object('event_id',job.event_id,'event_type',event.event_type,'published_at',null));
  stamp := floor(extract(epoch from clock_timestamp()))::bigint::text;
  -- pg_net sends the exact body::text bytes. Only a short-lived HMAC is queued, never the secret.
  signature := encode(extensions.hmac(convert_to(stamp||'.'||payload::text,'UTF8'),convert_to(secret,'UTF8'),'sha256'),'hex');
  update public.outbox_webhook_deliveries set attempts=attempts+1, requested_at=clock_timestamp(),
   next_attempt_at=clock_timestamp()+interval '10 seconds' where event_id=job.event_id;
  begin
   rid := net.http_post(url=>endpoint, body=>payload,
    headers=>jsonb_build_object('Content-Type','application/json',
     'X-CraveLog-Webhook-Timestamp',stamp,'X-CraveLog-Webhook-Signature',signature),
    timeout_milliseconds=>3000);
   update public.outbox_webhook_deliveries set request_id=rid where event_id=job.event_id;
   sent := sent+1;
  exception when others then
   -- Enqueue errors must not undo the saved submission. Never persist SQL errors or secrets.
   update public.outbox_webhook_deliveries set request_id=null, last_error='enqueue_failed',
    next_attempt_at=clock_timestamp()+public.cravelog_webhook_retry_delay(job.attempts+1)
    where event_id=job.event_id;
  end;
 end loop;
 return sent;
end;
$$;

create or replace function public.cravelog_queue_outbox_webhook() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
 if new.event_type in ('post.ingested','food.saved') and new.published_at is null then
  insert into public.outbox_webhook_deliveries(event_id) values(new.event_id) on conflict do nothing;
  perform public.cravelog_retry_outbox_webhooks(new.event_id);
 end if;
 return new;
end;
$$;
revoke all on function public.cravelog_webhook_retry_delay(integer),
 public.cravelog_retry_outbox_webhooks(uuid), public.cravelog_queue_outbox_webhook()
 from public, anon, authenticated, service_role;
drop trigger if exists cravelog_outbox_webhook_retry on public.outbox_events;
create trigger cravelog_outbox_webhook_retry after insert on public.outbox_events
 for each row execute function public.cravelog_queue_outbox_webhook();

-- Repair older HTTP-only completions when upgrading: receipt alone cannot retire work.
update public.outbox_webhook_deliveries d set completed_at=null, outcome=null, next_attempt_at=clock_timestamp()
 from public.outbox_events e join public.submissions s on s.id=e.submission_id
 where d.event_id=e.event_id and d.outcome='delivered' and e.published_at is null and s.status='fetching';

-- Existing pending work gets a notification at the next scheduled dispatcher run.
insert into public.outbox_webhook_deliveries(event_id)
 select e.event_id from public.outbox_events e join public.submissions s on s.id=e.submission_id
 where e.published_at is null and (e.event_type='food.saved' or (e.event_type='post.ingested' and s.status='fetching'))
 on conflict do nothing;
commit;
