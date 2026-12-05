

from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, field_validator
from typing import Optional

from auth import get_port, get_supabase_client, init_supabase
from supabase_auth.errors import AuthApiError
from database import (
    close_db,
    create_task_db,
    delete_task_db,
    get_stats_db,
    get_task_db,
    health_check_db,
    init_db,
    list_tasks_db,
    reset_tasks_db,
    update_task_db,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    init_supabase()
    yield
    close_db()


app = FastAPI(
    title="Task API",
    version="1.0",
    description="A PostgreSQL-backed CRUD API for managing a to-do list.",
    lifespan=lifespan,
)

# ---------------------------------------------------------------------------
# Request/response models (Pydantic gives us validation + OpenAPI for free)
# ---------------------------------------------------------------------------

class TaskCreate(BaseModel):
    title: str

    @field_validator("title")
    @classmethod
    def title_not_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("title must not be empty")
        return v


class TaskUpdate(BaseModel):
    title: Optional[str] = None
    done: Optional[bool] = None

    @field_validator("title")
    @classmethod
    def title_not_empty_if_present(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and not v.strip():
            raise ValueError("title must not be empty")
        return v


class Task(BaseModel):
    id: int
    title: str
    done: bool


class AuthCredentials(BaseModel):
    email: str
    password: str

    @field_validator("email")
    @classmethod
    def email_not_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("email must not be empty")
        return v.strip()

    @field_validator("password")
    @classmethod
    def password_not_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("password must not be empty")
        return v


def _serialize_supabase_obj(obj) -> dict:
    if isinstance(obj, dict):
        return obj
    if hasattr(obj, "model_dump"):
        return obj.model_dump(mode="json")
    return dict(vars(obj))


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    """
    The assignment spec wants 400 Bad Request for invalid/missing fields
    (e.g. missing title). FastAPI's default for this is 422, so we
    translate it here to match the spec.
    """
    errors = exc.errors()
    message = errors[0]["msg"] if errors else "Invalid request body"
    return JSONResponse(status_code=400, content={"error": message})


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    """Uniform { "error": ... } shape for 404s and other raised HTTPExceptions."""
    return JSONResponse(status_code=exc.status_code, content={"error": exc.detail})


# ---------------------------------------------------------------------------
# Stage 1: root + health
# ---------------------------------------------------------------------------

@app.get("/", summary="API info")
def root():
    """Describes this API and lists its endpoints."""
    return {
        "name": "Task API",
        "version": "1.0",
        "endpoints": [
            "/tasks",
            "/tasks/{id}",
            "/health",
            "/stats",
            "/reset",
        ],
    }


@app.get("/health", summary="Health check")
def health():
    """Health check that verifies database connectivity."""
    if not health_check_db():
        raise HTTPException(status_code=503, detail="Database unavailable")
    return {"status": "ok", "db": "ok"}


# ---------------------------------------------------------------------------
# Stage 2: Read
# ---------------------------------------------------------------------------

@app.get("/tasks", response_model=list[Task], summary="List tasks")
def list_tasks(
    done: Optional[bool] = None,
    search: Optional[str] = None,
    limit: Optional[int] = None,
    offset: int = 0,
):
    """
    List all tasks.

    Optional query params (bonus/stretch):
    - done: filter by completion status
    - search: case-insensitive substring match on title
    - limit / offset: pagination
    """
    return list_tasks_db(done=done, search=search, limit=limit, offset=offset)


@app.get("/tasks/{task_id}", response_model=Task, summary="Get a single task")
def get_task(task_id: int):
    task = get_task_db(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail=f"Task {task_id} not found")
    return task


# ---------------------------------------------------------------------------
# Stage 3: Create
# ---------------------------------------------------------------------------

@app.post(
    "/tasks",
    response_model=Task,
    status_code=status.HTTP_201_CREATED,
    summary="Create a task",
)
def create_task(payload: TaskCreate):
    return create_task_db(payload.title.strip())


# ---------------------------------------------------------------------------
# Stage 4: Update & Delete
# ---------------------------------------------------------------------------

@app.put("/tasks/{task_id}", response_model=Task, summary="Update a task")
def update_task(task_id: int, payload: TaskUpdate):
    if get_task_db(task_id) is None:
        raise HTTPException(status_code=404, detail=f"Task {task_id} not found")

    if payload.title is None and payload.done is None:
        raise HTTPException(
            status_code=400, detail="Provide at least one of: title, done"
        )

    new_title = payload.title.strip() if payload.title is not None else None
    updated = update_task_db(task_id, title=new_title, done=payload.done)
    return updated


@app.delete(
    "/tasks/{task_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a task",
)
def delete_task(task_id: int):
    deleted = delete_task_db(task_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Task {task_id} not found")
    return None


# ---------------------------------------------------------------------------
# ★ Extras (optional but included as reference)
# ---------------------------------------------------------------------------

@app.get("/stats", summary="Task stats")
def stats():
    return get_stats_db()


@app.post("/reset", response_model=list[Task], summary="Reset to example tasks")
def reset():
    return reset_tasks_db()


# ---------------------------------------------------------------------------
# A4 Stage 1: Authentication (Signup & Login)
# ---------------------------------------------------------------------------

@app.post(
    "/auth/signup",
    status_code=status.HTTP_201_CREATED,
    summary="Register a new user",
)
def signup(payload: AuthCredentials):
    try:
        supabase = get_supabase_client()
        response = supabase.auth.sign_up(
            {"email": payload.email, "password": payload.password}
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except AuthApiError as exc:
        status_code = exc.status if exc.status and 400 <= exc.status < 500 else 400
        raise HTTPException(status_code=status_code, detail=exc.message) from exc

    user = getattr(response, "user", None)
    if user is None:
        raise HTTPException(status_code=400, detail="Could not create user")
    return {"user": _serialize_supabase_obj(user)}


@app.post("/auth/login", summary="Log in and receive JWT tokens")
def login(payload: AuthCredentials):
    try:
        supabase = get_supabase_client()
        response = supabase.auth.sign_in_with_password(
            {"email": payload.email, "password": payload.password}
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except AuthApiError as exc:
        raise HTTPException(
            status_code=401, detail="Invalid login credentials"
        ) from exc

    session = getattr(response, "session", None)
    if session is None or not getattr(session, "access_token", None):
        raise HTTPException(status_code=401, detail="Invalid login credentials")

    return {
        "access_token": session.access_token,
        "refresh_token": session.refresh_token,
        "token_type": "bearer",
    }


# ---------------------------------------------------------------------------
# A4 Stage 2: Public & Protected Routes
# ---------------------------------------------------------------------------

@app.get("/public/info", summary="Public information endpoint")
def public_info():
    return {"message": "Welcome stranger! This info is public."}


@app.get("/protected/profile", summary="Protected user profile")
def protected_profile(request: Request):
    auth_header = request.headers.get("Authorization", "")
    parts = auth_header.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise HTTPException(status_code=401, detail="Access token required")

    token = parts[1].strip()
    try:
        supabase = get_supabase_client()
        response = supabase.auth.get_user(token)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired token") from exc

    user = getattr(response, "user", None)
    if user is None:
        raise HTTPException(status_code=401, detail="Invalid or expired token")

    user_dict = _serialize_supabase_obj(user)
    return {
        "user": {
            "id": user_dict.get("id"),
            "email": user_dict.get("email"),
            "created_at": user_dict.get("created_at"),
        }
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=get_port(), reload=True)
