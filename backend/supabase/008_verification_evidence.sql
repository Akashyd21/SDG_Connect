-- Evidence and verification metadata for coding, media, and field submissions.
-- Run after migrations 001-007.

alter table public.activities
  drop constraint if exists activities_submission_type_check;

alter table public.activities
  add constraint activities_submission_type_check
  check (submission_type in ('coding', 'field', 'media'));

alter table public.submissions
  add column if not exists commit_sha text;
alter table public.submissions
  add column if not exists source_file_url text;
alter table public.submissions
  add column if not exists video_file_url text;
alter table public.submissions
  add column if not exists source_file_name text;
alter table public.submissions
  add column if not exists raw_asset_hash text;
alter table public.submissions
  add column if not exists capture_challenge text;
alter table public.submissions
  add column if not exists captured_at timestamptz;
alter table public.submissions
  add column if not exists verification_status text not null default 'needs_review'
    check (verification_status in ('pending', 'passed', 'needs_review', 'rejected'));
alter table public.submissions
  add column if not exists automated_checks jsonb not null default '{}'::jsonb;

