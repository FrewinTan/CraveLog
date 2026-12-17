-- TEST ONLY: substitutes HTTP/Vault services in an empty disposable Postgres database.
-- Never run this fixture on a hosted Supabase project.
create schema net;
create schema vault;
create table vault.test_secrets(name text primary key, decrypted_secret text);
create view vault.decrypted_secrets as select * from vault.test_secrets;
create table net.test_requests (
 id bigserial primary key, url text, body jsonb, headers jsonb, timeout_milliseconds integer
);
create table net._http_response (
 id bigint primary key, status_code integer, timed_out boolean, error_msg text
);
create function net.http_post(url text, body jsonb default '{}'::jsonb,
 params jsonb default '{}'::jsonb, headers jsonb default '{}'::jsonb,
 timeout_milliseconds integer default 5000) returns bigint language plpgsql as $$
declare rid bigint;
begin
 if current_setting('test.webhook_enqueue_error',true)='yes' then raise exception 'test enqueue failure'; end if;
 insert into net.test_requests(url,body,headers,timeout_milliseconds)
 values(url,body,headers,timeout_milliseconds) returning id into rid;
 return rid;
end $$;
