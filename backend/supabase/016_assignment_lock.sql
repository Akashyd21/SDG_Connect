-- Prevent two simultaneous assignment requests from generating duplicate tasks.
-- Locks expire after two minutes so a crashed request cannot block a student forever.
create table if not exists public.assignment_locks (
  student_id uuid primary key references public.profiles(id) on delete cascade,
  locked_until timestamptz not null
);

create or replace function public.acquire_assignment_lock(p_student_id uuid)
returns boolean
language plpgsql
security definer
set search_path = public
as $$
declare
  acquired boolean := false;
begin
  insert into public.assignment_locks(student_id, locked_until)
  values (p_student_id, now() + interval '2 minutes')
  on conflict (student_id) do update
    set locked_until = excluded.locked_until
    where public.assignment_locks.locked_until < now()
  returning true into acquired;
  return coalesce(acquired, false);
end;
$$;

create or replace function public.release_assignment_lock(p_student_id uuid)
returns void
language sql
security definer
set search_path = public
as $$
  delete from public.assignment_locks where student_id = p_student_id;
$$;

revoke all on function public.acquire_assignment_lock(uuid) from public;
revoke all on function public.release_assignment_lock(uuid) from public;
grant execute on function public.acquire_assignment_lock(uuid) to service_role;
grant execute on function public.release_assignment_lock(uuid) to service_role;
