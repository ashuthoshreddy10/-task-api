import os
import time
from pathlib import Path
from typing import Optional

import psycopg
from dotenv import load_dotenv
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from repository import TaskRepository

BASE_DIR = Path(__file__).resolve().parent
INIT_SQL_PATH = BASE_DIR / "sql" / "init.sql"

DEFAULT_TASKS = [
    {"title": "Buy milk", "done": False},
    {"title": "Walk the dog", "done": False},
    {"title": "Write README", "done": True},
]

FALLBACK_INIT_SQL = """
CREATE TABLE IF NOT EXISTS tasks (
    id SERIAL PRIMARY KEY,
    title TEXT NOT NULL,
    done BOOLEAN NOT NULL DEFAULT FALSE
);
"""


def get_database_url(database_url: Optional[str] = None) -> str:
    """Resolve and validate the PostgreSQL connection string from the environment."""
    load_dotenv()
    url = database_url or os.environ.get("DATABASE_URL", "").strip()
    if not url:
        raise RuntimeError(
            "DATABASE_URL environment variable is not set. "
            "Copy .env.example to .env or set DATABASE_URL in the environment."
        )
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://") :]
    return url


def _row_to_task(row: dict) -> dict:
    """Normalize a database row dictionary to the API task shape."""
    return {
        "id": int(row["id"]),
        "title": str(row["title"]),
        "done": bool(row["done"]),
    }


class PostgresTaskRepository(TaskRepository):
    """PostgreSQL-backed TaskRepository using psycopg 3 connection pooling."""

    def __init__(
        self,
        database_url: Optional[str] = None,
        max_retries: int = 10,
        retry_delay: float = 1.5,
    ) -> None:
        self._database_url = database_url
        self._max_retries = max_retries
        self._retry_delay = retry_delay
        self._pool: Optional[ConnectionPool] = None

    def _get_pool(self) -> ConnectionPool:
        """Lazily create and open the connection pool."""
        if self._pool is None:
            conninfo = get_database_url(self._database_url)
            self._pool = ConnectionPool(
                conninfo=conninfo,
                min_size=1,
                max_size=5,
                kwargs={"row_factory": dict_row},
                open=True,
            )
        return self._pool

    def init_db(self) -> None:
        """Wait for PostgreSQL readiness, apply schema, and seed default tasks once."""
        conninfo = get_database_url(self._database_url)
        last_error: Optional[Exception] = None
        for attempt in range(1, self._max_retries + 1):
            try:
                with psycopg.connect(conninfo, connect_timeout=3) as probe:
                    probe.execute("SELECT 1")
                break
            except Exception as exc:
                last_error = exc
                if attempt == self._max_retries:
                    raise RuntimeError(
                        f"Could not connect to PostgreSQL after {self._max_retries} attempts: {last_error}"
                    ) from last_error
                time.sleep(self._retry_delay)

        init_sql = (
            INIT_SQL_PATH.read_text(encoding="utf-8")
            if INIT_SQL_PATH.exists()
            else FALLBACK_INIT_SQL
        )

        pool = self._get_pool()
        with pool.connection() as conn:
            with conn.transaction():
                conn.execute(init_sql)
                row = conn.execute("SELECT COUNT(*) AS cnt FROM tasks").fetchone()
                if row["cnt"] == 0:
                    with conn.cursor() as cur:
                        cur.executemany(
                            "INSERT INTO tasks (title, done) VALUES (%s, %s)",
                            [(t["title"], bool(t["done"])) for t in DEFAULT_TASKS],
                        )

    def close(self) -> None:
        """Close the PostgreSQL connection pool cleanly."""
        if self._pool is not None:
            self._pool.close()
            self._pool = None

    def health_check(self) -> bool:
        """Run SELECT 1 against PostgreSQL to verify database connectivity."""
        try:
            pool = self._get_pool()
            with pool.connection() as conn:
                conn.execute("SELECT 1").fetchone()
            return True
        except Exception:
            return False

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
            conditions.append("done = %s")
            params.append(bool(done))

        if search:
            conditions.append("POSITION(%s IN LOWER(title)) > 0")
            params.append(search.lower())

        if conditions:
            query += " WHERE " + " AND ".join(conditions)

        query += " ORDER BY id ASC"

        if limit is not None:
            query += " LIMIT %s OFFSET %s"
            params.extend([limit, offset])
        elif offset:
            query += " OFFSET %s"
            params.append(offset)

        pool = self._get_pool()
        with pool.connection() as conn:
            rows = conn.execute(query, params).fetchall()
            return [_row_to_task(row) for row in rows]

    def get_task(self, task_id: int) -> Optional[dict]:
        pool = self._get_pool()
        with pool.connection() as conn:
            row = conn.execute(
                "SELECT id, title, done FROM tasks WHERE id = %s",
                (task_id,),
            ).fetchone()
            return _row_to_task(row) if row is not None else None

    def get_stats(self) -> dict:
        pool = self._get_pool()
        with pool.connection() as conn:
            row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    COALESCE(SUM(CASE WHEN done THEN 1 ELSE 0 END), 0) AS done_count
                FROM tasks
                """
            ).fetchone()
            total = int(row["total"])
            done_count = int(row["done_count"])
            return {"total": total, "done": done_count, "open": total - done_count}

    def create_task(self, title: str) -> dict:
        pool = self._get_pool()
        with pool.connection() as conn:
            with conn.transaction():
                row = conn.execute(
                    "INSERT INTO tasks (title, done) VALUES (%s, %s) RETURNING id, title, done",
                    (title, False),
                ).fetchone()
                return _row_to_task(row)

    def update_task(
        self,
        task_id: int,
        title: Optional[str] = None,
        done: Optional[bool] = None,
    ) -> Optional[dict]:
        pool = self._get_pool()
        with pool.connection() as conn:
            with conn.transaction():
                existing = conn.execute(
                    "SELECT id, title, done FROM tasks WHERE id = %s",
                    (task_id,),
                ).fetchone()
                if existing is None:
                    return None

                new_title = title if title is not None else existing["title"]
                new_done = bool(done) if done is not None else bool(existing["done"])
                updated = conn.execute(
                    "UPDATE tasks SET title = %s, done = %s WHERE id = %s RETURNING id, title, done",
                    (new_title, new_done, task_id),
                ).fetchone()
                return _row_to_task(updated)

    def delete_task(self, task_id: int) -> bool:
        pool = self._get_pool()
        with pool.connection() as conn:
            with conn.transaction():
                cur = conn.execute(
                    "DELETE FROM tasks WHERE id = %s",
                    (task_id,),
                )
                return cur.rowcount > 0

    def reset_tasks(self) -> list[dict]:
        pool = self._get_pool()
        with pool.connection() as conn:
            with conn.transaction():
                conn.execute("TRUNCATE TABLE tasks RESTART IDENTITY")
                with conn.cursor() as cur:
                    cur.executemany(
                        "INSERT INTO tasks (title, done) VALUES (%s, %s)",
                        [(t["title"], bool(t["done"])) for t in DEFAULT_TASKS],
                    )
        return self.list_tasks()
