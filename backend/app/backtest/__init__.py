"""Deterministic rule backtesting and synthetic data generation package."""

from app.backtest.generate_data import (
    CATEGORIES,
    CHANNELS,
    CSV_COLUMNS,
    DEFAULT_NUM_ROWS,
    DEFAULT_SEED,
    EDGE_CASE_AMOUNTS,
    TXN_TYPES,
    generate_transactions,
    write_synthetic_csv,
)
from app.backtest.runner import run_backtest

__all__ = [
    "CATEGORIES",
    "CHANNELS",
    "CSV_COLUMNS",
    "DEFAULT_NUM_ROWS",
    "DEFAULT_SEED",
    "EDGE_CASE_AMOUNTS",
    "TXN_TYPES",
    "generate_transactions",
    "run_backtest",
    "write_synthetic_csv",
]
