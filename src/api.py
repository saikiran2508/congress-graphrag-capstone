"""iCitizen /ask API - the website's chatbot endpoint, around hybrid.py.

    GET  /                             ->  a small test page (question box; DEMO_PAGE=0 turns it off)
    POST /ask     {"question": "..."}  ->  {"id", "answer", "route", "facts", "seconds", "model"}
    GET  /health                       ->  {"status": "ok" | "starting" | "error", ...}
    GET  /health?deep=1                ->  also runs one small Neptune query

Answers come from the hybrid: GraphRAG when the question links to the graph, the MCP
agent when it doesn't, "decline, then help" for data the graph doesn't hold.

Protection (all set by environment variables, see DEPLOY.md):
    ALLOWED_ORIGINS   comma-separated website origins allowed to call from a browser
                      (e.g. https://icitizen.com,https://staging.icitizen.com); "*" = any
    API_KEY           optional shared secret: if set, /ask requires header X-API-Key.
                      Meant to be added by API Gateway, never put in browser code.
    RATE_PER_MINUTE   questions per visitor per minute (default 10)
    RATE_PER_DAY      questions per visitor per day   (default 200)
    RATE_TOTAL_PER_DAY  questions per day from everyone together (default 0 = no cap);
                      protects the Gemini quota when the address is public
    CLIENT_IP_HEADER  header holding the visitor's real IP when the API sits behind a local
                      tunnel (Cloudflare: CF-Connecting-IP). Only trusted for requests that
                      arrive from this machine (the tunnel), never from outside.
    MAX_QUESTION_CHARS  (default 500)
    ANSWER_TIMEOUT_S  give up waiting for an answer after this long (default 25;
                      API Gateway's own limit is 30)
    MAX_QUEUE         questions allowed to wait for the one answer slot (default 4)
    ASK_LOG           questions/answers log, JSON lines (default ask_log.jsonl;
                      empty = no log). Visitor IPs are stored only as a short hash.

Run:
    testing (notebook terminal): python api.py --port 5055
    on the server:               gunicorn -c gunicorn.conf.py api:app
"""
import argparse
import concurrent.futures
import datetime as dt
import hashlib
import hmac
import json
import logging
import os
import threading
import time
import uuid
from collections import defaultdict, deque

from flask import Flask, jsonify, request

log = logging.getLogger("icitizen-ask")


def _env_int(name, default):
    """Read an integer environment variable, falling back to a default if unset or invalid.

    Args:
        name: Environment variable name.
        default: Value used when the variable is missing or not an integer.
    """
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


class Settings:
    """API settings read from environment variables (origins, API key, rate limits, timeouts, log path).

    See the module docstring for every variable and its default.
    """
    def __init__(self):
        """Read all settings from the environment."""
        origins = os.getenv("ALLOWED_ORIGINS", "")
        self.allow_any_origin = origins.strip() == "*"
        self.allowed_origins = {o.strip().rstrip("/") for o in origins.split(",") if o.strip() and o.strip() != "*"}
        self.api_key = os.getenv("API_KEY") or None
        self.rate_per_minute = _env_int("RATE_PER_MINUTE", 10)
        self.rate_per_day = _env_int("RATE_PER_DAY", 200)
        self.rate_total_per_day = _env_int("RATE_TOTAL_PER_DAY", 0)
        self.client_ip_header = os.getenv("CLIENT_IP_HEADER") or None
        self.max_question_chars = _env_int("MAX_QUESTION_CHARS", 500)
        self.answer_timeout_s = _env_int("ANSWER_TIMEOUT_S", 25)
        self.max_queue = _env_int("MAX_QUEUE", 4)
        self.log_path = os.getenv("ASK_LOG", "ask_log.jsonl")


# ---------------------------------------------------------------------------
# Rate limiting (in memory; one server process)
# ---------------------------------------------------------------------------

class RateLimiter:
    """In-memory rate limiter: per-visitor per-minute and per-day limits plus an optional global daily cap.

    Thread-safe; counts are kept in process memory and reset when the server restarts.
    """
    def __init__(self, per_minute, per_day, total_per_day=0):
        """Create a limiter.

        Args:
            per_minute: Questions allowed per visitor in any 60-second window.
            per_day: Questions allowed per visitor per calendar day.
            total_per_day: Questions allowed per day from everyone together (0 = no cap).
        """
        self.per_minute, self.per_day, self.total_per_day = per_minute, per_day, total_per_day
        self.total = defaultdict(int)             # date -> count from everyone
        self.minute = defaultdict(deque)          # visitor -> timestamps in the last 60 s
        self.day = defaultdict(int)               # (visitor, date) -> count
        self.lock = threading.Lock()

    def check(self, visitor):
        """None if allowed (and counts it), else seconds to wait."""
        now = time.time()
        today = dt.date.today().isoformat()
        with self.lock:
            q = self.minute[visitor]
            while q and now - q[0] >= 60:
                q.popleft()
            if (self.per_day and self.day[(visitor, today)] >= self.per_day) or \
                    (self.total_per_day and self.total[today] >= self.total_per_day):
                tomorrow = dt.datetime.combine(dt.date.today() + dt.timedelta(days=1), dt.time())
                return max(1, int((tomorrow - dt.datetime.now()).total_seconds()))
            if self.per_minute and len(q) >= self.per_minute:
                return max(1, int(60 - (now - q[0])) + 1)
            q.append(now)
            self.day[(visitor, today)] += 1
            self.total[today] += 1
            if len(self.day) > 50000:             # drop old days
                for k in [k for k in self.day if k[1] != today]:
                    del self.day[k]
            return None


# ---------------------------------------------------------------------------
# The answering engine: one Hybrid, one question at a time
# ---------------------------------------------------------------------------

class Engine:
    """Owns the Hybrid (graph client + MCP session are shared, so questions run one at a time
    on a single worker thread). Starts in the background so the server comes up immediately."""

    def __init__(self, factory, max_queue):
        """Start building the answering engine in a background thread.

        Args:
            factory: Callable that returns a ready ``hybrid.Hybrid`` instance.
            max_queue: Questions allowed to wait for the single answer worker.
        """
        self.factory = factory
        self.max_queue = max_queue
        self.hybrid = None
        self.error = None
        self.started = time.time()
        self.pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="answer")
        self.waiting = 0
        self.lock = threading.Lock()
        self._ready = threading.Event()
        threading.Thread(target=self._start, daemon=True, name="engine-start").start()

    def _start(self):
        """Build the hybrid engine and warm up the MCP agent; record any startup error."""
        try:
            self.hybrid = self.factory()
            # Start the MCP agent now, so the first question routed to MCP isn't slow
            try:
                _ = self.hybrid.agent
            except Exception as exc:  # noqa: BLE001 - GraphRAG still works without it
                log.warning("MCP agent did not start yet (%s); will retry on first use", exc)
                if hasattr(self.hybrid, "_agent"):
                    self.hybrid._agent = None
        except Exception as exc:  # noqa: BLE001
            self.error = f"{type(exc).__name__}: {exc}"
            log.exception("engine failed to start")
        finally:
            self._ready.set()

    @property
    def status(self):
        """Current engine state.

        Returns:
            "ok" when ready, "error" if startup failed, otherwise "starting".
        """
        if self.hybrid is not None:
            return "ok"
        return "error" if self._ready.is_set() else "starting"

    def submit(self, fn, timeout):
        """Run fn(hybrid) on the answer thread. Raises Busy, TimeoutError or fn's error."""
        if self.hybrid is None:
            raise NotReady(self.error)
        with self.lock:
            if self.waiting >= self.max_queue + 1:
                raise Busy()
            self.waiting += 1
        try:
            fut = self.pool.submit(fn, self.hybrid)
            return fut.result(timeout=timeout)   # on timeout the answer finishes in the background
        except concurrent.futures.TimeoutError as exc:
            raise TimeoutError() from exc
        finally:
            with self.lock:
                self.waiting -= 1


class Busy(Exception):
    """Raised when the answer queue is full."""
    pass


class NotReady(Exception):
    """Raised when a question arrives before the engine has finished starting."""
    pass


def _is_rate_limit(exc):
    """Return True if an exception is an LLM provider rate-limit / quota error (HTTP 429)."""
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    text = f"{type(exc).__name__} {exc}".lower()
    return code == 429 or "resource_exhausted" in text or "ratelimit" in text or "rate limit" in text


# ---------------------------------------------------------------------------
# Test page at "/" (set DEMO_PAGE=0 to turn it off)
# ---------------------------------------------------------------------------

DEMO_HTML = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>iCitizen Senate assistant - test page</title>
<style>
  :root { --bg:#f7f7f5; --card:#fff; --ink:#1a1a1a; --muted:#5f5e5a; --line:#e2e1dc; --accent:#1f4e8c; --chip:#eef2f8; --err:#b3261e; }
  @media (prefers-color-scheme: dark) {
    :root { --bg:#151515; --card:#1f1f1f; --ink:#ececea; --muted:#a3a29c; --line:#34332f; --accent:#8ab4f8; --chip:#26303d; --err:#f2b8b5; } }
  * { box-sizing:border-box; }
  body { margin:0; background:var(--bg); color:var(--ink); font:16px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif; }
  main { max-width:760px; margin:0 auto; padding:32px 20px 60px; }
  h1 { font-size:1.45rem; margin:0 0 4px; }
  .sub { color:var(--muted); margin:0 0 22px; font-size:.95rem; }
  form { display:flex; gap:8px; }
  textarea { flex:1; resize:vertical; min-height:52px; padding:12px 14px; font:inherit; color:var(--ink);
             background:var(--card); border:1px solid var(--line); border-radius:10px; }
  button { font:inherit; cursor:pointer; border-radius:10px; }
  #ask { padding:0 22px; border:0; background:var(--accent); color:var(--card); font-weight:600; }
  #ask:disabled { opacity:.55; cursor:wait; }
  .examples { display:flex; flex-wrap:wrap; gap:6px; margin:12px 0 26px; }
  .examples button { border:1px solid var(--line); background:var(--chip); color:var(--ink); padding:5px 11px; font-size:.86rem; }
  .card { background:var(--card); border:1px solid var(--line); border-radius:12px; padding:18px 20px; }
  .answer { white-space:pre-wrap; margin:0; }
  .cite { color:var(--accent); cursor:pointer; text-decoration:underline dotted; text-underline-offset:3px; }
  .meta { color:var(--muted); font-size:.82rem; margin-top:12px; }
  details { margin-top:14px; } summary { cursor:pointer; color:var(--muted); font-size:.9rem; }
  ol.facts { padding-left:0; list-style:none; margin:10px 0 0; }
  ol.facts li { padding:9px 11px; border-radius:8px; margin-bottom:6px; font-size:.88rem; border:1px solid var(--line); }
  ol.facts li.hit { border-color:var(--accent); }
  ol.facts b { color:var(--accent); margin-right:6px; }
  ol.facts small { display:block; color:var(--muted); margin-top:3px; word-break:break-all; }
  .error { color:var(--err); }
  .thinking { color:var(--muted); }
  footer { color:var(--muted); font-size:.8rem; margin-top:28px; }
</style></head>
<body><main>
  <h1>iCitizen Senate assistant</h1>
  <p class="sub">Test page. Answers come only from the 119th Senate co-sponsorship graph, and every claim is cited.</p>
  <form id="f">
    <textarea id="q" maxlength="500" placeholder="Ask about senators, policy areas, or bills (e.g. S. 1021)" required></textarea>
    <button id="ask" type="submit">Ask</button>
  </form>
  <div class="examples" id="ex"></div>
  <div id="out"></div>
  <footer>Covers sponsorship, co-sponsorship, bill status, communities and issue coalitions. Not covered: floor votes, speeches, House members, bill text.</footer>
</main>
<script>
const EXAMPLES = [
  "Who are Amy Klobuchar's top Republican partners on agriculture?",
  "Did S.Res. 501 pass the Senate?",
  "Which policy areas are the most bipartisan?",
  "Who is Maine's senior senator closest to?",
  "How did Susan Collins vote on the 2025 budget reconciliation bill?"
];
const $ = (id) => document.getElementById(id);
const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };

EXAMPLES.forEach((t) => { const b = el("button", null, t); b.type = "button"; b.onclick = () => { $("q").value = t; ask(); }; $("ex").appendChild(b); });
$("f").onsubmit = (e) => { e.preventDefault(); ask(); };
$("q").onkeydown = (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ask(); } };

function render(data) {
  const card = el("div", "card");
  const ans = el("p", "answer");
  const facts = data.facts || [];
  const ids = new Set(facts.map((f) => f.id));
  // turn [F2], [T1.F3, T1.F4] markers into clickable citations (text only, no HTML injection)
  const re = /\\[((?:T\\d+\\.)?F\\d+(?:\\s*,\\s*(?:T\\d+\\.)?F\\d+)*)\\]/g;
  let last = 0, m;
  const text = data.answer || "";
  while ((m = re.exec(text))) {
    ans.appendChild(document.createTextNode(text.slice(last, m.index)));
    ans.appendChild(document.createTextNode("["));
    m[1].split(/\\s*,\\s*/).forEach((id, i) => {
      if (i) ans.appendChild(document.createTextNode(", "));
      const c = el("span", ids.has(id) ? "cite" : null, id);
      if (ids.has(id)) c.onclick = () => showFact(id);
      ans.appendChild(c);
    });
    ans.appendChild(document.createTextNode("]"));
    last = re.lastIndex;
  }
  ans.appendChild(document.createTextNode(text.slice(last)));
  card.appendChild(ans);
  card.appendChild(el("div", "meta", `${data.seconds}s  |  answered by ${data.route}  |  id ${data.id}`));
  if (facts.length) {
    const d = el("details"); d.id = "factbox";
    d.appendChild(el("summary", null, `Graph facts (${facts.length})`));
    const ol = el("ol", "facts");
    facts.forEach((f) => {
      const li = el("li"); li.id = "fact-" + f.id;
      li.appendChild(el("b", null, f.id)); li.appendChild(document.createTextNode(f.text));
      if (f.source) li.appendChild(el("small", null, "source: " + f.source));
      ol.appendChild(li);
    });
    d.appendChild(ol); card.appendChild(d);
  }
  return card;
}

function showFact(id) {
  const box = $("factbox"); if (!box) return;
  box.open = true;
  document.querySelectorAll("ol.facts li").forEach((li) => li.classList.toggle("hit", li.id === "fact-" + id));
  const li = $("fact-" + id); if (li) li.scrollIntoView({ behavior: "smooth", block: "center" });
}

async function ask() {
  const q = $("q").value.trim(); if (!q) return;
  const out = $("out"); out.replaceChildren(el("p", "thinking", "Thinking... (usually 1-4 s, up to about 20 s)"));
  $("ask").disabled = true;
  try {
    const res = await fetch("ask", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ question: q }) });
    const data = await res.json();
    out.replaceChildren(res.ok ? render(data) : el("p", "error", data.message || "Something went wrong."));
  } catch (err) {
    out.replaceChildren(el("p", "error", "Can't reach the assistant right now."));
  } finally { $("ask").disabled = false; }
}
</script>
</body></html>
"""


# ---------------------------------------------------------------------------
# The app
# ---------------------------------------------------------------------------

def create_app(hybrid_factory=None, settings=None):
    """Build the Flask app that serves /, /ask and /health.

    Args:
        hybrid_factory: Callable returning a ``hybrid.Hybrid``; defaults to a real one with
            its own logging turned off. Tests can pass a fake.
        settings: ``Settings`` instance; defaults to one read from the environment.

    Returns:
        The configured Flask application.
    """
    s = settings or Settings()
    if hybrid_factory is None:
        def hybrid_factory():
            """Default factory: a real ``hybrid.Hybrid`` with its own log disabled."""
            import hybrid
            return hybrid.Hybrid(verbose=False, log_path=None)   # api.py keeps its own log
    engine = Engine(hybrid_factory, s.max_queue)
    limiter = RateLimiter(s.rate_per_minute, s.rate_per_day, s.rate_total_per_day)
    log_lock = threading.Lock()
    app = Flask(__name__)
    if hasattr(app, "json") and hasattr(app.json, "sort_keys"):
        app.json.sort_keys = False                # keep answer fields in a readable order
    app.extensions["icitizen_engine"] = engine

    def key_ok():
        """Return True if no API key is configured or the X-API-Key header matches it."""
        if not s.api_key:
            return True
        return hmac.compare_digest(request.headers.get("X-API-Key", ""), s.api_key)

    def visitor():
        """Identify the visitor (client IP) for rate limiting.

        Trusts ``CLIENT_IP_HEADER`` only for requests from the local tunnel, and X-Forwarded-For
        only when the request carries the gateway's API key.
        """
        # Behind API Gateway the visitor's IP is the first X-Forwarded-For entry. Only trusted
        # when the request carries the gateway's key (otherwise anyone could fake the header).
        ip = request.remote_addr or "?"
        if s.client_ip_header and ip in ("127.0.0.1", "::1") and request.headers.get(s.client_ip_header):
            return request.headers[s.client_ip_header].split(",")[0].strip()   # behind a local tunnel
        fwd = request.headers.get("X-Forwarded-For", "")
        if fwd and s.api_key and key_ok():
            ip = fwd.split(",")[0].strip()
        return ip

    def error(status, code, message, **extra):
        """Build a JSON error response.

        Args:
            status: HTTP status code.
            code: Short machine-readable error code.
            message: Human-readable message.
            **extra: Extra fields to include.
        """
        return jsonify({"error": code, "message": message, **extra}), status

    def write_log(entry):
        """Append one JSON entry to the ask log, if logging is enabled."""
        if not s.log_path:
            return
        with log_lock, open(s.log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")

    @app.after_request
    def cors(resp):
        """Add CORS headers for allowed website origins."""
        origin = (request.headers.get("Origin") or "").rstrip("/")
        if origin and (s.allow_any_origin or origin in s.allowed_origins):
            resp.headers["Access-Control-Allow-Origin"] = "*" if s.allow_any_origin else origin
            resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
            resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
            resp.headers["Access-Control-Max-Age"] = "600"
        resp.headers["Vary"] = "Origin"
        return resp

    @app.route("/", methods=["GET"])
    def demo_page():
        """GET / - serve the small test page (disabled with DEMO_PAGE=0)."""
        if os.getenv("DEMO_PAGE", "1") == "0":
            return error(404, "not_found", "Use POST /ask or GET /health.")
        return DEMO_HTML, 200, {"Content-Type": "text/html; charset=utf-8"}

    @app.route("/health", methods=["GET"])
    def health():
        """GET /health - engine status; with ?deep=1 also runs a small Neptune query."""
        out = {"status": engine.status, "uptime_s": round(time.time() - engine.started)}
        if engine.error:
            out["error"] = engine.error
        h = engine.hybrid
        if h is not None:
            out["model"] = getattr(getattr(h.rag, "llm", None), "model", None)
            out["senators_loaded"] = len(h.rag.retriever.L.senators)
            out["mcp_agent"] = "started" if getattr(h, "_agent", None) is not None else "not started"
            if request.args.get("deep"):
                try:
                    n = engine.submit(lambda hy: hy.rag.g.run("MATCH (s:Senator) RETURN count(s) AS n")[0]["n"],
                                      timeout=10)
                    out["neptune"] = f"ok ({n} senators)"
                except Busy:
                    out["neptune"] = "busy (answering questions)"
                except Exception as exc:  # noqa: BLE001
                    out["neptune"] = f"error: {type(exc).__name__}"
                    out["status"] = "error"
        code = 200 if out["status"] == "ok" else 503
        return jsonify(out), code

    @app.route("/ask", methods=["POST", "OPTIONS"])
    def ask():
        """POST /ask - validate the question, apply rate limits, and return the hybrid answer.

        Request body: ``{"question": "..."}``.
        Response: ``{"id", "answer", "route", "facts", "seconds", "model"}`` or a JSON error.
        """
        if request.method == "OPTIONS":           # browser preflight
            return "", 204
        if not key_ok():
            return error(401, "unauthorized", "Missing or wrong API key.")
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return error(400, "bad_request", 'Send JSON like {"question": "..."}.')
        q = body.get("question")
        if not isinstance(q, str) or not q.strip():
            return error(400, "empty_question", "Please type a question.")
        q = " ".join(q.split())
        if len(q) > s.max_question_chars:
            return error(400, "question_too_long",
                         f"Please keep questions under {s.max_question_chars} characters.",
                         max_chars=s.max_question_chars)
        who = visitor()
        wait = limiter.check(who)
        if wait is not None:
            resp = error(429, "rate_limited", "You're asking questions too quickly. Please wait a moment.",
                         retry_after_s=wait)
            resp[0].headers["Retry-After"] = str(wait)
            return resp

        rid = uuid.uuid4().hex[:12]
        t0 = time.time()
        status, entry = 200, {"id": rid, "time": dt.datetime.now().isoformat(timespec="seconds"),
                              "visitor": hashlib.sha256(who.encode()).hexdigest()[:10], "question": q}
        try:
            r = engine.submit(lambda hy: hy.ask(q), timeout=s.answer_timeout_s)
            facts = [{k: f.get(k) for k in ("id", "text", "source") if f.get(k) is not None}
                     for f in r.get("facts") or []]
            out = {"id": rid, "question": q, "answer": r["answer"], "route": r.get("route"),
                   "facts": facts, "seconds": round(time.time() - t0, 2), "model": r.get("model")}
            entry.update(route=r.get("route"), answer=r["answer"], seconds=out["seconds"])
            return jsonify(out)
        except NotReady:
            status = 503
            return error(503, "starting", "The assistant is starting up. Please try again in a minute.")
        except Busy:
            status = 503
            return error(503, "busy", "The assistant is busy right now. Please try again in a few seconds.")
        except TimeoutError:
            status = 504
            return error(504, "timeout", "That question took too long to answer. Please try again or rephrase it.")
        except Exception as exc:  # noqa: BLE001
            if _is_rate_limit(exc):
                status = 503
                return error(503, "model_busy",
                             "The assistant has hit its usage limit for the moment. Please try again in a minute.")
            status = 500
            log.exception("answer failed (id %s)", rid)
            entry["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
            return error(500, "internal_error", "Something went wrong answering that question.", id=rid)
        finally:
            entry.update(status=status, seconds=entry.get("seconds", round(time.time() - t0, 2)))
            write_log(entry)

    @app.errorhandler(404)
    def not_found(_):
        """404 handler with a hint about the available endpoints."""
        return error(404, "not_found", "Use POST /ask or GET /health (or open / for the test page).")

    @app.errorhandler(405)
    def wrong_method(_):
        """405 handler with a hint about the available endpoints."""
        return error(405, "method_not_allowed", "Use POST /ask or GET /health.")

    return app


def _load_dotenv():
    """Load a local .env file if python-dotenv is installed."""
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:
        pass


_load_dotenv()
logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s")

# gunicorn imports `app`; created lazily so importing this module for tests has no side effects
app = None
if os.getenv("ICITIZEN_API_NO_AUTOSTART") != "1" and __name__ != "__main__":
    app = create_app()


def main():
    """Run the development server (use gunicorn in production)."""
    ap = argparse.ArgumentParser(description="iCitizen /ask API (development server).")
    ap.add_argument("--port", type=int, default=5055)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()
    a = create_app()
    print(f"iCitizen API on http://{args.host}:{args.port}  (POST /ask, GET /health) - development server; "
          f"use gunicorn on the real server")
    a.run(host=args.host, port=args.port, threaded=True)


if __name__ == "__main__":
    main()