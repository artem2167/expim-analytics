"""Публичный показ: у каждого посетителя своя копия базы с данными задания.

Проверяющие не видят и не портят записи друг друга, а контрольные цифры
у нового посетителя всегда исходные. Включается ключом --demo.
"""
import os
import re
import shutil
import sqlite3
import threading
import uuid
from pathlib import Path

from .db import connect, db_path

COOKIE = "demo"
MAX_COPIES = 100          # вытесняется копия, которой дольше всех не пользовались
MAX_PAGES = 1280          # 5 МБ на копию при странице 4 КБ
_VISITOR = re.compile(r"[0-9a-f]{32}")
_lock = threading.Lock()


def enabled() -> bool:
    return os.environ.get("EXPIM_DEMO") == "1"


def new_visitor() -> str:
    return uuid.uuid4().hex


def is_visitor(value: str | None) -> bool:
    """Значение приходит от браузера и становится именем файла: чужой формат не пропускаем."""
    return bool(value and _VISITOR.fullmatch(value))


def _folder() -> Path:
    return db_path().with_name("visitors")


def start() -> None:
    shutil.rmtree(_folder(), ignore_errors=True)
    _folder().mkdir(parents=True)


def open_copy(visitor: str) -> sqlite3.Connection:
    path = _folder() / f"{visitor}.db"
    with _lock:  # страница шлёт несколько запросов сразу, копия нужна одна
        if path.exists():
            os.utime(path)
        else:
            copies = sorted(_folder().glob("*.db"), key=lambda p: p.stat().st_mtime)
            for old in copies[:max(0, len(copies) - MAX_COPIES + 1)]:
                old.unlink(missing_ok=True)
            shutil.copyfile(db_path(), path)
        con = connect(path)
    con.execute(f"PRAGMA max_page_count = {MAX_PAGES}")
    return con


def reset(con: sqlite3.Connection) -> None:
    """Возвращает исходные данные внутри открытой копии, не трогая файл под другими запросами."""
    source = connect(db_path())
    try:
        source.backup(con)
    finally:
        source.close()
