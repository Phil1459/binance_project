# Build 1-second OHLCV bars from raw trade databases.
"""
Provide the bar build pipeline.

This module reads raw SQLite trade files and writes per-symbol 1-second bar
Parquet files.
"""

import sqlite3
from contextlib import closing
from pathlib import Path

import pandas as pd
from config.logging_setup import setup_logger
from config.settings import PROCESSED_DIR, RAW_DIR

BAR_INTERVAL = "1s"
BAR_INTERVAL_MS = 1_000
FETCH_SIZE = 50_000


logger = setup_logger(
    name="build_bars",
    log_file="logs/build_bars.log",
)


def extract_date_part(raw_db_path: Path) -> str:
    """
    Extract the date part from a raw trade database path.

    Parameters:
        raw_db_path (Path): Raw SQLite database path.

    Returns:
        str: Date part from the database filename.
    """
    return raw_db_path.stem.replace("trades_", "")


def get_symbols(conn: sqlite3.Connection) -> list[str]:
    """
    Return all symbols contained in a raw trade database.

    Parameters:
        conn (sqlite3.Connection): Open SQLite database connection.

    Returns:
        list[str]: Sorted list of symbols.
    """
    rows = conn.execute("""
        SELECT DISTINCT symbol
        FROM trades
        ORDER BY symbol;
    """).fetchall()

    return [row[0] for row in rows]


def output_path_for(symbol: str, date_part: str) -> Path:
    """
    Return the output path for one symbol and date.

    Parameters:
        symbol (str): Trading pair symbol.
        date_part (str): Date part from the raw database filename.

    Returns:
        Path: Target Parquet output path.
    """
    return (
        PROCESSED_DIR
        / f"bars_{BAR_INTERVAL}"
        / symbol
        / f"bars_{BAR_INTERVAL}_{symbol}_{date_part}.parquet"
    )


def done_path_for(date_part: str) -> Path:
    """
    Return the completion marker path for one processed date.

    Parameters:
        date_part (str): Date part from the raw database filename.

    Returns:
        Path: Completion marker path.
    """
    return PROCESSED_DIR / f"bars_{BAR_INTERVAL}" / ".done" / f"trades_{date_part}.done"


def build_bars_for_symbol(
    conn: sqlite3.Connection,
    symbol: str,
    date_part: str,
    output_path: Path,
) -> None:
    """
    Build and save bars for one symbol from a raw database.

    Trades are read sequentially in exchange trade ID order and aggregated in
    one pass. Missing seconds between trades are filled with flat zero-volume
    bars using the previous close.

    Parameters:
        conn (sqlite3.Connection): Open SQLite database connection.
        symbol (str): Trading pair symbol.
        date_part (str): Date part from the raw database filename.
        output_path (Path): Target Parquet output path.
    """
    logger.info(
        "Building bars interval=%s symbol=%s date=%s output=%s",
        BAR_INTERVAL,
        symbol,
        date_part,
        output_path,
    )

    query = """
        SELECT
            trade_time,
            exchange_trade_id,
            price,
            quantity,
            is_buyer_maker
        FROM trades
        WHERE symbol = ?
        ORDER BY exchange_trade_id;
    """

    cursor = conn.execute(query, (symbol,))

    bars = []

    current_bucket = None
    current_open = None
    current_high = None
    current_low = None
    current_close = None
    current_price_quantity_sum = 0.0
    current_volume = 0.0
    current_buy_volume = 0.0
    current_sell_volume = 0.0
    current_trade_count = 0

    while rows := cursor.fetchmany(FETCH_SIZE):
        for (
            trade_time,
            _exchange_trade_id,
            price,
            quantity,
            is_buyer_maker,
        ) in rows:
            bucket_time = (trade_time // BAR_INTERVAL_MS) * BAR_INTERVAL_MS

            if current_bucket is None:
                current_bucket = bucket_time
                current_open = price
                current_high = price
                current_low = price
                current_close = price
                current_price_quantity_sum = price * quantity
                current_volume = quantity
                current_buy_volume = quantity if is_buyer_maker == 0 else 0.0
                current_sell_volume = quantity if is_buyer_maker == 1 else 0.0
                current_trade_count = 1
                continue

            if bucket_time < current_bucket:
                raise ValueError(
                    "Trade time moved backwards "
                    f"symbol={symbol} "
                    f"current_bucket={current_bucket} "
                    f"trade_bucket={bucket_time}"
                )

            if bucket_time > current_bucket:
                current_vwap = (
                    current_price_quantity_sum / current_volume
                    if current_volume > 0
                    else float("nan")
                )

                bars.append(
                    (
                        symbol,
                        current_bucket,
                        current_open,
                        current_high,
                        current_low,
                        current_close,
                        current_vwap,
                        current_volume,
                        current_buy_volume,
                        current_sell_volume,
                        current_trade_count,
                    )
                )

                previous_close = current_close
                missing_bucket = current_bucket + BAR_INTERVAL_MS

                while missing_bucket < bucket_time:
                    bars.append(
                        (
                            symbol,
                            missing_bucket,
                            previous_close,
                            previous_close,
                            previous_close,
                            previous_close,
                            float("nan"),
                            0.0,
                            0.0,
                            0.0,
                            0,
                        )
                    )

                    missing_bucket += BAR_INTERVAL_MS

                current_bucket = bucket_time
                current_open = price
                current_high = price
                current_low = price
                current_close = price
                current_price_quantity_sum = price * quantity
                current_volume = quantity
                current_buy_volume = quantity if is_buyer_maker == 0 else 0.0
                current_sell_volume = quantity if is_buyer_maker == 1 else 0.0
                current_trade_count = 1
                continue

            current_high = max(current_high, price)
            current_low = min(current_low, price)
            current_close = price
            current_price_quantity_sum += price * quantity
            current_volume += quantity

            if is_buyer_maker == 0:
                current_buy_volume += quantity
            else:
                current_sell_volume += quantity

            current_trade_count += 1

    if current_bucket is not None:
        current_vwap = (
            current_price_quantity_sum / current_volume
            if current_volume > 0
            else float("nan")
        )

        bars.append(
            (
                symbol,
                current_bucket,
                current_open,
                current_high,
                current_low,
                current_close,
                current_vwap,
                current_volume,
                current_buy_volume,
                current_sell_volume,
                current_trade_count,
            )
        )

    if not bars:
        logger.warning(
            "No bars created interval=%s symbol=%s date=%s",
            BAR_INTERVAL,
            symbol,
            date_part,
        )
        return

    df = pd.DataFrame(
        bars,
        columns=[
            "symbol",
            "timestamp",
            "open",
            "high",
            "low",
            "close",
            "vwap",
            "volume",
            "buy_volume",
            "sell_volume",
            "trade_count",
        ],
    )

    df["timestamp"] = pd.to_datetime(
        df["timestamp"],
        unit="ms",
        utc=True,
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(output_path, index=False)

    logger.info(
        "Saved bars interval=%s symbol=%s date=%s rows=%d start=%s end=%s output=%s",
        BAR_INTERVAL,
        symbol,
        date_part,
        len(df),
        df["timestamp"].min(),
        df["timestamp"].max(),
        output_path,
    )


def build_bars_for_file(raw_db_path: Path) -> None:
    """
    Build bars for every symbol in one raw database file.

    Parameters:
        raw_db_path (Path): Raw SQLite database path.
    """
    date_part = extract_date_part(raw_db_path)

    logger.info(
        "Processing raw database date=%s path=%s",
        date_part,
        raw_db_path,
    )

    with closing(sqlite3.connect(raw_db_path)) as conn:
        logger.debug(
            "Opened database path=%s",
            raw_db_path,
        )

        conn.execute("PRAGMA cache_size=-200000;")

        symbols = get_symbols(conn)

        if not symbols:
            logger.warning(
                "No symbols found date=%s path=%s",
                date_part,
                raw_db_path,
            )
            return

        logger.info(
            "Found symbols date=%s symbols=%s",
            date_part,
            ", ".join(symbols),
        )

        for symbol in symbols:
            output_path = output_path_for(symbol, date_part)

            if output_path.exists():
                logger.info(
                    "Skipping existing bars interval=%s symbol=%s date=%s output=%s",
                    BAR_INTERVAL,
                    symbol,
                    date_part,
                    output_path,
                )
                continue

            build_bars_for_symbol(
                conn=conn,
                symbol=symbol,
                date_part=date_part,
                output_path=output_path,
            )

    done_path = done_path_for(date_part)

    if not done_path.exists():
        done_path.parent.mkdir(parents=True, exist_ok=True)
        done_path.touch()

        logger.info(
            "Created completion marker interval=%s date=%s marker=%s",
            BAR_INTERVAL,
            date_part,
            done_path,
        )


def main() -> None:
    """
    Run the bar build pipeline for all raw databases.
    """
    logger.info(
        "Starting bar build pipeline raw_dir=%s processed_dir=%s interval=%s",
        RAW_DIR,
        PROCESSED_DIR,
        BAR_INTERVAL,
    )

    raw_files = sorted(RAW_DIR.glob("trades_*.sqlite"))

    if not raw_files:
        logger.warning(
            "No raw SQLite files found raw_dir=%s",
            RAW_DIR,
        )
        return

    logger.info(
        "Found raw SQLite files count=%d",
        len(raw_files),
    )

    for raw_db_path in raw_files:
        date_part = extract_date_part(raw_db_path)
        done_path = done_path_for(date_part)

        if done_path.exists():
            logger.info(
                "Skipping completed raw database interval=%s date=%s marker=%s",
                BAR_INTERVAL,
                date_part,
                done_path,
            )
            continue

        try:
            build_bars_for_file(raw_db_path)
        except Exception:
            logger.exception(
                "Failed processing raw database path=%s",
                raw_db_path,
            )

    logger.info("Finished bar build pipeline")


if __name__ == "__main__":
    main()
