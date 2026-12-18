"""DuckDB helpers for bounded-memory Parquet aggregation and validation."""

import argparse
import math
import os
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb
from config.data_settings import DATA_DIR
from src.data_processing.common import (
    atomic_output,
    interval_ms,
    trade_date,
    validate_symbol,
)


@contextmanager
def connection():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".duckdb-", dir=DATA_DIR) as temp:
        with duckdb.connect(config={
            "threads": os.getenv("DUCKDB_THREADS", "2"),
            "memory_limit": os.getenv("DUCKDB_MEMORY_LIMIT", "1GB"),
            "temp_directory": temp,
        }) as conn:
            conn.execute("SET TimeZone = 'UTC'")
            yield conn


def open_trades(conn, source: Path) -> tuple[str, str, tuple]:
    day = trade_date(source)
    symbol = validate_symbol(source.parent.name)
    if source.suffix != ".parquet" or not source.is_file():
        raise ValueError(f"Missing raw Parquet: {source}")
    conn.read_parquet(str(source)).create_view("trades")
    count, buys, sells, invalid = conn.execute("""
        SELECT count(*), coalesce(sum(quantity) FILTER (WHERE is_buyer_maker = 0), 0),
               coalesce(sum(quantity) FILTER (WHERE is_buyer_maker = 1), 0),
               count(*) FILTER (WHERE symbol IS DISTINCT FROM ? OR trade_time IS NULL
                   OR trade_time < 0 OR exchange_trade_id IS NULL
                   OR is_buyer_maker IS NULL OR is_buyer_maker NOT IN (0, 1)
                   OR price IS NULL OR quantity IS NULL OR NOT isfinite(price)
                   OR NOT isfinite(quantity) OR price <= 0 OR quantity <= 0)
        FROM trades
    """, [symbol]).fetchone()
    if not count or invalid or not all(math.isfinite(x) for x in (buys, sells)):
        raise ValueError(f"Invalid or empty raw Parquet: {source}")
    return symbol, day, (count, buys, sells)


def write_aggregate(
    conn, query: str, output: Path, expected: tuple, *, bars: bool
) -> None:
    with atomic_output(output) as temp:
        # COPY receives a new, unique path with an explicit file format.
        temp.unlink()
        # Quote the generated path as a SQL string literal.
        target = "'" + str(temp).replace("'", "''") + "'"
        conn.execute(f"COPY ({query}) TO {target} (FORMAT PARQUET, COMPRESSION ZSTD)")
        conn.read_parquet(str(temp)).create_view("result")
        columns = "sum(trade_count), " if bars else ""
        actual = conn.execute(
            f"SELECT {columns}sum(buy_volume), sum(sell_volume) FROM result"
        ).fetchone()
        conn.execute("DROP VIEW result")
        volumes = actual[1:] if bars else actual
        if (bars and actual[0] != expected[0]) or any(
            value is None
            or not math.isclose(value, target, rel_tol=1e-9, abs_tol=1e-12)
            for value, target in zip(volumes, expected[1:], strict=True)
        ):
            raise RuntimeError(f"Aggregate validation failed: {output}")


def cli(builder, description: str) -> None:
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("source", type=Path, help="Per-symbol raw Parquet file")
    parser.add_argument("--interval", type=int, default=1, help="Interval in seconds")
    args = parser.parse_args()
    interval_ms(args.interval)
    print(builder(args.source, args.interval))
