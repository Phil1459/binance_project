"""Convert a sealed SQLite day into lossless per-symbol Parquet files."""

import argparse
import sqlite3
from contextlib import closing
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
from src.data_processing.common import (
    atomic_output,
    ensure_unpublished,
    raw_path,
    require_closed,
)

SCHEMA = pa.schema([
    ("id", pa.int64()),
    ("event_type", pa.string()),
    ("event_time", pa.int64()),
    ("trade_time", pa.int64()),
    ("exchange_trade_id", pa.int64()),
    ("symbol", pa.string()),
    ("price", pa.float64()),
    ("quantity", pa.float64()),
    ("is_buyer_maker", pa.int64()),
    ("raw_json", pa.string()),
])
BATCH_SIZE = 50_000


def convert_database(source: Path) -> list[Path]:
    day = require_closed(source)
    outputs = []
    # The marker guarantees a static, fully checkpointed database.
    uri = source.resolve().as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        columns = [row[1] for row in conn.execute("PRAGMA table_info(trades)")]
        if set(columns) != set(SCHEMA.names):
            raise ValueError(f"Unexpected SQLite schema: {columns}")
        counts = conn.execute(
            "SELECT symbol, COUNT(*) FROM trades GROUP BY symbol ORDER BY symbol"
        ).fetchall()
        if not counts:
            raise ValueError(f"Empty database: {source}")
        for symbol, expected in counts:
            output = raw_path(symbol, day)
            ensure_unpublished(output, day)
            cursor = conn.execute(
                f"SELECT {', '.join(SCHEMA.names)} FROM trades WHERE symbol = ? "
                "ORDER BY exchange_trade_id", (symbol,),
            )
            written = 0
            with atomic_output(output) as temp:
                with pq.ParquetWriter(temp, SCHEMA, compression="zstd") as writer:
                    while rows := cursor.fetchmany(BATCH_SIZE):
                        table = pa.Table.from_arrays(
                            [
                                pa.array(col, type=field.type)
                                for col, field in zip(
                                    zip(*rows, strict=True), SCHEMA, strict=True
                                )
                            ],
                            schema=SCHEMA,
                        )
                        writer.write_table(table)
                        written += len(rows)
                parquet = pq.ParquetFile(temp)
                if (
                    written != expected
                    or parquet.metadata.num_rows != expected
                    or not parquet.schema_arrow.equals(SCHEMA)
                ):
                    raise RuntimeError(f"Parquet validation failed: {output}")
            outputs.append(output)
    return outputs


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    args = parser.parse_args()
    for path in convert_database(args.source):
        print(path)


if __name__ == "__main__":
    main()
