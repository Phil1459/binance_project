# Architecture

```text
config/                     Environment settings and logging
src/
  binance/                  Exchange REST clients
  trade_collector/          Standalone SQLite trade capture
    __main__.py             Executable entry point
    collector.py            WebSocket, buffering and daily rotation
    db.py                   SQLite schema, writes and completion marker
    stream.py               Trade URL and payload validation
  data_processing/          SQLite export and Parquet analysis
    convert_trades.py        Chunked SQLite-to-Parquet export
    build_bars.py            OHLCV aggregation
    build_price_distribution.py
    aggregation.py           Shared DuckDB access and aggregate validation
    common.py                Dataset paths and atomic publication
    manifest.py              Daily archive checksums and manifest validation
  live/                     Existing live market-data processing
scripts/                    Bash orchestration and one-off Python migration
notebooks/                  Local research
tests/                     Automated tests
```

The collector does not import trading or data-processing modules and does not
require DuckDB, PyArrow or API keys. For a standalone deployment, its Python
runtime dependencies are `websockets` and `python-dotenv` (install with
`pip install -r requirements-collector.txt`); copy its package and
`config/data_settings.py`, `config/logging_setup.py` with package structure intact.

Bash orchestrates daily processing; Python owns dataset transformations and
validation. SQLite is temporary staging; raw Parquet is the durable analytical
source. The live-processing package remains separate from the archival collector.

Future work: independent monitoring/alerts, order-book capture, shared strategy
interfaces, backtesting, risk management and execution infrastructure.
