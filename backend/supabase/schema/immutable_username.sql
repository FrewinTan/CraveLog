-- Existing projects: run once in Supabase SQL Editor.
-- Preserve current usernames while allowing password, session and other metadata updates.
begin;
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
