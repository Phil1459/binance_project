"""Market-data configuration, independent of trading credentials."""

import os
from pathlib import Path

from dotenv import load_dotenv

PROJECT_DIR = Path(__file__).resolve().parents[1]
load_dotenv(PROJECT_DIR / ".env")

DATA_DIR = (PROJECT_DIR / os.getenv("DATA_DIR", "data")).resolve()
STAGING_DIR = DATA_DIR / "staging"
RAW_DIR = DATA_DIR / "raw"
PROCESSED_DIR = DATA_DIR / "processed"
MANIFEST_DIR = DATA_DIR / "manifests"
SYMBOLS = [
    value.strip().upper()
    for value in os.getenv("SYMBOLS", "BTCUSDT").split(",")
    if value.strip()
]
