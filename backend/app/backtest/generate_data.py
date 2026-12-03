"""Deterministic generator for SYNTHETIC transaction data used in backtesting.

All generated records are 100% synthetic and intended solely for PoC
backtesting and boundary verification. No real customer or bank data is used.
"""

from __future__ import annotations

import argparse
import csv
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

DEFAULT_SEED = 42
DEFAULT_NUM_ROWS = 50_000

TXN_TYPES: tuple[str, ...] = ("recurring", "one_time")
CATEGORIES: tuple[str, ...] = (
    "mutual_fund",
    "insurance_premium",
    "credit_card_bill",
    "utility",
    "subscription",
    "other",
)
CHANNELS: tuple[str, ...] = ("card", "upi", "ppi")
EDGE_CASE_AMOUNTS: tuple[int, ...] = (15000, 15001, 100000, 100001)
CSV_COLUMNS: tuple[str, ...] = (
    "txn_id",
    "timestamp",
    "txn_type",
    "amount",
    "category",
    "channel",
)

_BASE_TIMESTAMP = datetime(2024, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
_REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_OUTPUT_PATH = _REPO_ROOT / "data" / "transactions" / "synthetic.csv"


def _format_amount(value: int | float) -> str:
    """Format whole-number amounts cleanly as integers and decimals to 2 places."""
    if isinstance(value, int) or float(value).is_integer():
        return str(int(round(value)))
    return f"{value:.2f}"


def _sample_amount(rng: random.Random, category: str) -> float:
    """Sample a realistic synthetic INR transaction amount for a category."""
    bucket = rng.random()
    if category in ("mutual_fund", "insurance_premium", "credit_card_bill"):
        if bucket < 0.35:
            return round(rng.uniform(500, 15000), 2)
        if bucket < 0.80:
            return round(rng.uniform(15001, 100000), 2)
        return round(rng.uniform(100001, 250000), 2)

    if bucket < 0.65:
        return round(rng.uniform(99, 15000), 2)
    if bucket < 0.92:
        return round(rng.uniform(15001, 60000), 2)
    return round(rng.uniform(60001, 150000), 2)


def generate_transactions(
    num_rows: int = DEFAULT_NUM_ROWS,
    seed: int = DEFAULT_SEED,
) -> list[dict[str, Any]]:
    """Generate deterministic synthetic transactions including boundary edge cases.

    Guarantees that for every category in ``CATEGORIES`` and every boundary amount
    in ``EDGE_CASE_AMOUNTS`` (15000, 15001, 100000, 100001), recurring
    transactions exist across all channels.

    Args:
        num_rows: Total number of synthetic transactions to generate. Must be at
            least the number of mandatory edge-case rows (72).
        seed: Fixed PRNG seed for reproducibility.

    Returns:
        List of transaction dictionaries with keys matching ``CSV_COLUMNS``.
    """
    edge_specs: list[tuple[str, int, str, str]] = [
        ("recurring", amount, category, channel)
        for category in CATEGORIES
        for amount in EDGE_CASE_AMOUNTS
        for channel in CHANNELS
    ]

    if num_rows < len(edge_specs):
        raise ValueError(
            f"num_rows ({num_rows}) must be at least {len(edge_specs)} to include all edge cases"
        )

    rng = random.Random(seed)
    raw_rows: list[tuple[datetime, str, int | float, str, str]] = []

    for txn_type, amount, category, channel in edge_specs:
        ts = _BASE_TIMESTAMP + timedelta(seconds=rng.randint(0, 90 * 86400 - 1))
        raw_rows.append((ts, txn_type, amount, category, channel))

    remaining = num_rows - len(edge_specs)
    category_weights = (0.20, 0.15, 0.15, 0.22, 0.18, 0.10)
    channel_weights = (0.40, 0.48, 0.12)

    for _ in range(remaining):
        ts = _BASE_TIMESTAMP + timedelta(seconds=rng.randint(0, 90 * 86400 - 1))
        txn_type = "recurring" if rng.random() < 0.72 else "one_time"
        category = rng.choices(CATEGORIES, weights=category_weights, k=1)[0]
        channel = rng.choices(CHANNELS, weights=channel_weights, k=1)[0]
        amount = _sample_amount(rng, category)
        raw_rows.append((ts, txn_type, amount, category, channel))

    raw_rows.sort(key=lambda item: item[0])

    records: list[dict[str, Any]] = []
    for idx, (ts, txn_type, amount, category, channel) in enumerate(raw_rows, start=1):
        records.append(
            {
                "txn_id": f"SYNTH-{idx:06d}",
                "timestamp": ts.isoformat().replace("+00:00", "Z"),
                "txn_type": txn_type,
                "amount": _format_amount(amount),
                "category": category,
                "channel": channel,
            }
        )

    return records


def write_synthetic_csv(
    output_path: Path = DEFAULT_OUTPUT_PATH,
    num_rows: int = DEFAULT_NUM_ROWS,
    seed: int = DEFAULT_SEED,
) -> Path:
    """Generate synthetic transactions and write them to a CSV file.

    Args:
        output_path: Destination CSV path.
        num_rows: Number of synthetic transaction rows to write.
        seed: Fixed random seed for reproducible output.

    Returns:
        The resolved Path to the generated CSV file.
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)
    records = generate_transactions(num_rows=num_rows, seed=seed)

    with output_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(CSV_COLUMNS))
        writer.writeheader()
        writer.writerows(records)

    return output_path


def main() -> None:
    """CLI entrypoint for generating synthetic backtest transactions."""
    parser = argparse.ArgumentParser(
        description="Generate SYNTHETIC transaction data for e-mandate AFA backtesting."
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_PATH,
        help="Output CSV file path.",
    )
    parser.add_argument(
        "--rows",
        type=int,
        default=DEFAULT_NUM_ROWS,
        help="Number of synthetic rows to generate (default: 50000).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=DEFAULT_SEED,
        help="Fixed PRNG seed (default: 42).",
    )
    args = parser.parse_args()
    written = write_synthetic_csv(output_path=args.output, num_rows=args.rows, seed=args.seed)
    print(f"Wrote {args.rows} SYNTHETIC rows (seed={args.seed}) to {written}")


if __name__ == "__main__":
    main()
