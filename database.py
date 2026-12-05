"""SQLite helpers and schema for the appointment booking application."""

import os
import sqlite3
from flask import current_app, g


SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    phone TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS admins (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS services (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    duration_minutes INTEGER NOT NULL DEFAULT 30 CHECK (duration_minutes > 0),
    price REAL NOT NULL DEFAULT 0 CHECK (price >= 0),
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1))
);

CREATE TABLE IF NOT EXISTS providers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    bio TEXT NOT NULL DEFAULT '',
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1))
);

CREATE TABLE IF NOT EXISTS provider_services (
    provider_id INTEGER NOT NULL REFERENCES providers(id) ON DELETE CASCADE,
    service_id INTEGER NOT NULL REFERENCES services(id) ON DELETE CASCADE,
    PRIMARY KEY (provider_id, service_id)
);

CREATE TABLE IF NOT EXISTS provider_availability (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    provider_id INTEGER NOT NULL REFERENCES providers(id) ON DELETE CASCADE,
    day_of_week INTEGER NOT NULL CHECK (day_of_week BETWEEN 0 AND 6),
    start_time TEXT NOT NULL,
    end_time TEXT NOT NULL,
    slot_minutes INTEGER NOT NULL DEFAULT 30 CHECK (slot_minutes BETWEEN 5 AND 480),
    CHECK (start_time < end_time),
    UNIQUE (provider_id, day_of_week, start_time, end_time)
);

CREATE TABLE IF NOT EXISTS appointments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    service_id INTEGER NOT NULL REFERENCES services(id) ON DELETE RESTRICT,
    provider_id INTEGER NOT NULL REFERENCES providers(id) ON DELETE RESTRICT,
    appointment_date TEXT NOT NULL,
    appointment_time TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'approved', 'cancelled', 'rejected', 'completed', 'expired')),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE UNIQUE INDEX IF NOT EXISTS unique_live_appointment_slot
ON appointments(provider_id, appointment_date, appointment_time)
WHERE status IN ('pending', 'approved');

CREATE INDEX IF NOT EXISTS appointments_user_date
ON appointments(user_id, appointment_date, appointment_time);
CREATE INDEX IF NOT EXISTS appointments_status_date
ON appointments(status, appointment_date);
"""

STARTER_SERVICES = (
    ("General Consultation", "A one-to-one consultation for your questions and concerns.", 30, 40.00),
    ("Follow-up Visit", "Review progress and discuss next steps with a provider.", 20, 25.00),
    ("Wellness Assessment", "A longer appointment focused on your overall wellbeing.", 45, 60.00),
)


def get_db():
    """Return this request's SQLite connection, creating it on first use."""
    if "db" not in g:
        db_path = current_app.config["DATABASE"]
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        connection = sqlite3.connect(db_path, timeout=10, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 10000")
        g.db = connection
    return g.db


def close_db(_error=None):
    connection = g.pop("db", None)
    if connection is not None:
        connection.close()


def init_db():
    """Create the schema and a small starter catalog on a new database."""
    db = get_db()
    db.executescript(SCHEMA)

    if db.execute("SELECT COUNT(*) FROM services").fetchone()[0] == 0:
        db.executemany(
            "INSERT INTO services (name, description, duration_minutes, price) VALUES (?, ?, ?, ?)",
            STARTER_SERVICES,
        )

    if db.execute("SELECT COUNT(*) FROM providers").fetchone()[0] == 0:
        db.execute(
            "INSERT INTO providers (name, title, bio) VALUES (?, ?, ?)",
            ("Jordan Lee", "Wellness Consultant", "Friendly, experienced support tailored to your needs."),
        )
        provider_id = db.execute("SELECT id FROM providers ORDER BY id LIMIT 1").fetchone()["id"]
        service_ids = db.execute("SELECT id FROM services").fetchall()
        db.executemany(
            "INSERT INTO provider_services (provider_id, service_id) VALUES (?, ?)",
            [(provider_id, row["id"]) for row in service_ids],
        )
        db.executemany(
            """INSERT INTO provider_availability
               (provider_id, day_of_week, start_time, end_time, slot_minutes)
               VALUES (?, ?, ?, ?, ?)""",
            [(provider_id, day, "09:00", "17:00", 30) for day in range(5)],
        )
