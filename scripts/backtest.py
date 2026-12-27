#!/usr/bin/env python3
"""Run a local, research-only Stark Trader backtest from a 1-minute OHLCV CSV."""
import argparse
import csv
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from agents.backtester import run_backtest


def read_candles(csv_path):
    required = {"open_time", "open", "high", "low", "close", "volume"}
    rows = []
    with Path(csv_path).open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError("CSV is empty or has no header row.")
        fields = set(reader.fieldnames)
        missing = required - fields
        if len(fields) != len(reader.fieldnames):
            raise ValueError("CSV contains duplicate column names.")
        if missing:
            raise ValueError("CSV is missing required columns: " + ", ".join(sorted(missing)))
        for row in reader:
            candle = {key: row[key] for key in required}
            if row.get("close_time") not in (None, ""):
                candle["close_time"] = row["close_time"]
            rows.append(candle)
    return rows


def main():
    parser = argparse.ArgumentParser(
        description="Backtest Stark Trader's technical fallback on closed 1-minute candles. No orders are placed."
    )
    parser.add_argument("csv_file", help="CSV with open_time,open,high,low,close,volume[,close_time]")
    parser.add_argument("--symbol", default="BTCUSDT")
    parser.add_argument("--initial-balance", type=float, default=1000.0)
    parser.add_argument("--leverage", type=int, default=5)
    parser.add_argument("--max-open-positions", type=int, default=4)
    parser.add_argument("--fee-rate", type=float, default=0.0004, help="Fee per side as a decimal; default 0.0004 = 0.04%%")
    parser.add_argument("--slippage-bps", type=float, default=2.0, help="Estimated adverse slippage per side in basis points")
    parser.add_argument("--take-profit-pct", type=float, default=0.6)
    parser.add_argument("--stop-loss-pct", type=float, default=0.3)
    parser.add_argument("--trailing-activation-pct", type=float, default=0.4)
    parser.add_argument("--as-of-ms", type=int, default=None, help="Exclude candles not closed before this Unix millisecond timestamp")
    parser.add_argument("--output", help="Optional path to write the complete JSON result")
    args = parser.parse_args()

    try:
        candles = read_candles(args.csv_file)
        if args.output and Path(args.output).resolve() == Path(args.csv_file).resolve():
            raise ValueError("output path must not overwrite the input CSV.")
        result = run_backtest(
            candles,
            symbol=args.symbol,
            initial_balance=args.initial_balance,
            leverage=args.leverage,
            max_open_positions=args.max_open_positions,
            fee_rate=args.fee_rate,
            slippage_bps=args.slippage_bps,
            take_profit_pct=args.take_profit_pct,
            stop_loss_pct=args.stop_loss_pct,
            trailing_activation_pct=args.trailing_activation_pct,
            as_of_ms=args.as_of_ms,
        )
    except (OSError, ValueError, csv.Error) as exc:
        parser.error(str(exc))

    report = {
        "symbol": result["symbol"],
        "candles_used": result["candles_used"],
        "initial_balance": result["initial_balance"],
        "final_balance": result["final_balance"],
        "metrics": result["metrics"],
        "assumptions": result["assumptions"],
    }
    print(json.dumps(report, indent=2, allow_nan=False))
    if args.output:
        output_path = Path(args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(result, indent=2, allow_nan=False), encoding="utf-8")
        print(f"Full results written to {output_path}")


if __name__ == "__main__":
    main()
