"""Tests for backend/forms/google_form.py, using the real data of the 'Testing-1' form."""

import json
from urllib.parse import parse_qs, urlparse

import pytest

from backend.forms.google_form import (
    FormError,
    FormNotAccessible,
    build_prefill_url,
    parse_form_html,
    validate_form_url,
    viewform_url,
)

# Copied from FB_PUBLIC_LOAD_DATA_ of the real test form (settings blob at the end removed).
FB_DATA = r'''[null,[null,[[1879963915,"Full name ",null,0,[[1905147576,null,1]],null,null,null,null,null,null,[null,"\n\nFull name\n\n"]],[1708639969,"  Email address  ",null,0,[[1505552390,null,1]],null,null,null,null,null,null,[null,"  Email address  "]],[354411328,"  USN  ",null,0,[[1861929485,null,1]],null,null,null,null,null,null,[null,"  USN  "]],[2122753756,"  Branch  ",null,3,[[1919378187,[["AIML",null,null,null,0],["CSE",null,null,null,0],["ISE",null,null,null,0],["ECE",null,null,null,0],["Others",null,null,null,0]],1,null,null,null,null,null,0]],null,null,null,null,null,null,[null,"  Branch  "]],[1611990011,"  Year of study  ",null,2,[[1296541917,[["1st",null,null,null,0],["2nd",null,null,null,0],["3rd",null,null,null,0],["4th",null,null,null,0]],1,null,null,null,null,null,0]],null,null,null,null,null,null,[null,"  Year of study  "]],[1201669612,"  Which state has the largest area in India?  ",null,2,[[1333889338,[["Rajasthan",null,null,null,0],["Maharashtra",null,null,null,0],["Madhya Pradesh",null,null,null,0],["Uttar Pradesh",null,null,null,0]],1,null,null,null,null,null,0]],null,null,null,null,null,null,[null,"  Which state has the largest area in India?  "]],[540405260,"  State the capital of Karnataka  ",null,0,[[2061167224,null,1]],null,null,null,null,null,null,[null,"  State the capital of Karnataka  "]],[1895444074,"  What is an IP address?  ",null,2,[[153148641,[["a unique number identifying a device on a network",null,null,null,0],["a type of email, a web browser",null,null,null,0],["a programming language",null,null,null,0]],1,null,null,null,null,null,0]],null,null,null,null,null,null,[null,"  What is an IP address?  "]],[1362811370,"  Which of these is a major cause of climate change?  ",null,3,[[743554097,[["burning fossil fuels",null,null,null,0],["planting trees",null,null,null,0],["solar power",null,null,null,0],["recycling",null,null,null,0]],1,null,null,null,null,null,0]],null,null,null,null,null,null,[null,"  Which of these is a major cause of climate change?  "]],[1546920800,"  Which of these are programming languages?  ",null,4,[[630199580,[["Python",null,null,null,0],["HTML",null,null,null,0],["Java",null,null,null,0],["CSS",null,null,null,0],["Rust",null,null,null,0]],1,null,null,null,null,null,0]],null,null,null,null,null,null,[null,"  Which of these are programming languages?  "]],[418523147,"  Which of these are mammals?   ",null,2,[[65197162,[["Whale",null,null,null,0],["Shark",null,null,null,0],["Bat",null,null,null,0],["Penguin",null,null,null,0],["Dolphin",null,null,null,0]],1,null,null,null,null,null,0]],null,null,null,null,null,null,[null,"  Which of these are mammals?   "]],[945730463,"  Which planet is known as the Red Planet?   ",null,2,[[769846488,[["Venus",null,null,null,0],["Mars",null,null,null,0],["Jupiter",null,null,null,0],["Saturn",null,null,null,0]],1,null,null,null,null,null,0]],null,null,null,null,null,null,[null,"  Which planet is known as the Red Planet?   "]],[1947437654,"  What does CPU stand for?  ",null,3,[[1305545337,[["Central Processing Unit",null,null,null,0],["Computer Personal Unit",null,null,null,0],["Central Program Utility",null,null,null,0],["Core Processing Unit",null,null,null,0]],1,null,null,null,null,null,0]],null,null,null,null,null,null,[null,"  What does CPU stand for?  "]],[41695293,"   In one sentence, what is machine learning?  ",null,0,[[181692774,null,1]],null,null,null,null,null,null,[null,"   In one sentence, what is machine learning?  "]],[659648041,"  Briefly explain why the sky is blue  ",null,1,[[708140016,null,1]],null,null,null,null,null,null,[null,"  Briefly explain why the sky is blue  "]],[370997023,"  Rate your confidence from 1 to 5  ",null,5,[[1205847729,[["1"],["2"],["3"],["4"],["5"]],1,["Low","High"]]],null,null,null,null,null,null,[null,"  Rate your confidence from 1 to 5  "]],[1264445003,"  Preferred date for the workshop  ",null,9,[[471751239,null,1,null,null,null,null,[0,1]]],null,null,null,null,null,null,[null,"  Preferred date for the workshop  "]]],null,null,null,null,null,null,"Testing-1",76,[null,null,null,2,null,null,2],null,null,null,null,[2],null,null,null,null,null,null,null,null,null,[null,"Testing-1"]],"/forms","Untitled form",null,null,null,"0",null,0,0,null,"",0,"e/1FAIpQLSeIFsmtlopA_UaxDo1oYnjTRErZU7Ct2B_LdtFV9ljQQzskqg",1,"[]",1,0,1]'''

HTML = f"<html><head></head><body><script>var FB_PUBLIC_LOAD_DATA_ = {FB_DATA};</script></body></html>"
FORM_URL = "https://docs.google.com/forms/d/e/1FAIpQLSeIFsmtlopA_UaxDo1oYnjTRErZU7Ct2B_LdtFV9ljQQzskqg/viewform"


@pytest.fixture(scope="module")
def form():
    return parse_form_html(HTML)


def q_by_text(form, text):
    return next(q for q in form["questions"] if q["text"] == text)


# ── parsing ──────────────────────────────────────────────────────────────────

def test_title_and_count(form):
    assert form["title"] == "Testing-1"
    assert len(form["questions"]) == 17
    assert form["unsupported"] == []


def test_types_in_order(form):
    assert [q["type"] for q in form["questions"]] == [
        "short_text", "short_text", "short_text", "dropdown", "mcq", "mcq", "short_text", "mcq",
        "dropdown", "checkbox", "mcq", "mcq", "dropdown", "short_text", "paragraph", "linear_scale", "date",
    ]


def test_titles_are_cleaned(form):
    assert form["questions"][0]["text"] == "Full name"
    assert form["questions"][10]["text"] == "Which of these are mammals?"


def test_entry_ids_match_the_real_page(form):
    # The page's hidden input is named entry.630199580_sentinel for the checkbox question
    checkbox = q_by_text(form, "Which of these are programming languages?")
    assert checkbox["entry_id"] == 630199580
    assert checkbox["id"] == "630199580"


def test_options(form):
    branch = q_by_text(form, "Branch")
    assert branch["options"] == ["AIML", "CSE", "ISE", "ECE", "Others"]
    assert len(q_by_text(form, "Which of these are mammals?")["options"]) == 5  # includes Dolphin
    scale = q_by_text(form, "Rate your confidence from 1 to 5")
    assert scale["options"] == ["1", "2", "3", "4", "5"]
    assert scale["scale_labels"] == ["Low", "High"]


def test_required_flag(form):
    assert all(q["required"] for q in form["questions"])


# ── fetch helpers ────────────────────────────────────────────────────────────

def test_missing_data_means_not_accessible():
    with pytest.raises(FormNotAccessible):
        parse_form_html("<html>Sign in</html>")


def test_js_hex_escapes_are_handled():
    html = HTML.replace('"Testing-1",76', '"Test\\x3d1",76')
    assert parse_form_html(html)["title"] == "Test=1"


@pytest.mark.parametrize("bad", [
    "http://docs.google.com/forms/d/e/x/viewform",   # not https
    "https://evil.com/forms/d/e/x/viewform",
    "https://docs.google.com.evil.com/forms/d/e/x",
    "https://docs.google.com/document/d/abc",
    "http://169.254.169.254/latest/meta-data",
    "file:///etc/passwd",
    "",
])
def test_only_google_forms_links_are_accepted(bad):
    with pytest.raises(FormError):
        validate_form_url(bad)


def test_good_links_accepted():
    assert validate_form_url(FORM_URL)
    assert validate_form_url("https://forms.gle/abc123")


def test_viewform_url_strips_query():
    assert viewform_url(FORM_URL + "?usp=send_form#x") == FORM_URL
    assert viewform_url("https://docs.google.com/forms/d/AbC_123/edit") == "https://docs.google.com/forms/d/AbC_123/viewform"


# ── pre-filled links ─────────────────────────────────────────────────────────

def params_of(url):
    return parse_qs(urlparse(url).query)


def test_prefill_full_answer_set(form):
    ids = {q["text"]: q["id"] for q in form["questions"]}
    answers = {
        ids["Full name"]: "Pratham K",
        ids["Branch"]: "cse",  # case-insensitive match
        ids["Year of study"]: "3rd",
        ids["Which of these are programming languages?"]: ["Python", "Java", "Rust"],
        ids["Rate your confidence from 1 to 5"]: "4",
        ids["Preferred date for the workshop"]: "2026-12-25",
        ids["Briefly explain why the sky is blue"]: "Rayleigh scattering & more",
    }
    url, skipped = build_prefill_url(FORM_URL, form["questions"], answers)
    p = params_of(url)
    assert url.startswith(FORM_URL + "?usp=pp_url")
    assert skipped == []
    assert p["entry.1905147576"] == ["Pratham K"]
    assert p["entry.1919378187"] == ["CSE"]                       # canonical option text
    assert p["entry.1296541917"] == ["3rd"]
    assert p["entry.630199580"] == ["Python", "Java", "Rust"]     # one parameter per ticked box
    assert p["entry.1205847729"] == ["4"]
    assert (p["entry.471751239_year"], p["entry.471751239_month"], p["entry.471751239_day"]) == (["2026"], ["12"], ["25"])
    assert p["entry.708140016"] == ["Rayleigh scattering & more"]  # survives URL encoding


def test_prefill_skips_what_it_cannot_use(form):
    ids = {q["text"]: q["id"] for q in form["questions"]}
    answers = {
        ids["Branch"]: "Mechanical",                    # not an option
        ids["Preferred date for the workshop"]: "next friday",
        ids["Rate your confidence from 1 to 5"]: "9",   # outside the scale
        "999": "unknown question",
        ids["USN"]: "",                                 # empty -> ignored, not "skipped"
    }
    url, skipped = build_prefill_url(FORM_URL, form["questions"], answers)
    assert sorted(skipped) == sorted([ids["Branch"], ids["Preferred date for the workshop"], ids["Rate your confidence from 1 to 5"]])
    assert params_of(url) == {"usp": ["pp_url"]}


def test_prefill_other_option_and_time():
    questions = [
        {"id": "1", "entry_id": 1, "type": "mcq", "options": ["A"], "has_other": True},
        {"id": "2", "entry_id": 2, "type": "time", "options": [], "has_other": False},
    ]
    url, skipped = build_prefill_url(FORM_URL, questions, {"1": "Something else", "2": "14:30"})
    p = params_of(url)
    assert skipped == []
    assert p["entry.1"] == ["__other_option__"] and p["entry.1.other_option_response"] == ["Something else"]
    assert p["entry.2_hour"] == ["14"] and p["entry.2_minute"] == ["30"]


def test_grid_questions_are_reported_not_guessed():
    grid = '[1,"Rate these",null,7,[[10,[["Row 1"]],1],[11,[["Row 2"]],1]],null,null,null,null,null,null,[null,"Rate these"]]'
    html = HTML.replace('"Testing-1",76', '"Testing-1",76').replace("[[1879963915,", f"[{grid},[1879963915,", 1)
    form = parse_form_html(html)
    assert form["unsupported"] == ["Rate these"]
    assert len(form["questions"]) == 17