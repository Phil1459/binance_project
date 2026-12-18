# SQLite storage helpers for raw Binance trade data.
"""
Provide raw trade database utilities.

This module creates daily SQLite trade databases and inserts Binance trade
messages into the trades table.
"""

import json
import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path


def daily_database_path(database_dir: str | Path) -> str:
    """
    Return the daily raw trade database path.

    Parameters:
        database_dir (str): Directory for raw SQLite database files.

    Returns:
        str: Daily SQLite database path.
    """
    date_str = datetime.now(UTC).strftime("%Y_%m_%d")
    return str(Path(database_dir) / f"trades_{date_str}.sqlite")


def connect_db(database_path: str | Path) -> sqlite3.Connection:
    """
    Open and initialize a raw trade SQLite database.

    Parameters:
        database_path (str): SQLite database path.

    Returns:
        sqlite3.Connection: Open SQLite database connection.
    """
    Path(database_path).parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(database_path, timeout=30)

    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA temp_store=MEMORY;")
    conn.execute("PRAGMA busy_timeout=30000;")
    conn.execute("""
                CREATE TABLE IF NOT EXISTS trades (

                    id INTEGER PRIMARY KEY AUTOINCREMENT,

                    event_type TEXT NOT NULL,
                    event_time INTEGER NOT NULL,
                    trade_time INTEGER NOT NULL,

                    exchange_trade_id INTEGER NOT NULL,


                    symbol TEXT NOT NULL,

                    price REAL NOT NULL,
                    quantity REAL NOT NULL,

                    is_buyer_maker INTEGER NOT NULL,

                    raw_json TEXT NOT NULL,

                    UNIQUE(symbol, exchange_trade_id)
                );
    """)

    conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_trades_symbol_time
                ON trades(symbol, trade_time)
    """)

    conn.commit()

    return conn


def insert_trades(conn: sqlite3.Connection, messages: list[dict]) -> None:
    """
    Insert Binance trade messages into the trades table.

    Parameters:
        conn (sqlite3.Connection): Open SQLite database connection.
        messages (list[dict]): Binance trade messages.
    """
    rows = [
        (
            msg["e"],
            msg["E"],
            msg["T"],
            msg["s"],
            msg["t"],
            float(msg["p"]),
            float(msg["q"]),
            int(msg["m"]),
            json.dumps(msg),
        )
        for msg in messages
    ]

    with conn:
        conn.executemany(
            """
            INSERT INTO trades (
                event_type,
                event_time,
                trade_time,
                symbol,
                exchange_trade_id,
                price,
                quantity,
                is_buyer_maker,
                raw_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(symbol, exchange_trade_id) DO NOTHING
            """,
            rows,
        )


def closed_marker(path: Path) -> Path:
    """Return the marker for a database that will never receive more trades."""
    return path.with_suffix(".sqlite.done")


def seal_database(path: Path) -> None:
    """Checkpoint and close an inactive database before publishing its marker."""
    conn = sqlite3.connect(
        path.resolve().as_uri() + "?mode=rw", uri=True, timeout=30
    )
    try:
        busy, _, _ = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        if busy:
            raise RuntimeError(f"WAL checkpoint busy: {path}")
    finally:
        conn.close()
    if any(
        Path(f"{path}{suffix}").exists() for suffix in ("-wal", "-shm", "-journal")
    ):
        raise RuntimeError(f"SQLite sidecars remain: {path}")
    with path.open("rb") as file:
        os.fsync(file.fileno())
    with closed_marker(path).open("wb") as file:
        os.fsync(file.fileno())
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
