from typing import Optional

from postgres_repository import PostgresTaskRepository
from repository import TaskRepository

_repository: Optional[TaskRepository] = None


def get_repository() -> TaskRepository:
    """Return the active TaskRepository instance (PostgreSQL by default)."""
    global _repository
    if _repository is None:
        _repository = PostgresTaskRepository()
    return _repository


def set_repository(repo: Optional[TaskRepository]) -> None:
    """Override or reset the active repository instance (used by tests)."""
    global _repository
    if _repository is not None and _repository is not repo:
        _repository.close()
    _repository = repo


def init_db() -> None:
    get_repository().init_db()


def close_db() -> None:
    global _repository
    if _repository is not None:
        _repository.close()
        _repository = None


def health_check_db() -> bool:
    return get_repository().health_check()


def list_tasks_db(
    done: Optional[bool] = None,
    search: Optional[str] = None,
    limit: Optional[int] = None,
    offset: int = 0,
) -> list[dict]:
    return get_repository().list_tasks(
        done=done, search=search, limit=limit, offset=offset
    )


def get_task_db(task_id: int) -> Optional[dict]:
    return get_repository().get_task(task_id)


def get_stats_db() -> dict:
    return get_repository().get_stats()


def create_task_db(title: str) -> dict:
    return get_repository().create_task(title)


def update_task_db(
    task_id: int,
    title: Optional[str] = None,
    done: Optional[bool] = None,
) -> Optional[dict]:
    return get_repository().update_task(task_id, title=title, done=done)


def delete_task_db(task_id: int) -> bool:
    return get_repository().delete_task(task_id)


def reset_tasks_db() -> list[dict]:
    return get_repository().reset_tasks()
