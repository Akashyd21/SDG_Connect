-- Exhibition-critical fix: award points exactly once and update leaderboard data.
-- Run after 010_submission_feedback.sql and before deployment.

create or replace function public.review_submission_and_award(
  p_submission_id uuid,
  p_decision text,
  p_feedback text,
  p_points integer
)
returns jsonb
language plpgsql
security definer
set search_path = public
as $$
declare
  old_row public.submissions%rowtype;
  new_status text;
  safe_points integer;
  point_delta integer;
begin
  if p_decision not in ('approve', 'request_changes') then
    raise exception 'Invalid review decision';
  end if;

  select * into old_row
  from public.submissions
  where id = p_submission_id
  for update;

  if not found then
    raise exception 'Submission was not found';
  end if;

  new_status := case when p_decision = 'approve' then 'approved' else 'needs_changes' end;
  safe_points := case when new_status = 'approved' then greatest(0, least(coalesce(p_points, 0), 100)) else 0 end;
  point_delta := safe_points - case when old_row.submission_status = 'approved' then coalesce(old_row.points_awarded, 0) else 0 end;

  update public.submissions
  set submission_status = new_status,
      faculty_feedback = coalesce(p_feedback, ''),
      points_awarded = safe_points
  where id = p_submission_id;

  update public.profiles
  set points = greatest(0, coalesce(points, 0) + point_delta),
      tasks_completed_count = greatest(0, coalesce(tasks_completed_count, 0)
        + case when new_status = 'approved' and old_row.submission_status <> 'approved' then 1
               when new_status <> 'approved' and old_row.submission_status = 'approved' then -1
               else 0 end),
      updated_at = now()
  where id = old_row.student_id;

  update public.ongoing_tasks
  set status = case when new_status = 'approved' then 'completed' else 'needs_review' end
  where student_id = old_row.student_id and activity_id = old_row.activity_id;

  return (select to_jsonb(s) from public.submissions s where s.id = p_submission_id);
end;
$$;

revoke all on function public.review_submission_and_award(uuid, text, text, integer) from public;
grant execute on function public.review_submission_and_award(uuid, text, text, integer) to service_role;
