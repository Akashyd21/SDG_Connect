-- Allow media-skilled students to receive the media-first workflow.
-- Run after 013_realtime_workflow.sql.
alter table public.activities
  drop constraint if exists activities_stage_check;

alter table public.activities
  add constraint activities_stage_check
  check (stage in ('single', 'coding', 'field', 'media'));
