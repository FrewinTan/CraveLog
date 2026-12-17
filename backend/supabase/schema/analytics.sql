-- Run after schema.sql and the UPDATED webhook_retry.sql (if installed).
-- Adds private, eventually consistent Spark analytics. Existing food is preserved.
begin;
alter table public.outbox_events drop constraint if exists outbox_events_event_type_check;
alter table public.outbox_events add constraint outbox_events_event_type_check
 check (event_type in ('post.ingested','post.extracted','post.failed','food.saved'));

create table if not exists public.food_analytics (
 owner_id uuid primary key references auth.users(id) on delete cascade,
 requested_revision bigint not null default 0,
 processed_revision bigint not null default 0,
 summary jsonb not null default '{"saved_foods":0,"dishes":0,"cuisines":[],"restaurants":[]}',
 updated_at timestamptz,
 check (processed_revision between 0 and requested_revision)
);
alter table public.food_analytics enable row level security;
drop policy if exists food_analytics_own on public.food_analytics;
create policy food_analytics_own on public.food_analytics for select to authenticated
 using (owner_id=(select auth.uid()));
revoke all on public.food_analytics from public, anon, authenticated, service_role;
grant select on public.food_analytics to authenticated;

create or replace function public.cravelog_enqueue_food_analytics(p_food public.foods) returns void
language plpgsql security definer set search_path = '' as $$
declare eid uuid:=gen_random_uuid(); revision bigint; source text;
begin
 select source_url into source from public.submissions where id=p_food.submission_id and owner_id=p_food.owner_id;
 insert into public.food_analytics(owner_id,requested_revision) values(p_food.owner_id,1)
 on conflict(owner_id) do update set requested_revision=public.food_analytics.requested_revision+1
 returning requested_revision into revision;
 insert into public.outbox_events(event_id,owner_id,submission_id,event_type,payload)
 values(eid,p_food.owner_id,p_food.submission_id,'food.saved',jsonb_build_object(
  'event_id',eid,'event_type','food.saved','schema_version',1,'occurred_at',clock_timestamp(),
  'submission_id',p_food.submission_id,'source_url',source,'food_id',p_food.id,'revision',revision));
end;
$$;
create or replace function public.cravelog_food_saved_event() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
 -- Stars are private UI preferences and do not change these statistics.
 if tg_op='UPDATE' and (new.record-'favorite') is not distinct from (old.record-'favorite') then return new; end if;
 perform public.cravelog_enqueue_food_analytics(new);
 return new;
end;
$$;
revoke all on function public.cravelog_enqueue_food_analytics(public.foods), public.cravelog_food_saved_event()
 from public, anon, authenticated, service_role;
drop trigger if exists cravelog_food_saved on public.foods;
create trigger cravelog_food_saved after insert or update of record on public.foods
 for each row execute function public.cravelog_food_saved_event();

-- Event IDs are only notifications. Resolve ownership and current data in Postgres,
-- never from untrusted Kafka fields. A single statement gives a consistent snapshot.
create or replace function public.cravelog_worker_analytics_snapshot(p_event_ids uuid[]) returns jsonb
language plpgsql stable security definer set search_path = '' as $$
begin
 if p_event_ids is null or cardinality(p_event_ids) not between 1 and 100 then
  raise exception using errcode='CL409',message='Invalid analytics batch.';
 end if;
 if (select count(*) from public.foods f where f.owner_id in (
  select e.owner_id from public.outbox_events e where e.event_id=any(p_event_ids) and e.event_type='food.saved'))>10000 then
  raise exception using errcode='CL409',message='Analytics snapshot exceeds the single-server limit.';
 end if;
 return (select coalesce(jsonb_agg(jsonb_build_object('owner_id',a.owner_id,'revision',a.requested_revision,
  'foods',(select coalesce(jsonb_agg(jsonb_build_object('restaurant',f.record->>'restaurant',
   'cuisine',f.record->>'cuisine','dish_count',case when jsonb_typeof(f.record->'dishes')='array'
    then jsonb_array_length(f.record->'dishes') else 0 end)),'[]'::jsonb)
   from public.foods f where f.owner_id=a.owner_id))),'[]'::jsonb)
  from public.food_analytics a where a.processed_revision<a.requested_revision and a.owner_id in (
   select e.owner_id from public.outbox_events e where e.event_id=any(p_event_ids) and e.event_type='food.saved'));
end;
$$;

create or replace function public.cravelog_worker_analytics_store(p_owner_id uuid,p_revision bigint,p_summary jsonb)
returns boolean language plpgsql security definer set search_path = '' as $$
begin
 if p_summary is null or jsonb_typeof(p_summary) is distinct from 'object'
  or jsonb_typeof(p_summary->'cuisines') is distinct from 'array'
  or jsonb_typeof(p_summary->'restaurants') is distinct from 'array'
  or jsonb_array_length(p_summary->'cuisines')>5 or jsonb_array_length(p_summary->'restaurants')>5
  or coalesce((p_summary->>'saved_foods')::bigint,-1)<0 or coalesce((p_summary->>'dishes')::bigint,-1)<0 then
  raise exception using errcode='CL409',message='Invalid analytics summary.';
 end if;
 -- If food changed while Spark was running, the newer revision remains pending.
 -- A later snapshot cannot be overwritten by a delayed or repeated batch.
 update public.food_analytics set summary=p_summary,processed_revision=p_revision,updated_at=clock_timestamp()
 where owner_id=p_owner_id and p_revision>processed_revision and p_revision<=requested_revision;
 return found;
end;
$$;
revoke all on function public.cravelog_worker_analytics_snapshot(uuid[]),
 public.cravelog_worker_analytics_store(uuid,bigint,jsonb) from public,anon,authenticated;
grant execute on function public.cravelog_worker_analytics_snapshot(uuid[]),
 public.cravelog_worker_analytics_store(uuid,bigint,jsonb) to service_role;

create or replace function public.cravelog_analytics() returns jsonb
language sql stable security invoker set search_path = '' as $$
 select coalesce((select jsonb_build_object('pending',requested_revision>processed_revision,
  'updated_at',updated_at,'summary',summary) from public.food_analytics where owner_id=auth.uid()),
  '{"pending":false,"updated_at":null,"summary":{"saved_foods":0,"dishes":0,"cuisines":[],"restaurants":[]}}'::jsonb);
$$;
revoke all on function public.cravelog_analytics() from public,anon;
grant execute on function public.cravelog_analytics() to authenticated;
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

create or replace function public.cravelog_worker_publish_result(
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


-- One notification per existing notebook; rerunning the migration does not enqueue duplicates.
do $$ declare food public.foods; begin
 for food in select distinct on (f.owner_id) f.* from public.foods f
  where not exists(select 1 from public.food_analytics a where a.owner_id=f.owner_id)
  order by f.owner_id,f.id
 loop perform public.cravelog_enqueue_food_analytics(food); end loop;
end $$;
commit;
