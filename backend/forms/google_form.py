"""Read a Google Form straight from its page data, and build pre-filled links.

A public form page embeds all of its questions in a JavaScript variable,
``FB_PUBLIC_LOAD_DATA_``. That data holds the real question IDs ("entry" IDs),
which is much sturdier than scraping the page's obfuscated CSS classes, and it
lets us fill a form WITHOUT clicking anything: Google accepts a link such as

    https://docs.google.com/forms/d/e/<id>/viewform?usp=pp_url&entry.123=Hello

and opens the form with those answers already filled in.

Limits:
  * Only forms that open without signing in can be fetched by the server.
  * The data format is not documented by Google, so it can change. Anything this
    module does not recognise is reported (``unsupported``) instead of guessed.
"""

import datetime
import json
import re
from urllib.parse import urlencode, urlparse

import httpx


class FormError(Exception):
    """The link or the form data could not be used."""


class FormNotAccessible(FormError):
    """The form exists but the server cannot read it (sign-in required, closed, ...)."""


# Google's numeric question type -> the type names the rest of AutoForm uses
_TYPE_NAMES = {
    0: "short_text",
    1: "paragraph",
    2: "mcq",
    3: "dropdown",
    4: "checkbox",
    5: "linear_scale",
    9: "date",
    10: "time",
}
# Items that are not questions (section titles, images, videos): skipped silently
_DECORATION_TYPES = {6, 8, 11, 12}

_ALLOWED_HOSTS = {"docs.google.com", "forms.gle"}
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)


# ── parsing ───────────────────────────────────────────────────────────────────

def _clean(text) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _extract_data(html: str) -> list:
    match = re.search(r"FB_PUBLIC_LOAD_DATA_\s*=\s*", html)
    if not match:
        raise FormNotAccessible(
            "Could not read the questions. The form may need sign-in, be closed, "
            "or Google changed its page format."
        )
    start = html.find("[", match.end())
    end = html.find("</script>", start)
    chunk = html[start:end if end != -1 else None]
    # Inside the page the data is a JS literal: \x3d-style escapes are not valid JSON
    chunk = re.sub(r"\\x([0-9a-fA-F]{2})", r"\\u00\1", chunk)
    try:
        data, _ = json.JSONDecoder().raw_decode(chunk)
    except json.JSONDecodeError as e:
        raise FormError(f"Could not parse the form data: {e}") from e
    return data


def parse_form_html(html: str) -> dict:
    """Return {"title", "questions", "unsupported"} for a form page's HTML."""
    data = _extract_data(html)
    try:
        items = data[1][1] or []
        title = data[1][8] if len(data[1]) > 8 and isinstance(data[1][8], str) else ""
    except (IndexError, TypeError) as e:
        raise FormError("The form data has an unexpected shape.") from e

    questions: list[dict] = []
    unsupported: list[str] = []

    for item in items:
        try:
            item_title = _clean(item[1])
            type_code = item[3]
            entries = item[4]
        except (IndexError, TypeError):
            continue
        if type_code in _DECORATION_TYPES:
            continue
        type_name = _TYPE_NAMES.get(type_code)
        # Grids and other multi-row questions have several entries: not supported yet
        if type_name is None or not entries or len(entries) != 1:
            unsupported.append(item_title or f"(type {type_code})")
            continue

        entry = entries[0]
        q = {
            "id": str(entry[0]),
            "entry_id": entry[0],
            "text": item_title,
            "type": type_name,
            "options": [],
            "required": len(entry) > 2 and entry[2] == 1,
            "has_other": False,
        }
        raw_options = entry[1] if len(entry) > 1 and entry[1] else []
        if type_name in ("mcq", "dropdown", "checkbox"):
            for opt in raw_options:
                label = _clean(opt[0]) if opt else ""
                is_other = len(opt) > 4 and opt[4] == 1
                if is_other:
                    q["has_other"] = True
                elif label:
                    q["options"].append(label)
        elif type_name == "linear_scale":
            q["options"] = [_clean(opt[0]) for opt in raw_options if opt]
            if len(entry) > 3 and isinstance(entry[3], list):
                q["scale_labels"] = [_clean(x) for x in entry[3]]
        questions.append(q)

    return {"title": _clean(title), "questions": questions, "unsupported": unsupported}


# ── fetching ──────────────────────────────────────────────────────────────────

def validate_form_url(url: str) -> str:
    """Accept only Google Forms links. The server fetches this URL, so anything
    else (internal addresses, other sites) must be refused."""
    parsed = urlparse((url or "").strip())
    if parsed.scheme != "https" or parsed.hostname not in _ALLOWED_HOSTS:
        raise FormError("Please paste a Google Forms link (docs.google.com/forms/... or forms.gle/...).")
    if parsed.hostname == "docs.google.com" and not parsed.path.startswith("/forms/"):
        raise FormError("That is not a Google Forms link.")
    return parsed.geturl()


def viewform_url(final_url: str) -> str:
    """Normalise any form link to its fill-in page, without query or fragment."""
    match = re.match(r"^/forms/d/(e/[^/]+|[^/]+)", urlparse(final_url).path)
    if not match:
        raise FormError("Could not find the form's ID in that link.")
    return f"https://docs.google.com/forms/d/{match.group(1)}/viewform"


async def load_form(url: str) -> dict:
    """Fetch and parse a form. Returns parse_form_html()'s result plus "form_url"."""
    url = validate_form_url(url)
    async with httpx.AsyncClient(
        follow_redirects=True, timeout=15, headers={"User-Agent": _USER_AGENT, "Accept-Language": "en"}
    ) as client:
        try:
            resp = await client.get(url)
        except httpx.HTTPError as e:
            raise FormError(f"Could not reach Google Forms: {type(e).__name__}") from e

    if resp.url.host != "docs.google.com":  # redirected to a sign-in page, for example
        raise FormNotAccessible("This form needs you to sign in, so the server cannot read it.")
    if resp.status_code != 200:
        raise FormNotAccessible(f"Google returned status {resp.status_code} for that form.")

    form = parse_form_html(resp.text)
    form["form_url"] = viewform_url(str(resp.url))
    return form


# ── pre-filled links ──────────────────────────────────────────────────────────

def _match_option(answer: str, options: list[str]) -> str | None:
    a = _clean(answer).lower()
    return next((o for o in options if o.lower() == a), None)


def build_prefill_url(form_url: str, questions: list[dict], answers: dict) -> tuple[str, list[str]]:
    """Build a pre-filled link. Returns (url, skipped) where ``skipped`` lists the
    question IDs whose answer could not be used (not an option, bad date, ...)."""
    by_id = {q["id"]: q for q in questions}
    params: list[tuple[str, str]] = [("usp", "pp_url")]
    skipped: list[str] = []

    for qid, answer in answers.items():
        q = by_id.get(qid)
        if q is None or answer in (None, "", []):
            continue
        key = f"entry.{q['entry_id']}"
        kind = q["type"]

        if kind in ("mcq", "dropdown", "checkbox"):
            values = answer if isinstance(answer, list) else [answer]
            ok = True
            for value in values:
                option = _match_option(str(value), q["options"])
                if option is not None:
                    params.append((key, option))
                elif q["has_other"]:
                    params.append((key, "__other_option__"))
                    params.append((f"{key}.other_option_response", str(value)))
                else:
                    ok = False
            if not ok:
                skipped.append(qid)
        elif kind == "linear_scale":
            option = _match_option(str(answer), q["options"])
            if option is None:
                skipped.append(qid)
            else:
                params.append((key, option))
        elif kind == "date":
            try:
                d = datetime.date.fromisoformat(str(answer))
            except ValueError:
                skipped.append(qid)
                continue
            params += [(f"{key}_year", str(d.year)), (f"{key}_month", str(d.month)), (f"{key}_day", str(d.day))]
        elif kind == "time":
            try:
                t = datetime.time.fromisoformat(str(answer))
            except ValueError:
                skipped.append(qid)
                continue
            params += [(f"{key}_hour", str(t.hour)), (f"{key}_minute", str(t.minute))]
        else:  # short_text, paragraph
            params.append((key, str(answer)))

    return f"{form_url}?{urlencode(params)}", skipped