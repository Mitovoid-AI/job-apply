"""Bulk apply: a tailored resume, filled form and Submit for every job in a frozen target list, in parallel.

    python -m backend.bulk run data/bulk/targets-2026-11-25.json [--workers 4] [--windows 3]
    python -m backend.bulk status data/bulk/targets-2026-11-25.json

The user picked the list and asked for every job on it to be submitted; nothing outside it is touched.
LLM calls (resume tailor + form-answer drafts) go through backend.claude_bridge, i.e. the signed-in
Claude Code CLI, for this process only. Jobs of one company are prepared one after another (the tailor
names its output after the company), and each resume is copied to data/resumes/<job id>.pdf.

Preparing feeds a queue that the submit windows work through. A job is submitted only when no required
field is empty and no CAPTCHA shows (window._auto_submit); otherwise it ends as "needs_you" with the
reason. Questions only the user can answer are never guessed, unless the user asked for that (--guess:
answered from the profile; never ID numbers, birth date, file uploads or are-you-human questions). Progress lives in
data/bulk/progress-<batch>.json, so a stopped run picks up where it left off.
"""

import argparse
import contextlib
import json
import os
import queue
import random
import re
import shutil
import sys
import threading
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path

from . import apply, claude_bridge, jd, jobs, prepare, runners, settings, store, window
from .forms import filler, reader

_print_lock = threading.Lock()
# The LLM provider's own limits (Groq free tier: 8,000 tokens/minute, 1,000 requests/day for this key).
# Per day: pause the run until it resets. Per minute: wait and retry the job. Too large: shorter description.
_DAILY = re.compile(r"per day|\bTPD\b|\bRPD\b|quota|insufficient.?credit", re.I)
_MINUTE = re.compile(r"per minute|\bTPM\b|\bRPM\b|rate.?limit|\b429\b", re.I)
_TOO_LARGE = re.compile(r"request too large|context length|maximum context|too many tokens", re.I)
# No internet / provider unreachable: wait and retry, never mark the job failed for it.
_NETWORK = re.compile(r"APIConnectionError|connection error|ConnectError|ConnectTimeout|timed out|getaddrinfo|"
                      r"temporary failure in name resolution|network is unreachable|Max retries exceeded|"
                      r"RemoteProtocolError|ERR_INTERNET_DISCONNECTED|ERR_NAME_NOT_RESOLVED|ERR_NETWORK_CHANGED", re.I)
_wait = {"s": 0}  # seconds the provider said to wait (daily limit)


def _retry_after(msg: str) -> int:
    m = re.search(r"try again in\s*(?:(\d+)h)?\s*(?:(\d+)m(?!s))?\s*(?:([\d.]+)s)?", msg, re.I)
    if not m or not any(m.groups()):
        return 1800
    h, mi, s = (float(x) if x else 0 for x in m.groups())
    return int(h * 3600 + mi * 60 + s)
_stop = threading.Event()  # Claude needs the user (sign-in / usage limit): stop preparing


def log(msg: str) -> None:
    line = f"{datetime.now():%H:%M:%S} {msg}"
    with _print_lock:
        print(line, flush=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")


def record(job_id: str, **kw) -> None:
    def change(p):
        p.setdefault(job_id, {}).update(kw, at=datetime.now().isoformat(timespec="seconds"))
        return p
    store.update_json(PROGRESS, {}, change)


def short(e: Exception) -> str:
    return re.sub(r"\s+", " ", str(e)).strip()[:220] or type(e).__name__


# ---------- preparing ----------
_orig_resume = runners.resume
_env_lock = threading.Lock()


@contextlib.contextmanager
def _tailor_env():
    """TAILOR_LLM_EXTRA_BODY, when set, replaces LLM_EXTRA_BODY for the tailor subprocess only. Groq counts input +
    max_completion_tokens against its tokens-per-minute limit, and a reasoning model's resume rewrite needs a
    bigger output cap than the form answers, whose prompts are longer. Run with --workers 1 when using it."""
    extra = os.environ.get("TAILOR_LLM_EXTRA_BODY")
    if not extra:
        yield
        return
    with _env_lock:
        old = os.environ.get("LLM_EXTRA_BODY")
        os.environ["LLM_EXTRA_BODY"] = extra
        try:
            yield
        finally:
            if old is None:
                os.environ.pop("LLM_EXTRA_BODY", None)
            else:
                os.environ["LLM_EXTRA_BODY"] = old


def _resume_unique(job: dict) -> dict:
    # The tailor's own page fetch often gets only the form (Greenhouse); the cached description is complete.
    text = (jd.ensure(job) or {}).get("text") or ""
    src = settings.DATA / "bulk" / "jd" / f"{job['id']}.txt"
    out = None
    for limit in (4000, 2000):  # the free tier rejects one request over 8,000 tokens
        if len(text) >= 300:
            src.parent.mkdir(parents=True, exist_ok=True)
            src.write_text(f"{job['title']} at {job['company']}\nLocation: {job.get('location') or ''}\n\n{text[:limit]}",
                           encoding="utf-8")
        try:
            with _tailor_env():
                out = _orig_resume(job, src if src.exists() else None)
            break
        except Exception as e:  # noqa: BLE001
            if limit == 2000 or not _TOO_LARGE.search(str(e)):
                raise
        finally:
            src.unlink(missing_ok=True)
    dst = settings.DATA / "resumes" / f"{job['id']}.pdf"
    dst.parent.mkdir(exist_ok=True)
    shutil.copy2(out["pdf"], dst)
    entry = runners._ensure_tracked(job)
    jobs.update_entry(entry["id"], {"resume_pdf": str(dst)})
    return {**out, "pdf": str(dst)}


_CLAIM_MINUTES = 45  # a "working" claim older than this is from a runner that died


def _claim(jid: str) -> bool:
    """Mark the job as being prepared by this process, unless it's done or another runner is on it.
    Lets two runs (e.g. Groq on one half, Claude on the other) share one progress file safely."""
    ok = {}

    def change(p):
        cur = p.get(jid) or {}
        st = cur.get("state")
        busy = (st == "working" and cur.get("pid") != os.getpid()
                and datetime.now() - datetime.fromisoformat(cur.get("at", "2000-01-01T00:00:00")) < timedelta(minutes=_CLAIM_MINUTES))
        if st in ("prepared", "needs_you", "applied") or busy:
            ok["v"] = False
            return p
        p[jid] = {**cur, "state": "working", "pid": os.getpid(), "at": datetime.now().isoformat(timespec="seconds")}
        ok["v"] = True
        return p
    store.update_json(PROGRESS, {}, change)
    return ok["v"]


def _prepare_one(job: dict, submit_q: queue.Queue) -> None:
    jid = job["id"]
    if not _claim(jid):
        return
    entry = runners._ensure_tracked(job)
    pdf = entry.get("resume_pdf") or ""
    if pdf and Path(pdf).parent != settings.DATA / "resumes":  # an old, maybe shared, company-named file
        jobs.update_entry(entry["id"], {"resume_pdf": None})
    res = None
    attempt = net_waits = 0
    while attempt < 6:
        if _stop.is_set():
            return
        try:
            res = prepare.prepare_job(job, evaluate=False)
            break
        except Exception as e:  # noqa: BLE001
            full = f"{type(e).__name__}: {e}"
            if _NETWORK.search(full):
                net_waits += 1
                if net_waits > 20:  # ~20 min offline: pause the run, the keep-going loop retries later
                    _stop.set()
                    _wait["s"] = max(_wait["s"], 600)
                    record(jid, state="pending", reason=f"offline: {short(e)}")
                    log("PAUSED          no connection for ~20 min")
                    return
                log(f"waiting 60 s    no connection ({job['company']})")
                time.sleep(60)
                continue
            attempt += 1
            if claude_bridge.stats["stopped"] or isinstance(e, claude_bridge.Stop) or (_DAILY.search(full) and not _TOO_LARGE.search(full)):
                _stop.set()
                _wait["s"] = max(_wait["s"], _retry_after(full))
                record(jid, state="pending", reason=claude_bridge.stats["stopped"] or f"LLM daily limit: {short(e)}")
                log(f"PAUSED          LLM daily limit or sign-in: {short(e)[:160]}")
                return
            if _MINUTE.search(full) and not _TOO_LARGE.search(full) and attempt < 6:
                log(f"waiting 65 s    per-minute LLM limit ({job['company']})")
                time.sleep(65)
                continue
            record(jid, state="failed", step="prepare", reason=short(e))
            log(f"FAILED prepare  {job['company']} | {job['title'][:50]}: {short(e)[:120]}")
            return
    b = apply.get_batch(BATCH) or {}
    bj = next((x for x in b.get("jobs", []) if x.get("n") == res["n"]), None) or {}
    drafts = [f["key"] for f in bj.get("fields", []) if f.get("source") == "draft" and not f.get("approved")]
    if drafts:  # the user asked for everything to go out without review
        apply.update_job(BATCH, res["n"], [{"key": k, "approved": True} for k in drafts], None)
    guessed = _guess_needs(job, res["n"]) if GUESS and any(apply._field_needs(f) for f in bj.get("fields", [])) else []
    if guessed:
        bj = next((x for x in (apply.get_batch(BATCH) or {}).get("jobs", []) if x.get("n") == res["n"]), None) or {}
        log(f"guessed         {job['company']} | {'; '.join(guessed)[:160]}")
    needs = [f["label"] for f in bj.get("fields", []) if apply._field_needs(f)]
    if needs:
        record(jid, state="needs_you", step="prepare", n=res["n"], needs=needs, drafts=len(drafts), guessed=guessed,
               resume_pdf=bj.get("resume_pdf"), reason=f"{len(needs)} required answer(s) only you can give")
        log(f"NEEDS YOU       {job['company']} | {job['title'][:50]}: {', '.join(needs)[:120]}")
        return
    record(jid, state="prepared", n=res["n"], drafts=len(drafts), guessed=guessed, resume_pdf=bj.get("resume_pdf"))
    log(f"prepared        {job['company']} | {job['title'][:50]} ({len(drafts)} AI answers)")
    submit_q.put(jid)


# --guess: the user asked for every remaining required question to be answered from their profile instead of
# waiting for them. Never guessed: ID numbers and birth date (and file uploads, are-you-human questions below).
_NEVER_GUESS = re.compile(r"date of birth|\bdob\b|passport|pan (card|number)|aadhaar|social security|\bssn\b|national id", re.I)
# Where he lives and his right to work: when the profile rules couldn't answer one of these, it's usually because
# no option is true for him ("United States / Canada" only). A guess there would be a false statement: never guessed.
_FACT_Q = re.compile(r"location|country|based in|\breside|residen|citizen|nationality|authori[sz]|eligib|visa|sponsor", re.I)
_GUESS_PROMPT = """The candidate below asked you to answer the remaining required questions of his job application
yourself, without asking him. Give the most plausible answer that fits his profile and CV.
- Never contradict the profile: citizenship, work authorization, visa sponsorship, degree, employers, years
  of experience and salary come from it exactly.
- For a fact the profile doesn't state (heard of the company before, relatives there, state of residence,
  "if other, please specify"), give the most likely answer for him, short and plain.
- A link the profile doesn't have (portfolio piece, assignment URL): use his GitHub or website link.
- Questions with options: reply with exactly one option copied from the list. If no option is true for
  him, reply null: never pick an option that is false for him.
- Free text: first person, at most 60 words.
Return ONLY JSON: {{"answers": {{"<key>": "<answer or null>"}}}}

Job: {title} at {company} (location: {location})

Candidate profile:
{profile}

Candidate CV (excerpt):
{cv}

Questions:
{questions}
"""


def _guess_needs(job: dict, n: int) -> list[str]:
    """Answer job n's still-empty required questions from the profile (--guess). Returns "label = answer" lines."""
    from . import llm
    from .forms import answers
    bj = next((x for x in (apply.get_batch(BATCH) or {}).get("jobs", []) if x.get("n") == n), None) or {}
    qs = [f for f in bj.get("fields", []) if apply._field_needs(f) and f.get("type") != "file"
          and not answers.is_bot_check(f) and not _NEVER_GUESS.search(f.get("label") or "")
          and not _FACT_Q.search(f.get("label") or "")]
    if not qs:
        return []
    a, _ = answers._profile()
    cv = settings.CV.read_text(encoding="utf-8")[:4000] if settings.CV.exists() else ""
    questions = "\n".join(f'- key "{q["key"]}" ({q["type"]}): {q["label"]}'
                          + (f"\n  options: {json.dumps(q['options'][:40], ensure_ascii=False)}" if q.get("options") else "")
                          for q in qs)
    prompt = _GUESS_PROMPT.format(title=job.get("title", ""), company=job.get("company", ""),
                                  location=job.get("location") or "not stated", cv=cv, questions=questions,
                                  profile="\n".join(f"- {k}: {v}" for k, v in a.items() if v not in (None, "")))
    got = {}
    for attempt in range(4):
        try:
            got = llm.ask_json(prompt).get("answers") or {}
            break
        except Exception as e:  # noqa: BLE001
            if _MINUTE.search(str(e)) and not _TOO_LARGE.search(str(e)) and attempt < 3:
                time.sleep(65)
                continue
            log(f"guess failed    {job['company']}: {short(e)[:120]}")
            return []
    edits, done = [], []
    for q in qs:
        v = got.get(q["key"])
        if str(v).strip().lower() in ("null", "none", "n/a", ""):
            continue
        v = answers.best_option(str(v), q["options"]) if q.get("options") else v
        if v not in (None, ""):
            edits.append({"key": q["key"], "value": str(v)})
            done.append(f"{q['label'][:80]} = {str(v)[:80]}")
    if edits:
        apply.update_job(BATCH, n, edits, None)
        keys = {e["key"] for e in edits}

        def label(b):  # so the Apply page says which answers were made up, not "edited by you"
            for x in b.get("jobs", []):
                if x.get("n") == n:
                    for f in x.get("fields", []):
                        if f.get("key") in keys:
                            f["note"] = "made up from your profile (you asked not to be asked)"
            return b
        store.update_json(settings.APPLY_DIR / f"{BATCH}.json", {}, label)
    return done


def _prepare_group(group: list[dict], submit_q: queue.Queue) -> None:
    for job in group:
        if _stop.is_set():
            return
        _prepare_one(job, submit_q)


# ---------- submitting ----------
def _launch(p, i: int):
    return p.chromium.launch_persistent_context(
        str(settings.DATA / f"browser-profile-w{i}"), channel="chrome", headless=False,
        viewport={"width": 1280, "height": 900}, args=["--start-minimized"])


def _submit_one(ctx, jid: str) -> None:
    prog = (store.read_json(PROGRESS, {}) or {}).get(jid, {})
    b = apply.get_batch(BATCH) or {}
    job = next((x for x in b.get("jobs", []) if x.get("n") == prog.get("n")), None)
    if not job:
        record(jid, state="failed", step="submit", reason="not found in the batch")
        return
    if (job.get("result") or {}).get("status") == "submitted":
        record(jid, state="applied")
        return
    page = ctx.new_page()
    try:
        reader.open_form(page, job["url"], window._source(job))
        live = reader.read_page(page)["fields"]
        fields = window._merge(live, job.get("fields", []))
        if job.get("resume_pdf"):
            for f in fields:
                if f["type"] == "file" and (re.search(r"resume|cv", f["label"], re.I) or f["key"] == "resume"):
                    f["value"] = job["resume_pdf"]
        report = filler.fill(page, fields)
        missing = filler.unfilled_required(page, fields)
        outcome = window._auto_submit(page, missing, page.url)
        if outcome.get("proof"):
            window._record(BATCH, job, outcome["proof"], by_dashboard=True)
            apply.set_result(BATCH, job["n"], "submitted", f"Submitted by bulk apply ({outcome['proof']})")
            jobs.update_entry(job["pipeline_id"], {"applied_via": "bulk"}) if job.get("pipeline_id") is not None else None
            record(jid, state="applied", proof=outcome["proof"])
            log(f"APPLIED         {job['company']} | {job['role'][:50]} ({outcome['proof'][:60]})")
        else:
            record(jid, state="needs_you", step="submit", reason=outcome["reason"], missing=missing,
                   problems=[p.get("label") for p in report.get("problems", [])])
            log(f"NEEDS YOU       {job['company']} | {job['role'][:50]}: {outcome['reason'][:120]}")
    finally:
        try:
            page.close()
        except Exception:  # noqa: BLE001
            pass


def _submit_worker(i: int, submit_q: queue.Queue, preparing_done: threading.Event, gap: tuple[float, float]) -> None:
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        ctx = _launch(p, i)
        while True:
            try:
                jid = submit_q.get(timeout=5)
            except queue.Empty:
                if preparing_done.is_set():
                    break
                continue
            for attempt in (1, 2):
                try:
                    _submit_one(ctx, jid)
                    break
                except Exception as e:  # noqa: BLE001
                    msg = short(e)
                    if attempt == 1 and re.search(r"closed|crash|disconnected|Target page", msg, re.I):
                        try:
                            ctx.close()
                        except Exception:  # noqa: BLE001
                            pass
                        ctx = _launch(p, i)
                        continue
                    if attempt == 1 and re.search(r"timeout|net::|navigation", msg, re.I):
                        continue
                    record(jid, state="failed", step="submit", reason=msg)
                    log(f"FAILED submit   {jid}: {msg[:140]}")
                    break
            time.sleep(random.uniform(*gap))
        try:
            ctx.close()
        except Exception:  # noqa: BLE001
            pass


# ---------- run / status ----------
def run(targets: list[dict], workers: int, windows: int, gap: tuple[float, float], use_claude: bool,
        retry_failed: bool = True) -> None:
    runners.resume = _resume_unique
    prepare._batch_name = lambda: BATCH
    if use_claude:
        claude_bridge.stats["stopped"] = None  # re-check the sign-in on every pass
        if not os.environ.get("LLM_BASE_URL", "").startswith("http://127.0.0.1"):
            claude_bridge.use_for_this_process()
        llm_desc = f"Claude {claude_bridge.MODEL} via {os.environ['LLM_BASE_URL']}"
    else:
        from . import llm
        base_url, _, model, _ = llm.config()
        llm_desc = f"{model} at {base_url} (from .env)"
    log(f"start: {len(targets)} jobs, {workers} preparing, {windows} submit windows, LLM {llm_desc}")

    prog = store.read_json(PROGRESS, {}) or {}
    by_id = {j["id"]: j for j in jobs.list_jobs()}
    submit_q: queue.Queue = queue.Queue()
    groups: dict[str, list[dict]] = defaultdict(list)
    for t in targets:
        state = (prog.get(t["id"]) or {}).get("state")
        if state in ("applied", "needs_you") or (state == "failed" and not retry_failed):
            continue
        if state == "prepared":
            submit_q.put(t["id"])
            continue
        job = by_id.get(t["id"])
        if not job:
            record(t["id"], state="failed", step="prepare", reason="no longer in the scan (posting closed?)")
            continue
        groups[job["company"]].append(job)
    log(f"to prepare: {sum(map(len, groups.values()))} jobs at {len(groups)} companies; already prepared: {submit_q.qsize()}")

    preparing_done = threading.Event()
    subs = [threading.Thread(target=_submit_worker, args=(i + 1, submit_q, preparing_done, gap), daemon=True)
            for i in range(windows)]
    for t in subs:
        t.start()
    # Big companies first so they don't end up last; --small-first runs the other way, so a second
    # runner on the same list meets the first one in the middle instead of chasing it.
    order = sorted(groups.values(), key=len, reverse=not SMALL_FIRST)
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(workers) as ex:
        list(ex.map(lambda g: _prepare_group(g, submit_q), order))
    preparing_done.set()
    for t in subs:
        t.join()
    if _stop.is_set():
        log(f"STOPPED preparing: {claude_bridge.stats['stopped']}")
    status(targets)


def status(targets: list[dict]) -> dict:
    prog = store.read_json(PROGRESS, {}) or {}
    states = Counter((prog.get(t["id"]) or {}).get("state", "pending") for t in targets)
    questions = Counter(q for t in targets for q in (prog.get(t["id"]) or {}).get("needs", []))
    reasons = Counter(re.sub(r"\(.*", "", (prog.get(t["id"]) or {}).get("reason", ""))[:70]
                      for t in targets if (prog.get(t["id"]) or {}).get("state") in ("needs_you", "failed"))
    out = {"batch": BATCH, "states": dict(states), "claude_calls": claude_bridge.stats["calls"],
           "questions_for_you": questions.most_common(), "reasons": reasons.most_common(12)}
    log("STATUS " + json.dumps(out, ensure_ascii=False))
    return out


def main() -> None:
    global BATCH, PROGRESS, LOG
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run", "status"])
    ap.add_argument("targets")
    ap.add_argument("--workers", type=int, default=4, help="jobs prepared at once (Claude + tailor)")
    ap.add_argument("--windows", type=int, default=3, help="Chrome windows submitting at once")
    ap.add_argument("--gap", type=float, nargs=2, default=(15, 35), help="seconds between submits per window")
    ap.add_argument("--only", nargs="*", help="limit to these job ids (for a first small run)")
    ap.add_argument("--claude", action="store_true", help="LLM calls through the signed-in claude CLI instead of .env")
    ap.add_argument("--keep-going", action="store_true", help="after a daily LLM limit, sleep until it resets and continue")
    ap.add_argument("--half", type=int, choices=[1, 2], help="only the first or second half of the target list")
    ap.add_argument("--small-first", action="store_true", help="companies with the fewest jobs first")
    ap.add_argument("--guess", action="store_true", help="answer the questions only you can answer from your profile "
                    "instead of stopping (never ID numbers, birth date, uploads or are-you-human questions)")
    a = ap.parse_args()
    global SMALL_FIRST, GUESS
    SMALL_FIRST, GUESS = a.small_first, a.guess
    data = json.load(open(a.targets, encoding="utf-8"))
    targets = [t for t in data["jobs"] if not a.only or t["id"] in a.only]
    if a.half:
        mid = len(targets) // 2
        targets = targets[:mid] if a.half == 1 else targets[mid:]
    stamp = re.search(r"\d{4}-\d{2}-\d{2}", Path(a.targets).name)
    BATCH = f"bulk-{stamp.group(0)}" if stamp else f"bulk-{datetime.now():%Y-%m-%d}"
    PROGRESS = settings.DATA / "bulk" / f"progress-{BATCH}.json"
    LOG = settings.DATA / "bulk" / f"log-{BATCH}.txt"
    PROGRESS.parent.mkdir(exist_ok=True)
    if a.cmd == "status":
        status(targets)
    else:
        first = True
        while True:
            _stop.clear()
            _wait["s"] = 0
            run(targets, a.workers, a.windows, tuple(a.gap), a.claude, retry_failed=first)
            first = False
            if not (_stop.is_set() and a.keep_going):
                break
            wait = max(120, _wait["s"] or 1800) + 60
            log(f"sleeping {wait // 60} min until the LLM limit resets, then continuing")
            time.sleep(wait)


BATCH = PROGRESS = LOG = None
SMALL_FIRST = GUESS = False

if __name__ == "__main__":
    sys.exit(main())
