"""Build aggressor-side volume distributions from raw Parquet using DuckDB."""

from pathlib import Path

from src.data_processing.aggregation import (
    cli,
    connection,
    open_trades,
    write_aggregate,
)
from src.data_processing.common import ensure_unpublished, interval_ms, processed_path


def build_price_distribution(source: Path, seconds: int = 1) -> Path:
    step = interval_ms(seconds)
    with connection() as conn:
        symbol, day, expected = open_trades(conn, source)
        output = processed_path(symbol, day, "price_dist", seconds)
        ensure_unpublished(output, day)
        query = f"""
            WITH grouped AS (
                SELECT (trade_time // {step}) * {step} AS bucket,
                    CAST(floor(price) AS BIGINT) AS price_bucket,
                    sum(CASE WHEN is_buyer_maker = 0 THEN quantity ELSE 0 END)
                        AS buy_volume,
                    sum(CASE WHEN is_buyer_maker = 1 THEN quantity ELSE 0 END)
                        AS sell_volume
                FROM trades GROUP BY bucket, price_bucket
            )
            SELECT to_timestamp(bucket / 1000.0) AS timestamp, price_bucket,
                buy_volume, sell_volume
            FROM grouped ORDER BY bucket, price_bucket
        """
        write_aggregate(conn, query, output, expected, bars=False)
    return output


if __name__ == "__main__":
    cli(build_price_distribution, __doc__)
