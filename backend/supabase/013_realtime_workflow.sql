-- Enable live dashboard updates for the exhibition.
-- Run after 011_realtime_profile_presence.sql.
do $$
declare
  table_name text;
begin
  foreach table_name in array array['activities', 'submissions', 'ongoing_tasks', 'notifications'] loop
    execute format('alter table public.%I replica identity full', table_name);
    begin
      execute format('alter publication supabase_realtime add table public.%I', table_name);
    exception when duplicate_object then null;
    end;
  end loop;
end;
$$;
