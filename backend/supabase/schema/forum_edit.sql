-- Existing projects: run after forum.sql. Preserves collection snapshots and discussion history.
begin;
create or replace function public.cravelog_forum_edit(p_post_id uuid,p_title text,p_body text)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare uid uuid:=auth.uid(); pid uuid;
begin
 if uid is null then raise insufficient_privilege; end if;
 if p_title is null or length(btrim(p_title)) not between 3 and 160
  or p_body is null or length(p_body)>5000 then
  raise exception using errcode='CL409',message='Invalid post details.';
 end if;
 update public.forum_posts set title=btrim(p_title),body=btrim(p_body)
  where id=p_post_id and owner_id=uid and deleted_at is null returning id into pid;
 if not found then raise exception using errcode='CL404',message='Post not found.'; end if;
 return public.cravelog_forum_post(pid);
end;
$$;
revoke all on function public.cravelog_forum_edit(uuid,text,text) from public,anon;
grant execute on function public.cravelog_forum_edit(uuid,text,text) to authenticated;
commit;
