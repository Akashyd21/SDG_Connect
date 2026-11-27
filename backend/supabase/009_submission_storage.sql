-- Private Supabase Storage bucket for uploaded evidence and media source files.
-- Run after 008_verification_evidence.sql.

insert into storage.buckets (id, name, public)
values ('submission-evidence', 'submission-evidence', false)
on conflict (id) do nothing;

create policy "students upload own submission evidence"
on storage.objects for insert to authenticated
with check (
  bucket_id = 'submission-evidence'
  and (storage.foldername(name))[1] = (select auth.uid()::text)
);

create policy "students and faculty read submission evidence"
on storage.objects for select to authenticated
using (
  bucket_id = 'submission-evidence'
  and (
    (storage.foldername(name))[1] = (select auth.uid()::text)
    or exists (
      select 1 from public.profiles
      where profiles.id = auth.uid() and profiles.role = 'faculty'
    )
  )
);
