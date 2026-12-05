"""Safe Stage 4 SQL exploration script using a disposable temporary database."""

import os
import tempfile
from pathlib import Path

from database import get_connection, init_db


def main() -> None:
    fd, raw_path = tempfile.mkstemp(prefix="explore_", suffix=".db")
    os.close(fd)
    temp_db = Path(raw_path)

    try:
        init_db(temp_db)
        conn = get_connection(temp_db)
        try:
            print("1) SELECT * FROM tasks;")
            print([dict(r) for r in conn.execute("SELECT * FROM tasks;").fetchall()])

            print("\n2) SELECT * FROM tasks WHERE done = 1;")
            print([dict(r) for r in conn.execute("SELECT * FROM tasks WHERE done = 1;").fetchall()])

            print("\n3) SELECT COUNT(*) FROM tasks;")
            print(conn.execute("SELECT COUNT(*) FROM tasks;").fetchone()[0])

            with conn:
                conn.execute("UPDATE tasks SET done = 1;")
            print("\n4) After UPDATE tasks SET done = 1; -> SELECT * FROM tasks;")
            print([dict(r) for r in conn.execute("SELECT * FROM tasks;").fetchall()])

            with conn:
                conn.execute("DELETE FROM tasks WHERE done = 1;")
            print("\n5) After DELETE FROM tasks WHERE done = 1; -> SELECT COUNT(*) FROM tasks;")
            print(conn.execute("SELECT COUNT(*) FROM tasks;").fetchone()[0])
        finally:
            conn.close()
    finally:
        if temp_db.exists():
            temp_db.unlink()


if __name__ == "__main__":
    main()
