"""LLM Council – three models vote on each non-personal form question.

Models used:
  • Groq  → openai/gpt-oss-120b      (voter 1 – primary + tiebreaker)
  • Groq  → openai/gpt-oss-20b       (voter 2 – fast secondary)
  • Groq  → qwen/qwen3.8-27b          (voter 3 – different model family)
  • Gemini→ gemini-3.8-flash          (image questions only: free tier allows 5 calls/min)

Note: mixtral-8x7b-32768 was removed from Groq in 2025 – replaced above.

Voting rules:
  • MCQ / dropdown  : majority vote; tie-break → main Groq model answer
  • Checkbox        : include an option if a majority of the answering models chose it
  • Text (short/long): pick the longest, most-detailed response
  • If a model times out or is rate-limited: use the remaining two
"""

import asyncio
import json
import logging
import re
from collections import Counter
from typing import Any

from groq import AsyncGroq
import google.generativeai as genai

from ..config import settings

logger = logging.getLogger(__name__)

# ── model names: change them HERE if a provider retires a model ───────────────
GROQ_MAIN_MODEL = "openai/gpt-oss-120b"        # voter 1, tiebreaker, retries
GROQ_FAST_MODEL = "openai/gpt-oss-20b"         # voter 2
GROQ_THIRD_MODEL = "qwen/qwen3.8-27b"          # voter 3 (different model family)
GEMINI_MODEL = "gemini-3.8-flash"              # images ONLY (free tier = 5 requests/min)

# Max questions being answered at once (each question fires 3 model calls).
_MAX_CONCURRENT_QUESTIONS = 3

# ── initialise clients lazily ─────────────────────────────────────────────────

_groq_client: AsyncGroq | None = None


def _groq() -> AsyncGroq:
    global _groq_client
    if _groq_client is None:
        _groq_client = AsyncGroq(api_key=settings.GROQ_API_KEY)
    return _groq_client


def _gemini_model():
    genai.configure(api_key=settings.GEMINI_API_KEY)
    return genai.GenerativeModel(GEMINI_MODEL)


# ── prompt builder ────────────────────────────────────────────────────────────

def _build_prompt(question: dict, form_type: str, form_title: str) -> str:
    q_type = question["type"]
    options_block = ""
    if question.get("options"):
        opts = "\n".join(f"  - {o}" for o in question["options"])
        options_block = f"\nAvailable options:\n{opts}"

    q_text = question["text"] or "[The question is shown as an image attached to this message — analyze it carefully]"
    image_note = "\n[An image is attached. Read it carefully to determine the answer.]" if question.get("image_url") else ""

    return f"""You are accurately filling a Google Form on behalf of a user.

Form title : {form_title}
Form type  : {form_type}
Question   : {q_text}{image_note}
Input type : {q_type}{options_block}

Rules:
- For MCQ or dropdown  : pick EXACTLY ONE option from the list (copy it verbatim).
- For checkbox         : pick ONE OR MORE options from the list (as a JSON array).
- For short_text / paragraph: write a concise, appropriate answer (plain string).
- For date             : return ISO format YYYY-MM-DD.
- For time             : return HH:MM (24h).
- For linear_scale     : return a single number from the scale range.
- NEVER invent an option that is not in the list for MCQ/checkbox/dropdown.
- If no option is clearly correct, pick the most neutral/reasonable one.

Return ONLY valid JSON with this structure (no markdown fences):
{{"answer": <string or array>, "confidence": <0-1 float>, "reasoning": "<one sentence>"}}"""


# ── vision helpers ────────────────────────────────────────────────────────────

async def _fetch_image_bytes(url: str) -> tuple[bytes, str]:
    """Fetch image from URL, return (bytes, mime_type). Runs in a thread."""
    import urllib.request

    def _sync():
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as r:
            mime = r.headers.get("Content-Type", "image/jpeg").split(";")[0].strip()
            return r.read(), mime

    return await asyncio.to_thread(_sync)


async def _call_gemini_vision(prompt: str, image_bytes: bytes, mime_type: str) -> dict | None:
    """Call Gemini with an inline image."""
    try:
        import google.ai.generativelanguage as glm

        model = _gemini_model()
        full_prompt = prompt + "\n\nIMPORTANT: Return ONLY the JSON object, no markdown."

        image_part = glm.Part(
            inline_data=glm.Blob(mime_type=mime_type, data=image_bytes)
        )
        resp = await asyncio.wait_for(
            model.generate_content_async([full_prompt, image_part]),
            timeout=30,
        )
        text = resp.text.strip()
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
        return json.loads(text)
    except asyncio.TimeoutError:
        logger.warning("gemini-vision timed out")
        return None
    except Exception as e:
        logger.warning("gemini-vision failed: %s: %s", type(e).__name__, e)
        return None


# ── individual model callers ──────────────────────────────────────────────────

def _parse_json(raw: str | None) -> dict:
    """Parse a model reply as JSON. Tolerates <think>...</think> blocks and
    text around the JSON object (reasoning models sometimes add them)."""
    raw = re.sub(r"<think>.*?</think>", "", raw or "", flags=re.S).strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", raw, re.S)
        if match:
            return json.loads(match.group(0))
        raise


async def _call_groq(model_id: str, prompt: str) -> dict | None:
    for attempt in range(3):
        try:
            resp = await asyncio.wait_for(
                _groq().chat.completions.create(
                    model=model_id,
                    messages=[{"role": "user", "content": prompt}],
                    response_format={"type": "json_object"},
                    temperature=0.1,
                    max_tokens=2048,  # reasoning models spend part of this on hidden thinking
                ),
                timeout=30,
            )
            return _parse_json(resp.choices[0].message.content)
        except asyncio.TimeoutError:
            logger.warning("%s timed out", model_id)
            return None
        except Exception as e:
            # Per-minute rate limit: wait a little and try again (max 3 tries)
            if type(e).__name__ == "RateLimitError" and attempt < 2:
                logger.warning("%s rate-limited, retrying in %ds", model_id, 3 * (attempt + 1))
                await asyncio.sleep(3 * (attempt + 1))
                continue
            logger.warning("%s failed: %s: %s", model_id, type(e).__name__, e)
            return None
    return None


async def _call_gemini(prompt: str) -> dict | None:
    try:
        model = _gemini_model()
        full_prompt = prompt + "\n\nIMPORTANT: Return ONLY the JSON object, no markdown."
        resp = await asyncio.wait_for(
            model.generate_content_async(full_prompt),
            timeout=30,
        )
        text = resp.text.strip()
        # Strip any accidental markdown fences
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
        return json.loads(text)
    except asyncio.TimeoutError:
        logger.warning("%s timed out", GEMINI_MODEL)
        return None
    except Exception as e:
        logger.warning("%s failed: %s: %s", GEMINI_MODEL, type(e).__name__, e)
        return None


# ── vote tallying ─────────────────────────────────────────────────────────────

def _match_option(ans: str, options: list[str]) -> str | None:
    """Return the declared option equal to ans (case-insensitive), else None."""
    ans_l = ans.strip().lower()
    return next((o for o in options if o.lower() == ans_l), None)


def _tally(responses: list[dict | None], question: dict) -> dict:
    """Aggregate responses from up to 3 models into a single final answer."""
    valid = [r for r in responses if r and "answer" in r]
    if not valid:
        # All models failed – return empty string so the form can still be attempted
        return {"answer": "", "confidence": 0.0, "models_agreed": 0}

    q_type = question["type"]
    options = question.get("options", [])

    if q_type in ("mcq", "dropdown", "linear_scale"):
        # Majority vote. Answers that are not a declared option are dropped,
        # NOT turned into options[0] (that would bias results toward option A).
        votes: Counter = Counter()
        for r in valid:
            ans = str(r["answer"]).strip()
            if options:
                ans = _match_option(ans, options)
                if ans is None:
                    continue
            votes[ans] += 1
        if not votes:
            # No usable vote; run_council() will retry with a stricter prompt.
            return {"answer": "", "confidence": 0.0, "models_agreed": 0}
        winner, count = votes.most_common(1)[0]
        return {"answer": winner, "confidence": count / len(valid), "models_agreed": count}

    elif q_type == "checkbox":
        # Include an option only if a true majority of answering models chose it
        # (1 of 1, 2 of 2, 2 of 3).
        threshold = len(valid) // 2 + 1
        option_votes: Counter = Counter()
        for r in valid:
            chosen = r["answer"]
            if isinstance(chosen, str):
                chosen = [chosen]
            for item in chosen:
                item = str(item).strip()
                if options:
                    item = _match_option(item, options)
                    if item is None:
                        continue  # never invent an option
                option_votes[item] += 1
        final = [opt for opt, cnt in option_votes.items() if cnt >= threshold]
        if not final and option_votes:
            # No majority: take the single most-voted option (ties -> first seen,
            # which is the 70B model's choice) instead of blindly using options[0].
            final = [max(option_votes, key=option_votes.get)]
        return {"answer": final, "confidence": max(option_votes.values(), default=0) / len(valid),
                "models_agreed": len(valid)}

    else:
        # Text: pick the longest response from valid answers
        best = max(valid, key=lambda r: len(str(r.get("answer", ""))))
        return {"answer": best["answer"],
                "confidence": best.get("confidence", 0.8),
                "models_agreed": len(valid)}


# ── public API ────────────────────────────────────────────────────────────────

async def _answer_question(q: dict, form_type: str, form_title: str) -> dict:
    """Run the council for ONE question and return its tally."""
    prompt = _build_prompt(q, form_type, form_title)

    if q.get("image_url"):
        # Vision question — only Gemini supports images; LLaMA models are text-only
        try:
            image_bytes, mime_type = await _fetch_image_bytes(q["image_url"])
            gemini_resp = await _call_gemini_vision(prompt, image_bytes, mime_type)
        except Exception as e:
            logger.warning("image fetch failed for %s: %s: %s", q["id"], type(e).__name__, e)
            gemini_resp = None

        tally = _tally([gemini_resp], q)
        tally["model_responses"] = {"gemini-vision": gemini_resp}
        return tally

    # Text question — fire all three Groq models concurrently
    llama_resp, llama8b_resp, third_resp = await asyncio.gather(
        _call_groq(GROQ_MAIN_MODEL, prompt),
        _call_groq(GROQ_FAST_MODEL, prompt),
        _call_groq(GROQ_THIRD_MODEL, prompt),
    )

    tally = _tally([llama_resp, llama8b_resp, third_resp], q)
    options = q.get("options") or []
    is_choice = bool(options) and q["type"] in ("mcq", "dropdown")

    # Tie-break: when no two models agree, trust the 70B model, but only if its
    # answer is actually one of the options.
    if is_choice and tally["models_agreed"] == 1 and llama_resp and "answer" in llama_resp:
        llama_choice = _match_option(str(llama_resp["answer"]), options)
        if llama_choice:
            tally["answer"] = llama_choice
            tally["tiebreak"] = True

    # Validate MCQ / dropdown answer is in options; retry once if not
    if is_choice and not _match_option(str(tally["answer"]), options):
        retry_prompt = prompt + f"\n\nYou MUST pick one of: {options}"
        retry = await _call_groq(GROQ_MAIN_MODEL, retry_prompt)
        retry_choice = _match_option(str(retry["answer"]), options) if retry and "answer" in retry else None
        if retry_choice:
            tally["answer"] = retry_choice

    tally["model_responses"] = {
        "groq-main":   llama_resp,
        "groq-fast":   llama8b_resp,
        "groq-third":  third_resp,
    }
    return tally


async def run_council(
    questions: list[dict],
    form_type: str,
    form_title: str,
) -> dict[str, dict]:
    """
    Run the LLM council on a list of questions, several at a time.

    Returns a dict keyed by question id:
      { "q_0": {"answer": ..., "confidence": ..., "models_agreed": ...,
                 "model_responses": [...]}, ... }
    """
    sem = asyncio.Semaphore(_MAX_CONCURRENT_QUESTIONS)

    async def _guarded(q: dict) -> dict:
        async with sem:
            try:
                return await _answer_question(q, form_type, form_title)
            except Exception as e:
                # One bad question must not sink the whole form.
                logger.exception("council failed for question %s: %s", q.get("id"), e)
                return {"answer": "", "confidence": 0.0, "models_agreed": 0}

    tallies = await asyncio.gather(*(_guarded(q) for q in questions))
    return {q["id"]: t for q, t in zip(questions, tallies)}