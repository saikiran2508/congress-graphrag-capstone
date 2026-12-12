"""Run the /ask API from the SageMaker notebook with a free public HTTPS address
(Cloudflare quick tunnel). For demos and testing: it works only while the notebook is
running, and the address changes every time you start it.

In a notebook cell (in ~/SageMaker, next to api.py):
    import public_api
    public_api.start()                                   # prints https://....trycloudflare.com
    public_api.start(origins="https://your-site.com")    # only that website's browsers may call it
    public_api.status()                                  # is it still up?
    public_api.stop()                                    # always stop it when you're done

Limits while public (change with arguments to start()): 10 questions per visitor per minute,
200 per visitor per day, 500 per day from everyone together (protects the Gemini quota).
No API key is used here: anyone with the address can ask, so share it only with the team.
"""
import json
import os
import platform
import re
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
CLOUDFLARED = os.path.join(HERE, "cloudflared")
API_LOG = os.path.join(HERE, "api_server.log")
TUNNEL_LOG = os.path.join(HERE, "tunnel.log")
URL_FILE = os.path.join(HERE, "public_url.txt")
PORT = 5055
_procs = {}
URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")


def _download_cloudflared():
    """Download the cloudflared binary for this machine's architecture (first run only).

    Raises:
        SystemExit: If the CPU architecture is not supported.
    """
    arch = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}.get(platform.machine())
    if not arch:
        raise SystemExit(f"Unsupported machine type {platform.machine()}")
    url = f"https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-{arch}"
    print("Downloading cloudflared (once)...", flush=True)
    urllib.request.urlretrieve(url, CLOUDFLARED)
    os.chmod(CLOUDFLARED, 0o755)


def _health(base, timeout=5):
    """Call ``<base>/health`` and return the status code and JSON body.

    Args:
        base: Base URL of the API.
        timeout: Seconds to wait.

    Returns:
        Tuple of (HTTP status, parsed JSON body or {}).
    """
    try:
        with urllib.request.urlopen(f"{base}/health", timeout=timeout) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read())
        except Exception:  # noqa: BLE001
            return e.code, {}
    except Exception as e:  # noqa: BLE001
        return None, {"error": str(e)}


def _tail(path, n=1500):
    """Return the last ``n`` characters of a log file, or "" if it cannot be read."""
    try:
        return open(path, encoding="utf-8", errors="replace").read()[-n:]
    except OSError:
        return ""


def start(origins="*", per_minute=10, per_day=200, total_per_day=500, port=PORT, wait_s=120, api_cmd=None):
    """Start the API and the tunnel; return the public https address."""
    stop(quiet=True)
    if not os.path.exists(CLOUDFLARED):
        _download_cloudflared()

    env = dict(os.environ, ALLOWED_ORIGINS=origins, RATE_PER_MINUTE=str(per_minute),
               RATE_PER_DAY=str(per_day), RATE_TOTAL_PER_DAY=str(total_per_day),
               CLIENT_IP_HEADER="CF-Connecting-IP")
    env.pop("API_KEY", None)        # no gateway here to add a key
    cmd = api_cmd or [sys.executable, "api.py", "--port", str(port)]
    _procs["api"] = subprocess.Popen(cmd, cwd=HERE, env=env, stdout=open(API_LOG, "w"),
                                     stderr=subprocess.STDOUT)

    print("Starting the API (connecting to Neptune, starting the MCP agent)...", flush=True)
    local = f"http://127.0.0.1:{port}"
    t0 = time.time()
    while True:
        if _procs["api"].poll() is not None:
            print(_tail(API_LOG))
            raise SystemExit("The API stopped while starting - see the log above.")
        code, body = _health(local)
        if code == 200:
            break
        if body.get("status") == "error":
            print(json.dumps(body, indent=1))
            stop(quiet=True)
            raise SystemExit("The API could not start - see the error above.")
        if time.time() - t0 > wait_s:
            print(_tail(API_LOG))
            stop(quiet=True)
            raise SystemExit("The API did not become ready in time.")
        time.sleep(2)
    print(f"API ready: {body.get('senators_loaded')} senators, model {body.get('model')}", flush=True)

    _procs["tunnel"] = subprocess.Popen(
        [CLOUDFLARED, "tunnel", "--url", local, "--no-autoupdate", "--protocol", "http2"],
        cwd=HERE, stdout=open(TUNNEL_LOG, "w"), stderr=subprocess.STDOUT)
    url = None
    t0 = time.time()
    while time.time() - t0 < 60:
        m = URL_RE.search(_tail(TUNNEL_LOG, 20000))
        if m:
            url = m.group(0)
            break
        if _procs["tunnel"].poll() is not None:
            break
        time.sleep(1)
    if not url:
        print(_tail(TUNNEL_LOG))
        stop(quiet=True)
        raise SystemExit("The tunnel did not start - see the log above.")

    # the address can take a few seconds to start working
    for _ in range(30):
        if _health(url, timeout=10)[0] == 200:
            break
        time.sleep(2)
    open(URL_FILE, "w").write(url + "\n")
    print(f"\nPublic address:  {url}")
    print(f"  ask:     POST {url}/ask   {{\"question\": \"...\"}}")
    print(f"  health:  GET  {url}/health")
    print(f"Allowed website origins: {origins}  |  limits: {per_minute}/min and {per_day}/day per visitor, "
          f"{total_per_day}/day in total")
    print("Stop it with public_api.stop() when you're done.")
    return url


def status():
    """Print whether the API and tunnel processes are running and check the public /health.

    Returns:
        The public URL, or None if no tunnel has been started.
    """
    url = open(URL_FILE).read().strip() if os.path.exists(URL_FILE) else None
    running = {k: p.poll() is None for k, p in _procs.items()}
    print("processes:", running or "none started from this notebook session")
    if url:
        code, body = _health(url, timeout=10)
        print(f"{url}/health -> {code} {json.dumps(body)}")
    return url


def stop(quiet=False):
    """Stop the tunnel and API processes started from this notebook session.

    Args:
        quiet: If True, do not print a message.
    """
    for name in ("tunnel", "api"):
        p = _procs.pop(name, None)
        if p and p.poll() is None:
            p.terminate()
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()
    # also stop copies left over from an earlier kernel session
    subprocess.run(["pkill", "-f", f"{CLOUDFLARED} tunnel"], check=False)
    subprocess.run(["pkill", "-f", "api.py --port"], check=False)
    if os.path.exists(URL_FILE):
        os.remove(URL_FILE)
    if not quiet:
        print("Stopped the tunnel and the API.")
