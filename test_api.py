import os
import sqlite3
from pathlib import Path
from typing import Optional

import pytest
from fastapi.testclient import TestClient

from database import set_repository
from main import app
from postgres_repository import DEFAULT_TASKS, PostgresTaskRepository, get_database_url
from repository import TaskRepository


class SQLiteTestRepository(TaskRepository):
    """Isolated temporary SQLite TaskRepository used to verify the API contract without touching Postgres."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    @staticmethod
    def _row_to_task(row: sqlite3.Row) -> dict:
        return {"id": row["id"], "title": row["title"], "done": bool(row["done"])}

    def init_db(self) -> None:
        conn = self._connect()
        try:
            with conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS tasks (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        title TEXT NOT NULL,
                        done BOOLEAN NOT NULL DEFAULT 0
                    )
                    """
                )
                count = conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
                if count == 0:
                    conn.executemany(
                        "INSERT INTO tasks (title, done) VALUES (?, ?)",
                        [(t["title"], int(t["done"])) for t in DEFAULT_TASKS],
                    )
        finally:
            conn.close()

    def close(self) -> None:
        pass

    def health_check(self) -> bool:
        conn = self._connect()
        try:
            conn.execute("SELECT 1").fetchone()
            return True
        finally:
            conn.close()

    def list_tasks(
        self,
        done: Optional[bool] = None,
        search: Optional[str] = None,
        limit: Optional[int] = None,
        offset: int = 0,
    ) -> list[dict]:
        query = "SELECT id, title, done FROM tasks"
        conditions: list[str] = []
        params: list[object] = []

        if done is not None:
            conditions.append("done = ?")
            params.append(int(done))
        if search:
            conditions.append("INSTR(LOWER(title), ?) > 0")
            params.append(search.lower())
        if conditions:
            query += " WHERE " + " AND ".join(conditions)
        query += " ORDER BY id ASC"
        if limit is not None:
            query += " LIMIT ? OFFSET ?"
            params.extend([limit, offset])
        elif offset:
            query += " LIMIT -1 OFFSET ?"
            params.append(offset)

        conn = self._connect()
        try:
            rows = conn.execute(query, params).fetchall()
            return [self._row_to_task(r) for r in rows]
        finally:
            conn.close()

    def get_task(self, task_id: int) -> Optional[dict]:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT id, title, done FROM tasks WHERE id = ?", (task_id,)
            ).fetchone()
            return self._row_to_task(row) if row is not None else None
        finally:
            conn.close()

    def get_stats(self) -> dict:
        conn = self._connect()
        try:
            row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    COALESCE(SUM(CASE WHEN done = 1 THEN 1 ELSE 0 END), 0) AS done_count
                FROM tasks
                """
            ).fetchone()
            total = row["total"]
            done_count = row["done_count"]
            return {"total": total, "done": done_count, "open": total - done_count}
        finally:
            conn.close()

    def create_task(self, title: str) -> dict:
        conn = self._connect()
        try:
            with conn:
                cur = conn.execute(
                    "INSERT INTO tasks (title, done) VALUES (?, ?)", (title, 0)
                )
                return {"id": cur.lastrowid, "title": title, "done": False}
        finally:
            conn.close()

    def update_task(
        self,
        task_id: int,
        title: Optional[str] = None,
        done: Optional[bool] = None,
    ) -> Optional[dict]:
        conn = self._connect()
        try:
            with conn:
                row = conn.execute(
                    "SELECT id, title, done FROM tasks WHERE id = ?", (task_id,)
                ).fetchone()
                if row is None:
                    return None
                new_title = title if title is not None else row["title"]
                new_done = int(done) if done is not None else row["done"]
                conn.execute(
                    "UPDATE tasks SET title = ?, done = ? WHERE id = ?",
                    (new_title, new_done, task_id),
                )
                return {"id": task_id, "title": new_title, "done": bool(new_done)}
        finally:
            conn.close()

    def delete_task(self, task_id: int) -> bool:
        conn = self._connect()
        try:
            with conn:
                cur = conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
                return cur.rowcount > 0
        finally:
            conn.close()

    def reset_tasks(self) -> list[dict]:
        conn = self._connect()
        try:
            with conn:
                conn.execute("DELETE FROM tasks")
                conn.execute("DELETE FROM sqlite_sequence WHERE name = 'tasks'")
                conn.executemany(
                    "INSERT INTO tasks (title, done) VALUES (?, ?)",
                    [(t["title"], int(t["done"])) for t in DEFAULT_TASKS],
                )
        finally:
            conn.close()
        return self.list_tasks()


@pytest.fixture()
def isolated_repo(tmp_path):
    """Provide an isolated repository per test so the user's Postgres/SQLite data is never touched."""
    test_pg_url = os.environ.get("TEST_DATABASE_URL")
    if test_pg_url:
        repo = PostgresTaskRepository(database_url=test_pg_url, max_retries=3, retry_delay=0.5)
        set_repository(repo)
        repo.init_db()
        repo.reset_tasks()
        yield repo
        set_repository(None)
    else:
        db_file = tmp_path / "test_tasks.db"
        repo = SQLiteTestRepository(db_file)
        set_repository(repo)
        yield repo
        set_repository(None)


def test_db_auto_created_and_seeded_once(isolated_repo):
    with TestClient(app) as client:
        resp = client.get("/tasks")
        assert resp.status_code == 200
        tasks = resp.json()
        assert len(tasks) == 3
        assert tasks == [
            {"id": 1, "title": "Buy milk", "done": False},
            {"id": 2, "title": "Walk the dog", "done": False},
            {"id": 3, "title": "Write README", "done": True},
        ]

    # Re-initializing on restart must not duplicate seed rows
    set_repository(isolated_repo)
    with TestClient(app) as client:
        resp = client.get("/tasks")
        assert resp.status_code == 200
        assert len(resp.json()) == 3


def test_health_endpoint(isolated_repo):
    with TestClient(app) as client:
        resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.json() == {"status": "ok", "db": "ok"}


def test_get_single_task_and_404(isolated_repo):
    with TestClient(app) as client:
        resp = client.get("/tasks/1")
        assert resp.status_code == 200
        assert resp.json() == {"id": 1, "title": "Buy milk", "done": False}

        missing = client.get("/tasks/999")
        assert missing.status_code == 404
        assert missing.json() == {"error": "Task 999 not found"}


def test_create_task_and_validation(isolated_repo):
    with TestClient(app) as client:
        r_missing = client.post("/tasks", json={})
        assert r_missing.status_code == 400
        assert "error" in r_missing.json()

        r_empty = client.post("/tasks", json={"title": "   "})
        assert r_empty.status_code == 400
        assert "error" in r_empty.json()

        r_created = client.post("/tasks", json={"title": "  Learn Postgres  "})
        assert r_created.status_code == 201
        assert r_created.json() == {"id": 4, "title": "Learn Postgres", "done": False}


def test_update_task_and_validation(isolated_repo):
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


def test_delete_task_and_404(isolated_repo):
    with TestClient(app) as client:
        r404 = client.delete("/tasks/999")
        assert r404.status_code == 404
        assert r404.json() == {"error": "Task 999 not found"}

        r204 = client.delete("/tasks/2")
        assert r204.status_code == 204
        assert r204.content == b""

        r_check = client.get("/tasks/2")
        assert r_check.status_code == 404


def test_query_filters_stats_and_reset(isolated_repo):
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


def test_persistence_across_restarts(isolated_repo):
    with TestClient(app) as client:
        created = client.post("/tasks", json={"title": "Survives restart"}).json()
        client.put(f"/tasks/{created['id']}", json={"done": True})
        client.delete("/tasks/1")

    set_repository(isolated_repo)
    with TestClient(app) as client_after_restart:
        tasks = client_after_restart.get("/tasks").json()
        ids = [t["id"] for t in tasks]
        assert 1 not in ids
        assert created["id"] in ids
        fetched = client_after_restart.get(f"/tasks/{created['id']}").json()
        assert fetched == {"id": created["id"], "title": "Survives restart", "done": True}


def test_sql_injection_safety(isolated_repo):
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


def test_database_url_normalization(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgres://postgres:dev@db:5432/tasks")
    assert get_database_url() == "postgresql://postgres:dev@db:5432/tasks"

    monkeypatch.setenv("DATABASE_URL", "postgresql://postgres:dev@localhost:5432/tasks")
    assert get_database_url() == "postgresql://postgres:dev@localhost:5432/tasks"


def test_postgres_retry_fails_clearly_when_unreachable():
    repo = PostgresTaskRepository(
        database_url="postgresql://postgres:dev@127.0.0.1:59999/tasks",
        max_retries=2,
        retry_delay=0.1,
    )
    with pytest.raises(RuntimeError, match="Could not connect to PostgreSQL after 2 attempts"):
        repo.init_db()
