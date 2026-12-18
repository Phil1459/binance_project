"""Shared dataset paths, atomic writes and processing configuration."""

import json
import os
import re
import tempfile
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from config.data_settings import DATA_DIR, MANIFEST_DIR, PROCESSED_DIR, RAW_DIR


def trade_date(path: Path) -> str:
    match = re.fullmatch(r"trades_(\d{4}_\d{2}_\d{2})\.(?:sqlite|parquet)", path.name)
    if not match:
        raise ValueError(f"Invalid trade filename: {path}")
    day = match[1]
    datetime.strptime(day, "%Y_%m_%d")
    return day


def validate_symbol(symbol: str) -> str:
    if not re.fullmatch(r"[A-Z0-9]+", symbol):
        raise ValueError(f"Invalid symbol: {symbol!r}")
    return symbol


def interval_ms(seconds: int) -> int:
    if seconds <= 0 or 86400 % seconds:
        raise ValueError("Interval must be a positive divisor of 86400 seconds")
    return seconds * 1000


def require_closed(source: Path) -> str:
    day = trade_date(source)
    if source.suffix != ".sqlite" or not source.is_file():
        raise ValueError(f"Missing SQLite source: {source}")
    if day >= datetime.now(UTC).strftime("%Y_%m_%d"):
        raise ValueError(f"Refusing active or future date: {day}")
    if not source.with_suffix(".sqlite.done").is_file():
        raise ValueError(f"Missing closed-database marker: {source}")
    if any(
        Path(f"{source}{suffix}").exists() for suffix in ("-wal", "-shm", "-journal")
    ):
        raise ValueError(f"SQLite sidecars remain: {source}")
    return day


def raw_path(symbol: str, day: str) -> Path:
    return RAW_DIR / validate_symbol(symbol) / f"trades_{day}.parquet"


def processed_path(symbol: str, day: str, kind: str, seconds: int) -> Path:
    interval_ms(seconds)
    name = f"{kind}_{seconds}s"
    return (
        PROCESSED_DIR
        / validate_symbol(symbol)
        / name
        / f"{name}_{symbol}_{day}.parquet"
    )


def ensure_unpublished(path: Path, day: str) -> None:
    marker = MANIFEST_DIR / f"trades_{day}.done"
    if marker.exists():
        files = json.loads(marker.read_text())["files"]
        if path.relative_to(DATA_DIR).as_posix() in files:
            raise FileExistsError(f"Refusing to overwrite published dataset: {path}")


def fsync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@contextmanager
def atomic_output(path: Path):
    """Publish a file only after the caller has written and validated it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    os.close(fd)
    temp = Path(name)
    try:
        yield temp
        with temp.open("rb") as file:
            os.fsync(file.fileno())
        os.replace(temp, path)
        fsync_directory(path.parent)
        # Also persist newly created directory entries before source deletion.
        for parent in path.parent.parents:
            if parent == DATA_DIR.parent:
                fsync_directory(parent)
                break
            fsync_directory(parent)
    finally:
        temp.unlink(missing_ok=True)
