"""A local OpenAI-style chat endpoint answered by the signed-in Claude Code CLI (no API key).

The resume tailor and the form-answer drafts speak the OpenAI chat API. Pointing their LLM_BASE_URL
here (bulk.py does it for its own process and the tailor subprocesses only; no .env changes) makes
them use Claude through the user's own Claude login. Listens on 127.0.0.1 only. Each request runs
`claude -p` with every tool and MCP server off, in an empty folder.

Errors the caller shouldn't retry (not signed in, usage limit) come back as HTTP 401 / 403, which
the OpenAI client raises at once instead of retrying.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import settings

MODEL = os.environ.get("BULK_CLAUDE_MODEL") or "claude-haiku-5-5"
SYSTEM = ("You are the text-completion backend of a local script. Reply with exactly what the request asks "
          "for and nothing else: no preamble, no explanation, no markdown code fences. When it asks for JSON, "
          "output only the JSON.")
_TOOLS = ["Bash", "Edit", "Write", "Read", "Glob", "Grep", "WebFetch", "WebSearch", "Task", "Agent",
          "NotebookEdit", "TodoWrite", "Skill"]
_NO_WINDOW = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
_CWD = tempfile.mkdtemp(prefix="claude-bridge-")
_slots = threading.Semaphore(int(os.environ.get("BRIDGE_MAX_CALLS", "6")))
stats = {"calls": 0, "errors": 0, "stopped": None}


class Stop(RuntimeError):
    """Claude can't answer until the user acts (sign in, wait for the usage limit)."""


def _text(content) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(p.get("text", "") for p in content or [] if isinstance(p, dict))


def complete(messages: list[dict], model: str = MODEL, timeout: int = 300) -> str:
    prompt = "\n\n".join(_text(m.get("content")) for m in messages if _text(m.get("content")).strip())
    exe = shutil.which(settings.CLAUDE_BIN) or settings.CLAUDE_BIN
    cmd = [exe, "-p", "Do exactly what the input asks.", "--model", model, "--output-format", "json",
           "--system-prompt", SYSTEM, "--strict-mcp-config", "--no-session-persistence",
           "--disallowedTools", *_TOOLS]
    with _slots:
        stats["calls"] += 1
        r = subprocess.run(cmd, cwd=_CWD, input=prompt, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout, **_NO_WINDOW)
    out = (r.stdout or "").strip()
    try:
        data = json.loads(out.splitlines()[-1]) if out else {}
    except (json.JSONDecodeError, IndexError):
        data = {"result": out, "is_error": r.returncode != 0}
    result = str(data.get("result") or "")
    blob = f"{result} {r.stderr or ''} {out[:300]}"
    # Only on a failed call: a good answer can itself say "authentication" (a job's gaps, a form answer).
    if re.search(r"not logged in|please run /login|invalid api key|authentication", blob, re.I) and data.get("is_error", True):
        stats["stopped"] = "Claude Code isn't signed in. Run `claude` in a terminal and use /login."
        raise Stop(stats["stopped"])
    if re.search(r"usage limit|limit reached|rate limit|out of (credits|usage)|5-hour limit", blob, re.I) and data.get("is_error", True):
        stats["stopped"] = f"Claude usage limit reached: {result[:160]}"
        raise Stop(stats["stopped"])
    if data.get("is_error") or not result:
        stats["errors"] += 1
        raise RuntimeError(f"Claude gave no answer (exit {r.returncode}): {(result or r.stderr or out)[:200]}")
    return re.sub(r"^```[\w-]*\s*|\s*```$", "", result.strip())


class _Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        if not self.path.rstrip("/").endswith("/chat/completions"):
            return self._send(404, {"error": {"message": "only /v1/chat/completions"}})
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            text = complete(body.get("messages") or [])
        except Stop as e:
            return self._send(401 if "signed in" in str(e) else 403, {"error": {"message": str(e), "type": "claude_stop"}})
        except Exception as e:  # noqa: BLE001 - reported to the caller, which retries 5xx
            return self._send(500, {"error": {"message": str(e)[:300]}})
        self._send(200, {"id": "bridge", "object": "chat.completion", "model": MODEL,
                         "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
                         "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}})

    def log_message(self, *a):
        pass


def start() -> str:
    """Serve on a free 127.0.0.1 port in a daemon thread; returns the base URL (…/v1)."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_port}/v1"


def use_for_this_process() -> str:
    """Start the bridge and point this process and its children (the tailor) at it."""
    base = start()
    os.environ.update(LLM_BASE_URL=base, LLM_API_KEY="claude-bridge", LLM_MODEL=MODEL, LLM_EXTRA_BODY="{}",
                      OPENROUTER_API_KEY="claude-bridge")
    return base
