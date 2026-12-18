"""Collect Binance Spot trades in daily, UTC-rotated SQLite files."""

import asyncio
import fcntl
import logging
import re
from pathlib import Path

import websockets
from config.data_settings import STAGING_DIR, SYMBOLS
from src.trade_collector.db import (
    closed_marker,
    connect_db,
    daily_database_path,
    insert_trades,
    seal_database,
)
from src.trade_collector.stream import parse_trade, trade_stream_url
from websockets.exceptions import WebSocketException

BATCH_SIZE = 250
FLUSH_INTERVAL_SECONDS = 1.0
logger = logging.getLogger("trade_collector")


async def collect_trades() -> None:
    if not SYMBOLS:
        raise ValueError("SYMBOLS must not be empty")
    STAGING_DIR.mkdir(parents=True, exist_ok=True)
    with (STAGING_DIR / ".collector.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        await _collect()


async def _collect() -> None:
    path = Path(daily_database_path(STAGING_DIR))
    for old in sorted(STAGING_DIR.glob("trades_*.sqlite")):
        if (
            re.fullmatch(r"trades_\d{4}_\d{2}_\d{2}\.sqlite", old.name)
            and old.name < path.name
            and not closed_marker(old).exists()
            and old.exists()
        ):
            seal_database(old)
    if closed_marker(path).exists():
        raise RuntimeError(f"Refusing to reopen sealed database: {path}")
    conn = connect_db(path)
    buffer = []
    loop = asyncio.get_running_loop()
    last_flush = loop.time()
    symbols = set(SYMBOLS)

    def flush() -> None:
        nonlocal last_flush
        if buffer:
            insert_trades(conn, buffer)
            buffer.clear()
        last_flush = loop.time()

    def rotate() -> None:
        nonlocal path, conn
        new_path = Path(daily_database_path(STAGING_DIR))
        if new_path == path:
            return
        if new_path < path or closed_marker(new_path).exists():
            raise RuntimeError(f"Unsafe database rotation: {new_path}")
        try:
            flush()
            conn.close()
            seal_database(path)
            conn = connect_db(new_path)
        except OSError as exc:
            raise RuntimeError(f"Database rotation failed: {path}") from exc
        path = new_path
        logger.info("Rotated to %s", path)

    logger.info("Collecting %s into %s", SYMBOLS, path)
    try:
        while True:
            rotate()
            try:
                async with websockets.connect(
                    trade_stream_url(SYMBOLS), ping_interval=30, ping_timeout=30,
                    close_timeout=10,
                ) as websocket:
                    logger.info("Connected to Binance")
                    while True:
                        rotate()
                        timeout = max(
                            0.001, FLUSH_INTERVAL_SECONDS - (loop.time() - last_flush)
                        )
                        try:
                            message = await asyncio.wait_for(websocket.recv(), timeout)
                        except TimeoutError:
                            flush()
                            continue
                        rotate()
                        try:
                            trade = parse_trade(message, symbols)
                        except (ValueError, KeyError, TypeError, OverflowError):
                            logger.warning(
                                "Rejected malformed trade message: %.300s", message
                            )
                        else:
                            buffer.append(trade)
                        if (
                            len(buffer) >= BATCH_SIZE
                            or loop.time() - last_flush >= FLUSH_INTERVAL_SECONDS
                        ):
                            flush()
            except (OSError, WebSocketException, TimeoutError):
                logger.exception("WebSocket failure; reconnecting in 5 seconds")
                flush()
                await asyncio.sleep(5)
    finally:
        # Never seal the current day on shutdown: a restart may append to it.
        try:
            if buffer:
                flush()
        finally:
            conn.close()
