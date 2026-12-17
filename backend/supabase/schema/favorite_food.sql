-- Existing projects: run in SQL Editor after schema.sql. No table/data migration needed.
begin;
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
commit;
