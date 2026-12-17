-- Saved food editing, append-only review snapshots, and account isolation.
begin;
insert into auth.users(id) values ('11111111-1111-4111-8111-111111111111'), ('22222222-2222-4222-8222-222222222222');
set local role authenticated;
select set_config('request.jwt.claim.sub', '11111111-1111-4111-8111-111111111111', true);
do $$
declare sid uuid; fid uuid; result jsonb;
begin
  sid := (public.cravelog_begin('https://www.instagram.com/p/editfood/')->'submission'->>'id')::uuid;
  perform public.cravelog_ready(sid, 'Original caption', 'html', 'hash', 'public_page_json', 'v1',
    '[{"id":"c1","restaurant":"Original","dishes":[],"evidence":{"restaurant":"original evidence"}}]');
  perform public.cravelog_confirm(sid, '[{"id":"c1","restaurant":"Reviewed","dishes":[]}]');
  select id into fid from public.foods where submission_id = sid;
  perform set_config('test.edit_food_id', fid::text, true);
  result := public.cravelog_edit_food(fid, '{"id":"c1","restaurant":"Updated","location":"Singapore","cuisine":"Cafe","dishes":[{"name":"Tea","price":"4.50","currency":"SGD","evidence":""}],"evidence":{"restaurant":"forged"}}');
  assert result->>'id' = fid::text;
  assert result->>'restaurant' = 'Updated';
  assert result->'evidence'->>'restaurant' = 'original evidence';
  assert result->>'source_url' = 'https://www.instagram.com/p/editfood/';
  assert (select count(*) from public.reviews) = 2;
  assert exists(select 1 from public.reviews where extracted->0->>'restaurant' = 'Reviewed' and confirmed->0->>'restaurant' = 'Updated');
  assert (select candidates->0->>'restaurant' from public.extracted_data where submission_id = sid) = 'Original';
  -- Sending the same saved details twice does not duplicate history.
  perform public.cravelog_edit_food(fid, result || '{"id":"c1"}');
  assert (select count(*) from public.reviews) = 2;
  perform public.cravelog_edit_food(fid, result || '{"id":"c1","restaurant":"Updated again"}');
  assert (select count(*) from public.reviews) = 3;
  begin
    perform public.cravelog_edit_food(fid, '{"id":"other","restaurant":"Bad","dishes":[]}');
    raise exception 'Candidate ID was changed';
  exception when sqlstate 'CL409' then null; end;
end $$;
select set_config('request.jwt.claim.sub', '22222222-2222-4222-8222-222222222222', true);
do $$ begin
  begin
    perform public.cravelog_edit_food(current_setting('test.edit_food_id')::uuid, '{"id":"c1","restaurant":"Stolen","dishes":[]}');
    raise exception 'Other account edited food';
  exception when sqlstate 'CL404' then null; end;
end $$;
set local role anon;
do $$ begin
  begin
    perform public.cravelog_edit_food(current_setting('test.edit_food_id')::uuid, '{}');
    raise exception 'Anonymous edit succeeded';
  exception when insufficient_privilege then null; end;
end $$;
rollback;
