import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from database import get_connection, init_db
from main import app


@pytest.fixture()
def temp_db(tmp_path, monkeypatch):
    """Provide an isolated temporary SQLite database path for each test."""
    db_file = tmp_path / "test_tasks.db"
    monkeypatch.setenv("TASKS_DB_PATH", str(db_file))
    return db_file


def test_db_auto_created_and_seeded_once(temp_db):
    assert not temp_db.exists()

    with TestClient(app) as client:
        assert temp_db.exists()
        resp = client.get("/tasks")
        assert resp.status_code == 200
        tasks = resp.json()
        assert len(tasks) == 3
        assert tasks == [
            {"id": 1, "title": "Buy milk", "done": False},
            {"id": 2, "title": "Walk the dog", "done": False},
            {"id": 3, "title": "Write README", "done": True},
        ]

    # Restarting the app must not duplicate seed rows
    with TestClient(app) as client:
        resp = client.get("/tasks")
        assert resp.status_code == 200
        assert len(resp.json()) == 3


def test_schema_and_sqlite_boolean_representation(temp_db):
    init_db(temp_db)
    conn = get_connection(temp_db)
    try:
        cols = {
            row["name"]: row["type"]
            for row in conn.execute("PRAGMA table_info(tasks)").fetchall()
        }
        assert cols == {"id": "INTEGER", "title": "TEXT", "done": "BOOLEAN"}

        raw_rows = conn.execute("SELECT id, title, done FROM tasks ORDER BY id").fetchall()
        assert [(r["id"], r["title"], r["done"]) for r in raw_rows] == [
            (1, "Buy milk", 0),
            (2, "Walk the dog", 0),
            (3, "Write README", 1),
        ]
    finally:
        conn.close()


def test_get_single_task_and_404(temp_db):
    with TestClient(app) as client:
        resp = client.get("/tasks/1")
        assert resp.status_code == 200
        assert resp.json() == {"id": 1, "title": "Buy milk", "done": False}

        missing = client.get("/tasks/999")
        assert missing.status_code == 404
        assert missing.json() == {"error": "Task 999 not found"}


def test_create_task_and_validation(temp_db):
    with TestClient(app) as client:
        r_missing = client.post("/tasks", json={})
        assert r_missing.status_code == 400
        assert "error" in r_missing.json()

        r_empty = client.post("/tasks", json={"title": "   "})
        assert r_empty.status_code == 400
        assert "error" in r_empty.json()

        r_created = client.post("/tasks", json={"title": "  Learn SQLite  "})
        assert r_created.status_code == 201
        assert r_created.json() == {"id": 4, "title": "Learn SQLite", "done": False}


def test_update_task_and_validation(temp_db):
    with TestClient(app) as client:
        r404 = client.put("/tasks/999", json={"done": True})
        assert r404.status_code == 404
        assert r404.json() == {"error": "Task 999 not found"}

        r400_empty = client.put("/tasks/1", json={})
        assert r400_empty.status_code == 400
        assert r400_empty.json() == {"error": "Provide at least one of: title, done"}

        r400_blank = client.put("/tasks/1", json={"title": "   "})
        assert r400_blank.status_code == 400
        assert "error" in r400_blank.json()

        r_done = client.put("/tasks/2", json={"done": True})
        assert r_done.status_code == 200
        assert r_done.json() == {"id": 2, "title": "Walk the dog", "done": True}

        r_title = client.put("/tasks/2", json={"title": "  Walk the dog twice  "})
        assert r_title.status_code == 200
        assert r_title.json() == {"id": 2, "title": "Walk the dog twice", "done": True}


def test_delete_task_and_404(temp_db):
    with TestClient(app) as client:
        r404 = client.delete("/tasks/999")
        assert r404.status_code == 404
        assert r404.json() == {"error": "Task 999 not found"}

        r204 = client.delete("/tasks/2")
        assert r204.status_code == 204
        assert r204.content == b""

        r_check = client.get("/tasks/2")
        assert r_check.status_code == 404


def test_query_filters_stats_and_reset(temp_db):
    with TestClient(app) as client:
        assert client.get("/tasks?done=true").json() == [
            {"id": 3, "title": "Write README", "done": True}
        ]
        assert client.get("/tasks?search=MILK").json() == [
            {"id": 1, "title": "Buy milk", "done": False}
        ]
        assert len(client.get("/tasks?limit=2&offset=1").json()) == 2
        assert client.get("/stats").json() == {"total": 3, "done": 1, "open": 2}

        client.post("/tasks", json={"title": "Extra"})
        assert client.get("/stats").json() == {"total": 4, "done": 1, "open": 3}

        reset_resp = client.post("/reset")
        assert reset_resp.status_code == 200
        assert len(reset_resp.json()) == 3


def test_persistence_across_restarts(temp_db):
    with TestClient(app) as client:
        created = client.post("/tasks", json={"title": "Survives restart"}).json()
        client.put(f"/tasks/{created['id']}", json={"done": True})
        client.delete("/tasks/1")

    with TestClient(app) as client_after_restart:
        tasks = client_after_restart.get("/tasks").json()
        ids = [t["id"] for t in tasks]
        assert 1 not in ids
        assert created["id"] in ids
        fetched = client_after_restart.get(f"/tasks/{created['id']}").json()
        assert fetched == {"id": created["id"], "title": "Survives restart", "done": True}


def test_sql_injection_safety(temp_db):
    payload = "x'); DROP TABLE tasks; --"
    with TestClient(app) as client:
        r = client.post("/tasks", json={"title": payload})
        assert r.status_code == 201
        assert r.json()["title"] == payload

        search_r = client.get("/tasks", params={"search": "' OR 1=1 --"})
        assert search_r.status_code == 200
        assert search_r.json() == []

        all_tasks = client.get("/tasks").json()
        assert len(all_tasks) == 4


def test_uvicorn_startup_and_persistence_from_subprocess(temp_db):
    """Verify the documented uvicorn startup command works end-to-end across restarts."""
    env = os.environ.copy()
    env["TASKS_DB_PATH"] = str(temp_db)
    project_dir = str(Path(__file__).resolve().parent)

    proc1 = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "main:app", "--port", "8765"],
        cwd=project_dir,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        for _ in range(30):
            try:
                r = httpx.get("http://127.0.0.1:8765/health", timeout=0.5)
                if r.status_code == 200:
                    break
            except Exception:
                time.sleep(0.2)
        else:
            pytest.fail("uvicorn server did not become ready in time")

        created = httpx.post(
            "http://127.0.0.1:8765/tasks",
            json={"title": "Real process task"},
            timeout=2.0,
        )
        assert created.status_code == 201
    finally:
        proc1.terminate()
        proc1.wait(timeout=5)

    proc2 = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "main:app", "--port", "8766"],
        cwd=project_dir,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        for _ in range(30):
            try:
                r = httpx.get("http://127.0.0.1:8766/health", timeout=0.5)
                if r.status_code == 200:
                    break
            except Exception:
                time.sleep(0.2)
        else:
            pytest.fail("second uvicorn server did not become ready in time")

        tasks = httpx.get("http://127.0.0.1:8766/tasks", timeout=2.0).json()
        assert len(tasks) == 4
        assert any(t["title"] == "Real process task" for t in tasks)
    finally:
        proc2.terminate()
        proc2.wait(timeout=5)
