import re
from typing import Any
from urllib.parse import urlparse
from urllib.request import Request, urlopen

STOPWORDS = {"about", "after", "and", "are", "from", "have", "into", "that", "the", "their", "this", "with", "your", "student", "activity", "project", "work"}


def _tokens(value: object) -> set[str]:
    words = re.findall(r"[a-z0-9][a-z0-9+#.-]{2,}", str(value or "").lower())
    return {word.strip(".-") for word in words if word not in STOPWORDS}


def _github_context(url: str) -> str:
    parsed = urlparse(url or "")
    if parsed.hostname != "github.com":
        return ""
    parts = [part for part in parsed.path.split("/") if part]
    if len(parts) < 2:
        return ""
    owner, repo = parts[:2]
    try:
        request = Request(
            f"https://api.github.com/repos/{owner}/{repo}/readme",
            headers={"Accept": "application/vnd.github.raw+json", "User-Agent": "SDG-Connect"},
        )
        with urlopen(request, timeout=8) as response:
            return response.read().decode("utf-8", errors="ignore")[:12000]
    except Exception:
        return ""


def evaluate_alignment(activity: dict[str, Any], submission: dict[str, Any]) -> dict[str, Any]:
    """Compare evidence with the assigned activity; faculty retains final authority."""
    requirements = [
        activity.get("title"), activity.get("description"), activity.get("problem_statement"),
        activity.get("sdg_relation"), activity.get("department"),
        *activity.get("matched_skills", []), *activity.get("matched_interests", []),
        *activity.get("requirements", []), *activity.get("deliverables", []),
        *activity.get("evaluation_criteria", []),
    ]
    evidence = [
        submission.get("summary"), submission.get("github_repo_url"),
        submission.get("video_file_name"), submission.get("source_file_name"),
        submission.get("location"), _github_context(str(submission.get("github_repo_url") or "")),
    ]
    required_tokens = _tokens(" ".join(str(value or "") for value in requirements))
    evidence_tokens = _tokens(" ".join(str(value or "") for value in evidence))
    matched_tokens = sorted(required_tokens & evidence_tokens)
    overlap = len(matched_tokens) / max(len(required_tokens), 1)
    sdgs = {str(value) for value in activity.get("sdgs", [])}
    evidence_text = " ".join(str(value or "") for value in evidence).lower()
    matched_sdgs = sorted(goal for goal in sdgs if f"sdg {goal}" in evidence_text or f"goal {goal}" in evidence_text)
    artifact_present = bool(submission.get("github_repo_url") or submission.get("video_file_name") or submission.get("field_evidence"))
    workflow_passed = bool((submission.get("verification") or {}).get("workflowPassed"))
    checks = {
        "artifact_present": artifact_present,
        "summary_present": bool(str(submission.get("summary") or "").strip()),
        "sdg_reference_found": bool(matched_sdgs),
        "github_workflow_passed": workflow_passed if submission.get("github_repo_url") else None,
    }
    score = round(min(1.0, overlap * 0.65 + (0.2 if artifact_present else 0) + (0.15 if matched_sdgs else 0)), 2)
    missing = []
    if not checks["summary_present"]: missing.append("Student summary is missing")
    if not artifact_present: missing.append("Required evidence artifact is missing")
    if not matched_sdgs: missing.append("The submission does not explicitly mention the assigned SDG")
    if submission.get("github_repo_url") and not workflow_passed: missing.append("No successful workflow result was found for the submitted repository")
    status = "aligned" if score >= 0.65 and not missing else "needs_review"
    if score < 0.35: status = "mismatch_review"
    return {
        "status": status, "alignment_score": score,
        "matched_requirements": matched_tokens[:30], "missing_requirements": missing,
        "checks": checks,
        "explanation": "Automated comparison is advisory; faculty must inspect the evidence and make the final decision.",
    }
