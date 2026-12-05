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
