"""Automatic apply: you tick jobs on the Jobs page and press Apply. Each job gets a tailored resume and
its answers (reused if the job is already prepared in a batch), then a hidden browser fills the form
and presses Submit. Nothing is shown on screen.

Rules it never breaks:
- CAPTCHAs are never solved, and the browser isn't disguised to get past bot checks: a job that
  shows a CAPTCHA goes to "needs you", and you finish it in a visible window.
- A form that asks "are you a human / an AI?" or an anti-bot puzzle goes to "needs you", unanswered.
- An email code ("enter the 8-character code to confirm you're a human") is typed by you on the
  Apply page; the form waits CODE_WAIT seconds for it. Codes are never read from your email.
- A job counts as applied only when the site's confirmation shows ("unconfirmed" otherwise).

State lives in memory and data/autoapply.json (so the page survives a reload). One run at a time.
"""

import queue
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime

from . import apply, jd, jobs, prepare, settings, store, window
from .forms import answers, flow, reader

CODE_WAIT = 15 * 60  # seconds a submitted form waits for the email code you type
GAP = 15  # seconds between two submits (politeness to the sites)
PREP_WORKERS = 2
MAX_JOBS = 100

FINAL = {"applied", "needs_you", "unconfirmed", "failed", "skipped", "stopped", "interrupted"}
CODE_TEXT = re.compile(r"verification code (was|has been) sent|security code|enter the \d+[- ]character code|"
                       r"confirm (that )?you'?re a human", re.I)
_EMAIL = re.compile(r"sent to\s+([^\s,]+@[^\s,]+?)[.,]?\s", re.I)

_lock = threading.RLock()
_state: dict = {}
_codes: dict[str, str] = {}
_stop = threading.Event()


def _path():
    return settings.DATA / "autoapply.json"


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _save() -> None:
    snap = state()
    store.update_json(_path(), {}, lambda _: snap)


def _load() -> None:
    """Last run from disk. A run that was going when the dashboard stopped can't continue."""
    data = store.read_json(_path(), {}) or {}
    if data.get("status") in ("running", "stopping"):
        data["status"] = "interrupted"
        data["finished_at"] = data.get("finished_at") or _now()
        for it in data.get("jobs", []):
            if it.get("state") not in FINAL:
                it.update(state="interrupted", reason="The dashboard stopped while this was in progress.")
    _state.clear()
    _state.update(data or {"status": "idle", "jobs": []})


def state() -> dict:
    with _lock:
        if not _state:
            _load()
        jobs_ = [dict(j) for j in _state.get("jobs", [])]
        counts: dict[str, int] = {}
        for j in jobs_:
            counts[j["state"]] = counts.get(j["state"], 0) + 1
        return {**{k: v for k, v in _state.items() if k != "jobs"}, "jobs": jobs_, "counts": counts}


def _item(job_id: str) -> dict:
    return next(j for j in _state["jobs"] if j["job_id"] == job_id)


def _set(job_id: str, **kw) -> None:
    with _lock:
        _item(job_id).update(kw, updated_at=_now())
    _save()


def _find_prepared(job_id: str) -> tuple[str, int] | None:
    """Newest batch entry for this job that wasn't submitted: reuse it instead of preparing again."""
    best = None
    for p in settings.APPLY_DIR.glob("*.json"):
        for j in (store.read_json(p, {}) or {}).get("jobs", []):
            if j.get("job_id") == job_id and (j.get("result") or {}).get("status") != "submitted":
                at = j.get("prepared_at") or ""
                if best is None or at > best[0]:
                    best = (at, p.stem, j["n"])
    return (best[1], best[2]) if best else None


def _batch_job(batch: str, n: int) -> dict | None:
    return next((j for j in (apply.get_batch(batch) or {}).get("jobs", []) if j.get("n") == n), None)


def start(job_ids: list[str]) -> dict:
    """Queue these jobs (ticked on the Jobs page) and start applying in the background."""
    ids = list(dict.fromkeys(job_ids))
    if not ids:
        raise ValueError("Tick at least one job")
    if len(ids) > MAX_JOBS:
        raise ValueError(f"At most {MAX_JOBS} jobs per run")
    with _lock:
        if not _state:
            _load()
        if _state.get("status") in ("running", "stopping"):
            raise RuntimeError("A run is already going: stop it or wait for it to finish")
        by_id = {j["id"]: j for j in jobs.list_jobs()}
        items = []
        for jid in ids:
            j = by_id.get(jid)
            if not j:
                continue
            it = {"job_id": jid, "company": j["company"], "title": j["title"], "url": j["url"],
                  "source": j.get("source"), "state": "queued", "reason": None, "batch": None, "n": None,
                  "proof": None, "code_hint": None, "code_expires": None, "updated_at": _now()}
            status = (j.get("pipeline") or {}).get("status")
            if status in jobs.APPLIED_OR_LATER:
                it.update(state="skipped", reason="Already applied")
            elif j.get("source") not in reader.ATS:
                it.update(state="skipped", reason="Only Greenhouse, Lever and Ashby forms can be filled automatically")
            items.append(it)
        _state.clear()
        _state.update({"id": datetime.now().strftime("%Y%m%d-%H%M%S"), "status": "running", "started_at": _now(),
                       "finished_at": None, "jobs": items})
        _codes.clear()
        _stop.clear()
    _save()
    threading.Thread(target=_run, args=([by_id[i["job_id"]] for i in items if i["state"] == "queued"],),
                     name="autoapply", daemon=True).start()
    return state()


def stop() -> dict:
    with _lock:
        if _state.get("status") == "running":
            _state["status"] = "stopping"
            _stop.set()
    _save()
    return state()


def give_code(job_id: str, code: str) -> dict:
    code = re.sub(r"\s+", "", code or "")
    if not re.fullmatch(r"[A-Za-z0-9]{4,12}", code):
        raise ValueError("The code is 4 to 12 letters or digits")
    with _lock:
        it = next((j for j in _state.get("jobs", []) if j["job_id"] == job_id), None)
        if not it or it["state"] != "code_needed":
            raise ValueError("That job isn't waiting for a code")
        _codes[job_id] = code
        it.update(reason="Code received: entering it…", updated_at=_now())
    _save()
    return state()


# ---------- preparing ----------
def _prepare(job: dict) -> None:
    jid = job["id"]
    _set(jid, state="preparing", reason="Tailoring the resume and answering the questions")
    found = _find_prepared(jid)
    if found:
        batch, n = found
    else:
        res = prepare.prepare_job(job, evaluate=False, batch=f"auto-apply-{date.today().isoformat()}")
        batch, n = res["batch"], res["n"]
    bj = _batch_job(batch, n) or {}
    drafts = [f["key"] for f in bj.get("fields", []) if f.get("source") == "draft" and not f.get("approved")]
    if drafts:  # you chose to send AI-written answers without reviewing them
        apply.update_job(batch, n, [{"key": k, "approved": True} for k in drafts], None)
    _set(jid, batch=batch, n=n)
    bot = [f["label"] for f in bj.get("fields", []) if answers.is_bot_check(f)]
    needs = [f["label"] for f in bj.get("fields", []) if apply._field_needs(f) and not answers.is_bot_check(f)]
    if bot:
        _set(jid, state="needs_you", reason=f"The form asks whether you're a human or an AI ({bot[0][:80]}): answer it yourself")
    elif needs:
        _set(jid, state="needs_you", reason=f"{len(needs)} answer(s) only you can give: {', '.join(needs)[:160]}")
    else:
        _set(jid, state="ready", reason=None)


# ---------- submitting (all browser work happens on the one submit thread) ----------
def _code_prompt(page) -> bool:
    try:
        return bool(CODE_TEXT.search(page.inner_text("body", timeout=3000)))
    except Exception:
        return False


def _errors(page) -> list[str]:
    try:
        texts = page.locator('.field-error, .error-message, [role="alert"], .helper-text--error').all_inner_texts()
    except Exception:
        return []
    return [t.strip() for t in texts if t.strip()][:3]


def _wait_result(page, start_url: str, wait: float = 60) -> dict:
    """After Submit: {"proof"} | {"captcha"} | {"code"} | {"errors"} | {} (nothing clear)."""
    deadline = time.time() + wait
    while time.time() < deadline:
        proof = window._submitted(page, start_url)
        if proof:
            return {"proof": proof}
        if window._captcha_showing(page):
            return {"captcha": True}
        if _code_prompt(page):
            return {"code": True}
        page.wait_for_timeout(1000)
    errs = _errors(page)
    return {"errors": errs} if errs else {}


def _record_applied(it: dict, proof: str) -> None:
    bj = _batch_job(it["batch"], it["n"])
    if bj:
        window._record(it["batch"], bj, proof, by_dashboard=True)
        apply.set_result(it["batch"], it["n"], "submitted", f"Submitted automatically ({proof})")
    _set(it["job_id"], state="applied", proof=proof, reason=None, code_hint=None, code_expires=None)


def _after_submit(page, it: dict, start_url: str, parked: dict) -> None:
    r = _wait_result(page, start_url)
    jid = it["job_id"]
    if r.get("proof"):
        _record_applied(it, r["proof"])
    elif r.get("captcha"):
        _set(jid, state="needs_you", reason="A CAPTCHA appeared after Submit. Open the form and finish it yourself.")
    elif r.get("code"):
        try:
            m = _EMAIL.search(page.inner_text("body", timeout=3000) + " ")
        except Exception:
            m = None
        _set(jid, state="code_needed", code_hint=m.group(1) if m else "your email",
             code_expires=datetime.fromtimestamp(time.time() + CODE_WAIT).isoformat(timespec="seconds"),
             reason="The site emailed you a code. Type it here to finish.")
        parked[jid] = {"page": page, "start_url": start_url, "until": time.time() + CODE_WAIT}
        return  # the page stays open for the code
    elif r.get("errors"):
        _set(jid, state="needs_you", reason=f"The site flagged the form: {' · '.join(r['errors'])[:200]}")
    else:
        _set(jid, state="unconfirmed", reason="Submit was pressed but no confirmation showed. Check your email.")
    page.context.close()


def _submit_one(browser, jid: str, parked: dict) -> None:
    it = _item(jid)
    bj = _batch_job(it["batch"], it["n"])
    if not bj:
        _set(jid, state="failed", reason="The prepared answers weren't found")
        return
    if (bj.get("result") or {}).get("status") == "submitted":
        _set(jid, state="skipped", reason="Already submitted")
        return
    ctx = browser.new_context(viewport={"width": 1280, "height": 900})
    page = ctx.new_page()
    try:
        _set(jid, state="filling", reason=None)
        reader.open_form(page, bj["url"], window._source(bj))
        res = flow.fill_form(page, bj.get("fields", []), bj, bj.get("resume_pdf"),
                             (jd.get(jid) or {}).get("text", ""))
        if res["bot_check"]:
            _set(jid, state="needs_you", reason=f"The form asks whether you're a human or an AI ({res['bot_check'][0][:80]}): answer it yourself")
        elif res["missing"]:
            _set(jid, state="needs_you", reason=f"Still empty: {', '.join(res['missing'])[:200]}")
        elif window._captcha_showing(page):
            _set(jid, state="needs_you", reason="The form shows a CAPTCHA. Open the form and finish it yourself.")
        else:
            btn = window._find_submit(page)
            if btn is None:
                _set(jid, state="needs_you", reason="Couldn't find the form's Submit button")
            else:
                _set(jid, state="submitting")
                start_url = page.url
                btn.scroll_into_view_if_needed(timeout=5000)
                btn.click(timeout=10000)
                _after_submit(page, it, start_url, parked)
                return
    except Exception as e:  # noqa: BLE001
        _set(jid, state="failed", reason=f"{type(e).__name__}: {str(e).splitlines()[0][:160]}")
    ctx.close()


def _enter_code(page, code: str) -> bool:
    """Type the code into the site's code boxes (one box per character, or one box)."""
    boxes = page.locator("input[id^='security-input']")
    if boxes.count() < len(code):
        boxes = page.locator("input[maxlength='1']:visible")
    if boxes.count() >= len(code):
        for i, ch in enumerate(code):
            boxes.nth(i).fill(ch, timeout=5000)
        return True
    one = page.locator("input[autocomplete='one-time-code']:visible, input[name*='code' i]:visible, input[id*='code' i]:visible")
    if one.count():
        one.first.fill(code, timeout=5000)
        return True
    return False


def _service_codes(parked: dict) -> None:
    """Finish forms whose email code you typed; give up on ones that waited too long."""
    for jid in list(parked):
        p = parked[jid]
        with _lock:
            code = _codes.pop(jid, None)
        page = p["page"]
        if code:
            try:
                if not _enter_code(page, code):
                    raise RuntimeError("couldn't find the code boxes")
                btn = window._find_submit(page)
                if btn is not None:
                    btn.click(timeout=10000)
                r = _wait_result(page, p["start_url"], wait=45)
                if r.get("proof"):
                    _record_applied(_item(jid), r["proof"])
                elif r.get("code") or _code_prompt(page):
                    _set(jid, reason="That code didn't work. Check it and type it again.")
                    continue  # still waiting
                elif r.get("captcha"):
                    _set(jid, state="needs_you", reason="A CAPTCHA appeared after the code. Open the form and finish it yourself.")
                else:
                    _set(jid, state="unconfirmed", reason="The code was entered but no confirmation showed. Check your email.")
            except Exception as e:  # noqa: BLE001
                _set(jid, state="needs_you", reason=f"Entering the code failed ({str(e).splitlines()[0][:100]}). Apply again from a window.")
        elif time.time() < p["until"]:
            continue
        else:
            _set(jid, state="needs_you", reason="The email code wasn't entered in time. Apply again from a window.",
                 code_hint=None, code_expires=None)
        try:
            page.context.close()
        except Exception:  # noqa: BLE001
            pass
        parked.pop(jid, None)


def _run(todo: list[dict]) -> None:
    from playwright.sync_api import sync_playwright
    ready: queue.Queue = queue.Queue()
    prep_done = threading.Event()

    def prep(job: dict) -> None:
        if _stop.is_set():
            return
        try:
            _prepare(job)
        except Exception as e:  # noqa: BLE001
            _set(job["id"], state="failed", reason=f"Preparing failed: {str(e).splitlines()[0][:160]}")
        if _item(job["id"])["state"] == "ready":
            if _stop.is_set():
                _set(job["id"], state="stopped", reason="Stopped before it was submitted")
            else:
                ready.put(job["id"])

    def prep_all() -> None:
        with ThreadPoolExecutor(PREP_WORKERS) as ex:
            list(ex.map(prep, todo))
        prep_done.set()

    threading.Thread(target=prep_all, name="autoapply-prep", daemon=True).start()
    parked: dict = {}
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome", headless=True)
            last = 0.0
            while True:
                _service_codes(parked)
                jid = None
                if not _stop.is_set():
                    try:
                        jid = ready.get(timeout=1)
                    except queue.Empty:
                        pass
                else:
                    time.sleep(1)
                if jid:
                    time.sleep(max(0.0, GAP - (time.time() - last)))
                    _submit_one(browser, jid, parked)
                    last = time.time()
                    continue
                # Done when nothing waits for a code and either you stopped it or every job went through.
                if not parked and (_stop.is_set() or (prep_done.is_set() and ready.empty())):
                    break
            browser.close()
    except Exception as e:  # noqa: BLE001  (browser failed to start, etc.)
        with _lock:
            for it in _state["jobs"]:
                if it["state"] not in FINAL and it["state"] != "code_needed":
                    it.update(state="failed", reason=f"The browser stopped: {str(e).splitlines()[0][:120]}")
    finally:
        prep_done.wait(timeout=5)
        with _lock:
            for it in _state["jobs"]:
                if it["state"] not in FINAL:
                    it.update(state="stopped", reason="Stopped before it was submitted", updated_at=_now())
            _state["status"] = "done"
            _state["finished_at"] = _now()
        _save()
