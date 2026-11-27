import json
from datetime import date, timedelta
from typing import Any

from sentence_transformers import SentenceTransformer

from .config import Settings
from .llm import LLMActivityGenerator
from .repository import ActivityRepository
from .schemas import Activity, AssignmentResponse, RecommendationResponse, StudentProfile


class Recommender:
    def __init__(self, settings: Settings, repository: ActivityRepository):
        self.settings = settings
        self.repository = repository
        provider = settings.llm_provider.lower().strip()
        llm_ready = provider in {"ollama", "groq"} or (provider == "openai" and bool(settings.openai_api_key))
        self.llm = LLMActivityGenerator(settings) if llm_ready else None
        self._encoder: SentenceTransformer | None = None

    @property
    def encoder(self) -> SentenceTransformer:
        if self._encoder is None:
            self._encoder = SentenceTransformer(
                self.settings.embedding_model,
                local_files_only=self.settings.embedding_local_files_only,
            )
        return self._encoder

    def recommend(
        self,
        profile: StudentProfile,
        activity_kind: str = "coding",
        prerequisite_activity_id: str | None = None,
    ) -> RecommendationResponse:
        query = (
            f"Department: {profile.department}. Skills: {', '.join(profile.skills)}. "
            f"SDGs: {profile.sdg_interests}. Level: {profile.skill_level}. "
            f"Available hours: {profile.available_hours}."
        )
        vector = self.encoder.encode(query, normalize_embeddings=True).tolist()
        if not self.llm:
            raise RuntimeError(
                "LLM generation is required for dynamic assignments. "
                "Configure Ollama or set LLM_PROVIDER=openai with OPENAI_API_KEY."
            )

        profile_data = profile.model_dump()
        context = self.repository.retrieve_rag_documents(profile_data, vector)
        if not context:
            context = self._default_rag_context(profile)

        # RAG supplies grounding knowledge only. The LLM creates a new activity
        # for this student; no pre-created activity is selected or reused.
        generated = self.llm.generate(profile, context, activity_kind)
        self._validate_generated_activity(generated, profile, activity_kind)
        queued = self.repository.create_pending_activity(
            generated.model_dump(exclude={"id", "score", "stage", "prerequisite_activity_id"}),
            profile.student_id,
            stage=activity_kind,
            prerequisite_activity_id=prerequisite_activity_id,
        )
        return RecommendationResponse(
            student_id=profile.student_id,
            activities=[Activity.model_validate(queued)],
            generated_activity_queued=True,
        )

    @staticmethod
    def _default_rag_context(profile: StudentProfile) -> list[dict[str, str]]:
        """Bootstrap grounding rules until the RAG table has documents."""
        return [
            {
                "title": "SDG task design rules",
                "content": (
                    "Create a measurable activity tied to the selected SDGs with a clear "
                    "deliverable, realistic steps, evidence requirements, and impact metric."
                ),
            },
            {
                "title": "Department adaptation rules",
                "content": (
                    f"Adapt the task to {profile.department}, skills ({', '.join(profile.skills)}), "
                    f"level ({profile.skill_level}), and {profile.available_hours} available hours."
                ),
            },
            {
                "title": "Submission rules",
                "content": (
                    "Use coding submission for software, data, AI, IoT, or programming work; "
                    "otherwise use field submission with evidence and location."
                ),
            },
        ]

    @staticmethod
    def _validate_generated_activity(activity: Activity, profile: StudentProfile, activity_kind: str) -> None:
        if not set(activity.sdgs).issubset(set(profile.sdg_interests)):
            raise RuntimeError("Generated activity contains an SDG outside the student's interests")
        if activity.hours > profile.available_hours:
            raise RuntimeError("Generated activity exceeds the student's available hours")
        if activity.department.lower() not in {profile.department.lower(), "all departments"}:
            raise RuntimeError("Generated activity department does not match the student")
        expected_type = activity_kind if activity_kind in {"coding", "field", "media"} else "field"
        if activity.submission_type != expected_type:
            raise RuntimeError(f"Generated activity must be a {expected_type} activity")
        if activity_kind == "field" and activity.hours > min(profile.available_hours, 4):
            raise RuntimeError("Field follow-up activity must fit within four hours")


class ActiveAssignmentError(RuntimeError):
    """Raised when a student requests a second task before finishing the first."""


class AssignmentAgent:
    """Guarded assignment workflow around RAG retrieval and LLM generation."""

    DEADLINE_DAYS = {"beginner": 14, "intermediate": 10, "advanced": 7}

    def __init__(self, recommender: Recommender, repository: ActivityRepository):
        self.recommender = recommender
        self.repository = repository

    def assign(self, profile: StudentProfile) -> AssignmentResponse:
        if not self.repository.acquire_assignment_lock(profile.student_id):
            raise ActiveAssignmentError("A task request is already being processed; please wait a moment")
        try:
            if self.repository.active_assignment(profile.student_id):
                raise ActiveAssignmentError("Complete the current assigned task before requesting a new task")
            prerequisite_id = self.repository.completed_primary_activity_id(profile.student_id)
            media_terms = ("video", "editing", "film", "animation", "multimedia", "premiere", "after effects")
            technical_terms = ("python", "program", "programming", "code", "software", "data", "ai", "iot", "machine learning", "deep learning", "web", "app")
            department_text = profile.department.lower()
            is_technical = any(term in department_text for term in ("computer", "information science", "artificial intelligence", "software", "data science"))
            is_technical = is_technical or any(term in skill.lower() for skill in profile.skills for term in technical_terms)
            primary_kind = "media" if any(term in skill.lower() for skill in profile.skills for term in media_terms) else ("coding" if is_technical else "field")
            activity_kind = "field" if prerequisite_id else primary_kind
            recommendation = self.recommender.recommend(profile, activity_kind, prerequisite_activity_id=prerequisite_id)
            if not recommendation.activities:
                raise RuntimeError("No suitable activity was found and generation is unavailable")
            deadline = date.today() + timedelta(days=self.DEADLINE_DAYS[profile.skill_level])
            activity = recommendation.activities[0].model_copy(update={"deadline": deadline})
            status = "approval_pending" if recommendation.generated_activity_queued else "assigned"
            message = (
                "A personalized activity is waiting for faculty approval. Complete and submit it, then request the next skill-matched field activity."
                if status == "approval_pending"
                else "A short field activity was generated from your completed primary activity and selected skills."
            )
            return AssignmentResponse(student_id=profile.student_id, activities=[activity], generated_activity_queued=recommendation.generated_activity_queued, status=status, deadline=deadline, message=message)
        finally:
            self.repository.release_assignment_lock(profile.student_id)


def build_llm_prompt(
    profile: StudentProfile,
    candidates: list[dict[str, Any]],
    activity_kind: str = "coding",
) -> str:
    """Prompt contract for an LLM adapter using structured JSON output."""
    return json.dumps(
        {
            "task": f"Generate one brand-new {activity_kind} SDG activity for this student using the retrieved context.",
            "rules": [
                "Return exactly one JSON object with these keys: title, description, sdgs, steps, difficulty, hours, why_it_fits, department, submission_type, problem_statement, teaching_goals, sdg_relation, matched_skills, matched_interests, required_tools, requirements, deliverables, submission_instructions, evaluation_criteria.",
                "Use the exact key names above. Do not use alternatives such as sdg_id, objectives, activity_name, or estimated_hours.",
                "Every detailed field must be present and specific: problem_statement, teaching_goals, sdg_relation, matched_skills, matched_interests, required_tools, requirements, deliverables, submission_instructions, and evaluation_criteria. Use arrays for list fields, not one paragraph.",
                "The description must explain the complete task, expected student action, and intended sustainability outcome in enough detail for the student to begin work.",
                "Keep SDGs within the student's selected SDG interests.",
                "Adapt examples, tools, and deliverables to the department and skill level.",
                "Set submission_type to coding for software, data, AI, IoT, or programming work; otherwise set it to field.",
                "Do not copy or reference a pre-created activity. Do not include an id.",
                "For coding, create a practical software, data, AI, IoT, or programming activity with a coding submission.",
                "For media, create a practical SDG-related video, animation, or multimedia editing activity with a media submission.",
                "For field, create a simple hands-on activity that can be completed in no more than four hours with a field submission.",
                "For a follow-up field activity, connect the hands-on work to at least one of the student's skills and make the deliverable measurable; do not generate another coding task.",
            ],
            "student": profile.model_dump(),
            "rag_context": candidates,
        }
    )
