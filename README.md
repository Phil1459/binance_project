# Binance Project

A modular crypto-market research and trading framework built on Binance data.

- **Data collection:** standalone Binance Spot trade collector, SQLite staging
  and daily Parquet archives for reproducible market-microstructure research.
- **Research:** local data analysis, feature engineering and strategy development.
- **Trading:** REST clients and live-market processing; a shared strategy,
  backtesting and execution framework is planned.

## Data flow

```mermaid
flowchart TD
    A[Binance Spot trade WebSocket] --> B[Standalone trade collector]
    B --> C[Daily SQLite staging]
    C -->|UTC rotation / WAL checkpoint| D[SQLite .done]
    J[Cron: 03:00 UTC - planned] --> E[Daily Bash pipeline]
    D --> E
    E --> F[Raw Parquet per symbol]
    F --> G[OHLCV bars]
    F --> H[Price distributions]
    F --> I[Validation and checksums]
    G --> I
    H --> I
    I --> K[Daily archive .done]
    K --> L[Delete staged SQLite]
    K --> M[rsync to local archive]
    M --> N[Research / notebooks]
```

## Setup

Python 3.12+ on Linux (server scripts require Bash, `flock`, SSH and rsync).

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python -m src.trade_collector
```

Public market-data collection requires no API credentials. Keep trading disabled
unless explicitly needed. For development, install `requirements-dev.txt`.

## Documentation

- [Architecture and project structure](docs/architecture.md)
- [Data pipeline, deployment and migration](docs/data_pipeline.md)
- [Dataset schemas and aggregation semantics](docs/data_schema.md)

The daily processing and sync scripts are implemented; production scheduling,
external monitoring, order-book collection and backtesting remain future work.
