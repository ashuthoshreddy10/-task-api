import os
import sqlite3
from pathlib import Path
from typing import Optional

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DB_PATH = BASE_DIR / "tasks.db"

DEFAULT_TASKS = [
    {"title": "Buy milk", "done": False},
    {"title": "Walk the dog", "done": False},
    {"title": "Write README", "done": True},
]


def get_db_path() -> Path:
    """Return the SQLite database path, always anchored to the project directory by default."""
    env_path = os.environ.get("TASKS_DB_PATH")
    if env_path:
        return Path(env_path)
    return DEFAULT_DB_PATH


def get_connection(db_path: Optional[Path] = None) -> sqlite3.Connection:
    """Open a SQLite connection with Row factory enabled."""
    target = db_path or get_db_path()
    conn = sqlite3.connect(str(target), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def row_to_task(row: sqlite3.Row) -> dict:
    """Convert a sqlite3.Row into the API task dictionary with Python bool."""
    return {
        "id": row["id"],
        "title": row["title"],
        "done": bool(row["done"]),
    }


def init_db(db_path: Optional[Path] = None) -> None:
    """Create the tasks table if missing and seed 3 example tasks atomically if empty."""
    conn = get_connection(db_path)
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


def list_tasks_db(
    done: Optional[bool] = None,
    search: Optional[str] = None,
    limit: Optional[int] = None,
    offset: int = 0,
    db_path: Optional[Path] = None,
) -> list[dict]:
    """Fetch tasks from SQLite with optional filtering, search, and pagination."""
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

    conn = get_connection(db_path)
    try:
        rows = conn.execute(query, params).fetchall()
        return [row_to_task(row) for row in rows]
    finally:
        conn.close()


def get_task_db(task_id: int, db_path: Optional[Path] = None) -> Optional[dict]:
    """Fetch a single task by ID from SQLite, or None if not found."""
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT id, title, done FROM tasks WHERE id = ?",
            (task_id,),
        ).fetchone()
        return row_to_task(row) if row is not None else None
    finally:
        conn.close()


def get_stats_db(db_path: Optional[Path] = None) -> dict:
    """Compute total, done, and open task counts from SQLite."""
    conn = get_connection(db_path)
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


def create_task_db(title: str, db_path: Optional[Path] = None) -> dict:
    """Insert a new task into SQLite and return the created task."""
    conn = get_connection(db_path)
    try:
        with conn:
            cursor = conn.execute(
                "INSERT INTO tasks (title, done) VALUES (?, ?)",
                (title, 0),
            )
            task_id = cursor.lastrowid
        return {"id": task_id, "title": title, "done": False}
    finally:
        conn.close()


def update_task_db(
    task_id: int,
    title: Optional[str] = None,
    done: Optional[bool] = None,
    db_path: Optional[Path] = None,
) -> Optional[dict]:
    """Update a task's title and/or done status in SQLite, or return None if not found."""
    conn = get_connection(db_path)
    try:
        with conn:
            row = conn.execute(
                "SELECT id, title, done FROM tasks WHERE id = ?",
                (task_id,),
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


def delete_task_db(task_id: int, db_path: Optional[Path] = None) -> bool:
    """Delete a task by ID from SQLite. Return True if a row was deleted."""
    conn = get_connection(db_path)
    try:
        with conn:
            cursor = conn.execute(
                "DELETE FROM tasks WHERE id = ?",
                (task_id,),
            )
            return cursor.rowcount > 0
    finally:
        conn.close()


def reset_tasks_db(db_path: Optional[Path] = None) -> list[dict]:
    """Reset the tasks table to the 3 default example tasks."""
    conn = get_connection(db_path)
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
    return list_tasks_db(db_path=db_path)
