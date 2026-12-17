begin;
insert into auth.users(id,raw_user_meta_data) values
 ('33333333-3333-4333-8333-333333333333','{"name":"Original"}');
do $$
declare candidate jsonb;
begin
 -- Auth refresh and unrelated metadata updates must continue to work.
 update auth.users set raw_user_meta_data=raw_user_meta_data || '{"theme":"light"}'::jsonb
  where id='33333333-3333-4333-8333-333333333333';
 update auth.users set raw_user_meta_data=raw_user_meta_data
  where id='33333333-3333-4333-8333-333333333333';
 foreach candidate in array array['{"name":"Changed"}'::jsonb,'{}'::jsonb,'{"name":null}'::jsonb] loop
  begin
   update auth.users set raw_user_meta_data=candidate
    where id='33333333-3333-4333-8333-333333333333';
   raise exception 'Username change was accepted';
  exception when check_violation then null;
  end;
 end loop;
 if not exists (select 1 from auth.users where id='33333333-3333-4333-8333-333333333333'
    and raw_user_meta_data='{"name":"Original","theme":"light"}'::jsonb) then
  raise exception 'Username or unrelated metadata changed unexpectedly';
 end if;
end;
$$;
rollback;
