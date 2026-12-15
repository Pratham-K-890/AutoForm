"""Web API — fill a Google Form from a pasted link. No account needed.

  POST /api/web/analyze : read the form from its link, answer it with the AI council
  POST /api/web/prefill : turn the final answers into a pre-filled Google Forms link

The user opens that link, checks the answers and presses Submit themselves.
Only forms that open without signing in can be read by the server.

There is no login, so the AI endpoints (this one and the extension's) are protected
by rate limits instead: a small limit per visitor and a daily cap for everyone,
shared by both endpoints, which keeps the free API quotas (Groq, Gemini) from
being used up by one person.
"""

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from slowapi import Limiter

from ..llm.council import build_warnings, run_council
from .google_form import FormError, FormNotAccessible, build_prefill_url, load_form
from .personal_info import detect_personal_questions, split_questions

# ── rate limits (edit here) ───────────────────────────────────────────────────
ANALYZE_PER_VISITOR = "8/hour"
ANALYZE_ALL_VISITORS = "300/day"
PREFILL_PER_VISITOR = "60/hour"


def client_ip(request: Request) -> str:
    """The visitor's address. On Render the real address arrives in X-Forwarded-For
    (the server only sees Render's proxy). A visitor can fake this header, which
    is why there is also a daily cap for everyone."""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


limiter = Limiter(key_func=client_ip)

router = APIRouter(prefix="/api/web", tags=["web"])


class AnalyzeRequest(BaseModel):
    form_url: str


class PrefillRequest(BaseModel):
    form_url: str
    answers: dict[str, Any]


async def _load_or_http_error(url: str) -> dict:
    try:
        return await load_form(url)
    except FormNotAccessible as e:
        raise HTTPException(status_code=422, detail=str(e))
    except FormError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/analyze")
@limiter.shared_limit(ANALYZE_ALL_VISITORS, scope="analyze-all", key_func=lambda request: "all-visitors")
@limiter.shared_limit(ANALYZE_PER_VISITOR, scope="analyze-visitor")
async def analyze(request: Request, body: AnalyzeRequest):
    form = await _load_or_http_error(body.form_url)
    questions = form["questions"]

    # Personal questions, dates, times and rating scales are answered by the user
    personal_qs = detect_personal_questions(questions)
    personal_ids = {q["id"] for q in personal_qs}
    _, ai_questions = split_questions(questions, personal_ids)

    results = await run_council(ai_questions, "general", form["title"])

    return {
        "form_title": form["title"],
        "form_url": form["form_url"],
        "unsupported": form["unsupported"],
        "questions": questions,
        "personal_questions": personal_qs,
        "ai_answers": {q_id: r["answer"] for q_id, r in results.items()},
        "council_details": {
            q_id: {
                "needs_review": r.get("needs_review", True),
                "review_reason": r.get("review_reason"),
            }
            for q_id, r in results.items()
        },
        "warnings": build_warnings(results),
    }


@router.post("/prefill")
@limiter.limit(PREFILL_PER_VISITOR)
async def prefill(request: Request, body: PrefillRequest):
    # The form is read again here, so the link is built from Google's own data
    # and never from question details sent by the browser.
    form = await _load_or_http_error(body.form_url)
    url, skipped = build_prefill_url(form["form_url"], form["questions"], body.answers)
    return {"url": url, "skipped": skipped}