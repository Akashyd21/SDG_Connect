-- Persist faculty feedback so students can see request-for-changes notes.
-- Run after 009_submission_storage.sql.

alter table public.submissions
  add column if not exists faculty_feedback text;
