"""SQLite 存取：核对单、袋子初始数据、倒袋记录、补记记录。"""
import os
import sqlite3

from flask import g

SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE TABLE IF NOT EXISTS bags (
    case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    bag_no INTEGER NOT NULL,
    init_total INTEGER NOT NULL CHECK (init_total >= 0),
    init_wrong INTEGER NOT NULL CHECK (init_wrong >= 0),
    PRIMARY KEY (case_id, bag_no)
);
CREATE TABLE IF NOT EXISTS ops (
    case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    src INTEGER NOT NULL,
    dst INTEGER NOT NULL,
    amount INTEGER NOT NULL CHECK (amount >= 1),
    PRIMARY KEY (case_id, seq)
);
CREATE TABLE IF NOT EXISTS measurements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    after_step INTEGER NOT NULL CHECK (after_step >= 0),
    bag_no INTEGER NOT NULL,
    wrong INTEGER NOT NULL CHECK (wrong >= 0),
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
"""


def db_path():
    return os.environ.get(
        "DATABASE_PATH", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "app.db")
    )


def get_db():
    if "db" not in g:
        path = db_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        g.db = conn
    return g.db


def close_db(exception=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    path = db_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    conn.commit()
    conn.close()
