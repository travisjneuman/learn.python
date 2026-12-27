# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "httpx==0.29.0",
#   "primitive-fastapi-forecast-demo @ https://github.com/primitivesystemsdev/examples/releases/download/python-worker-fbc17a67/primitive_fastapi_forecast_demo-0.0.5-py3-none-any.whl#sha256=b98ca667c48d3000dc0000b0ea98b3fd9a1c6f4d82e5fd43765f811a21327ea4",
# ]
# ///
"""Break it, step 3. What does the caller see if a background task fails?"""

import asyncio
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, Mock

from fastapi import BackgroundTasks, FastAPI
from httpx import ASGITransport, AsyncClient


async def post_once(app):
    # By default the test client would raise the server's exception.
    # Turn that off here to inspect the response already sent to the caller.
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test", trust_env=False) as client:
        return await client.post("/background-job")


def test_background_failure_after_response(monkeypatch):
    import app as lesson

    failed_task = AsyncMock(side_effect=RuntimeError("Task failed"))
    monkeypatch.setattr(lesson, "process_in_background", failed_task)
    monkeypatch.setattr(lesson, "task_log", [])

    response = asyncio.run(post_once(lesson.app))

    failed_task.assert_awaited_once()
    assert response.status_code == 200
    assert "started" in response.json()["message"]
    assert lesson.task_log == []


def recover(folder):
    from first_worker.app_jobs.jobs import Jobs

    database = folder / "jobs.sqlite"
    jobs = Jobs(database)
    jobs.init()
    app = FastAPI()
    start_worker = Mock(side_effect=RuntimeError("Worker unavailable"))

    @app.post("/background-job", status_code=202)
    def submit(tasks: BackgroundTasks):
        # One pretend user, one fixed request. All amounts are in cents.
        receipt = jobs.submit(1, "march", {"invoices": [50, 75], "payment": 125})
        tasks.add_task(start_worker)
        return receipt

    response = asyncio.run(post_once(app))
    start_worker.assert_called_once()
    assert response.status_code == 202
    receipt = response.json()
    assert receipt["state"] == "pending"
    assert Jobs(database).read(1, "march") == receipt
    print("Callback failed. Response 202. Saved request still pending.", flush=True)

    # One new Python process reads the saved input. No second POST.
    subprocess.run(
        [sys.executable, "-m", "first_worker.app_jobs", "work", str(database)], check=True
    )
    answer = Jobs(database).read(1, "march")
    assert answer == {**receipt, "state": "succeeded", "result": {"minimumInvoices": 2}}
    print("The same request succeeded. Two invoices add up to 125 cents.")


def test_callback_failure(tmp_path):
    import pytest

    pytest.importorskip("first_worker.app_jobs.jobs", reason="Optional SQLite worker exercise")
    recover(tmp_path)


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        recover(Path(folder))
