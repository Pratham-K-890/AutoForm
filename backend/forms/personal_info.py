"""Personal-information question detector.

Strategy:
  1. Fast keyword scan (no API calls), matching WHOLE WORDS only.
  2. Multi-word phrases ("roll number", "email address") are strong signals.
     Single generic words ("state", "city", "course", "cell") are weak: they
     only count when the question is short, has no "?", and does not start
     like a quiz question ("State the capital...", "Which city...").
  3. The category name is stored so the frontend can show an appropriate label.
"""

import re
from typing import Optional

# ── keyword registry ──────────────────────────────────────────────────────────

_CATEGORIES: dict[str, list[str]] = {
    "name": [
        "your name", "full name", "first name", "last name", "surname",
        "student name", "participant name", "name of student",
        "name of the student", "name of participant", "name of the participant",
    ],
    "email": [
        "email", "e-mail", "mail id", "email address", "your mail",
    ],
    "phone": [
        "phone", "mobile", "cell", "contact number", "whatsapp",
        "telephone", "phone number",
    ],
    "id": [
        "usn", "roll number", "roll no", "student id", "reg no",
        "registration number", "employee id", "admission number",
        "enrollment number", "hall ticket", "application number",
    ],
    "institution": [
        "college", "university", "institution", "school name", "institute",
    ],
    "department": [
        "department", "dept", "branch", "stream", "discipline", "major",
        "specialization", "course",
    ],
    "year": [
        "year of study", "current year", "academic year", "study year",
        "semester", "year (", "year:",
    ],
    "dob": [
        "date of birth", "dob", "birthday", "birth date",
    ],
    "age": ["your age", "age (", "age:"],
    "gender": ["gender", "your sex", "biological sex"],
    "address": [
        "address", "postal address", "your location", "city", "state",
        "country", "pin code", "zip code", "district",
    ],
}

# Single words that are clearly personal-info even on their own.
_STRONG_SINGLE = {"usn", "dob", "whatsapp", "surname", "telephone", "birthday", "gender"}

# A weak keyword only counts for questions with at most this many words.
_WEAK_MAX_WORDS = 8

# Quiz-style openers: "State the capital of India", "Which city is ..."
_QUIZ_OPENERS = {
    "state", "name", "which", "what", "who", "whom", "where", "when", "how",
    "why", "define", "explain", "describe", "list", "write", "identify",
    "find", "calculate", "give", "mention", "select", "choose", "is", "are",
}

# Words that make a question read like a sentence rather than a field label.
_SENTENCE_WORDS = {"is", "are", "was", "were", "used", "does", "do", "can", "will", "has", "have"}

# Question types the user always decides themselves (the AI never answers them).
_USER_DECIDED_TYPES = {"date", "time", "linear_scale"}


def _looks_like_scale(options: list[str]) -> bool:
    """True for 1-5 / 0-10 style options (consecutive whole numbers).
    Older extension builds report linear scales as plain multiple choice."""
    if len(options) < 3 or not all(str(o).strip().isdigit() for o in options):
        return False
    nums = sorted(int(str(o).strip()) for o in options)
    return all(b - a == 1 for a, b in zip(nums, nums[1:]))


# Questions that are just the bare field label.
_BARE_LABELS = {"name": "name"}


def _compile(kw: str) -> re.Pattern:
    """Whole-word pattern. Boundaries are only added on word-character edges,
    so keywords like "year (" or "year:" still work."""
    prefix = r"(?<!\w)" if kw[0].isalnum() else ""
    suffix = r"(?!\w)" if kw[-1].isalnum() else ""
    return re.compile(prefix + re.escape(kw) + suffix)


# category -> list of (compiled pattern, is_weak)
_PATTERNS: dict[str, list[tuple[re.Pattern, bool]]] = {
    category: [
        (_compile(kw), (" " not in kw) and (kw not in _STRONG_SINGLE) and kw.isalpha())
        for kw in keywords
    ]
    for category, keywords in _CATEGORIES.items()
}


def _match_category(text: str) -> Optional[str]:
    text_lower = text.lower().strip()
    if not text_lower:
        return None

    # Bare labels such as "Name" or "Name *"
    bare = re.sub(r"[\s*:]+$", "", text_lower)
    if bare in _BARE_LABELS:
        return _BARE_LABELS[bare]

    words = re.findall(r"\w+", text_lower)
    weak_allowed = (
        len(words) <= _WEAK_MAX_WORDS
        and "?" not in text_lower
        and (len(words) == 1 or words[0] not in _QUIZ_OPENERS)
        and not _SENTENCE_WORDS.intersection(words)
    )

    for category, patterns in _PATTERNS.items():
        for pattern, is_weak in patterns:
            if is_weak and not weak_allowed:
                continue
            if pattern.search(text_lower):
                return category
    return None


def detect_personal_questions(questions: list[dict]) -> list[dict]:
    """Return the subset of questions that contain personal-info fields.

    Each returned question dict has an extra key ``personal_category``
    set to the matched category name. Dates, times and rating scales are
    always flagged ("your choice"): the user decides those, not the AI.
    """
    flagged: list[dict] = []

    for q in questions:
        if q.get("type") in _USER_DECIDED_TYPES or _looks_like_scale(q.get("options") or []):
            matched_category = "your choice"
        else:
            matched_category = _match_category(q.get("text") or "")

        if matched_category:
            q_copy = dict(q)
            q_copy["personal_category"] = matched_category
            flagged.append(q_copy)

    return flagged


def split_questions(
    questions: list[dict],
    personal_ids: set[str],
) -> tuple[list[dict], list[dict]]:
    """Split the full question list into (personal, non_personal) lists."""
    personal = [q for q in questions if q["id"] in personal_ids]
    non_personal = [q for q in questions if q["id"] not in personal_ids]
    return personal, non_personal