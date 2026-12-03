"""Fill a live form from saved answers, then answer and fill the questions that only appear once
others are answered (Greenhouse asks "Please identify your race" after "Hispanic/Latino? No";
"If not, where are you located?" after "No"). Used by the form window and by automatic apply."""

import re

from . import answers, filler, reader


def _merge(live: list[dict], saved: list[dict]) -> list[dict]:
    """Saved answers onto the live form, by field key then by label (forms change; old batches have no selectors)."""
    by_key = {f.get("key"): f for f in saved}
    by_label = {answers._norm(f.get("label")): f for f in saved}
    out = []
    for f in live:
        s = by_key.get(f["key"]) or by_label.get(answers._norm(f["label"]))
        out.append({**f, "value": s.get("value") if s else None})
    return out


def _is_resume(f: dict) -> bool:
    return f["type"] == "file" and bool(re.search(r"resume|cv", f["label"], re.I) or f["key"] == "resume")


def _new_fields(page, known: set[str]) -> list[dict]:
    """Fields on the page now that weren't there before (dropdown options read only for those)."""
    new = [f for f in page.evaluate(reader._COLLECT)["fields"] if f["key"] not in known]
    for f in new:
        if f["type"] == "combobox":
            f["options"] = reader._combobox_options(page, f["selector"])
            f["search"] = not f["options"] or len(f["options"]) >= 80
            if len(f["options"]) >= 80:
                f["options"] = []
    return new


def fill_form(page, saved: list[dict], job: dict, resume_pdf: str | None, jd_text: str = "", rounds: int = 3) -> dict:
    """{fields, added, problems, missing, bot_check}. `job` needs company/title/location for the AI
    answers of new questions. bot_check: labels of are-you-human / anti-bot questions on the form."""
    fields = _merge(reader.read_page(page)["fields"], saved)
    for f in fields:
        if _is_resume(f) and resume_pdf:
            f["value"] = resume_pdf
    problems = list(filler.fill(page, fields).get("problems", []))
    added: list[dict] = []
    if not jd_text and job.get("job_id"):
        from .. import jd
        jd_text = (jd.get(job["job_id"]) or {}).get("text", "")
    for _ in range(rounds):
        new = _new_fields(page, {f["key"] for f in fields})
        if not new:
            break
        ans = answers.answer_fields(new, {"title": job.get("role") or job.get("title"), **job}, jd_text, resume_pdf)["fields"]
        problems += filler.fill(page, ans).get("problems", [])
        fields += ans
        added += ans
    return {"fields": fields, "added": added, "problems": problems,
            "missing": filler.unfilled_required(page, fields),
            "bot_check": [f["label"] for f in fields if answers.is_bot_check(f)]}
