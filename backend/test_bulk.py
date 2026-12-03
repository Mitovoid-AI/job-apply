"""Checks bulk apply's submit windows and the Claude bridge's HTTP side, with nothing sent anywhere:
python -m backend.test_bulk

- 2 submit windows work through 4 local fake forms (fine, fine, visible CAPTCHA, empty required field).
- The bridge answers an OpenAI-client request (Claude itself is stubbed out).
Temporary batch/progress files are removed at the end."""

import json
import queue
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import apply, bulk, claude_bridge, settings, store
from .forms import reader

FORM = """<html><body><h1>Apply</h1>{extra}<form action="/thanks" method="get">
<label for="first_name">First name *</label><input id="first_name" name="first_name" required>
<label for="email">Email *</label><input id="email" type="email" name="email" required>
<button type="submit">Submit application</button></form></body></html>"""
PAGES = {"/a": FORM.format(extra=""), "/b": FORM.format(extra=""),
         "/captcha": FORM.format(extra='<iframe src="/hcaptcha-frame" width="300" height="80"></iframe>'),
         "/missing": FORM.format(extra=""), "/thanks": "<html><body><h1>Thank you for applying!</h1></body></html>"}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = PAGES.get(self.path.split("?")[0], "<html><body>frame</body></html>")
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *a):
        pass


server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{server.server_port}"

bulk.BATCH = "zz-test-bulk"
bulk.PROGRESS = settings.DATA / "bulk" / "progress-zz-test-bulk.json"
bulk.LOG = settings.DATA / "bulk" / "log-zz-test-bulk.txt"
bulk.PROGRESS.parent.mkdir(exist_ok=True)
reader.open_form = lambda page, url, source: page.goto(url)  # local pages, no ATS redirects

field = lambda key, label, value: {"key": key, "label": label, "type": "text", "required": True,
                                   "value": value, "source": "profile"}
cases = {"/a": "applied", "/b": "applied", "/captcha": "needs_you", "/missing": "needs_you"}
q: queue.Queue = queue.Queue()
for i, path in enumerate(cases, 1):
    fields = [field("first_name", "First name", "Test"),
              field("email", "Email", None if path == "/missing" else "test@example.com")]
    n = apply.add_job(bulk.BATCH, {"job_id": f"zz{i}", "company": "Fake", "role": path, "url": base + path,
                                   "source": "greenhouse", "fields": fields, "result": None})
    bulk.record(f"zz{i}", state="prepared", n=n)
    q.put(f"zz{i}")

done = threading.Event()
done.set()  # nothing left to prepare: windows stop when the queue is empty
workers = [threading.Thread(target=bulk._submit_worker, args=(w, q, done, (0, 0))) for w in (1, 2)]
for t in workers:
    t.start()
for t in workers:
    t.join()

prog = store.read_json(bulk.PROGRESS, {})
bad = 0
for i, (path, want) in enumerate(cases.items(), 1):
    got = prog.get(f"zz{i}", {}).get("state")
    ok = got == want
    bad += not ok
    print("ok  " if ok else "FAIL", f"window submit {path}: {got} ({prog.get(f'zz{i}', {}).get('reason', '')[:70]})")

# Bridge: an OpenAI client gets Claude's text back (fenced JSON unwrapped by complete()).
claude_bridge.complete = lambda messages, model=claude_bridge.MODEL, timeout=300: '{"ok": true}'
from openai import OpenAI
url = claude_bridge.start()
reply = OpenAI(api_key="x", base_url=url).chat.completions.create(
    model="any", messages=[{"role": "user", "content": "say ok as JSON"}]).choices[0].message.content
ok = json.loads(reply) == {"ok": True}
bad += not ok
print("ok  " if ok else "FAIL", "bridge reply through the OpenAI client:", reply)

for p in [settings.APPLY_DIR / "zz-test-bulk.json", bulk.PROGRESS, bulk.LOG]:
    for f in (p, p.with_name(p.name + ".lock")):
        f.unlink(missing_ok=True)
for w in (1, 2):  # test browser profiles
    import shutil
    shutil.rmtree(settings.DATA / f"browser-profile-w{w}", ignore_errors=True)
server.shutdown()
print(f"{bad} FAILED" if bad else "all passed")
sys.exit(1 if bad else 0)
