#!/usr/bin/env python3
"""Build a side-by-side comparison from controlled XAUUSD backtest runs."""
from pathlib import Path
import json
import pandas as pd

root=Path("report")
rows=[]
for p in sorted(root.glob("*/summary.json")):
    # Diagnostic folders contain signal summaries, not backtest trade summaries.
    # Only include folders that have the trades.csv produced by the backtester.
    trades_path = p.parent / "trades.csv"
    if not trades_path.exists():
        continue
    d=json.loads(p.read_text())
    trades=pd.read_csv(trades_path)
    rows.append({
      "experiment":p.parent.name,
      "trades":d["trades"],
      "win_rate_pct":round(d["win_rate_pct"],2),
      "gross_pnl_usd":round(d["gross_pnl_usd"],2),
      "profit_factor":round(d["profit_factor"],3) if d["profit_factor"] is not None else None,
      "max_drawdown_usd":round(d["max_drawdown_usd"],2),
      "longest_losing_streak":d["longest_losing_streak"],
      "average_R":round(d["average_r"],3),
      "months_with_trades":trades["month"].nunique(),
      "positive_months":int((trades.groupby("month")["pnl_usd_gross"].sum()>0).sum()),
      "negative_months":int((trades.groupby("month")["pnl_usd_gross"].sum()<0).sum()),
      "average_trades_per_active_month":round(len(trades)/trades["month"].nunique(),2),
      "actual_data_end":d["actual_data_end_exclusive"],
      "lot_size":d["lot_size"],
      "trail_start_r":d.get("experiment",{}).get("trail_start_r",999),
      "trail_gap_r":d.get("experiment",{}).get("trail_gap_r",0.5),
      "strategy_mode":d.get("experiment",{}).get("strategy_mode","pullback"),
      "breakout_lookback":d.get("experiment",{}).get("breakout_lookback",None),
      "trailing_exits":int((trades["reason"]=="TRAIL_SL").sum()) if "reason" in trades else 0,
      "costs_note":d["costs"]
    })
out=pd.DataFrame(rows)
if out.empty: raise RuntimeError("No experiment summaries found")
out.to_csv(root/"comparison.csv",index=False)
(root/"comparison.json").write_text(out.to_json(orient="records",indent=2))
print(out.to_string(index=False))
