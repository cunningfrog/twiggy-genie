import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parent.parent
_TMP = Path(tempfile.mkdtemp(prefix="twiggy_test_"))
# Configure before any app import: unit tests use their own SQLite file.
os.environ["DATABASE_URL"] = f"sqlite:///{_TMP / 'unit.db'}"
os.environ["GENIE_AGENT"] = "rules"
os.environ.setdefault("LLM_API_KEY", "")
sys.path.insert(0, str(ROOT))


@pytest.fixture(scope="session")
def seeded():
    from app.seed import seed

    seed()
    return True


@pytest.fixture()
def db(seeded):
    from app.db import SessionLocal

    s = SessionLocal()
    yield s
    s.rollback()
    s.close()


@pytest.fixture()
def make_user(db):
    from app import users

    def _make(**profile):
        u, token = users.create_eval_user(db, profile or {"diet": "nonveg", "city": "Bengaluru"})
        db.flush()
        return u

    return _make


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def server():
    """A real uvicorn process (HTTP + MCP) on a free port with a fresh database."""
    port = _free_port()
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{_TMP / 'server.db'}", "PORT": str(port),
           "SIM_SECONDS_PER_MINUTE": "0.2", "SIM_TICK_SECONDS": "0.5", "GENIE_AGENT": "rules", "LLM_API_KEY": ""}
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port), "--log-level",
                             "warning"], cwd=ROOT, env=env)
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            if httpx.get(base + "/healthz", timeout=1).status_code == 200:
                break
        except Exception:
            time.sleep(0.2)
    else:
        proc.kill()
        raise RuntimeError("server did not start")
    yield base
    proc.terminate()
    proc.wait(timeout=10)


@pytest.fixture()
def eval_token(server):
    def _tok(**profile):
        body = {"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 500, **profile}
        r = httpx.post(server + "/api/eval/token", json=body)
        assert r.status_code == 200, r.text
        return r.json()["token"]

    return _tok
