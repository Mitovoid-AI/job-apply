"""Answer each form field: profile values by rules, the rest drafted by the LLM.

Every answer gets a source: profile | resume | draft (LLM) | need (only the user knows) | empty
(optional, left blank). Nothing here invents facts: rules only copy profile values, and the LLM is
told to answer only from cv.md + the profile and to leave anything else empty.
"""

import json
import re

from .. import llm, settings, store

MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august",
          "september", "october", "november", "december"]
EEO = re.compile(r"gender|race|ethnic|hispanic|latin[oa]|veteran|disabilit|sexual orientation|pronoun|caste|religion", re.I)
MARKETING = re.compile(r"future (job )?opportunit|newsletter|marketing|talent (pool|community)|keep me updated|stay in touch", re.I)
CONSENT = re.compile(r"agree|consent|acknowledge|privacy|terms|certify|accurate", re.I)
# Facts only the candidate knows and the profile doesn't hold: never drafted, always left for them.
# (Start date, age, criminal record, referral, past employers, relatives and non-competes are in the
# profile now, so the LLM answers those from it.)
ONLY_YOU = re.compile(
    r"(know|heard) (about|of) .{0,40}before|before (our|this) reach|"
    r"date of birth|\bdob\b|marital|passport|pan (card|number)|aadhaar|service bond|disciplinary", re.I)

# "Are you a human / an AI agent?" and anti-bot puzzles ("solve for X: 1 + X = 3"): never answered for
# the user, by a rule or the AI. Automatic submitting skips any form that has one (autoapply.py).
BOT_CHECK = re.compile(
    r"\b(?:if|are)\s+you\s+(?:are\s+)?(?:an?\s+)?(?:ai\b|ai[- ]agent|llm|large language model|bot\b|robot|automated)"
    r"|\bi\s*(?:am|'m)\s+(?:a\s+)?human\b|\bi\s*(?:am|'m)\s+an?\s+(?:ai|llm|bot)\b|not a robot|captcha"
    r"|prevent(?:ing)? automated|solve for x|\d\s*[-+*x×]\s*x\s*=\s*\d", re.I)


def is_bot_check(field: dict) -> bool:
    return bool(BOT_CHECK.search(" ".join([field.get("label") or "", *(field.get("options") or [])])))


# Greenhouse's "Employment" block (company-name-0, title-0, start-date-month-0 ... current-role-0_1) is the
# candidate's current job, not the hiring company and not the education dates its labels look like.
_EMPLOYMENT_KEY = re.compile(r"^(company-name|title|start-date-month|start-date-year|end-date-month|end-date-year|current-role)-0(?:_1)?$")


def employment_value(field: dict, a: dict) -> tuple[str | None, str] | None:
    """(value, note) for a field of that block (value None = the profile lacks it), else None."""
    m = _EMPLOYMENT_KEY.match(field.get("key") or "")
    if not m:
        return None
    from datetime import datetime
    now = datetime.now()  # end date: hidden once "current role" is ticked; this month if it still shows
    v = {"company-name": a.get("current_company"), "title": a.get("current_title"),
         "start-date-month": a.get("current_job_start_month"), "start-date-year": a.get("current_job_start_year"),
         "end-date-month": now.strftime("%B"), "end-date-year": str(now.year), "current-role": "yes"}[m.group(1)]
    return (str(v) if v not in (None, "") else None), "current job (employment section)"


_INDIA = re.compile(r"\bindia\b|bengaluru|bangalore|hyderabad|pune|mumbai|gurgaon|gurugram|noida|delhi|chennai|"
                    r"kolkata|ahmedabad|jaipur|kochi|chandigarh", re.I)
_ABROAD = re.compile(r"united states|america|united kingdom|britain|england|\beurope|\beu\b|canada|australia|"
                     r"singapore|hong kong|germany|france|netherlands|ireland|spain|poland|japan|korea|israel|"
                     r"\buae\b|dubai|switzerland|sweden|mexico|brazil|new zealand", re.I)
_US_UK = re.compile(r"\bU\.?S\.?A?\b|\bUK\b|\bU\.K\.")  # case-sensitive: "require us to sponsor" isn't the US


def _where(label: str, job: dict | None) -> str | None:
    """'india' / 'abroad' for a work-permission question: the country it names, else the job's location."""
    if _INDIA.search(label):
        return "india"
    if _ABROAD.search(label) or _US_UK.search(label):
        return "abroad"
    loc = str((job or {}).get("location") or "")
    if _INDIA.search(loc):
        return "india"
    if _ABROAD.search(loc) or _US_UK.search(loc):
        return "abroad"
    # Any other named place (San Francisco, CA; Toronto; Lehi, UT…) is outside India. Just "Remote",
    # "Anywhere" or nothing: let the LLM decide from the job description.
    rest = re.sub(r"remote|anywhere|worldwide|global|hybrid|on-?site|flexible|[^a-z]+", " ", loc.lower()).strip()
    return "abroad" if rest else None


def _norm(s) -> str:
    return re.sub(r"[^a-z0-9+]+", " ", str(s or "").lower()).strip()


def best_option(value, options: list[str]) -> str | None:
    """Pick the option that matches value: exact, then starts-with, then whole-word contains."""
    if value in (None, "") or not options:
        return None
    v = _norm(value)
    norm = [(_norm(o), o) for o in options]
    for n, o in norm:
        if n == v:
            return o
    for n, o in norm:
        if n.startswith(v + " ") or n.startswith(v):
            return o
    for n, o in norm:
        if re.search(rf"\b{re.escape(v)}\b", n):
            return o
    for n, o in norm:
        if n and re.search(rf"\b{re.escape(n)}\b", v):
            return o
    return None


def _years_option(years: float, options: list[str]) -> str | None:
    """'1+ Years' / '1-2 years' / '0-1 Years' style bands: the band that contains `years`."""
    best = None
    for o in options:
        n = _norm(o)
        if "fresher" in n:
            if years < 0.5:
                return o
            continue
        m = re.match(r"(\d+(?:\.\d+)?)\s*(?:-|to)\s*(\d+(?:\.\d+)?)", n)
        if m and float(m.group(1)) <= years < float(m.group(2)):
            return o
        m = re.match(r"(\d+(?:\.\d+)?)\s*\+", n)
        if m and float(m.group(1)) <= years and (best is None or float(m.group(1)) > best[0]):
            best = (float(m.group(1)), o)
    return best[1] if best else None


def _yes_no(text) -> str | None:
    t = _norm(text)
    if t.startswith(("yes", "y ")) or t == "y":
        return "Yes"
    if t.startswith(("no", "n ")) or t == "n":
        return "No"
    return None


def _num(text) -> str:
    m = re.search(r"\d+(?:\.\d+)?", str(text or ""))
    return m.group(0) if m else ""


def _profile() -> tuple[dict, dict]:
    prof = store.to_plain(store.read_yaml(settings.PROFILE) or {})
    return prof.get("application_answers") or {}, prof.get("candidate") or {}


def rule_value(label: str, ftype: str, options: list[str], a: dict, job: dict | None = None) -> tuple[object, str] | None:
    """(value, note) from the profile for well-known questions, or None (then the LLM answers)."""
    L = label.lower()
    name = str(a.get("full_name") or "").split()
    exp = float(_num(a.get("total_experience_years")) or 0)

    def opt(v):
        return best_option(v, options) if options else v

    if re.search(r"preferred (first )?name", L):
        return (name[0] if name else None), ""
    if re.search(r"first name|given name", L):
        return (name[0] if name else None), ""
    if re.search(r"last name|surname|family name", L):
        return (" ".join(name[1:]) if len(name) > 1 else None), ""
    if re.search(r"^(full )?name\b|your name|full name", L):
        return a.get("full_name"), ""
    # Contact fields only for short, direct labels: "Please email me about openings" or "years using
    # Git(Hub)" or a policy text that mentions phones aren't asking for the address itself.
    short = len(L) <= 45 and "?" not in L and not re.search(r"years|experience|policy|please|agree|consent", L)
    if short and re.search(r"e-?mail", L):
        return a.get("email"), ""
    if short and re.search(r"phone|mobile|contact number", L):
        return a.get("phone"), ""
    if short and re.search(r"linkedin", L):
        return a.get("linkedin"), ""
    if short and re.search(r"github", L):
        return a.get("github"), ""
    if short and re.search(r"portfolio|personal (web)?site|^website|other website", L):
        return a.get("portfolio"), ""
    if re.search(r"twitter|x\.com", L):
        return None, ""
    if ftype in ("combobox", "select") and re.fullmatch(r"country", L.strip()):
        return opt("India"), ""
    # Only a short "Location / City" question: "geographic location" inside a salary question isn't one.
    # \b both sides: "ethni-city" isn't a city question.
    if re.search(r"\b(location|city)\b", L) and len(L) <= 60 \
            and not re.search(r"prefer|relocat|applying for|willing|salary|compensation|office|secondary", L):
        if options:  # a country list: "India"; anything else (offices, US states): the LLM decides
            pick = best_option(a.get("current_city"), options) or best_option("India", options)
            return (pick, "") if pick else None
        return a.get("current_city"), ""
    if re.search(r"current (company|employer|organi[sz]ation)|^company$|^org", L):
        return a.get("current_company"), ""
    if re.search(r"designation|current (job )?title|current role|job title", L):
        return a.get("current_title"), ""
    numeric_only = bool(re.search(r"lakh|\blpa\b|in days|numeric|number of days", L))
    # The notice PERIOD, not a "Privacy / GDPR / Data Protection Notice" to acknowledge.
    if re.search(r"notice", L) and not re.search(r"privacy|gdpr|data protection|acknowledg|policy|notices", L):
        n = str(a.get("notice_period") or "")
        if re.search(r"immediate", n, re.I):
            return ("0" if numeric_only else "Immediate"), ""
        days = _num(n)
        return ((days if numeric_only else (f"{days} days" if days and n.strip() == days else n)) or None), ""
    generic_exp = re.search(r"(total|relevant|overall)\s+(professional\s+|work\s+)?experience"
                            r"|^(how many )?years of (total |professional |work )?experience( do you have)?\??$"
                            r"|^(professional |work )?experience( \(years\))?\??$", L.strip())
    if generic_exp:
        if options:
            return _years_option(exp, options), "counts internships"
        return (str(int(exp)) if exp == int(exp) else str(exp)), "counts internships"
    for pattern, key in ((r"current (ctc|salary|compensation)|present ctc", "current_ctc_lpa"),
                         (r"expected (ctc|salary|compensation)", "expected_ctc_lpa")):
        if re.search(pattern, L):
            if _where(label, job) != "india":  # INR lakh figures only fit Indian jobs; else the LLM converts
                return None
            v = _num(a.get(key))
            return ((v if numeric_only or ftype != "textarea" else f"{v} LPA") if v else None), ""
    if re.search(r"relocat", L) and options:
        pick = opt(_yes_no(a.get("willing_to_relocate")))
        return (pick, "") if pick else None
    # Work permission: the country the question names, else the job's country. India: authorized, no
    # sponsorship. Anywhere else: not authorized, needs sponsorship (the candidate's own answer).
    if re.search(r"sponsor|(require|need)s? (a )?visa|visa (support|sponsorship)|work permit|"
                 r"right to work support", L):
        where = _where(label, job)
        if where is None:
            return None
        want = "Yes" if where == "abroad" else "No"
        if options:
            pick = opt(want)
            return (pick, "") if pick else None
        return ("Yes, I will need visa sponsorship" if want == "Yes" else "No"), ""
    if re.search(r"authori[sz]ed to work|work authori[sz]ation|legally (allowed|eligible)|right to work|"
                 r"eligible to work|work rights|permitted to work", L):
        where = _where(label, job)
        if where is None:
            return None
        if options:
            pick = opt("Yes" if where == "india" else "No")
            return (pick, "") if pick else None
        return (a.get("work_authorization_india") if where == "india" else a.get("work_authorization_abroad")), ""
    # \bsource\b: "third-party resources" in a consent text isn't a "how did you hear" question.
    if re.search(r"how did you (hear|come to know|find)|\bsource\b|referr?al source", L) and options:
        pick = None
        for want in (a.get("how_did_you_hear"), "Website", "Company website", "Careers page", "Job board", "Other"):
            pick = pick or best_option(want, options)
        return (pick, "") if pick else None
    if EEO.search(L):
        # The candidate's own answers where they gave one; otherwise the form's decline option.
        mine = []
        if re.search(r"pronoun", L):
            mine = [a.get("pronouns"), "He/Him", "He"]
        elif re.search(r"hispanic|latin[oa]", L):
            mine = [a.get("hispanic_latino"), "No", "Not Hispanic or Latino"]
        elif re.search(r"gender|\bsex\b", L):
            mine = [a.get("gender"), "Male", "Man"]
        elif re.search(r"race|ethnic", L):
            mine = [a.get("race_ethnicity"), "Asian"]
        elif re.search(r"veteran", L):
            mine = [a.get("veteran_status"), "I am not a protected veteran", "Not a protected veteran", "No"]
        elif re.search(r"disabilit", L):
            mine = [a.get("disability_status"), "No, I do not have a disability", "No, I don't have a disability", "No"]
        mine = [m for m in mine if m]
        if mine and not options:
            return mine[0], ""
        for want in mine + [a.get("eeo_default"), "Prefer not to say", "Decline to self-identify",
                            "I don't wish to answer", "Decline", "Prefer not"]:
            pick = best_option(want, options) if options else None
            if pick:
                return pick, ""
        return None, ""
    if re.search(r"school|university|college|institut", L):
        # "Did you graduate from a 4 year university?" is a yes/no question, and "Law School Class Rank"
        # isn't asking for the name: only "School", "University name", "Which college…" are.
        if re.match(r"\s*(did|do|does|have|has|are|were|is|will|can)\b", L) or \
                re.search(r"rank|transcript|gpa|grade|year|degree in|law school|high school", L) or \
                (options and best_option("Yes", options) and best_option("No", options)):
            return None
        if options:
            pick = best_option(a.get("university"), options)
            return (pick, "") if pick else None
        return a.get("university"), ""
    if re.fullmatch(r"degree", L.strip()) or re.search(r"highest (degree|qualification)", L):
        if options:
            return best_option("Bachelor's Degree", options) or best_option(a.get("highest_degree"), options), ""
        return a.get("highest_degree"), ""
    if re.search(r"discipline|major|field of study|branch|speciali[sz]ation", L):
        if options:
            return (best_option(a.get("discipline"), options) or best_option("Computer Science", options)), \
                   "closest option to your discipline"
        return a.get("discipline"), ""
    if re.search(r"start (date )?month", L):
        return opt(a.get("education_start_month")), ""
    if re.search(r"start (date )?year", L):
        return str(a.get("education_start_year") or "") or None, ""
    if re.search(r"end (date )?month|graduation month", L):
        return opt(a.get("education_end_month")), ""
    if re.search(r"end (date )?year|graduation year|year of (passing|graduation)", L):
        return str(a.get("education_end_year") or a.get("graduation_year") or "") or None, ""
    if re.search(r"\bc?gpa\b|cgpa", L):
        if re.search(r"\(graduate\)|graduate gpa|doctor|phd|master|post-?grad", L) and not re.search(r"undergrad", L):
            if options:  # no graduate or doctoral degree
                pick = next((best_option(w, options) for w in ("Not applicable", "Other/Not Applicable", "N/A")
                             if best_option(w, options)), None)
                return (pick, "no graduate/doctoral degree") if pick else None
            return "N/A", "no graduate/doctoral degree"
        gpa = a.get("cgpa")
        if not gpa:
            return None, ""
        if options:
            pick = best_option(gpa, options)
            if not pick and any("out of 4" in _norm(o) for o in options):
                # 7.6/10 -> about 3.0/4.0: a rough linear conversion; the nearest option at or below it.
                g4 = round(float(_num(gpa)) / float(_num(a.get("cgpa_scale")) or 10) * 4, 1)
                best = None
                for o in options:
                    m = re.match(r"\s*(\d(?:\.\d+)?)\s*out of 4", o, re.I)
                    if m and float(m.group(1)) <= g4 and (best is None or float(m.group(1)) > best[0]):
                        best = (float(m.group(1)), o)
                pick = best[1] if best else None
            return (pick, f"CGPA {gpa}/{a.get('cgpa_scale') or 10} on a 4.0 scale (linear)") if pick else None
        return str(gpa), ""
    # "Intermediate" = class 12 in India, but not in "Beginner / Intermediate / Advanced".
    if re.search(r"12th|class xii|class 12|higher secondary|intermediate", L) \
            and not re.search(r"beginner|advanced|expert|proficien|level", L):
        return (str(a.get("class_12_percent")) if a.get("class_12_percent") else None), ""
    if re.search(r"10th|class x\b|class 10|secondary school|matric", L):
        return (str(a.get("class_10_percent")) if a.get("class_10_percent") else None), ""
    return None


_PROMPT = """You fill in a job application for the candidate below. Answer each question using ONLY
facts from the CV and profile. Never invent experience, employers, numbers, dates or preferences.

Rules:
- Free-text questions ("why us", "describe a project/bug", "how do you use AI", "what would you
  change with AI"): first person, specific, max 100 words, built from the CV's real projects and
  experience and the job description. A one-word question gets one word.
- Questions with options: reply with one option copied exactly from the list.
- Work permission, visas, salary and relocation depend on the job's country (shown below) and the
  profile: in India he is authorized; anywhere else he needs visa sponsorship. Salary for a job
  outside India: use the profile's figure for that currency (yearly, or divide by 12 for monthly).
- Mention the CGPA or degree only when the question asks for it.
- If the answer is a fact about him that the CV/profile doesn't state (e.g. "did you know us before",
  relatives at the company), set "value": null and "needs_user": true. Never guess those.
- Yes/No about willingness or eligibility: answer from the profile; if it doesn't cover it, needs_user.

Return ONLY JSON: {{"answers": {{"<key>": {{"value": <string or null>, "needs_user": <bool>, "reason": "<short>"}}}}}}

Job: {title} at {company} (location: {location})
Job description (excerpt):
{jd}

Candidate profile:
{profile}

Candidate CV:
{cv}

Questions:
{questions}
"""


def answer_fields(fields: list[dict], job: dict, jd_text: str, resume_pdf: str | None) -> dict:
    """Fill value/source/note on each field. Returns {fields, consent, needs, drafts}."""
    a, cand = _profile()
    out, consent, open_q = [], [], []
    for f in fields:
        f = {**f, "value": None, "source": "empty", "note": ""}
        label, ftype = f["label"], f["type"]
        if ftype == "file":
            if re.search(r"resume|cv", label, re.I) and resume_pdf:
                f.update(value=resume_pdf, source="resume")
            out.append(f)
            continue
        # A group of checkboxes ("Are you authorized…? [ ] Yes, no visa needed [ ] No, I need support") is a
        # choice question like a radio group, not a consent box: never just "tick" it.
        if ftype == "checkbox" and len(f.get("options") or []) > 1:
            ftype = "radio_like"
        if is_bot_check(f):
            f.update(source="need", note="are-you-human / anti-bot question: answer it yourself")
            out.append(f)
            continue
        emp = employment_value(f, a)
        if emp is not None:
            value, note = emp
            if value and f.get("options"):
                value = best_option(value, f["options"])
            f.update(value=value, source="profile" if value else ("need" if f["required"] else "empty"), note=note)
            out.append(f)
            continue
        if ftype == "checkbox":
            if MARKETING.search(label) and not f["required"]:
                f["note"] = "marketing opt-in: left unticked"
            elif f["required"] or CONSENT.search(label):
                f.update(value="yes", source="profile", note="consent: ticked")
                consent.append(label)
            out.append(f)
            continue
        hit = rule_value(label, ftype, f.get("options") or [], a, job)
        opts = f.get("options") or []
        if hit is not None and hit[0] not in (None, "") and opts:
            match = best_option(hit[0], opts)
            # A rule answer that isn't one of the question's options is a misfire ("Gurugram" for a race
            # question, "15 days" for a privacy notice): drop it and let the LLM pick a real option.
            hit = (match, hit[1]) if match else None
        if hit is not None:
            value, note = hit
            if value not in (None, ""):
                f.update(value=str(value), source="profile", note=note)
            else:
                f.update(source="need" if f["required"] else "empty")
            out.append(f)
            continue
        out.append(f)
        if ONLY_YOU.search(label):
            f.update(source="need" if f["required"] else "empty", note="only you know this")
            continue
        open_q.append(f)

    if open_q and llm.available():
        cv = settings.CV.read_text(encoding="utf-8") if settings.CV.exists() else ""
        prof_lines = "\n".join(f"- {k}: {v}" for k, v in a.items() if v not in (None, ""))
        prof_lines += f"\n- target_roles: {cand.get('target_roles')}\n- locations: {cand.get('locations')}"
        qs = "\n".join(
            f'- key "{q["key"]}" ({q["type"]}{", required" if q["required"] else ""}): {q["label"]}'
            + (f"\n  options: {json.dumps(q['options'][:40], ensure_ascii=False)}" if q.get("options") else "")
            for q in open_q)
        try:
            data = llm.ask_json(_PROMPT.format(title=job.get("title", ""), company=job.get("company", ""),
                                               location=job.get("location") or "not stated",
                                               jd=(jd_text or "")[:3500], profile=prof_lines, cv=cv[:6000], questions=qs))
            answers = data.get("answers", {})
        except Exception as e:  # LLM down: leave the questions to the user
            answers = {}
            for q in open_q:
                q["note"] = f"AI draft failed ({type(e).__name__}); fill in yourself"
        for q in open_q:
            ans = answers.get(q["key"]) or {}
            val = ans.get("value")
            if q.get("options") and val:
                val = best_option(val, q["options"])
            if val and not ans.get("needs_user"):
                q.update(value=str(val), source="draft", approved=False, note=ans.get("reason", "")[:120])
            else:
                q.update(source="need" if q["required"] else "empty",
                         note=(ans.get("reason") or q.get("note") or "only you can answer this")[:120])
    else:
        for q in open_q:
            q.update(source="need" if q["required"] else "empty", note="no AI key set: fill in yourself")

    return {
        "fields": out,
        "consent": consent,
        "needs": sum(1 for f in out if f["required"] and f["source"] == "need"),
        "drafts": sum(1 for f in out if f["source"] == "draft"),
    }
