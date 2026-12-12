"""/ask API tests with a fake answering engine (no Neptune, no LLM)."""
import time
from types import SimpleNamespace

import pytest

import api


class FakeHybrid:
    """Answers every question the same way, like hybrid.Hybrid.ask would."""

    def __init__(self, error=None):
        self.error = error
        self._agent = None
        self.agent = "fake-agent"          # api.py warms the MCP agent up at start
        self.rag = SimpleNamespace(llm=SimpleNamespace(model="fake"),
                                   retriever=SimpleNamespace(L=SimpleNamespace(senators=[1, 2, 3])))

    def ask(self, question):
        if self.error:
            raise self.error
        return {"answer": f"Answer to: {question} [F1]", "route": "graphrag", "model": "fake",
                "facts": [{"id": "F1", "text": "A fact.", "source": "Senator:K000367", "extra": 1}]}


def make_client(monkeypatch, hybrid=None, **env):
    """Build a test client with settings from env vars and wait for the engine to start."""
    monkeypatch.setenv("ASK_LOG", "")
    for k, v in env.items():
        monkeypatch.setenv(k, str(v))
    app = api.create_app(hybrid_factory=lambda: hybrid or FakeHybrid(), settings=api.Settings())
    engine = app.extensions["icitizen_engine"]
    for _ in range(100):
        if engine.status != "starting":
            break
        time.sleep(0.01)
    return app.test_client()


def test_health_ok(monkeypatch):
    r = make_client(monkeypatch).get("/health")
    body = r.get_json()
    assert r.status_code == 200 and body["status"] == "ok"
    assert body["model"] == "fake" and body["senators_loaded"] == 3


def test_ask_returns_answer_route_and_clean_facts(monkeypatch):
    r = make_client(monkeypatch).post("/ask", json={"question": "  Who   works with Klobuchar? "})
    body = r.get_json()
    assert r.status_code == 200
    assert body["question"] == "Who works with Klobuchar?"            # whitespace collapsed
    assert body["route"] == "graphrag" and body["answer"].endswith("[F1]")
    assert body["facts"] == [{"id": "F1", "text": "A fact.", "source": "Senator:K000367"}]


@pytest.mark.parametrize("payload, code", [
    (None, "bad_request"),
    ({"question": "   "}, "empty_question"),
    ({"question": "x" * 600}, "question_too_long"),
])
def test_ask_rejects_bad_input(monkeypatch, payload, code):
    client = make_client(monkeypatch)
    r = client.post("/ask", data="not json") if payload is None else client.post("/ask", json=payload)
    assert r.status_code == 400 and r.get_json()["error"] == code


def test_api_key_required_when_set(monkeypatch):
    client = make_client(monkeypatch, API_KEY="s3cret")
    assert client.post("/ask", json={"question": "hi"}).status_code == 401
    ok = client.post("/ask", json={"question": "hi"}, headers={"X-API-Key": "s3cret"})
    assert ok.status_code == 200


def test_rate_limit_per_visitor(monkeypatch):
    client = make_client(monkeypatch, RATE_PER_MINUTE=2)
    codes = [client.post("/ask", json={"question": f"q{i}"}).status_code for i in range(3)]
    assert codes == [200, 200, 429]


def test_cors_only_for_allowed_origins(monkeypatch):
    client = make_client(monkeypatch, ALLOWED_ORIGINS="https://staging.icitizen.com")
    good = client.get("/health", headers={"Origin": "https://staging.icitizen.com"})
    bad = client.get("/health", headers={"Origin": "https://evil.example"})
    assert good.headers.get("Access-Control-Allow-Origin") == "https://staging.icitizen.com"
    assert "Access-Control-Allow-Origin" not in bad.headers


def test_model_rate_limit_becomes_503(monkeypatch):
    err = RuntimeError("429 RESOURCE_EXHAUSTED")
    r = make_client(monkeypatch, hybrid=FakeHybrid(error=err)).post("/ask", json={"question": "hi"})
    assert r.status_code == 503 and r.get_json()["error"] == "model_busy"


def test_rate_limiter_unit():
    lim = api.RateLimiter(per_minute=1, per_day=5)
    assert lim.check("a") is None
    assert lim.check("a") > 0            # must wait
    assert lim.check("b") is None        # other visitors unaffected
