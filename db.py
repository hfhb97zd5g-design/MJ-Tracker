"""SQLite-Zugriff (nur Standardbibliothek)."""
import os
import sqlite3
from flask import g

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("DATA_DIR", os.path.join(BASE_DIR, "data"))
DB_PATH = os.environ.get("DB_PATH", os.path.join(DATA_DIR, "tracker.db"))

DEFAULT_SETTINGS = {
    "height_cm": "175",
    "goal_weight_kg": "",
    "start_weight_kg": "",
    "unit": "kg",
    "half_life_days": "5",
    "absorption_half_life_days": "0.5",
    "bioavailability_pct": "80",
    "dose_mg": "5",
    "interval_days": "7",
    "injection_weekday": "-1",
    "late_tolerance_days": "1",
    "pen_total_mg": "60",
    "pen_strength_mg": "15",
    "pen_shelf_days": "30",
    "medication": "Mounjaro (Tirzepatid)",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS pens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT,
    strength_mg REAL NOT NULL DEFAULT 15,
    total_mg REAL NOT NULL DEFAULT 60,
    start_date TEXT NOT NULL,
    end_date TEXT,
    notes TEXT
);
CREATE TABLE IF NOT EXISTS injections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    dose_mg REAL NOT NULL,
    site TEXT,
    medication TEXT,
    pen_id INTEGER REFERENCES pens(id) ON DELETE SET NULL,
    notes TEXT,
    source TEXT DEFAULT 'manuell',
    dedup_key TEXT UNIQUE
);
CREATE INDEX IF NOT EXISTS idx_inj_ts ON injections(ts);
CREATE TABLE IF NOT EXISTS weights (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    weight_kg REAL NOT NULL,
    notes TEXT,
    source TEXT DEFAULT 'manuell',
    dedup_key TEXT UNIQUE
);
CREATE INDEX IF NOT EXISTS idx_w_ts ON weights(ts);
CREATE TABLE IF NOT EXISTS daily (
    date TEXT PRIMARY KEY,
    calories REAL,
    protein_g REAL,
    water_ml REAL
);
CREATE TABLE IF NOT EXISTS measurements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT NOT NULL UNIQUE,
    waist_cm REAL, hip_cm REAL, chest_cm REAL, arm_cm REAL, thigh_cm REAL,
    bodyfat_pct REAL,
    notes TEXT
);
"""


def connect(path=None):
    con = sqlite3.connect(path or DB_PATH, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA journal_mode = WAL")  # schont SD-Karte & erlaubt parallele Leser
    con.execute("PRAGMA synchronous = NORMAL")
    return con


def init_db():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    con = connect()
    con.executescript(SCHEMA)
    for k, v in DEFAULT_SETTINGS.items():
        con.execute("INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (k, v))
    con.commit()
    con.close()


def get_db():
    if "db" not in g:
        g.db = connect()
    return g.db


def close_db(_exc=None):
    con = g.pop("db", None)
    if con is not None:
        con.close()


def get_settings(con):
    s = dict(DEFAULT_SETTINGS)
    for row in con.execute("SELECT key, value FROM settings"):
        s[row["key"]] = row["value"]
    return s


def fnum(value, default=None):
    try:
        if value is None or str(value).strip() == "":
            return default
        return float(str(value).replace(",", "."))
    except ValueError:
        return default


def save_setting(con, key, value):
    con.execute("INSERT INTO settings(key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, str(value)))


def inj_key(ts, dose):
    return "inj|%s|%.3f" % (ts[:16], float(dose))


def weight_key(ts, kg):
    return "w|%s|%.2f" % (ts[:16], float(kg))


def pen_for_date(con, date_str):
    """Pen, der zum Datum aktiv war (Startdatum <= Datum <= Enddatum)."""
    row = con.execute(
        "SELECT id FROM pens WHERE start_date <= ? AND (end_date IS NULL OR end_date = '' OR end_date >= ?) "
        "ORDER BY start_date DESC, id DESC LIMIT 1", (date_str[:10], date_str[:10])).fetchone()
    return row["id"] if row else None


def active_pen(con):
    return con.execute(
        "SELECT * FROM pens WHERE end_date IS NULL OR end_date = '' ORDER BY start_date DESC, id DESC LIMIT 1"
    ).fetchone()
