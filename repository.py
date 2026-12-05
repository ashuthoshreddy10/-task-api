from abc import ABC, abstractmethod
from typing import Optional


class TaskRepository(ABC):
    """Abstract repository interface for task persistence."""

    @abstractmethod
    def init_db(self) -> None:
        """Initialize the schema and seed default tasks if the store is empty."""

    @abstractmethod
    def close(self) -> None:
        """Release any open database connections or pools."""

    @abstractmethod
    def health_check(self) -> bool:
        """Return True if the backing database is reachable and healthy."""

    @abstractmethod
    def list_tasks(
        self,
        done: Optional[bool] = None,
        search: Optional[str] = None,
        limit: Optional[int] = None,
        offset: int = 0,
    ) -> list[dict]:
        """List tasks with optional filtering, substring search, and pagination."""

    @abstractmethod
    def get_task(self, task_id: int) -> Optional[dict]:
        """Fetch a single task by ID, or None if not found."""

    @abstractmethod
    def get_stats(self) -> dict:
        """Return aggregate counts: total, done, and open."""

    @abstractmethod
    def create_task(self, title: str) -> dict:
        """Create a new task and return the created record."""

    @abstractmethod
    def update_task(
        self,
        task_id: int,
        title: Optional[str] = None,
        done: Optional[bool] = None,
    ) -> Optional[dict]:
        """Update a task's title and/or done status, or return None if not found."""

    @abstractmethod
    def delete_task(self, task_id: int) -> bool:
        """Delete a task by ID. Return True if a row was deleted."""

    @abstractmethod
    def reset_tasks(self) -> list[dict]:
        """Reset the task store to the default example tasks."""
