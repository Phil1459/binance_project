"""One-off migration of offline SQLite archives using the daily pipeline."""

import argparse
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

# Support direct execution: python scripts/migrate_historical_trades.py ...
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from config.data_settings import STAGING_DIR  # noqa: E402
from src.data_processing.common import trade_date  # noqa: E402
from src.trade_collector.db import seal_database  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "source_dir", type=Path, help="Offline, complete SQLite archives"
    )
    parser.add_argument("--interval", type=int, default=1)
    args = parser.parse_args()
    source_dir = args.source_dir.resolve()
    if source_dir == STAGING_DIR or not source_dir.is_dir():
        parser.error("Use an existing offline directory, not live staging")
    sources = sorted(source_dir.glob("trades_*.sqlite"))
    if not sources:
        parser.error("No historical SQLite files found")
    today = datetime.now(UTC).strftime("%Y_%m_%d")
    for source in sources:
        if trade_date(source) >= today:
            raise ValueError(f"Not a historical date: {source}")
        if any(
            Path(f"{source}{suffix}").exists()
            for suffix in ("-wal", "-shm", "-journal")
        ):
            raise ValueError(f"Source is not a clean offline database: {source}")
    for source in sources:
        # Never delete legacy databases automatically. Same conversion/validation
        # as production, without reimplementing processing orchestration.
        if not source.with_suffix(".sqlite.done").exists():
            seal_database(source)
    subprocess.run(
        [
            "bash", str(ROOT / "scripts/process_daily_data.sh"),
            "--source-dir", str(source_dir), "--keep-source",
            "--interval", str(args.interval),
        ],
        cwd=ROOT,
        env={**os.environ, "PYTHON": sys.executable},
        check=True,
    )


if __name__ == "__main__":
    main()
