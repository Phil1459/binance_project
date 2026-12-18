"""Publish and verify immutable daily archives using SHA-256 manifests."""

import argparse
import hashlib
import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path, PurePosixPath

from config.data_settings import DATA_DIR, MANIFEST_DIR
from src.data_processing.common import (
    atomic_output,
    interval_ms,
    require_closed,
    validate_symbol,
)


def digest(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def manifest_path(day: str) -> Path:
    datetime.strptime(day, "%Y_%m_%d")
    return MANIFEST_DIR / f"trades_{day}.done"


def expected_paths(symbols: list[str], day: str, seconds: int) -> set[str]:
    interval_ms(seconds)
    files = set()
    for symbol in symbols:
        validate_symbol(symbol)
        files.add(f"raw/{symbol}/trades_{day}.parquet")
        for kind in ("bars", "price_dist"):
            name = f"{kind}_{seconds}s"
            files.add(f"processed/{symbol}/{name}/{name}_{symbol}_{day}.parquet")
    return files


def load_manifest(marker: Path) -> dict:
    data = json.loads(marker.read_text())
    day = datetime.strptime(data["date"], "%Y_%m_%d").strftime("%Y_%m_%d")
    files = data["files"]
    if (
        data["version"] != 1
        or data["date"] != day
        or marker.name != f"trades_{day}.done"
        or not isinstance(files, dict)
        or not files
        or not re.fullmatch(r"[a-f0-9]{64}", data["source_sha256"])
    ):
        raise ValueError(f"Invalid manifest: {marker}")
    symbols = [
        PurePosixPath(name).parent.name for name in files if name.startswith("raw/")
    ]
    if not symbols or set(files) != expected_paths(
        symbols, day, data["interval_seconds"]
    ):
        raise ValueError(f"Unexpected manifest paths: {marker}")
    if any(not re.fullmatch(r"[a-f0-9]{64}", checksum) for checksum in files.values()):
        raise ValueError(f"Invalid checksums: {marker}")
    return data


def create_manifest(source: Path, outputs: list[Path], seconds: int) -> Path:
    day = require_closed(source)
    marker = manifest_path(day)
    if marker.exists():
        raise FileExistsError(marker)
    files = {
        path.resolve().relative_to(DATA_DIR).as_posix(): digest(path)
        for path in outputs
    }
    uri = source.resolve().as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        symbols = [row[0] for row in conn.execute("SELECT DISTINCT symbol FROM trades")]
    if (
        not symbols
        or set(files) != expected_paths(symbols, day, seconds)
        or len(outputs) != len(files)
    ):
        raise ValueError("Incomplete daily output set")
    data = {
        "version": 1,
        "date": day,
        "interval_seconds": seconds,
        "source_sha256": digest(source),
        "files": files,
    }
    with atomic_output(marker) as temp:
        temp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    return marker


def verify_manifest(
    marker: Path, root: Path, source: Path | None = None, seconds: int | None = None
) -> None:
    data = load_manifest(marker)
    if seconds is not None and seconds != data["interval_seconds"]:
        raise ValueError(f"Interval differs from published archive: {marker}")
    if source is not None:
        if (
            require_closed(source) != data["date"]
            or digest(source) != data["source_sha256"]
        ):
            raise ValueError(f"Source differs from published archive: {source}")
    for name, checksum in data["files"].items():
        path = root / name
        if digest(path) != checksum:
            raise ValueError(f"Checksum mismatch: {path}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create")
    create.add_argument("source", type=Path)
    create.add_argument("--interval", required=True, type=int)
    create.add_argument("outputs", nargs="+", type=Path)
    verify = sub.add_parser("verify")
    verify.add_argument("marker", type=Path)
    verify.add_argument("--root", type=Path, default=DATA_DIR)
    verify.add_argument("--source", type=Path)
    verify.add_argument("--interval", type=int)
    listing = sub.add_parser("list")
    listing.add_argument("marker", type=Path)
    args = parser.parse_args()
    if args.command == "create":
        print(create_manifest(args.source, args.outputs, args.interval))
    elif args.command == "verify":
        verify_manifest(args.marker, args.root, args.source, args.interval)
    else:
        for name in load_manifest(args.marker)["files"]:
            print(name)


if __name__ == "__main__":
    main()
