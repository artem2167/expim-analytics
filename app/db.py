import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

SQL_DIR = Path(__file__).parent / "sql"
DEFAULT_PATH = Path(__file__).parent.parent / "data" / "app.db"


def db_path() -> Path:
    return Path(os.environ.get("EXPIM_DB", DEFAULT_PATH))


def read_sql(name: str) -> str:
    return (SQL_DIR / name).read_text(encoding="utf-8")


def connect(path=None) -> sqlite3.Connection:
    # Потоки: FastAPI открывает и закрывает зависимость в разных потоках пула,
    # но одновременно соединением пользуется только один запрос.
    con = sqlite3.connect(path or db_path(), isolation_level=None, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


@contextmanager
def transaction(con: sqlite3.Connection):
    """Всё или ничего. IMMEDIATE сразу берёт блокировку записи, поэтому
    две одновременные продажи не спишут один и тот же остаток."""
    con.execute("BEGIN IMMEDIATE")
    try:
        yield con
    except BaseException:
        if con.in_transaction:  # при переполнении SQLite откатывает сам
            con.execute("ROLLBACK")
        raise
    con.execute("COMMIT")
