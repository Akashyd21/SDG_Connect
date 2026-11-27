-- Broadcast profile deletion/update events to already-open dashboards.
-- Run this migration once in the Supabase SQL Editor before deployment.
alter table public.profiles replica identity full;

do $$
begin
  alter publication supabase_realtime add table public.profiles;
exception
  when duplicate_object then null;
end;
$$;
