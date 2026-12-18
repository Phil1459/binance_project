"""Run the standalone collector with graceful SIGTERM/SIGINT shutdown."""

import asyncio
import signal

from config.logging_setup import setup_logger
from src.trade_collector.collector import collect_trades


async def main() -> None:
    setup_logger("trade_collector", "logs/trade_collector.log")
    task = asyncio.create_task(collect_trades())
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, task.cancel)
    try:
        await task
    except asyncio.CancelledError:
        pass


if __name__ == "__main__":
    asyncio.run(main())
