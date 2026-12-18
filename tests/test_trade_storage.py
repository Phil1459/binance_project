"""Collector and publication safety tests without optional analytics libraries."""

import asyncio
import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
from src.data_processing import common, manifest
from src.trade_collector import collector
from src.trade_collector.db import (
    closed_marker,
    connect_db,
    insert_trades,
    seal_database,
)
from src.trade_collector.stream import parse_trade

DAY = "2026_06_11"


def trade(
    symbol="BTCUSDT", trade_id=1, time_ms=1781136000000,
    price="100", quantity="1", maker=False,
):
    return {"e": "trade", "E": time_ms, "T": time_ms, "s": symbol,
            "t": trade_id, "p": price, "q": quantity, "m": maker, "M": True}


def test_parse_rejects_missing_trade_time():
    payload = trade()
    del payload["T"]
    with pytest.raises(KeyError):
        parse_trade(json.dumps({"data": payload}), {"BTCUSDT"})


def test_parse_and_deduplicate(tmp_path):
    db = tmp_path / f"trades_{DAY}.sqlite"
    payload = trade()
    assert parse_trade(json.dumps({"data": payload}), {"BTCUSDT"}) == payload
    conn = connect_db(db)
    try:
        insert_trades(conn, [payload, payload, trade("ETHUSDT")])
        assert conn.execute("SELECT count(*) FROM trades").fetchone()[0] == 2
        stored = conn.execute("SELECT raw_json FROM trades LIMIT 1").fetchone()[0]
        assert json.loads(stored) == payload
    finally:
        conn.close()
    seal_database(db)
    assert closed_marker(db).is_file()
    assert not Path(f"{db}-wal").exists()
    assert common.require_closed(db) == DAY


def test_current_day_cannot_be_processed(tmp_path):
    day = datetime.now(UTC).strftime("%Y_%m_%d")
    db = tmp_path / f"trades_{day}.sqlite"
    db.touch()
    closed_marker(db).touch()
    with pytest.raises(ValueError, match="active or future"):
        common.require_closed(db)


def test_atomic_write_failure_keeps_existing_file(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "DATA_DIR", tmp_path)
    output = tmp_path / "raw" / "existing.parquet"
    output.parent.mkdir()
    output.write_bytes(b"old")
    with pytest.raises(RuntimeError), common.atomic_output(output) as temp:
        temp.write_bytes(b"partial")
        raise RuntimeError("write failed")
    assert output.read_bytes() == b"old"
    assert list(output.parent.iterdir()) == [output]


def test_manifest_detects_corruption_and_wrong_source(tmp_path, monkeypatch):
    for module in (common, manifest):
        monkeypatch.setattr(module, "DATA_DIR", tmp_path)
        monkeypatch.setattr(module, "MANIFEST_DIR", tmp_path / "manifests")
    db = tmp_path / f"trades_{DAY}.sqlite"
    conn = connect_db(db)
    insert_trades(conn, [trade()])
    conn.close()
    seal_database(db)
    outputs = [tmp_path / name for name in manifest.expected_paths(["BTCUSDT"], DAY, 1)]
    for output in outputs:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"fixture")
    with pytest.raises(ValueError, match="Incomplete"):
        manifest.create_manifest(db, outputs[:-1], 1)
    marker = manifest.create_manifest(db, outputs, 1)
    manifest.verify_manifest(marker, tmp_path, db)
    with pytest.raises(ValueError, match="Interval"):
        manifest.verify_manifest(marker, tmp_path, db, 15)
    outputs[0].write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="Checksum"):
        manifest.verify_manifest(marker, tmp_path, db)


def test_unsealed_source_is_rejected(tmp_path):
    db = tmp_path / f"trades_{DAY}.sqlite"
    db.touch()
    with pytest.raises(ValueError, match="Missing closed-database marker"):
        common.require_closed(db)



def test_rotation_assigns_first_new_day_trade_correctly(tmp_path, monkeypatch):
    day = DAY
    next_day = "2026_06_12"
    monkeypatch.setattr(collector, "STAGING_DIR", tmp_path)
    monkeypatch.setattr(collector, "SYMBOLS", ["BTCUSDT"])
    monkeypatch.setattr(
        collector, "daily_database_path",
        lambda directory: str(directory / f"trades_{day}.sqlite"),
    )

    class WebSocket:
        calls = 0

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def recv(self):
            nonlocal day
            self.calls += 1
            if self.calls == 3:
                raise asyncio.CancelledError
            if self.calls == 2:
                day = next_day
            return json.dumps({"data": trade(trade_id=self.calls)})

    monkeypatch.setattr(collector.websockets, "connect", lambda *a, **k: WebSocket())
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(collector.collect_trades())
    old = tmp_path / f"trades_{DAY}.sqlite"
    new = tmp_path / f"trades_{next_day}.sqlite"
    assert closed_marker(old).exists()
    assert not closed_marker(new).exists()
    for path, trade_id in ((old, 1), (new, 2)):
        conn = connect_db(path)
        try:
            assert conn.execute("SELECT exchange_trade_id FROM trades").fetchall() == [
                (trade_id,)
            ]
        finally:
            conn.close()


def test_shell_retry_keeps_source_on_checksum_failure(tmp_path, monkeypatch):
    for module in (common, manifest):
        monkeypatch.setattr(module, "DATA_DIR", tmp_path)
        monkeypatch.setattr(module, "MANIFEST_DIR", tmp_path / "manifests")
    db = tmp_path / "staging" / f"trades_{DAY}.sqlite"
    conn = connect_db(db)
    insert_trades(conn, [trade()])
    conn.close()
    seal_database(db)
    # These are fixtures for the shell's checksum gate, not Parquet tests.
    outputs = [
        tmp_path / name for name in manifest.expected_paths(["BTCUSDT"], DAY, 1)
    ]
    for output in outputs:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"fixture")
    marker = manifest.create_manifest(db, outputs, 1)
    root = Path(__file__).resolve().parents[1]

    def run(*args):
        return subprocess.run(
            ["bash", str(root / "scripts/process_daily_data.sh"), *args],
            cwd=root,
            env={**os.environ, "DATA_DIR": str(tmp_path), "PYTHON": sys.executable},
            capture_output=True, text=True, check=False,
        )

    outputs[0].write_bytes(b"broken")
    assert run().returncode != 0
    assert db.exists()
    outputs[0].write_bytes(b"fixture")
    result = run("--keep-source")
    assert result.returncode == 0, result.stderr
    assert db.exists()
    result = run()
    assert result.returncode == 0, result.stderr
    assert not db.exists()
    assert marker.exists() and closed_marker(db).exists()
