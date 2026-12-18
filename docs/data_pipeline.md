# Daily data pipeline

## Layout

```text
data/
  staging/
    trades_2026_12_17.sqlite
    trades_2026_12_17.sqlite.done
  raw/
    BTCUSDT/trades_2026_12_17.parquet
    ETHUSDT/trades_2026_12_17.parquet
  processed/
    BTCUSDT/
      bars_1s/bars_1s_BTCUSDT_2026_12_17.parquet
      price_dist_1s/price_dist_1s_BTCUSDT_2026_12_17.parquet
    ETHUSDT/...
  manifests/
    trades_2026_12_17.done
```

All paths derive from `DATA_DIR` in `.env` (default: `data`). The collector
rotates by UTC collection day and checkpoints SQLite before publishing
`*.sqlite.done`. It never reopens a sealed database. A single collector per
staging directory is enforced by a file lock. Malformed trade messages are
logged and rejected; exchange backfill and gap detection are not yet implemented.

## Server processing

```bash
bash scripts/process_daily_data.sh --interval 1 --keep-source  # first test
bash scripts/process_daily_data.sh --interval 1                # normal operation
```

The script processes past days with closed-database markers, not today's database.
It converts all symbols in the SQLite source in bounded batches (PyArrow), then
builds bars and price distributions from Parquet (DuckDB). Files are written to
temporary paths and atomically renamed after validation. Conversion checks row
counts and schemas; aggregation checks trade counts (bars) and aggressor volumes.
The final `.done` manifest lists the date, interval, source SHA-256 and SHA-256 of
every output. SQLite is only deleted after verification of the full manifest;
its small closed marker is retained. An empty or invalid source fails without
being deleted. A retry rebuilds unpublished files; a published date is immutable.
If a published archive differs from the SQLite source or has corrupted files,
the pipeline fails closed. Inspect before manually repairing; do not remove a
manifest merely to bypass an error. On a failure, later dates wait for the next run.

Run only one pipeline per data directory (enforced with `flock`). Do not run
individual export/build commands against the same unpublished day concurrently.
DuckDB defaults to two threads and a 1 GB memory limit per process; tune via
`DUCKDB_THREADS` and `DUCKDB_MEMORY_LIMIT`. Allow free disk space for temporary
files, the source SQLite, and all output files until successful validation.

### Planned cron configuration

The script is ready for scheduling; no crontab is installed by this repository.
On a cron implementation supporting `CRON_TZ`:

```cron
CRON_TZ=UTC
0 3 * * * /bin/bash /absolute/path/to/binance_project/scripts/process_daily_data.sh >> /absolute/path/to/binance_project/logs/data_pipeline.log 2>&1
```

Create `logs/` first. On other cron implementations, configure the job in UTC
according to the host's timezone. The default interpreter is `.venv/bin/python`;
set `PYTHON` to an absolute path if using a separate release environment.

## Historical migration (one-off)

On an offline, fully checkpointed copy of the old SQLite archives:

```bash
python scripts/migrate_historical_trades.py /absolute/path/to/legacy_sqlite --interval 1
```

The Python migration script seals historical sources and reuses the normal
pipeline. It builds all three datasets and manifests, keeping original SQLite
files for verification/backup. After verifying the archive, delete old SQLite
files manually if desired. Do not copy a live SQLite database without its WAL;
use a consistent SQLite backup or stop the writer and checkpoint first.
The old default `data/raw` can be used as the offline source directory after
cutover. The same date from a different SQLite archive is rejected if its source
checksum differs, even if some trades overlap. No automatic merging is performed.

## Local sync

```bash
cp .env.sync.example .env.sync
# Set absolute server and local paths, and configure SSH key authentication.
bash scripts/sync_data.sh
bash scripts/sync_logs.sh
```

Only paths in completed server manifests are copied. The local manifest is
published after all file checksums match. An interrupted sync can be retried.
Existing identical local manifests are skipped; differing manifests fail rather
than overwriting a published date. To audit an existing local date:

```bash
python -m src.data_processing.manifest verify data/manifests/trades_2026_12_17.done
```

Server Parquet retention/cleanup is not implemented. The old SQLite cleanup
and sync scripts are retired; disable their existing scheduled jobs.

## Manual analysis at another interval

```bash
python -m src.data_processing.build_bars data/raw/BTCUSDT/trades_2026_12_17.parquet --interval 15
python -m src.data_processing.build_price_distribution data/raw/BTCUSDT/trades_2026_12_17.parquet --interval 15
```

The notebooks continue to demonstrate 15-second data. Generate the corresponding
historical files locally first. Extra manually generated intervals are not added
to the published daily manifest and are not synchronized automatically.

## Deployment from the old layout

1. Prepare the new release and install dependencies in a separate virtualenv.
   Keep `DATA_DIR`, `.env` and logs outside release directories in production.
2. Disable old raw-SQLite sync/cleanup jobs. Update `.env` (`DATA_DIR` replaces
   `RAW_DIR`/`PROCESSED_DIR`) and `.env.sync` using the examples.
3. For the collector cutover, stop the old writer once, ensure today's SQLite
   is checkpointed and closed (no `-wal`, `-shm` or `-journal` sidecars), and move
   it from the old `data/raw/` to the new `data/staging/`. Do not mark today's
   database as done. Do not run the old collector and new collector against the
   same file. Preserve old historical SQLite files for migration.
4. Change the service entry point to `python -m src.trade_collector` and start it.
   Confirm new trades arrive. The cutover is not guaranteed gap-free; backfill
   remains a future task. Deploy processing-only updates independently later.
5. Test the daily pipeline using `--keep-source` and a temporary/test data root
   before enabling source deletion or installing the cron job.
