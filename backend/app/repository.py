from typing import Any
from uuid import UUID

from supabase import Client, create_client

from .config import Settings


class ActivityRepository:
    """Supabase data access. SQL filtering and vector ranking happen in Postgres RPC."""

    def __init__(self, settings: Settings):
        if not settings.supabase_url or not settings.supabase_service_role_key:
            raise RuntimeError("SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are required")
        self.client: Client = create_client(
            settings.supabase_url, settings.supabase_service_role_key
        )

    def match_activities(
        self, profile: dict[str, Any], embedding: list[float], limit: int
    ) -> list[dict[str, Any]]:
        result = self.client.rpc(
            "match_activities",
            {
                "query_embedding": embedding,
                "wanted_sdgs": profile["sdg_interests"],
                "wanted_department": profile["department"],
                "wanted_difficulty": profile["skill_level"],
                "max_hours": profile["available_hours"],
                "result_limit": limit,
            },
        ).execute()
        return result.data or []

    def retrieve_rag_documents(
        self, profile: dict[str, Any], embedding: list[float], limit: int = 6
    ) -> list[dict[str, Any]]:
        """Retrieve grounding knowledge, never an activity assignment."""
        result = self.client.rpc(
            "match_rag_documents",
            {
                "query_embedding": embedding,
                "wanted_sdgs": profile["sdg_interests"],
                "wanted_department": profile["department"],
                "result_limit": limit,
            },
        ).execute()
        return result.data or []

    def create_pending_activity(
        self,
        activity: dict[str, Any],
        student_id: str,
        stage: str = "single",
        prerequisite_activity_id: str | None = None,
    ) -> dict[str, Any]:
        payload = {
            **activity,
            "source": "ai_generated",
            "approval_status": "pending",
            "requested_by": student_id,
            "stage": stage,
            "prerequisite_activity_id": prerequisite_activity_id,
        }
        result = self.client.table("activities").insert(payload).execute()
        return result.data[0]

    def list_pending_activities(self, limit: int = 100) -> list[dict[str, Any]]:
        result = (
            self.client.table("activities")
            .select("*")
            .eq("approval_status", "pending")
            .order("created_at", desc=True)
            .limit(limit)
            .execute()
        )
        rows = result.data or []
        if not rows:
            return []
        profiles = (
            self.client.table("profiles")
            .select("id,name,usn,department")
            .eq("role", "student")
            .execute()
        ).data or []
        profile_by_id = {profile["id"]: profile for profile in profiles}
        result = []
        for row in rows:
            profile = profile_by_id.get(row.get("requested_by"))
            if profile:
                result.append({
                    **row,
                    "requested_by_name": profile.get("name"),
                    "requested_by_usn": profile.get("usn"),
                    "requested_by_department": profile.get("department"),
                })
        return result

    def list_student_activities(self, student_id: str, limit: int = 100) -> list[dict[str, Any]]:
        profile = (
            self.client.table("profiles")
            .select("id")
            .eq("id", student_id)
            .eq("role", "student")
            .limit(1)
            .execute()
        ).data or []
        if not profile:
            return []
        result = (
            self.client.table("activities")
            .select("*")
            .eq("requested_by", student_id)
            .in_("approval_status", ["pending", "approved", "rejected"])
            .order("created_at", desc=True)
            .limit(limit)
            .execute()
        )
        rows = result.data or []
        if not rows:
            return []

        # A field-stage activity is released only after the prerequisite
        # coding activity has an approved submission.
        prerequisite_ids = {
            row.get("prerequisite_activity_id")
            for row in rows
            if row.get("stage") == "field" and row.get("prerequisite_activity_id")
        }
        if not prerequisite_ids:
            return rows
        approved = (
            self.client.table("submissions")
            .select("activity_id")
            .eq("student_id", student_id)
            .eq("submission_status", "approved")
            .in_("activity_id", list(prerequisite_ids))
            .execute()
        ).data or []
        approved_ids = {row.get("activity_id") for row in approved}
        return [
            row for row in rows
            if row.get("stage") != "field"
            or row.get("prerequisite_activity_id") in approved_ids
        ]

    def list_students_by_department(self, department: str) -> list[dict[str, Any]]:
        department = " ".join(department.strip().split())
        profiles = (
            self.client.table("profiles")
            .select("id,name,usn,department,email,points,tasks_completed_count,ongoing_tasks_count,avatar,skills,interests")
            .eq("role", "student")
            .ilike("department", department)
            .order("name")
            .execute()
        ).data or []
        if not profiles:
            return []

        student_ids = [profile["id"] for profile in profiles]
        activities = (
            self.client.table("activities")
            .select("requested_by,approval_status")
            .in_("requested_by", student_ids)
            .execute()
        ).data or []
        submissions = (
            self.client.table("submissions")
            .select("student_id,submission_status")
            .in_("student_id", student_ids)
            .execute()
        ).data or []
        ongoing = (
            self.client.table("ongoing_tasks")
            .select("student_id,status")
            .in_("student_id", student_ids)
            .execute()
        ).data or []

        activity_statuses: dict[str, set[str]] = {}
        for activity in activities:
            activity_statuses.setdefault(activity["requested_by"], set()).add(activity["approval_status"])
        submission_statuses: dict[str, set[str]] = {}
        for submission in submissions:
            submission_statuses.setdefault(submission["student_id"], set()).add(submission["submission_status"])
        ongoing_statuses: dict[str, set[str]] = {}
        for task in ongoing:
            ongoing_statuses.setdefault(task["student_id"], set()).add(task["status"])

        result = []
        for profile in profiles:
            student_id = profile["id"]
            statuses = activity_statuses.get(student_id, set())
            active_work = ongoing_statuses.get(student_id, set()) - {"completed"}
            statuses_for_student = submission_statuses.get(student_id, set())
            if "approved" in statuses_for_student or (profile.get("tasks_completed_count") or 0) > 0:
                workflow_status = "completed"
            elif "pending" in statuses or "approved" in statuses:
                # A generated or faculty-approved task remains pending until
                # the student's submission receives marks and is approved.
                workflow_status = "pending"
            elif active_work:
                workflow_status = "in_progress"
            else:
                workflow_status = "not_started"
            result.append({**profile, "workflow_status": workflow_status})
        return result

    def add_feedback(self, feedback: dict[str, Any]) -> None:
        self.client.table("activity_feedback").insert(feedback).execute()

    def list_pending_submissions(self, limit: int = 100) -> list[dict[str, Any]]:
        """Return submission evidence for the faculty review queue."""
        result = (
            self.client.table("submissions")
            .select("*, profiles(name,usn,department), activities(title,submission_type,sdgs)")
            .order("submitted_at", desc=True)
            .limit(limit)
            .execute()
        )
        return result.data or []

    def list_student_submissions(self, student_id: str, limit: int = 100) -> list[dict[str, Any]]:
        result = (
            self.client.table("submissions")
            .select("*")
            .eq("student_id", student_id)
            .order("submitted_at", desc=True)
            .limit(limit)
            .execute()
        )
        return result.data or []

    def review_submission(self, submission_id: str, decision: str, faculty_feedback: str, points_awarded: int) -> dict[str, Any]:
        result = self.client.rpc(
            "review_submission_and_award",
            {
                "p_submission_id": submission_id,
                "p_decision": decision,
                "p_feedback": faculty_feedback,
                "p_points": points_awarded,
            },
        ).execute()
        if not result.data:
            raise ValueError("Submission was not found")
        return result.data if isinstance(result.data, dict) else result.data[0]

    def get_activity(self, activity_id: str) -> dict[str, Any] | None:
        result = self.client.table("activities").select("*").eq("id", activity_id).limit(1).execute()
        return result.data[0] if result.data else None

    def active_assignment(self, student_id: str) -> dict[str, Any] | None:
        """Return the student's current workflow record, if it exists."""
        try:
            UUID(student_id)
        except ValueError:
            # Demo/local-storage users are not Supabase Auth users.
            return None
        result = (
            self.client.table("ongoing_tasks")
            .select("id, activity_id, status, deadline")
            .eq("student_id", student_id)
            .in_("status", ["assigned", "enrolled", "in-progress", "submitted", "needs_review"])
            .limit(1)
            .execute()
        )
        rows = result.data or []
        if not rows:
            return None
        approved = (
            self.client.table("submissions")
            .select("activity_id")
            .eq("student_id", student_id)
            .in_("activity_id", [row["activity_id"] for row in rows])
            .eq("submission_status", "approved")
            .execute()
        ).data or []
        approved_ids = {row.get("activity_id") for row in approved}
        active_row = next((row for row in rows if row["activity_id"] not in approved_ids), None)
        if active_row:
            return active_row

        # AI-generated activities may exist before the student enrolls them in
        # ongoing_tasks. Treat pending/approved activities without an approved
        # submission as active too, so concurrent or repeated requests cannot
        # create another task from a stale frontend.
        activities = (
            self.client.table("activities")
            .select("id,approval_status,created_at")
            .eq("requested_by", student_id)
            .in_("approval_status", ["pending", "approved"])
            .order("created_at", desc=True)
            .limit(20)
            .execute()
        ).data or []
        if not activities:
            return None
        activity_ids = [row["id"] for row in activities]
        approved_submissions = (
            self.client.table("submissions")
            .select("activity_id")
            .eq("student_id", student_id)
            .eq("submission_status", "approved")
            .in_("activity_id", activity_ids)
            .execute()
        ).data or []
        completed_ids = {row.get("activity_id") for row in approved_submissions}
        return next((row for row in activities if row["id"] not in completed_ids), None)

    def completed_primary_activity_id(self, student_id: str) -> str | None:
        """Return the latest coding or media task with faculty-approved marks."""
        submitted = (
            self.client.table("submissions")
            .select("activity_id,submitted_at")
            .eq("student_id", student_id)
            .eq("submission_status", "approved")
            .order("submitted_at", desc=True)
            .limit(20)
            .execute()
        ).data or []
        if not submitted:
            return None
        activity_ids = [row["activity_id"] for row in submitted]
        coding = (
            self.client.table("activities")
            .select("id")
            .in_("id", activity_ids)
            .in_("submission_type", ["coding", "media"])
            .limit(1)
            .execute()
        ).data or []
        return coding[0]["id"] if coding else None

    def acquire_assignment_lock(self, student_id: str) -> bool:
        result = self.client.rpc("acquire_assignment_lock", {"p_student_id": student_id}).execute()
        return bool(result.data)

    def release_assignment_lock(self, student_id: str) -> None:
        self.client.rpc("release_assignment_lock", {"p_student_id": student_id}).execute()

    def list_leaderboard(self, limit: int = 100) -> list[dict[str, Any]]:
        result = (
            self.client.table("profiles")
            .select("id,name,usn,department,points,tasks_completed_count,avatar,badges")
            .eq("role", "student")
            .order("points", desc=True)
            .order("tasks_completed_count", desc=True)
            .order("name")
            .limit(limit)
            .execute()
        )
        return result.data or []

    def approve_activity(self, activity_id: str, approved: bool, note: str | None) -> None:
        status = "approved" if approved else "rejected"
        self.client.table("activities").update(
            {"approval_status": status, "reviewer_note": note}
        ).eq("id", activity_id).execute()

    def update_activity(self, activity_id: str, changes: dict[str, Any]) -> dict[str, Any]:
        payload = {key: value for key, value in changes.items() if value is not None}
        if not payload:
            raise ValueError("At least one activity field is required")
        result = self.client.table("activities").update(payload).eq("id", activity_id).execute()
        if not result.data:
            raise ValueError("Activity was not found")
        return result.data[0]
