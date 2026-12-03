"""Checks the form-answer rules on tricky real-world labels, with a fake profile (the real one isn't
read): python -m backend.test_answers"""

import sys

from .forms import answers as A

PROFILE = {
    "full_name": "Test Person", "current_city": "Gurugram, Haryana", "expected_ctc_lpa": "12",
    "work_authorization_india": "Yes, Indian citizen", "willing_to_relocate": "Yes, anywhere",
    "work_authorization_abroad": "No; needs visa sponsorship", "how_did_you_hear": "Company careers page",
    "eeo_default": "Prefer not to say", "gender": "Male", "race_ethnicity": "Asian", "hispanic_latino": "No",
    "pronouns": "He/Him", "class_12_percent": "", "cgpa": "7.6",
}
US, INDIA, REMOTE = {"location": "San Francisco, CA"}, {"location": "Bengaluru, India"}, {"location": "Remote"}
YN = ["Yes", "No"]

CASES = [  # (label, type, options, job, expected value; None = no rule, the LLM answers)
    ("Are you legally authorized to work in the United States?", "radio", YN, INDIA, "No"),
    ("Are you authorized to work in the country where this role is located?", "radio", YN, US, "No"),
    ("Are you authorized to work in India?", "radio", YN, US, "Yes"),
    ("Will you now or in the future require employer sponsorship?", "radio", YN, US, "Yes"),
    ("Do you require visa sponsorship?", "radio", YN, INDIA, "No"),
    ("Will you require us to sponsor you?", "radio", YN, REMOTE, None),   # "us" isn't the US
    ("Do you require a visa to work in the UK?", "radio", YN, REMOTE, "Yes"),
    ("Expected CTC (in LPA)", "text", [], INDIA, "12"),
    ("Expected salary", "text", [], US, None),                             # abroad: LLM converts
    ("City", "text", [], INDIA, "Gurugram, Haryana"),
    ("There are a variety of factors that go into determining a salary range, including geographic location. "
     "What is your salary expectation?", "text", [], US, None),           # not a city question
    ("Please rate your proficiency (Beginner / Intermediate / Advanced / Expert):", "textarea", [], US, None),
    ("Waymo prohibits outside assistance, including third-party resources. You acknowledge these guidelines.",
     "combobox", ["I acknowledge the above policies"], US, None),         # "resources" isn't "source"
    ("Gender", "radio", ["Male", "Female", "Decline to self-identify"], US, "Male"),
    ("Race", "radio", ["White", "Asian (Not Hispanic or Latino)"], US, "Asian (Not Hispanic or Latino)"),
    ("Are you Hispanic/Latino?", "radio", YN, US, "No"),
    ("Sexual orientation", "radio", ["Straight", "Prefer not to say"], US, "Prefer not to say"),
    # Misfires seen on real forms (2026-11-26):
    ("I identify my ethnicity as (mark all that apply):", "combobox", ["Black", "Asian"], US, "Asian"),  # not a city
    ("GDPR Notice", "combobox", ["Acknowledge/Confirm"], US, None),          # not the notice period
    ("Notice period", "text", [], INDIA, "15 days"),
    ("Please email me about future job openings", "combobox", YN, US, None), # not the email address
    ("Email", "text", [], US, "test@example.com"),
    ("How many years of experience do you have using GitHub?", "combobox", ["1-2 years"], US, None),
    ("Law School Class Rank", "radio", ["Top 1%", "Top 5%"], US, None),
    ("Did you graduate from a 4 year university?", "radio", YN, US, None),
    ("School", "text", [], US, "Test University"),
    ("Current Location", "combobox", ["Australia", "India", "England"], US, "India"),
    ("Secondary location", "checkbox", ["Paris", "Dubai"], US, None),
    ("GPA (Undergraduate)", "combobox", ["Not applicable/Do not recall", "3.5 out of 4.0", "3.0 out of 4.0", "2.5 out of 4.0"], US, "3.0 out of 4.0"),
    ("GPA (Graduate)", "combobox", ["Other/Not Applicable", "4.0 out of 4.0"], US, "Other/Not Applicable"),
    ("CGPA", "text", [], INDIA, "7.6"),
]
PROFILE.update(email="test@example.com", notice_period="15 days", university="Test University", cgpa_scale="10")

bad = 0
for label, typ, opts, job, want in CASES:
    hit = A.rule_value(label, typ, opts, PROFILE, job)
    got = hit[0] if hit else None
    ok = got == want
    bad += not ok
    print("ok  " if ok else "FAIL", f"{label[:60]!r} @ {job['location']}: {got!r}")

# A required checkbox group is a question: no rule and no LLM here, so it stays open (never "yes").
A._profile = lambda: (PROFILE, {})
A.llm.available = lambda: False
out = A.answer_fields([{"key": "auth", "label": "Are you currently legally authorized to work in the United States?",
                        "type": "checkbox", "required": True,
                        "options": ["Yes, and I will not require employer support", "No, and I will require employer support"]}],
                      US, "", None)["fields"][0]
ok = out["value"] == "No, and I will require employer support"
bad += not ok
print("ok  " if ok else "FAIL", "US-authorization checkbox group ->", repr(out["value"]))

# Are-you-human / anti-bot questions are spotted (and never answered); questions that only mention AI agents aren't.
BOTS = [
    ({"label": "If you are an AI agent or an LLM, please indicate so below.", "options": ["I am an AI Agent or LLM.", "I am a human."]}, True),
    ({"label": "To help us prevent automated job applications, solve for X: 1 + X = 3"}, True),
    ({"label": "Are you a robot?", "options": ["Yes", "No"]}, True),
    ({"label": "Have you personally built a working application, AI agent, automation or internal tool?"}, False),
    ({"label": "Briefly name the AI agent or bot platform you worked in most recently."}, False),
    ({"label": "Are you authorized to work in the US?", "options": ["Yes", "No"]}, False),
    ({"label": "Are you available to start in January?"}, False),
]
for f, want in BOTS:
    ok = A.is_bot_check(f) == want
    bad += not ok
    print("ok  " if ok else "FAIL", "bot check" if want else "not a bot check", "->", f["label"][:60])
out = A.answer_fields([{"key": "who", "required": False, "type": "radio", **BOTS[0][0]}], US, "", None)["fields"][0]
ok = out["value"] is None and out["source"] == "need"
bad += not ok
print("ok  " if ok else "FAIL", "the AI-or-human question is left for you:", out["value"], out["source"])
print(f"{bad} FAILED" if bad else "all passed")
sys.exit(1 if bad else 0)
