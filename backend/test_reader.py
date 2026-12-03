"""Checks that the form reader keeps each Yes/No (radio) question's text and required flag, and that
filler.unfilled_required notices an unanswered required radio question. Local pages only:
python -m backend.test_reader"""

import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from playwright.sync_api import sync_playwright

from .forms import filler, reader

PAGE = """<html><body><form>
<fieldset><legend>Do you need visa sponsorship? *</legend>
  <input type="radio" id="s1" name="sponsor" value="y"><label for="s1">Yes</label>
  <input type="radio" id="s2" name="sponsor" value="n"><label for="s2">No</label></fieldset>

<div class="field-entry"><label class="question-title">Are you authorized to work in the US?</label>
  <div><input type="radio" id="a1" name="auth" required><label for="a1">Yes</label>
       <input type="radio" id="a2" name="auth"><label for="a2">No</label></div></div>

<span id="relq">Can you relocate to Toronto?</span>
<div role="radiogroup" aria-labelledby="relq">
  <label><input type="radio" name="reloc" value="yes"> Yes</label>
  <label><input type="radio" name="reloc" value="no"> No</label></div>

<div class="application-question"><div class="application-label">Are you 18 or older? ✱</div>
  <label><input type="radio" name="age" value="Yes"> Yes</label>
  <label><input type="radio" name="age" value="No"> No</label></div>

<fieldset><legend>Which tools have you used?</legend>
  <label><input type="checkbox" name="tools" value="sql"> SQL</label>
  <label><input type="checkbox" name="tools" value="excel"> Excel</label></fieldset>

<input type="hidden" name="consent" value="0">
<label for="c1">I agree to the privacy policy *</label><input type="checkbox" id="c1" name="consent" value="1">

<label for="nm">Full name *</label><input id="nm" name="nm" required>

<div role="group" aria-labelledby="upload-label-resume" aria-required="true" class="file-upload">
  <div id="upload-label-resume" class="label upload-label">Resume/CV<span class="required">*</span></div>
  <div class="file-upload__wrapper"><button type="button">Attach</button><label class="visually-hidden" for="resume">Attach</label>
  <input id="resume" class="visually-hidden" type="file"></div></div>
<script>  // like Greenhouse: once a file is chosen, the input is replaced by the file's name
document.getElementById('resume').addEventListener('change', e => {
  const name = e.target.files[0].name;
  e.target.closest('.file-upload__wrapper').innerHTML = '<div class="file-upload__filename"><p>' + name + '</p></div>';
});</script>
<div role="group" aria-labelledby="upload-label-cover_letter" aria-required="false" class="file-upload">
  <div id="upload-label-cover_letter" class="label upload-label">Cover Letter</div>
  <button type="button">Attach</button><label class="visually-hidden" for="cover_letter">Attach</label>
  <input id="cover_letter" class="visually-hidden" type="file"></div>
</form></body></html>"""

WANT = {  # key: (label, required, type, options)
    "sponsor": ("Do you need visa sponsorship?", True, "radio", ["Yes", "No"]),
    "auth": ("Are you authorized to work in the US?", True, "radio", ["Yes", "No"]),
    "reloc": ("Can you relocate to Toronto?", False, "radio", ["Yes", "No"]),
    "age": ("Are you 18 or older?", True, "radio", ["Yes", "No"]),
    "tools": ("Which tools have you used?", False, "checkbox", ["SQL", "Excel"]),
    "consent": ("I agree to the privacy policy", True, "checkbox", []),
    "nm": ("Full name", True, "text", []),
    "resume": ("Resume/CV", True, "file", []),  # Greenhouse: the question is on the group, not the "Attach" label
    "cover_letter": ("Cover Letter", False, "file", []),
}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(PAGE.encode())

    def log_message(self, *a):
        pass


server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
bad = 0
with sync_playwright() as p:
    browser = p.chromium.launch(channel="chrome", headless=True)
    page = browser.new_page()
    page.goto(f"http://127.0.0.1:{server.server_port}/")
    fields = {f["key"]: f for f in reader.read_page(page)["fields"]}
    for key, (label, req, typ, opts) in WANT.items():
        f = fields.get(key) or {}
        got = (f.get("label"), f.get("required"), f.get("type"), f.get("options"))
        ok = got == (label, req, typ, opts)
        bad += not ok
        print("ok  " if ok else "FAIL", key, "->", got)

    # Required radio left empty must be reported; once answered it must not be.
    req_fields = [fields["sponsor"], fields["auth"], fields["age"]]
    missing = filler.unfilled_required(page, req_fields)
    ok = sorted(missing) == sorted(f["label"] for f in req_fields)
    bad += not ok
    print("ok  " if ok else "FAIL", "unanswered required radios reported:", missing)
    for f in req_fields:
        f["value"] = "No" if f["key"] == "sponsor" else "Yes"
    filler.fill(page, req_fields)
    missing = filler.unfilled_required(page, req_fields)
    ok = missing == []
    bad += not ok
    print("ok  " if ok else "FAIL", "after filling, nothing missing:", missing)

    # An empty required resume upload is reported; once a file is attached it isn't.
    up = fields["resume"]
    missing = filler.unfilled_required(page, [up])
    ok = missing == ["Resume/CV"]
    bad += not ok
    print("ok  " if ok else "FAIL", "empty required resume reported:", missing)
    filler.fill(page, [{**up, "value": __file__}])
    missing = filler.unfilled_required(page, [up])
    ok = missing == []
    bad += not ok
    print("ok  " if ok else "FAIL", "attached resume not reported:", missing)

    # A checkbox group gets the box matching its answer ticked, never just the first box.
    grp = {**fields["tools"], "value": "Excel"}
    filler.fill(page, [grp])
    ticked = page.locator('input[name="tools"]').evaluate_all("els => els.filter(e => e.checked).map(e => e.value)")
    ok = ticked == ["excel"]
    bad += not ok
    print("ok  " if ok else "FAIL", "checkbox group ticks only the answered box:", ticked)

    # answers.py treats a required checkbox group as a question, not a consent box.
    from .forms import answers
    answers.llm.available = lambda: False  # no LLM here: an unanswered question must stay open, not "yes"
    out = answers.answer_fields([{**fields["tools"], "required": True}], {"location": "Remote"}, "", None)
    f = out["fields"][0]
    ok = f.get("value") is None and f.get("source") == "need"
    bad += not ok
    print("ok  " if ok else "FAIL", "required checkbox group isn't auto-ticked:", f.get("value"), f.get("source"))
    browser.close()
server.shutdown()
print(f"{bad} FAILED" if bad else "all passed")
sys.exit(1 if bad else 0)
