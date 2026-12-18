"""End-to-end integration tests for the daily pipeline using tiny trade fixtures."""

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from src.trade_collector.db import connect_db, insert_trades, seal_database

pq = pytest.importorskip("pyarrow.parquet")
pytest.importorskip("duckdb")

ROOT = Path(__file__).resolve().parents[1]
DAY = "2026_06_11"
T = 1781136000000


def message(symbol, trade_id, offset, price, quantity, maker):
    return {"e": "trade", "E": T + offset, "T": T + offset, "s": symbol,
            "t": trade_id, "p": str(price), "q": str(quantity), "m": maker}


def run_pipeline(root, *args):
    return subprocess.run(
        ["bash", str(ROOT / "scripts/process_daily_data.sh"), *args],
        cwd=ROOT, env={**os.environ, "DATA_DIR": str(root), "PYTHON": sys.executable},
        capture_output=True, text=True, check=False,
    )


def create_source(root):
    source = root / "staging" / f"trades_{DAY}.sqlite"
    conn = connect_db(source)
    trades = [
        message("BTCUSDT", 1, 0, 100, 2, False),
        message("BTCUSDT", 2, 100, 102, 1, True),
        message("BTCUSDT", 3, 2000, 101, 4, False),
        message("ETHUSDT", 1, 0, 50, 1, True),
    ]
    insert_trades(conn, trades)
    rows = conn.execute("SELECT * FROM trades ORDER BY id").fetchall()
    cols = [row[1] for row in conn.execute("PRAGMA table_info(trades)")]
    conn.close()
    seal_database(source)
    return source, [dict(zip(cols, row, strict=True)) for row in rows]


def test_full_daily_pipeline(tmp_path):
    source, expected = create_source(tmp_path)
    result = run_pipeline(tmp_path, "--keep-source")
    assert result.returncode == 0, result.stderr
    marker = tmp_path / "manifests" / f"trades_{DAY}.done"
    assert len(json.loads(marker.read_text())["files"]) == 6
    assert source.exists()
    raw = pq.read_table(tmp_path / "raw/BTCUSDT" / f"trades_{DAY}.parquet").to_pylist()
    assert raw == expected[:3]
    bars_path = tmp_path / "processed/BTCUSDT/bars_1s"
    bars = pq.read_table(bars_path / f"bars_1s_BTCUSDT_{DAY}.parquet").to_pylist()
    assert [row["trade_count"] for row in bars] == [2, 0, 1]
    assert bars[0]["open"] == 100 and bars[0]["close"] == 102
    assert bars[0]["vwap"] == pytest.approx(302 / 3)
    assert bars[1]["close"] == 102 and bars[1]["vwap"] is None
    dist_path = tmp_path / "processed/BTCUSDT/price_dist_1s"
    dist = pq.read_table(dist_path / f"price_dist_1s_BTCUSDT_{DAY}.parquet").to_pylist()
    assert sum(row["buy_volume"] for row in dist) == 6
    assert sum(row["sell_volume"] for row in dist) == 1
    # Tampered output prevents even a retry from deleting the source.
    raw_path = tmp_path / "raw/BTCUSDT" / f"trades_{DAY}.parquet"
    original = raw_path.read_bytes()
    raw_path.write_bytes(b"bad")
    assert run_pipeline(tmp_path).returncode != 0
    assert source.exists()
    raw_path.write_bytes(original)
    result = run_pipeline(tmp_path)
    assert result.returncode == 0, result.stderr
    assert not source.exists()
    assert marker.exists()
    assert run_pipeline(tmp_path).returncode == 0


def test_invalid_source_is_preserved(tmp_path):
    source = tmp_path / "staging" / f"trades_{DAY}.sqlite"
    source.parent.mkdir()
    conn = sqlite3.connect(source)
    conn.execute("CREATE TABLE wrong_schema (id INTEGER)")
    conn.close()
    seal_database(source)
    result = run_pipeline(tmp_path)
    assert result.returncode != 0
    assert source.exists()
    assert not (tmp_path / "manifests" / f"trades_{DAY}.done").exists()


def test_alternate_interval(tmp_path):
    create_source(tmp_path)
    result = run_pipeline(tmp_path, "--interval", "15")
    assert result.returncode == 0, result.stderr
    bars_path = tmp_path / "processed/BTCUSDT/bars_15s"
    bars = pq.read_table(bars_path / f"bars_15s_BTCUSDT_{DAY}.parquet").to_pylist()
    assert len(bars) == 1 and bars[0]["trade_count"] == 3
    assert bars[0]["vwap"] == pytest.approx(706 / 7)
