"""Alternative single-file FastAPI + sqlite3 implementation for Stage 6 (AI Rematch)."""

import os
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, HTTPException, status
from pydantic import BaseModel

DB_PATH = Path(__file__).resolve().parent / "tasks_ai.db"


def get_db_path() -> Path:
    return Path(os.environ.get("AI_TASKS_DB_PATH", str(DB_PATH)))


def get_db():
    conn = sqlite3.connect(str(get_db_path()), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def init_db():
    conn = sqlite3.connect(str(get_db_path()), check_same_thread=False)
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
            if conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 0:
                conn.executemany(
                    "INSERT INTO tasks (title, done) VALUES (?, ?)",
                    [("Buy milk", 0), ("Walk the dog", 0), ("Write README", 1)],
                )
    finally:
        conn.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(title="Task API (AI Rematch)", version="1.0", lifespan=lifespan)


class TaskCreate(BaseModel):
    title: str


class TaskUpdate(BaseModel):
    title: Optional[str] = None
    done: Optional[bool] = None


def to_dict(row: sqlite3.Row) -> dict:
    return {"id": row["id"], "title": row["title"], "done": bool(row["done"])}


@app.get("/tasks")
def list_tasks(db: sqlite3.Connection = Depends(get_db)):
    rows = db.execute("SELECT id, title, done FROM tasks ORDER BY id").fetchall()
    return [to_dict(r) for r in rows]


@app.get("/tasks/{task_id}")
def get_task(task_id: int, db: sqlite3.Connection = Depends(get_db)):
    row = db.execute("SELECT id, title, done FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Task not found")
    return to_dict(row)


@app.post("/tasks", status_code=status.HTTP_201_CREATED)
def create_task(payload: TaskCreate, db: sqlite3.Connection = Depends(get_db)):
    if not payload.title.strip():
        raise HTTPException(status_code=400, detail="Title cannot be empty")
    with db:
        cur = db.execute("INSERT INTO tasks (title, done) VALUES (?, 0)", (payload.title.strip(),))
    return {"id": cur.lastrowid, "title": payload.title.strip(), "done": False}


@app.put("/tasks/{task_id}")
def update_task(task_id: int, payload: TaskUpdate, db: sqlite3.Connection = Depends(get_db)):
    row = db.execute("SELECT id, title, done FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Task not found")
    new_title = payload.title.strip() if payload.title is not None else row["title"]
    new_done = int(payload.done) if payload.done is not None else row["done"]
    with db:
        db.execute("UPDATE tasks SET title = ?, done = ? WHERE id = ?", (new_title, new_done, task_id))
    return {"id": task_id, "title": new_title, "done": bool(new_done)}


@app.delete("/tasks/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_task(task_id: int, db: sqlite3.Connection = Depends(get_db)):
    with db:
        cur = db.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
    if cur.rowcount == 0:
        raise HTTPException(status_code=404, detail="Task not found")
    return None
