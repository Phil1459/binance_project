"""Shared Binance Spot trade-stream helpers."""

import json
import math


def trade_stream_url(symbols: list[str]) -> str:
    streams = "/".join(f"{symbol.lower()}@trade" for symbol in symbols)
    return f"wss://stream.binance.com:9443/stream?streams={streams}"


def parse_trade(message: str, symbols: set[str]) -> dict:
    """Reject non-trade or malformed messages before they enter the buffer."""
    data = json.loads(message)["data"]
    if not isinstance(data, dict) or data["e"] != "trade" or data["s"] not in symbols:
        raise ValueError("Unexpected trade payload")
    if any(
        type(data[key]) is not int or not 0 <= data[key] <= 2**63 - 1
        for key in ("E", "T", "t")
    ):
        raise ValueError("Invalid trade timestamp or ID")
    if type(data["m"]) is not bool:
        raise ValueError("Invalid maker flag")
    if any(
        not isinstance(data[key], str)
        or not math.isfinite(float(data[key]))
        or float(data[key]) <= 0
        for key in ("p", "q")
    ):
        raise ValueError("Invalid price or quantity")
    return data
