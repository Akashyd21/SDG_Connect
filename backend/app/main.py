from functools import lru_cache

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.middleware.cors import CORSMiddleware
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from .config import Settings, get_settings
from .repository import ActivityRepository
from .alignment import evaluate_alignment
from .schemas import (
    ActivityEditRequest, ApprovalRequest, AssignmentResponse, AuthLoginRequest, AuthResponse,
    AuthSignupRequest, ChatRequest, ChatResponse, FeedbackRequest,
    RecommendationResponse, StudentProfile, SubmissionAlignmentRequest, SubmissionReviewRequest,
)
from .llm import LLMActivityGenerator
from .services import ActiveAssignmentError, AssignmentAgent, Recommender
from supabase import Client, create_client

limiter = Limiter(key_func=get_remote_address)
app = FastAPI(title="SDG Campus Recommendation API", version="1.0.0")
configured_origins = [
    origin.strip().rstrip("/")
    for origin in get_settings().frontend_origin.split(",")
    if origin.strip()
]
allowed_origins = sorted(set(configured_origins + [
    "http://localhost:5500",
    "http://127.0.0.1:5500",
]))
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH"],
    allow_headers=["Authorization", "Content-Type"],
)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
bearer = HTTPBearer(auto_error=False)


@lru_cache
def get_repository() -> ActivityRepository:
    return ActivityRepository(get_settings())


@lru_cache
def get_recommender() -> Recommender:
    settings = get_settings()
    return Recommender(settings, get_repository())


@lru_cache
def get_llm() -> LLMActivityGenerator:
    return LLMActivityGenerator(get_settings())


@lru_cache
def get_assignment_agent() -> AssignmentAgent:
    return AssignmentAgent(get_recommender(), get_repository())


@lru_cache
def get_auth_client() -> Client:
    settings = get_settings()
    if not settings.supabase_url or not settings.supabase_publishable_key:
        raise RuntimeError("SUPABASE_URL and SUPABASE_PUBLISHABLE_KEY are required")
    return create_client(settings.supabase_url, settings.supabase_publishable_key)


def current_profile(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
) -> dict[str, object]:
    """Verify the Supabase access token before touching private platform data."""
    if not credentials:
        raise HTTPException(status_code=401, detail="Authentication required")
    try:
        # Validate the bearer token with the server-side Supabase client. The
        # publishable client is also used by signup/login, but its cached auth
        # state can race with concurrent dashboard requests.
        auth_user = get_repository().client.auth.get_user(credentials.credentials)
        user = getattr(auth_user, "user", None)
        user_id = getattr(user, "id", None)
        if not user_id:
            raise HTTPException(status_code=401, detail="Invalid or expired session")
        # get_user validates the bearer token, but the publishable-key client
        # does not automatically attach that token to this separate table
        # request. Use the server-side repository only for the profile lookup
        # after validation, avoiding a false 401 caused by RLS.
        result = get_repository().client.table("profiles").select("*").eq("id", user_id).single().execute()
        if not result.data:
            raise HTTPException(status_code=403, detail="Profile is not available")
        return result.data
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired session") from exc


def faculty_profile(profile: dict[str, object] = Depends(current_profile)) -> dict[str, object]:
    if profile.get("role") != "faculty":
        raise HTTPException(status_code=403, detail="Faculty access required")
    return profile


def _auth_response(auth_data, role: str) -> AuthResponse:
    session = auth_data.session
    if not session or not auth_data.user:
        raise HTTPException(status_code=409, detail="Account created. Confirm your email before signing in.")
    client = get_auth_client()
    profile = client.table("profiles").select("*").eq("id", auth_data.user.id).eq("role", role).single().execute()
    if not profile.data:
        raise HTTPException(status_code=500, detail="Authentication succeeded but the user profile is missing")
    return AuthResponse(
        access_token=session.access_token,
        refresh_token=session.refresh_token,
        expires_in=session.expires_in,
        user=profile.data,
    )


@app.post("/auth/signup", response_model=AuthResponse)
@limiter.limit("10/minute")
def auth_signup(request: Request, payload: AuthSignupRequest) -> AuthResponse:
    try:
        client = get_auth_client()
        metadata = payload.model_dump(exclude={"password", "email"})
        auth_data = client.auth.sign_up({
            "email": str(payload.email),
            "password": payload.password,
            "options": {"data": metadata},
        })
        return _auth_response(auth_data, payload.role)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/auth/login", response_model=AuthResponse)
@limiter.limit("20/minute")
def auth_login(request: Request, payload: AuthLoginRequest) -> AuthResponse:
    try:
        client = get_auth_client()
        identifier = payload.identifier.strip()
        email = identifier
        if payload.role == "student" and "@" not in identifier:
            lookup = client.rpc("lookup_student_email", {"input_usn": identifier.upper()}).execute()
            email = lookup.data or ""
        if not email:
            raise HTTPException(status_code=401, detail="Student account not found")
        auth_data = client.auth.sign_in_with_password({"email": email, "password": payload.password})
        return _auth_response(auth_data, payload.role)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=401, detail="Invalid credentials") from exc


@app.get("/health")
def health() -> dict[str, str]:
    settings = get_settings()
    provider = settings.llm_provider.lower().strip()
    return {
        "status": "ok",
        "llm_provider": provider,
        "llm_model": settings.ollama_model if provider == "ollama" else settings.llm_model,
    }


@app.get("/health/config")
def health_config() -> dict[str, object]:
    """Safe integration diagnostics; never returns secrets."""
    settings = get_settings()
    provider = settings.llm_provider.lower().strip()
    return {
        "status": "ok",
        "frontend_origins": allowed_origins,
        "supabase_configured": bool(settings.supabase_url and settings.supabase_service_role_key),
        "llm_provider": provider,
        "llm_model": settings.ollama_model if provider == "ollama" else settings.llm_model,
        "ollama_cloud_key_configured": bool(settings.ollama_api_key),
        "embedding_model": settings.embedding_model,
        "embedding_dimensions": settings.embedding_dimensions,
    }


@app.post("/recommendations", response_model=RecommendationResponse)
@limiter.limit(get_settings().rate_limit)
def recommendations(
    request: Request,
    profile: StudentProfile,
    user: dict[str, object] = Depends(current_profile),
    recommender: Recommender = Depends(get_recommender),
) -> RecommendationResponse:
    if str(profile.student_id) != str(user["id"]):
        raise HTTPException(status_code=403, detail="You can only request recommendations for your own account")
    try:
        return recommender.recommend(profile)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/agent/assign", response_model=AssignmentResponse)
@limiter.limit(get_settings().rate_limit)
def assign_activity(
    request: Request,
    profile: StudentProfile,
    user: dict[str, object] = Depends(current_profile),
    agent: AssignmentAgent = Depends(get_assignment_agent),
) -> AssignmentResponse:
    if str(profile.student_id) != str(user["id"]):
        raise HTTPException(status_code=403, detail="You can only request tasks for your own account")
    try:
        return agent.assign(profile)
    except ActiveAssignmentError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/chat", response_model=ChatResponse)
@limiter.limit(get_settings().rate_limit)
def chat(
    request: Request,
    payload: ChatRequest,
    user: dict[str, object] = Depends(current_profile),
    llm: LLMActivityGenerator = Depends(get_llm),
) -> ChatResponse:
    try:
        return llm.chat(payload)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Chat service unavailable: {exc}") from exc


@app.post("/feedback", status_code=204)
@limiter.limit(get_settings().rate_limit)
def feedback(
    request: Request,
    payload: FeedbackRequest,
    user: dict[str, object] = Depends(current_profile),
    repository: ActivityRepository = Depends(get_repository),
) -> None:
    if str(payload.student_id) != str(user["id"]):
        raise HTTPException(status_code=403, detail="You can only submit feedback for your own account")
    repository.add_feedback(payload.model_dump())


@app.patch("/admin/activities/{activity_id}/approval", status_code=204)
def approve_activity(
    activity_id: str,
    payload: ApprovalRequest,
    faculty: dict[str, object] = Depends(faculty_profile),
    repository: ActivityRepository = Depends(get_repository),
) -> None:
    if not payload.reviewer_note or len(payload.reviewer_note.strip()) < 10:
        raise HTTPException(status_code=422, detail="Faculty review note is required before approval")
    repository.approve_activity(activity_id, payload.approved, payload.reviewer_note)


@app.patch("/admin/activities/{activity_id}")
def edit_activity(
    activity_id: str,
    payload: ActivityEditRequest,
    faculty: dict[str, object] = Depends(faculty_profile),
    repository: ActivityRepository = Depends(get_repository),
) -> dict[str, object]:
    """Update the activity brief before or during faculty review."""
    try:
        return repository.update_activity(activity_id, payload.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/admin/activities/pending")
def pending_activities(
    faculty: dict[str, object] = Depends(faculty_profile),
    repository: ActivityRepository = Depends(get_repository),
) -> list[dict[str, object]]:
    """Return AI-generated activities waiting for faculty review.

    This prototype endpoint is intentionally read-only. Production deployment
    should add faculty JWT/role verification before exposing admin routes.
    """
    return repository.list_pending_activities()


@app.get("/activities/student/{student_id}")
def student_activities(
    student_id: str,
    user: dict[str, object] = Depends(current_profile),
    repository: ActivityRepository = Depends(get_repository),
) -> list[dict[str, object]]:
    if user.get("role") != "faculty" and str(student_id) != str(user["id"]):
        raise HTTPException(status_code=403, detail="You can only view your own activities")
    return repository.list_student_activities(student_id)


@app.get("/admin/submissions/pending")
def pending_submissions(
    faculty: dict[str, object] = Depends(faculty_profile),
    repository: ActivityRepository = Depends(get_repository),
) -> list[dict[str, object]]:
    """Return evidence bundles for the faculty review dashboard."""
    return repository.list_pending_submissions()


@app.post("/submissions/alignment")
def submission_alignment(
    payload: SubmissionAlignmentRequest,
    user: dict[str, object] = Depends(current_profile),
    repository: ActivityRepository = Depends(get_repository),
) -> dict[str, object]:
    activity = repository.get_activity(payload.activity_id)
    if not activity:
        raise HTTPException(status_code=404, detail="Assigned activity was not found")
    return evaluate_alignment(activity, payload.model_dump())


@app.get("/submissions/student/{student_id}")
def student_submissions(
    student_id: str,
    user: dict[str, object] = Depends(current_profile),
    repository: ActivityRepository = Depends(get_repository),
) -> list[dict[str, object]]:
    if user.get("role") != "faculty" and str(student_id) != str(user["id"]):
        raise HTTPException(status_code=403, detail="You can only view your own submissions")
    return repository.list_student_submissions(student_id)


@app.patch("/admin/submissions/{submission_id}/review")
def review_submission(
    submission_id: str,
    payload: SubmissionReviewRequest,
    faculty: dict[str, object] = Depends(faculty_profile),
    repository: ActivityRepository = Depends(get_repository),
) -> dict[str, object]:
    """Persist a faculty decision with the service-role repository client."""
    try:
        return repository.review_submission(
            submission_id,
            payload.decision,
            payload.faculty_feedback,
            payload.points_awarded,
        )
    except ValueError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@app.get("/admin/students")
def students_by_department(
    department: str,
    faculty: dict[str, object] = Depends(faculty_profile),
    repository: ActivityRepository = Depends(get_repository),
) -> list[dict[str, object]]:
    if str(faculty.get("department", "")).strip().lower() != str(department).strip().lower():
        raise HTTPException(status_code=403, detail="You can only view your department")
    return repository.list_students_by_department(department)


@app.get("/leaderboard")
def leaderboard(
    _user: dict[str, object] = Depends(current_profile),
    repository: ActivityRepository = Depends(get_repository),
) -> list[dict[str, object]]:
    """Return the authoritative student ranking from Supabase."""
    return repository.list_leaderboard()
