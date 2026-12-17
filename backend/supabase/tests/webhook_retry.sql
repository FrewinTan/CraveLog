-- Disposable Postgres with webhook_bootstrap.sql only. No outbound HTTP requests.
begin;
insert into auth.users(id) values ('11111111-1111-4111-8111-111111111111');
insert into vault.test_secrets values
 ('cravelog_publisher_webhook_url','https://publisher.example.com/webhooks/outbox'),
 ('cravelog_publisher_webhook_secret','test-only-signing-key-abcdefghijklmnopqrstuvwxyz');
set local role authenticated;
select set_config('request.jwt.claim.sub','11111111-1111-4111-8111-111111111111',true);
do $$ declare result jsonb; begin
 result:=public.cravelog_begin('https://www.instagram.com/p/webhookretry/');
 perform set_config('test.webhook_sid',result->'submission'->>'id',true);
 begin
  perform public.cravelog_retry_outbox_webhooks();
  raise exception 'Account could run webhook dispatcher';
 exception when insufficient_privilege then null;
 end;
 begin
  perform 1 from public.outbox_webhook_deliveries;
  raise exception 'Account could read private delivery data';
 exception when insufficient_privilege then null;
 end;
end $$;
reset role;
do $$
declare job public.outbox_webhook_deliveries; req net.test_requests; expected text;
begin
 select * into job from public.outbox_webhook_deliveries;
 assert job.attempts=1 and job.request_id is not null;
 perform set_config('test.webhook_event',job.event_id::text,true);
 select * into req from net.test_requests where id=job.request_id;
 assert req.url='https://publisher.example.com/webhooks/outbox';
 assert req.timeout_milliseconds=3000 and req.body->'record'->>'event_id'=job.event_id::text;
 assert not (req.headers ? 'X-CraveLog-Webhook-Secret');
 assert not (req.body->'record' ? 'payload') and not (req.body->'record' ? 'owner_id');
 expected:=encode(extensions.hmac(convert_to((req.headers->>'X-CraveLog-Webhook-Timestamp')||'.'||req.body::text,'UTF8'),
  convert_to('test-only-signing-key-abcdefghijklmnopqrstuvwxyz','UTF8'),'sha256'),'hex');
 assert req.headers->>'X-CraveLog-Webhook-Signature'=expected;
 assert public.cravelog_retry_outbox_webhooks()=0;
 assert (select count(*) from net.test_requests)=1;
 -- A response still in flight is not resent.
 update public.outbox_webhook_deliveries set next_attempt_at=clock_timestamp()-interval '1 second';
 assert public.cravelog_retry_outbox_webhooks()=0;
 assert (select count(*) from net.test_requests)=1;
 -- HTTP failure schedules from the previous attempt using exponential backoff.
 insert into net._http_response values(job.request_id,503,false,null);
 update public.outbox_webhook_deliveries set next_attempt_at=clock_timestamp()-interval '1 second';
 assert public.cravelog_retry_outbox_webhooks()=0;
 select * into job from public.outbox_webhook_deliveries;
 assert job.request_id is null and job.last_error='http_error' and job.attempts=1;
 assert job.next_attempt_at>=job.requested_at+interval '1 minute';
 -- Advance only this job's timestamps instead of sleeping.
 update public.outbox_webhook_deliveries set next_attempt_at=clock_timestamp()-interval '1 second';
 assert public.cravelog_retry_outbox_webhooks()=1;
 select * into job from public.outbox_webhook_deliveries;
 assert job.attempts=2;
 assert (select count(*) from net.test_requests)=2;
 assert (select count(distinct body->'record'->>'event_id') from net.test_requests)=1;
 insert into net._http_response values(job.request_id,null,true,'private network message');
 update public.outbox_webhook_deliveries set next_attempt_at=clock_timestamp()-interval '1 second';
 assert public.cravelog_retry_outbox_webhooks()=0;
 select * into job from public.outbox_webhook_deliveries;
 assert job.last_error='timeout' and job.request_id is null;
 assert job.next_attempt_at>=job.requested_at+interval '2 minutes';
 -- Backoff is bounded even after an extended outage.
 assert public.cravelog_webhook_retry_delay(1)=interval '1 minute';
 assert public.cravelog_webhook_retry_delay(2)=interval '2 minutes';
 assert public.cravelog_webhook_retry_delay(3)=interval '4 minutes';
 assert public.cravelog_webhook_retry_delay(4)=interval '8 minutes';
 assert public.cravelog_webhook_retry_delay(5)=interval '16 minutes';
 assert public.cravelog_webhook_retry_delay(6)=interval '30 minutes';
 assert public.cravelog_webhook_retry_delay(1000000)=interval '30 minutes';
 update public.outbox_webhook_deliveries set next_attempt_at=clock_timestamp()-interval '1 second';
 assert public.cravelog_retry_outbox_webhooks()=1;
 select * into job from public.outbox_webhook_deliveries;
 insert into net._http_response values(job.request_id,202,false,null);
 update public.outbox_webhook_deliveries set next_attempt_at=clock_timestamp()-interval '1 second';
 assert public.cravelog_retry_outbox_webhooks()=0;
 assert (select completed_at is null and last_status=202 and last_error='awaiting_publication' from public.outbox_webhook_deliveries);
 assert public.cravelog_retry_outbox_webhooks()=0;
 assert (select count(*) from net.test_requests)=3;
 -- Accepted HTTP without Kafka publication must still get another wake-up.
 update public.outbox_webhook_deliveries set next_attempt_at=clock_timestamp()-interval '1 second';
 assert public.cravelog_retry_outbox_webhooks()=1;
 assert (select count(*) from net.test_requests)=4;
 assert (select count(distinct body->'record'->>'event_id') from net.test_requests)=1;
end $$;

-- A duplicate notification after Kafka acknowledgement cannot reclaim the event.
set local role service_role;
do $$ declare event jsonb; begin
 event:=public.cravelog_worker_publish_claim();
 assert event->>'event_id'=current_setting('test.webhook_event');
 assert public.cravelog_worker_publish_result((event->>'event_id')::uuid,(event->>'claim_token')::uuid);
 assert public.cravelog_worker_publish_claim() is null;
end $$;
reset role;
-- Kafka acknowledgement retires delivery even when the last HTTP response is lost.
update public.outbox_webhook_deliveries set next_attempt_at=clock_timestamp()-interval '1 second';
select public.cravelog_retry_outbox_webhooks();
do $$ begin
 assert (select outcome='published' and completed_at is not null from public.outbox_webhook_deliveries);
 assert (select count(*) from net.test_requests)=4;
end $$;
-- Missing pg_net responses are retried after an acknowledgement grace period.
do $$ declare sid uuid; job public.outbox_webhook_deliveries; begin
 perform set_config('request.jwt.claim.sub','11111111-1111-4111-8111-111111111111',true);
 sid:=(public.cravelog_begin('https://www.instagram.com/p/webhookmissing/')->'submission'->>'id')::uuid;
 select d.* into job from public.outbox_webhook_deliveries d join public.outbox_events e using(event_id) where e.submission_id=sid;
 update public.outbox_webhook_deliveries set requested_at=clock_timestamp()-interval '3 minutes',
  next_attempt_at=clock_timestamp()-interval '1 second' where event_id=job.event_id;
 assert public.cravelog_retry_outbox_webhooks(job.event_id)=1;
 assert (select attempts=2 from public.outbox_webhook_deliveries where event_id=job.event_id);
 -- Marking the event published stops notification retries even if its HTTP response was lost.
 update public.outbox_events set published_at=clock_timestamp() where event_id=job.event_id;
 update public.outbox_webhook_deliveries set next_attempt_at=clock_timestamp()-interval '1 second' where event_id=job.event_id;
 assert public.cravelog_retry_outbox_webhooks(job.event_id)=0;
 assert (select outcome='published' from public.outbox_webhook_deliveries where event_id=job.event_id);
end $$;

-- A failed notification enqueue does not roll back the user's new link.
do $$ declare sid uuid; job public.outbox_webhook_deliveries; begin
 perform set_config('test.webhook_enqueue_error','yes',true);
 sid:=(public.cravelog_begin('https://www.instagram.com/p/webhookenqueue/')->'submission'->>'id')::uuid;
 select d.* into job from public.outbox_webhook_deliveries d join public.outbox_events e using(event_id) where e.submission_id=sid;
 assert job.last_error='enqueue_failed' and job.attempts=1 and job.request_id is null;
 assert (select status='fetching' from public.submissions where id=sid);
 perform set_config('test.webhook_enqueue_error','no',true);
 update public.outbox_webhook_deliveries set next_attempt_at=clock_timestamp()-interval '1 second' where event_id=job.event_id;
 assert public.cravelog_retry_outbox_webhooks(job.event_id)=1;
 update public.submissions set status='failed' where id=sid;
 update public.outbox_webhook_deliveries set next_attempt_at=clock_timestamp()-interval '1 second' where event_id=job.event_id;
 assert public.cravelog_retry_outbox_webhooks(job.event_id)=0;
 assert (select outcome='inactive' from public.outbox_webhook_deliveries where event_id=job.event_id);
end $$;

-- Unconfigured delivery stays pending and doesn't reject new submissions.
delete from vault.test_secrets;
do $$ declare sid uuid; begin
 sid:=(public.cravelog_begin('https://www.instagram.com/p/webhooknoconfig/')->'submission'->>'id')::uuid;
 assert (select d.last_error='not_configured' and d.attempts=0
  from public.outbox_webhook_deliveries d join public.outbox_events e using(event_id) where e.submission_id=sid);
end $$;
rollback;
