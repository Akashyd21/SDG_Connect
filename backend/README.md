# SDG recommendation backend

This service adds the guarded assignment-agent layer to the existing frontend.

Run these migrations in order: `supabase/001_activity_recommendations.sql`,
`supabase/002_frontend_platform.sql`, `supabase/003_assignment_agent.sql`, then
`supabase/004_dynamic_rag_generation.sql`. The fourth migration creates the
knowledge-only RAG table and retrieval RPC. It does not create activity tasks.
If Supabase signup reports `Database error saving new user`, also run
`supabase/005_auth_profile_trigger_fix.sql`.

## Run

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
uvicorn app.main:app --reload
```

For Railway, use the included `Procfile` and configure the service variables
from `.env.example`. Set `FRONTEND_ORIGIN` to the deployed Vercel URL (plus any
local development URLs). For the static frontend on Vercel, set
`window.SDG_API_BASE_URL` to the Railway public API URL before loading
`js/supabase-config.js`, or replace its local default during deployment.

After the existing migrations, run `supabase/006_priority_alignment.sql` once.
It adds profile availability fields, detailed activity fields, and the new
submission status without deleting the legacy columns needed by older records.
Finally, run `supabase/007_sequential_activity_workflow.sql` to enable the
coding-then-field activity sequence.
Run `supabase/008_verification_evidence.sql` to enable media submissions and
verification metadata for faculty review.
Run `supabase/009_submission_storage.sql` to create the private Supabase
Storage bucket used for uploaded evidence and editable media project files.
Run `supabase/010_submission_feedback.sql` to persist faculty feedback for
students.
Run `supabase/011_realtime_profile_presence.sql`, `supabase/012_secure_review_points.sql`,
and `supabase/013_realtime_workflow.sql` for profile monitoring, secure faculty
review/leaderboard updates, and live activity/submission dashboard updates.
Run `supabase/014_media_stage.sql` when using the media-first workflow.
Students with video or multimedia skills receive a media-production first
stage; programming students receive a coding first stage.

The backend supports both local Ollama and Ollama Cloud. For local Ollama, use
`http://127.0.0.1:11434/v1` and leave `OLLAMA_API_KEY` empty. For Ollama Cloud,
use `https://ollama.com/v1`, set `OLLAMA_API_KEY`, and choose a cloud model such
as `gemma4:31b-cloud`. Keep the key in the backend `.env` file only. The backend
calls Ollama's OpenAI-compatible endpoint and validates every generated activity
against the Pydantic `Activity` schema before saving it.

For local mode, separately run `ollama pull qwen3:14b` and `ollama serve`.
For Cloud mode, no local model download or Ollama server is required.

## Production deployment checklist

Set `FRONTEND_ORIGIN` to the exact deployed Vercel URL and set the frontend
`window.SDG_API_BASE_URL` to the public backend URL. Keep
`SUPABASE_SERVICE_ROLE_KEY`, `OLLAMA_API_KEY`, `GROQ_API_KEY`, and any LLM keys
only in the backend environment. The browser sends only the signed-in user's
short-lived Supabase access token plus the minimum profile/task data needed for
AI generation; it never receives a service-role key.

The backend must have the embedding model available before startup when
`EMBEDDING_LOCAL_FILES_ONLY=true`; otherwise set that flag false only during a
controlled image build and pre-download the model. Test the complete student →
AI task → faculty review → submission → points flow with two separate accounts.

## Populate RAG embeddings

The migrations create knowledge documents, but vector columns are initially
empty. After applying the migrations and configuring `.env`, run:

```powershell
cd backend
python -m scripts.embed_knowledge
```

This uses the local `BAAI/bge-large-en-v1.5` SentenceTransformers model and
stores normalized 1024-dimensional vectors in both `rag_documents` and existing
`activities`. Use `--force` after changing the embedding model or source text.
The model dimension must remain 1024 because the current Supabase columns use
`vector(1024)`.

`POST /agent/assign` accepts `student_id`, `department`, `skills`,
`sdg_interests`, `skill_level`, and `available_hours`. The backend embeds the
profile, retrieves SDG/department/task-design knowledge through
`match_rag_documents`, and asks the LLM to generate a coding activity on the
first assignment request. After the student submits that coding activity, the
next assignment request generates a short field activity. The generated
records are saved with `source=ai_generated` and remain `pending` until admin
approval. The agent blocks a second active Supabase assignment.

## LLM choices

Keep the LLM behind the provider adapter in `app/llm.py`. Ollama and Groq are
supported providers; Groq uses `GROQ_API_KEY`, `LLM_PROVIDER=groq`, and an
OpenAI-compatible model such as `openai/gpt-oss-20b`. OpenAI remains available
by setting `LLM_PROVIDER=openai` and supplying `OPENAI_API_KEY`. The adapter requests JSON, parses fenced or plain JSON, and
retries once when the model output fails schema validation. Do not let the LLM
choose final SDG eligibility or approval status; those rules remain enforced in
Python/Postgres.
