import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

DEFAULT_DB_PATH = os.getenv("DB_PATH", "./data/invest.db")


def get_db_path() -> str:
    return os.getenv("DB_PATH", DEFAULT_DB_PATH)


def init_db(db_path: str | None = None) -> None:
    path = Path(db_path or get_db_path())
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                token TEXT PRIMARY KEY,
                username TEXT NOT NULL,
                csrf_token TEXT NOT NULL,
                expires_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS watchlist_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                market TEXT NOT NULL CHECK (market IN ('KR', 'US')),
                symbol TEXT NOT NULL,
                name TEXT NOT NULL,
                base_price REAL NOT NULL CHECK (base_price > 0),
                currency TEXT NOT NULL CHECK (currency IN ('KRW', 'USD')),
                memo TEXT DEFAULT '',
                is_demo INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(market, symbol)
            );

            CREATE TABLE IF NOT EXISTS price_steps (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                item_id INTEGER NOT NULL REFERENCES watchlist_items(id) ON DELETE CASCADE,
                side TEXT NOT NULL CHECK (side IN ('BUY', 'SELL')),
                mode TEXT NOT NULL CHECK (mode IN ('PERCENT', 'ABSOLUTE')),
                value REAL NOT NULL,
                target_qty REAL,
                target_amount REAL,
                memo TEXT DEFAULT '',
                is_active INTEGER NOT NULL DEFAULT 1,
                last_triggered_at TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS quote_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                item_id INTEGER NOT NULL REFERENCES watchlist_items(id) ON DELETE CASCADE,
                price REAL,
                prev_close REAL,
                trade_date TEXT,
                fetched_at TEXT NOT NULL,
                source TEXT NOT NULL,
                is_unofficial INTEGER NOT NULL DEFAULT 0,
                is_delayed INTEGER NOT NULL DEFAULT 1,
                is_eod_final INTEGER NOT NULL DEFAULT 0,
                split_factor REAL NOT NULL DEFAULT 1.0,
                split_warning INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL CHECK (status IN ('OK', 'FAILED', 'STALE')),
                error_message TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS trade_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                item_id INTEGER NOT NULL REFERENCES watchlist_items(id) ON DELETE CASCADE,
                side TEXT NOT NULL CHECK (side IN ('BUY', 'SELL')),
                trade_date TEXT NOT NULL,
                price REAL NOT NULL CHECK (price > 0),
                quantity REAL NOT NULL CHECK (quantity > 0),
                fee REAL NOT NULL DEFAULT 0,
                memo TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS news_disclosures (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                item_id INTEGER NOT NULL REFERENCES watchlist_items(id) ON DELETE CASCADE,
                category TEXT NOT NULL CHECK (category IN ('NEWS', 'DISCLOSURE')),
                title TEXT NOT NULL,
                published_date TEXT NOT NULL,
                source_name TEXT NOT NULL,
                url TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS alert_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                step_id INTEGER NOT NULL REFERENCES price_steps(id) ON DELETE CASCADE,
                item_id INTEGER NOT NULL REFERENCES watchlist_items(id) ON DELETE CASCADE,
                triggered_price REAL NOT NULL,
                target_price REAL NOT NULL,
                trade_date TEXT NOT NULL,
                message TEXT NOT NULL,
                channel TEXT NOT NULL DEFAULT 'IN_APP',
                delivery_status TEXT NOT NULL DEFAULT 'RECORDED_ONLY',
                created_at TEXT NOT NULL
            );
            """
        )


@contextmanager
def get_conn(db_path: str | None = None):
    conn = sqlite3.connect(db_path or get_db_path())
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
