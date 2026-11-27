-- Sequential AI activity workflow.
-- Run after migrations 001-006.

alter table public.activities
  add column if not exists stage text not null default 'single'
    check (stage in ('single', 'coding', 'field'));

alter table public.activities
  add column if not exists prerequisite_activity_id uuid
    references public.activities(id) on delete set null;

create index if not exists activities_prerequisite_idx
  on public.activities(prerequisite_activity_id);
