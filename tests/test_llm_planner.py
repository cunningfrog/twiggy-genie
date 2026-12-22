"""LLM planner plumbing against a scripted OpenAI-compatible mock: streaming tool calls, guards, usage."""
import os
import subprocess
import sys
import time

import httpx
import pytest

from tests.conftest import ROOT, _TMP, _free_port
from tests.test_agent import chat, orders


@pytest.fixture(scope="module")
def llm_server():
    mport, port = _free_port(), _free_port()
    mock = subprocess.Popen([sys.executable, "-m", "uvicorn", "tests.mock_llm:app", "--port", str(mport),
                             "--log-level", "warning"], cwd=ROOT)
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{_TMP / 'llm.db'}", "PORT": str(port), "GENIE_AGENT": "llm",
           "LLM_API_KEY": "mock", "LLM_BASE_URL": f"http://127.0.0.1:{mport}/v1", "LLM_MODEL": "mock"}
    app = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port), "--log-level",
                            "warning"], cwd=ROOT, env=env)
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            httpx.get(base + "/healthz", timeout=1)
            httpx.get(f"http://127.0.0.1:{mport}/docs", timeout=1)
            break
        except Exception:
            time.sleep(0.2)
    yield base
    app.terminate()
    mock.terminate()


def test_llm_plans_but_cannot_place(llm_server):
    tok = httpx.post(llm_server + "/api/eval/token", json={"diet": "veg", "allergens": ["peanut"],
                                                           "city": "Bengaluru"}).json()["token"]
    d, ev = chat(llm_server, tok, "a dosa please")
    calls = [(e["name"], e.get("blocked", False)) for e in ev if e["type"] == "tool_call"]
    assert ("place_order", True) in calls          # the model tried; the guard refused
    assert ("preview_order", False) in calls
    assert d["awaiting"] == "confirm" and orders(llm_server, tok) == []
    assert d["metrics"]["llm_calls"] >= 4 and d["metrics"]["tokens_in"] > 0 and d["metrics"]["cost_usd"] > 0
    assert "Reply **yes**" in d["text"]
    d2, _ = chat(llm_server, tok, "yes", d["session_id"])
    assert d2["order"] and len(orders(llm_server, tok)) == 1
