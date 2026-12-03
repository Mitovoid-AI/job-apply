"""Prepare applications with Claude agents as the LLM: no API key, no CLI sign-in.

The resume tailor (career-ops-cli/tailor.py: same templates, same prompts, same one-page fitting) and
the form-answer drafts run unchanged. Each LLM request they make is saved as a prompt file; a Claude
agent writes the answer file; running the step again replays the saved answers and goes on to the next
request. Resumes compile with the engine the tailor finds first (Tectonic, then pdflatex) under a
per-job name, so jobs never overwrite each other. Nothing is submitted.

    python -m backend.claude_prepare split <targets.json>   # job.json per job + half-1.json / half-2.json
    python -m backend.claude_prepare step <job_id>          # one step; last line: ASK <prompt> <answer> | DONE <state> | ERROR <msg>
    python -m backend.claude_prepare status <half-N.json>
    python -m backend.claude_prepare recheck <half-N.json>  # real page counts; flags 2-page resumes for a rebuild

Exit codes for step: 0 done, 3 needs an answer, 1 error.
"""

import contextlib
import hashlib
import io
import json
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from . import apply, bulk, jd, jobs, llm, prepare, runners, settings, store
from .forms import reader

ROOT = settings.DATA / "bulk" / "claude"
BATCH = "bulk-2026-11-25"


class NeedAnswer(BaseException):  # BaseException: the tailor's own `except Exception` must not swallow it
    def __init__(self, prompt_path: Path, answer_path: Path):
        super().__init__(str(prompt_path))
        self.prompt_path, self.answer_path = prompt_path, answer_path


def _ask(d: Path, prompt: str) -> str:
    sha = hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:16]
    ans = d / "answers" / f"{sha}.txt"
    if ans.exists() and ans.read_text(encoding="utf-8").strip():
        return ans.read_text(encoding="utf-8").strip()
    (d / "ask").mkdir(parents=True, exist_ok=True)
    ans.parent.mkdir(parents=True, exist_ok=True)
    p = d / "ask" / f"{sha}.prompt.md"
    p.write_text(prompt, encoding="utf-8")
    raise NeedAnswer(p, ans)


class _FakeClient:
    """Stands in for the tailor's OpenAI client: answers come from the agent's answer files."""
    def __init__(self, d: Path):
        def create(model=None, messages=None, **kw):
            prompt = "\n\n".join(str(m.get("content", "")) for m in messages or [])
            text = _ask(d, prompt)
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text))])
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=create))


def _load_tailor():
    if str(settings.TAILOR_DIR) not in sys.path:
        sys.path.insert(0, str(settings.TAILOR_DIR))
    with contextlib.redirect_stdout(io.StringIO()):
        import tailor  # noqa: PLC0415 - the user's resume tailor repo
    return tailor


def _jd_text(job: dict) -> str:
    text = (jd.ensure(job) or {}).get("text") or ""
    return f"{job['title']} at {job['company']}\nLocation: {job.get('location') or ''}\n\n{text[:12000]}"


def _claude_resume(job: dict, d: Path, tailor) -> dict:
    jd_text = _jd_text(job)
    analysis = tailor.analyze_jd(jd_text)
    archetype = analysis.get("role_archetype")
    base_key = archetype if archetype in tailor.TEMPLATE_MAP else tailor.DEFAULT_BASE
    library = tailor.load_projects()
    info = tailor.base_project_info((tailor.TEMPLATES / tailor.TEMPLATE_MAP[base_key]).read_text(encoding="utf-8"), library)
    ranked = tailor.rank_projects(jd_text, analysis, base_key, info, library)
    pdf_path, result = tailor.run_tailor(jd_text, analysis, base_key, ranked["picks"], f"cv-ashutosh-{job['id']}")
    limit = tailor.PAGE_LIMIT.get(base_key, 1)
    if result["page_count"] > limit:
        raise RuntimeError(f"resume is {result['page_count']} pages (limit {limit}) after all shrink attempts")
    dst = settings.DATA / "resumes" / f"{job['id']}.pdf"
    dst.parent.mkdir(exist_ok=True)
    shutil.copy2(pdf_path, dst)
    entry = runners._ensure_tracked(job)
    meta = {"base": tailor.BASE_LABELS.get(base_key, base_key), "page_count": result["page_count"], "page_limit": limit,
            "projects": result.get("kept", []), "dropped": result.get("dropped", []), "built_by": "claude",
            "engine": getattr(tailor, "_LATEX_ENGINE", None), "keywords": analysis.get("keywords", [])[:20],
            "built_at": datetime.now().isoformat(timespec="seconds")}
    jobs.update_entry(entry["id"], {"resume_pdf": str(dst), "resume_meta": meta})
    return {"pdf": str(dst), **meta}


def _setup(d: Path, job: dict):
    bulk.BATCH = BATCH
    bulk.PROGRESS = settings.DATA / "bulk" / f"progress-{BATCH}.json"
    bulk.LOG = settings.DATA / "bulk" / f"log-{BATCH}.txt"
    tailor = _load_tailor()
    tailor.client = _FakeClient(d)
    runners.resume = lambda j, jd_file=None: _claude_resume(j, d, tailor)
    prepare._batch_name = lambda: BATCH

    def ask_json(prompt: str) -> dict:
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", _ask(d, prompt).strip())
        m = re.search(r"\{.*\}", raw, re.S)
        if not m:
            raise RuntimeError("the answer file has no JSON object")
        return json.loads(m.group(0))
    llm.ask_json = ask_json
    llm.available = lambda: True

    def read_form(url, source, browser=None):  # read the live form once per job
        f = d / "form.json"
        if f.exists():
            return json.loads(f.read_text(encoding="utf-8"))
        data = _orig_read_form(url, source, browser)
        f.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return data
    reader.read_form = read_form
    return tailor


_orig_read_form = reader.read_form


def _batch_job(job_id: str) -> dict | None:
    b = apply.get_batch(BATCH) or {}
    return next((x for x in b.get("jobs", []) if x.get("job_id") == job_id), None)


def _finish(job: dict, n: int) -> str:
    """Same as bulk apply: approve drafts (the user reviews before submitting), record needs."""
    bj = next((x for x in (apply.get_batch(BATCH) or {}).get("jobs", []) if x.get("n") == n), None) or {}
    drafts = [f["key"] for f in bj.get("fields", []) if f.get("source") == "draft" and not f.get("approved")]
    if drafts:
        apply.update_job(BATCH, n, [{"key": k, "approved": True} for k in drafts], None)
    needs = [f["label"] for f in bj.get("fields", []) if apply._field_needs(f)]
    state = "needs_you" if needs else "prepared"
    bulk.record(job["id"], state=state, step="prepare", n=n, needs=needs, drafts=len(drafts), resume_by="claude",
                resume_pdf=bj.get("resume_pdf"), reason=f"{len(needs)} required answer(s) only you can give" if needs else "")
    bulk.log(f"{'NEEDS YOU' if needs else 'prepared':<15} {job['company']} | {job['title'][:50]} (Claude resume, {len(drafts)} AI answers)")
    return state


def step(job_id: str) -> int:
    d = ROOT / job_id
    job = json.loads((d / "job.json").read_text(encoding="utf-8"))
    tailor = _setup(d, job)
    prog = (store.read_json(bulk.PROGRESS, {}) or {}).get(job_id, {})
    entry = runners._ensure_tracked(job)
    by_claude = (entry.get("resume_meta") or {}).get("built_by") == "claude" and Path(entry.get("resume_pdf") or "").exists()
    noise = io.StringIO()
    try:
        with contextlib.redirect_stdout(noise):
            bj = _batch_job(job_id)
            if prog.get("state") in ("prepared", "needs_you") and bj:
                if by_claude:  # nothing left to do
                    print_state = prog["state"]
                else:  # answers are done: only the resume is rebuilt with Claude
                    out = _claude_resume(job, d, tailor)

                    def change(b):
                        for x in b.get("jobs", []):
                            if x.get("job_id") == job_id:
                                x["resume_pdf"] = out["pdf"]
                                for f in x.get("fields", []):
                                    if f.get("type") == "file" and re.search(r"resume|cv", f.get("label", ""), re.I):
                                        f["value"] = out["pdf"]
                        return b
                    store.update_json(settings.APPLY_DIR / f"{BATCH}.json", {}, change)
                    bulk.record(job_id, resume_by="claude", resume_pdf=out["pdf"])
                    bulk.log(f"{'resume rebuilt':<15} {job['company']} | {job['title'][:50]} (Claude)")
                    print_state = prog["state"]
            else:
                if not by_claude and entry.get("resume_pdf"):
                    jobs.update_entry(entry["id"], {"resume_pdf": None})  # rebuild it with Claude
                res = prepare.prepare_job(job, evaluate=False)
                print_state = _finish(job, res["n"])
    except NeedAnswer as q:
        (d / "log.txt").open("a", encoding="utf-8").write(noise.getvalue())
        print(f"ASK {q.prompt_path} {q.answer_path}")
        return 3
    except (Exception, SystemExit) as e:  # noqa: BLE001 - the tailor exits with sys.exit on errors
        (d / "log.txt").open("a", encoding="utf-8").write(noise.getvalue())
        msg = re.sub(r"\s+", " ", str(e) or type(e).__name__)[:300]
        bulk.record(job_id, state="failed", step="prepare", reason=f"claude path: {msg}")
        bulk.log(f"FAILED prepare  {job['company']} | {job['title'][:50]}: {msg[:120]}")
        print(f"ERROR {msg}")
        return 1
    (d / "log.txt").open("a", encoding="utf-8").write(noise.getvalue())
    print(f"DONE {print_state}")
    return 0


def split(targets_path: str) -> None:
    data = json.load(open(targets_path, encoding="utf-8"))
    targets = data["jobs"]
    by_id = {j["id"]: j for j in jobs.list_jobs()}
    mid = len(targets) // 2  # same split as `bulk --half`
    for name, part in (("half-1", targets[:mid]), ("half-2", targets[mid:])):
        ids = []
        for t in part:
            job = by_id.get(t["id"])
            if not job:
                continue
            (ROOT / t["id"]).mkdir(parents=True, exist_ok=True)
            (ROOT / t["id"] / "job.json").write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
            ids.append(t["id"])
        (ROOT / f"{name}.json").write_text(json.dumps(ids, indent=0), encoding="utf-8")
        print(name, len(ids), "jobs")


def recheck(half_path: str) -> None:
    """Real page counts (pypdf) for this half's Claude resumes: fix resume_meta.page_count, and flag
    over-limit ones (built before the tailor's Tectonic page-count fix) so `step` rebuilds the resume."""
    from pypdf import PdfReader
    ids = set(json.load(open(half_path, encoding="utf-8")))
    redo = []
    for e in jobs.load_pipeline():
        pdf, meta = e.get("resume_pdf") or "", dict(e.get("resume_meta") or {})
        if Path(pdf).stem not in ids or meta.get("built_by") != "claude" or not Path(pdf).exists():
            continue
        n = len(PdfReader(pdf).pages)
        meta["page_count"] = n
        if n > (meta.get("page_limit") or 1):
            meta["built_by"] = "claude-overflow"  # step sees "not built by claude" and rebuilds only the resume
            redo.append(Path(pdf).stem)
        jobs.update_entry(e["id"], {"resume_meta": meta})
    print(json.dumps({"rebuild": redo}))


def status(half_path: str) -> None:
    from collections import Counter
    ids = json.load(open(half_path, encoding="utf-8"))
    prog = store.read_json(settings.DATA / "bulk" / f"progress-{BATCH}.json", {}) or {}
    st = Counter(((prog.get(i) or {}).get("state", "pending"), (prog.get(i) or {}).get("resume_by", "-")) for i in ids)
    print(json.dumps({f"{s} / resume by {r}": n for (s, r), n in sorted(st.items())}, indent=1))


if __name__ == "__main__":
    cmd, arg = sys.argv[1], sys.argv[2]
    sys.exit({"split": lambda: split(arg) or 0, "step": lambda: step(arg), "status": lambda: status(arg) or 0,
              "recheck": lambda: recheck(arg) or 0}[cmd]())
