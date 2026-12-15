"""LLM Council – three models vote on each non-personal form question.

Models used:
  • Groq  → openai/gpt-oss-120b      (voter 1 – main model, also breaks a three-way split)
  • Groq  → qwen/qwen3.8-27b          (voter 2 – a different model family)
  • Groq  → openai/gpt-oss-20b       (voter 3 – asked ONLY when voters 1 and 2 disagree)
  • Gemini→ gemini-3.8-flash          (image questions only: free tier allows 5 calls/min)

Note: mixtral-8x7b-32768 was removed from Groq in 2025 – replaced above.

Adaptive voting: voters 1 and 2 answer every question. If they agree, that is the answer
(one model call saved). If they disagree, or one of them fails, voter 3 is asked.

Voting rules:
  • MCQ / dropdown  : majority vote; tie-break → main Groq model answer
  • Checkbox        : include an option if a majority of the answering models chose it
  • Text (short/long): an answer two models agree on, else the main model's answer
  • If a model fails or is rate-limited: the remaining models still vote
"""

import asyncio
import json
import logging
import re
import time
import weakref
from collections import Counter
from typing import Any

from groq import AsyncGroq
import google.generativeai as genai

from ..config import settings

logger = logging.getLogger(__name__)

# ── model names: change them HERE if a provider retires a model ───────────────
GROQ_MAIN_MODEL = "openai/gpt-oss-120b"        # voter 1, tiebreaker, retries
GROQ_THIRD_MODEL = "qwen/qwen3.8-27b"          # voter 2 (different model family from voter 1)
GROQ_FAST_MODEL = "openai/gpt-oss-20b"         # voter 3: only asked when voters 1 and 2 disagree
GEMINI_MODEL = "gemini-3.8-flash"              # images ONLY (free tier = 5 requests/min)

# Max questions being answered at once (each question makes 2 or 3 model calls).
_MAX_CONCURRENT_QUESTIONS = 3

# ── Groq's free tier limits requests and tokens per minute ────────────────────
_MAX_CONCURRENT_GROQ_CALLS = 4   # model calls in flight at once, across all questions
_MAX_RETRY_WAIT = 20             # longest single wait we accept when Groq says "slow down" (seconds)
_MAX_TOTAL_WAIT = 30             # most time one call may spend waiting in total
_cooldown_until = 0.0            # time.monotonic() value: no call is sent before this
_slots_by_loop: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()
_NO_REASONING_PARAM: set[str] = set()  # models that rejected the reasoning_effort setting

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


def _slots() -> asyncio.Semaphore:
    """Limits how many Groq calls run at once (one counter per running event loop)."""
    loop = asyncio.get_running_loop()
    sem = _slots_by_loop.get(loop)
    if sem is None:
        sem = _slots_by_loop[loop] = asyncio.Semaphore(_MAX_CONCURRENT_GROQ_CALLS)
    return sem


def _retry_after_seconds(error: Exception) -> float | None:
    """How long Groq asks us to wait: the Retry-After header, else "try again in 6.7s" in the message."""
    try:
        header = error.response.headers.get("retry-after")  # type: ignore[attr-defined]
        if header:
            return float(header)
    except Exception:
        pass
    match = re.search(r"try again in\s+([0-9hms.]+)", str(error))
    if not match:
        return None
    units = {"h": 3600, "m": 60, "s": 1, "ms": 0.001}
    parts = re.findall(r"(\d+(?:\.\d+)?)(ms|h|m|s)", match.group(1))
    return sum(float(n) * units[u] for n, u in parts) if parts else None


async def _call_groq(model_id: str, prompt: str) -> dict | None:
    """One Groq call. On "rate limited" it waits as long as Groq asks (all calls pause
    together, so they do not all retry at once) and gives up if the wait is too long."""
    global _cooldown_until
    waited = 0.0
    for attempt in range(4):
        pause = _cooldown_until - time.monotonic()
        if pause > 0:
            await asyncio.sleep(pause)

        kwargs: dict[str, Any] = dict(
            model=model_id,
            messages=[{"role": "user", "content": prompt}],
            response_format={"type": "json_object"},
            temperature=0.1,
            max_tokens=2048,  # reasoning models spend part of this on hidden thinking
        )
        # gpt-oss models can think less: fewer tokens used, so fewer rate-limit hits and faster answers
        use_effort = model_id.startswith("openai/gpt-oss") and model_id not in _NO_REASONING_PARAM
        if use_effort:
            kwargs["extra_body"] = {"reasoning_effort": "low"}

        try:
            async with _slots():
                resp = await asyncio.wait_for(_groq().chat.completions.create(**kwargs), timeout=30)
            return _parse_json(resp.choices[0].message.content)
        except asyncio.TimeoutError:
            logger.warning("%s timed out", model_id)
            return None
        except Exception as e:
            name = type(e).__name__
            if name == "BadRequestError" and use_effort and "reasoning" in str(e).lower():
                _NO_REASONING_PARAM.add(model_id)  # this model does not accept the setting: stop sending it
                continue
            if name == "RateLimitError":
                wait = _retry_after_seconds(e)
                if wait is None:
                    wait = 3.0 * (attempt + 1)
                if wait > _MAX_RETRY_WAIT or waited + wait > _MAX_TOTAL_WAIT or attempt == 3:
                    logger.warning("%s rate-limited (Groq asked to wait %.0fs): giving up on this call", model_id, wait)
                    return None
                logger.warning("%s rate-limited, all Groq calls pause for %.1fs", model_id, wait)
                _cooldown_until = max(_cooldown_until, time.monotonic() + wait)
                waited += wait
                continue
            logger.warning("%s failed: %s: %s", model_id, name, e)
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


def _self_confidence(valid: list[dict]) -> float | None:
    """Average of the confidence values the models reported about themselves."""
    vals = []
    for r in valid:
        try:
            vals.append(float(r.get("confidence")))
        except (TypeError, ValueError):
            pass
    return sum(vals) / len(vals) if vals else None


def _text_key(answer) -> str:
    """Normalised form of a text answer, for comparing models (case/punctuation-insensitive)."""
    return re.sub(r"[\W_]+", " ", str(answer).lower()).strip()


def _tally(responses: list[dict | None], question: dict) -> dict:
    """Aggregate responses from up to 3 models into a single final answer."""
    valid = [r for r in responses if r and "answer" in r]
    if not valid:
        # All models failed – return empty string so the form can still be attempted
        return {"answer": "", "confidence": 0.0, "models_agreed": 0, "n_voters": 0}

    q_type = question["type"]
    options = question.get("options", [])
    extra = {"n_voters": len(valid), "self_confidence": _self_confidence(valid)}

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
            return {"answer": "", "confidence": 0.0, "models_agreed": 0, **extra}
        winner, count = votes.most_common(1)[0]
        return {"answer": winner, "confidence": count / len(valid), "models_agreed": count, **extra}

    elif q_type == "checkbox":
        # Include an option only if a true majority of answering models chose it
        # (1 of 1, 2 of 2, 2 of 3).
        threshold = len(valid) // 2 + 1
        option_votes: Counter = Counter()
        chosen_sets: list[frozenset] = []
        for r in valid:
            chosen = r["answer"]
            if isinstance(chosen, str):
                chosen = [chosen]
            picked = set()
            for item in chosen:
                item = str(item).strip()
                if options:
                    item = _match_option(item, options)
                    if item is None:
                        continue  # never invent an option
                picked.add(item)
            chosen_sets.append(frozenset(picked))
            option_votes.update(picked)
        # Keep the form's own option order so the result is the same on every run
        ordered = options if options else list(option_votes)
        final = [opt for opt in ordered if option_votes.get(opt, 0) >= threshold]
        if not final and option_votes:
            # No majority: take the single most-voted option (ties -> first seen,
            # which is the 70B model's choice) instead of blindly using options[0].
            final = [max(option_votes, key=option_votes.get)]
        return {"answer": final, "confidence": max(option_votes.values(), default=0) / len(valid),
                "models_agreed": len(valid), "unanimous": len(set(chosen_sets)) == 1, **extra}

    else:
        # Text: if two or more models gave the same answer (ignoring case and
        # punctuation) use it; otherwise use the first valid answer, which comes
        # from the strongest model (main > fast > third). "Longest wins" used to
        # favour whichever model rambled the most.
        counts = Counter(_text_key(r["answer"]) for r in valid)
        top_key, top_count = counts.most_common(1)[0]
        best = next(r for r in valid if _text_key(r["answer"]) == top_key) if top_count >= 2 else valid[0]
        answer = best["answer"]
        if isinstance(answer, list):
            answer = ", ".join(str(a) for a in answer)
        return {"answer": str(answer).strip(), "confidence": top_count / len(valid),
                "models_agreed": top_count, **extra}


# ── public API ────────────────────────────────────────────────────────────────

_LOW_SELF_CONFIDENCE = 0.6


def _review_reason(t: dict, q_type: str, single_ok: bool = False) -> str | None:
    """Why this answer should be checked by the user before filling (None = fine)."""
    if t.get("answer") in ("", None, []):
        return "no model gave an answer"
    if not single_ok and t.get("n_voters", 0) < 2:
        return "only one model answered"
    if q_type in ("mcq", "dropdown", "linear_scale") and t.get("models_agreed", 0) < 2 and not single_ok:
        return "the models disagreed"
    if q_type == "checkbox" and not t.get("unanimous", True):
        return "the models disagreed on some options"
    sc = t.get("self_confidence")
    if sc is not None and sc < _LOW_SELF_CONFIDENCE:
        return "the models were unsure"
    return None


def build_warnings(results: dict[str, dict]) -> list[str]:
    """Plain-language problems with a whole council run, for the popup to show."""
    total = len(results)
    if total == 0:
        return []
    empty = sum(1 for r in results.values() if r.get("answer") in ("", None, []))
    warnings: list[str] = []
    if empty == total:
        return ["No AI model could answer. Check the server log, the API keys and the model names."]
    if empty:
        warnings.append(f"{empty} of {total} questions got no AI answer.")

    attempts: Counter = Counter()
    failures: Counter = Counter()
    for r in results.values():
        for name, resp in (r.get("model_responses") or {}).items():
            attempts[name] += 1
            if resp is None:
                failures[name] += 1
    for name, n in attempts.items():
        if failures[name] == n:
            warnings.append(f"Model '{name}' failed on every question (check its key, name or rate limit).")
    return warnings


def _vote_key(resp: dict | None, q: dict):
    """A comparable form of a model's answer (None if it gave no usable answer)."""
    if not resp or "answer" not in resp:
        return None
    ans = resp["answer"]
    options = q.get("options") or []
    kind = q["type"]
    if kind in ("mcq", "dropdown", "linear_scale"):
        return (_match_option(str(ans), options) if options else _text_key(ans)) or None
    if kind == "checkbox":
        items = ans if isinstance(ans, list) else [ans]
        picked = {(_match_option(str(i), options) if options else _text_key(i)) for i in items}
        picked.discard(None)
        return frozenset(picked) or None
    return _text_key(", ".join(map(str, ans)) if isinstance(ans, list) else ans) or None


def _two_agree(a: dict | None, b: dict | None, q: dict) -> bool:
    key = _vote_key(a, q)
    return key is not None and key == _vote_key(b, q)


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
        reason = _review_reason(tally, q["type"], single_ok=True)  # only Gemini can read images
        tally["review_reason"], tally["needs_review"] = reason, bool(reason)
        return tally

    # Text question. Voters 1 and 2 (different model families) answer first, at the same time.
    llama_resp, third_resp = await asyncio.gather(
        _call_groq(GROQ_MAIN_MODEL, prompt),
        _call_groq(GROQ_THIRD_MODEL, prompt),
    )
    # Voter 3 is only asked when they disagree (or one of them failed)
    llama8b_resp = None
    asked_fast = not _two_agree(llama_resp, third_resp, q)
    if asked_fast:
        llama8b_resp = await _call_groq(GROQ_FAST_MODEL, prompt)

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

    reason = _review_reason(tally, q["type"])
    tally["review_reason"], tally["needs_review"] = reason, bool(reason)
    # Only models that were actually asked are listed (a model that was not needed is not a failure)
    tally["model_responses"] = {"groq-main": llama_resp, "groq-third": third_resp}
    if asked_fast:
        tally["model_responses"]["groq-fast"] = llama8b_resp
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