-- Allow deleting a demo/auth user together with their generated activities.
-- Run this once in Supabase SQL Editor before deleting the accounts.
-- This intentionally removes that user's activities and dependent demo records.

alter table public.activities
  drop constraint if exists activities_requested_by_fkey;

alter table public.activities
  add constraint activities_requested_by_fkey
  foreign key (requested_by)
  references auth.users(id)
  on delete cascade;
