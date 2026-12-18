"""Build OHLCV bars from per-symbol raw Parquet using DuckDB."""

from pathlib import Path

from src.data_processing.aggregation import (
    cli,
    connection,
    open_trades,
    write_aggregate,
)
from src.data_processing.common import ensure_unpublished, interval_ms, processed_path


def build_bars(source: Path, seconds: int = 1) -> Path:
    step = interval_ms(seconds)
    with connection() as conn:
        symbol, day, expected = open_trades(conn, source)
        output = processed_path(symbol, day, "bars", seconds)
        ensure_unpublished(output, day)
        query = f"""
            WITH grouped AS (
                SELECT (trade_time // {step}) * {step} AS bucket,
                    arg_min(price, exchange_trade_id) AS open,
                    max(price) AS high, min(price) AS low,
                    arg_max(price, exchange_trade_id) AS close,
                    sum(price * quantity) / sum(quantity) AS vwap,
                    sum(quantity) AS volume,
                    sum(CASE WHEN is_buyer_maker = 0 THEN quantity ELSE 0 END)
                        AS buy_volume,
                    sum(CASE WHEN is_buyer_maker = 1 THEN quantity ELSE 0 END)
                        AS sell_volume,
                    count(*) AS trade_count
                FROM trades GROUP BY bucket
            ), grid AS (
                SELECT unnest(generate_series(min(bucket), max(bucket), {step}))
                    AS bucket
                FROM grouped
            ), filled AS (
                SELECT grid.bucket, grouped.* EXCLUDE (bucket),
                    last_value(close IGNORE NULLS) OVER (ORDER BY grid.bucket
                        ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
                        AS previous_close
                FROM grid LEFT JOIN grouped USING (bucket)
            )
            SELECT '{symbol}' AS symbol, to_timestamp(bucket / 1000.0) AS timestamp,
                coalesce(open, previous_close) AS open,
                coalesce(high, previous_close) AS high,
                coalesce(low, previous_close) AS low,
                coalesce(close, previous_close) AS close, vwap,
                coalesce(volume, 0) AS volume, coalesce(buy_volume, 0) AS buy_volume,
                coalesce(sell_volume, 0) AS sell_volume,
                coalesce(trade_count, 0) AS trade_count
            FROM filled ORDER BY bucket
        """
        write_aggregate(conn, query, output, expected, bars=True)
    return output


if __name__ == "__main__":
    cli(build_bars, __doc__)
