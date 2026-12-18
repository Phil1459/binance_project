# Data schema (v1)

All files are Parquet with Zstandard compression, split by trading symbol and
UTC **collection date**. The filename identifies the SQLite capture partition,
not necessarily the exchange timestamp's date. Preserve late or midnight trades
as collected; use `trade_time` for analysis and deduplicate `(symbol,
exchange_trade_id)` across partitions when needed. A completion marker does not
prove that no trades were missed on the exchange.

## Raw trades

Every SQLite column is retained, including the original JSON payload. SQLite
integer, real and text values map to Parquet int64, float64 and string.

| Column | Meaning |
| --- | --- |
| `id` | Local SQLite row ID (not globally unique) |
| `event_type` | Binance event type |
| `event_time`, `trade_time` | Binance event and execution time, Unix milliseconds |
| `exchange_trade_id` | Exchange trade ID, unique per symbol within a database |
| `symbol` | Trading pair |
| `price`, `quantity` | Execution price and base-asset quantity |
| `is_buyer_maker` | 0 = buy aggressor, 1 = sell aggressor |
| `raw_json` | Original trade payload as stored by the collector |

## Bars

`symbol`, `timestamp` (UTC bucket start), `open`, `high`, `low`, `close`,
`vwap`, `volume`, `buy_volume`, `sell_volume`, `trade_count`.

Open/close use the lowest/highest exchange trade ID within each time bucket.
Between the first and last observed bucket, missing buckets carry the previous
close as OHLC, zero volume/count and null VWAP. No leading/trailing extrapolation.
VWAP = sum(price × quantity) / sum(quantity). Reaggregation must weight VWAP by
volume. For exact OHLC across boundaries or gaps, prefer raw trades (synthetic
zero-volume bars may affect OHLC when reaggregated). Buckets are epoch-aligned.

## Price distributions

`timestamp`, `price_bucket`, `buy_volume`, `sell_volume`. Price buckets have a
fixed width of one quote-currency unit (`floor(price)`); empty buckets are omitted.

Both builders default to 1 second; `--interval N` accepts positive whole seconds
that divide 86,400. The UTC timestamps and existing analysis column names are
preserved. Aggregates use floating-point arithmetic, so rounding can vary slightly.
