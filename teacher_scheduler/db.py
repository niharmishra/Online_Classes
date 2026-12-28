"""SQLite connection and schema.

Money is stored as integer paise (1 rupee = 100 paise) to avoid rounding errors.
"""
import os
import sqlite3
from contextlib import contextmanager

DB_PATH = os.environ.get("SCHEDULER_DB", os.path.join(os.path.dirname(__file__), "scheduler.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY,
    username      TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    full_name     TEXT    NOT NULL,
    role          TEXT    NOT NULL CHECK (role IN ('teacher', 'student')),
    password_hash BLOB    NOT NULL,
    salt          BLOB    NOT NULL,
    wallet_paise  INTEGER NOT NULL DEFAULT 0 CHECK (wallet_paise >= 0)
);

-- A teacher has one hourly rate per subject.
CREATE TABLE IF NOT EXISTS subjects (
    id         INTEGER PRIMARY KEY,
    teacher_id INTEGER NOT NULL REFERENCES users(id),
    name       TEXT    NOT NULL COLLATE NOCASE,
    rate_paise INTEGER NOT NULL CHECK (rate_paise > 0),
    active     INTEGER NOT NULL DEFAULT 1,
    UNIQUE (teacher_id, name)
);

CREATE TABLE IF NOT EXISTS bookings (
    id           INTEGER PRIMARY KEY,
    student_id   INTEGER NOT NULL REFERENCES users(id),
    teacher_id   INTEGER NOT NULL REFERENCES users(id),
    subject_id   INTEGER NOT NULL REFERENCES subjects(id),
    slot_date    TEXT    NOT NULL,
    start_hour   INTEGER NOT NULL CHECK (start_hour BETWEEN 0 AND 23),
    hours        INTEGER NOT NULL CHECK (hours > 0),
    rate_paise   INTEGER NOT NULL,   -- rate at the time of booking
    amount_paise INTEGER NOT NULL,
    status       TEXT    NOT NULL DEFAULT 'confirmed' CHECK (status IN ('confirmed', 'cancelled')),
    created_at   TEXT    NOT NULL,
    cancelled_by TEXT
);

-- One row per open hour. booking_id IS NULL means the hour is free.
CREATE TABLE IF NOT EXISTS slots (
    teacher_id INTEGER NOT NULL REFERENCES users(id),
    slot_date  TEXT    NOT NULL,
    hour       INTEGER NOT NULL CHECK (hour BETWEEN 0 AND 23),
    booking_id INTEGER REFERENCES bookings(id),
    PRIMARY KEY (teacher_id, slot_date, hour)
);

-- Wallet ledger: top-ups, booking charges and refunds.
CREATE TABLE IF NOT EXISTS transactions (
    id           INTEGER PRIMARY KEY,
    student_id   INTEGER NOT NULL REFERENCES users(id),
    booking_id   INTEGER REFERENCES bookings(id),
    kind         TEXT    NOT NULL CHECK (kind IN ('topup', 'booking', 'refund')),
    amount_paise INTEGER NOT NULL,
    reference    TEXT,
    created_at   TEXT    NOT NULL
);
"""


def connect(path=None):
    conn = sqlite3.connect(path or DB_PATH, timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def read(path=None):
    conn = connect(path)
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def transaction(path=None):
    """Takes the write lock up front, so two students cannot book the same hour."""
    conn = connect(path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")
    finally:
        conn.close()


def init_db(path=None):
    conn = connect(path)
    try:
        conn.executescript(SCHEMA)
    finally:
        conn.close()
