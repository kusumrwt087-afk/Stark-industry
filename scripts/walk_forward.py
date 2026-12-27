#!/usr/bin/env python3
"""Run an out-of-sample walk-forward paper backtest from a 1-minute CSV."""
import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from agents.walk_forward import run_walk_forward
from scripts.backtest import read_candles


def main():
    parser = argparse.ArgumentParser(
        description="Evaluate non-overlapping out-of-sample windows. No orders are placed."
    )
    parser.add_argument("csv_file", help="CSV with open_time,open,high,low,close,volume[,close_time]")
    parser.add_argument("--warmup-bars", type=int, default=300)
    parser.add_argument("--test-bars", type=int, default=1440)
    parser.add_argument("--step-bars", type=int, default=None)
    parser.add_argument("--initial-balance", type=float, default=1000.0)
    parser.add_argument("--leverage", type=int, default=5)
    parser.add_argument("--max-open-positions", type=int, default=4)
    parser.add_argument("--fee-rate", type=float, default=0.0004)
    parser.add_argument("--slippage-bps", type=float, default=2.0)
    parser.add_argument("--take-profit-pct", type=float, default=0.6)
    parser.add_argument("--stop-loss-pct", type=float, default=0.3)
    parser.add_argument("--trailing-activation-pct", type=float, default=0.4)
    parser.add_argument("--output", help="Optional JSON report path")
    args = parser.parse_args()

    result = run_walk_forward(
        read_candles(args.csv_file),
        warmup_bars=args.warmup_bars,
        test_bars=args.test_bars,
        step_bars=args.step_bars,
        initial_balance=args.initial_balance,
        leverage=args.leverage,
        max_open_positions=args.max_open_positions,
        fee_rate=args.fee_rate,
        slippage_bps=args.slippage_bps,
        take_profit_pct=args.take_profit_pct,
        stop_loss_pct=args.stop_loss_pct,
        trailing_activation_pct=args.trailing_activation_pct,
    )
    report = {
        "mode": result["mode"],
        "warmup_bars": result["warmup_bars"],
        "test_bars": result["test_bars"],
        "step_bars": result["step_bars"],
        "aggregate_metrics": result["aggregate_metrics"],
        "folds": [
            {key: value for key, value in fold.items() if key != "trades"}
            for fold in result["folds"]
        ],
        "assumptions": result["assumptions"],
    }
    encoded = json.dumps(report, indent=2, allow_nan=False)
    print(encoded)
    if args.output:
        Path(args.output).write_text(
            json.dumps(result, indent=2, allow_nan=False), encoding="utf-8"
        )
        print(f"Full results written to {args.output}")


if __name__ == "__main__":
    main()
