import importlib.util
from pathlib import Path

from fastapi.testclient import TestClient

AI_MAIN_PATH = Path(__file__).resolve().parent / "main.py"
spec = importlib.util.spec_from_file_location("ai_main", AI_MAIN_PATH)
ai_main = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ai_main)


def test_ai_version_crud_and_persistence(tmp_path, monkeypatch):
    db_file = tmp_path / "ai_test.db"
    monkeypatch.setenv("AI_TASKS_DB_PATH", str(db_file))

    with TestClient(ai_main.app) as client:
        assert len(client.get("/tasks").json()) == 3
        created = client.post("/tasks", json={"title": "AI task"}).json()
        assert created["id"] == 4
        updated = client.put(f"/tasks/{created['id']}", json={"done": True}).json()
        assert updated["done"] is True

    with TestClient(ai_main.app) as client_restarted:
        tasks = client_restarted.get("/tasks").json()
        assert len(tasks) == 4
        assert client_restarted.delete("/tasks/4").status_code == 204
        assert client_restarted.get("/tasks/4").status_code == 404
