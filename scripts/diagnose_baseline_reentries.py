#!/usr/bin/env python3
"""Scan every eligible M5 close using the unchanged baseline entry rules.

This is diagnostic only: it does not place trades or change the baseline.
It identifies signals that occur while a baseline position is open.
"""
from pathlib import Path
import json
import sys
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backtest_xauusd_1y as bt

REPORT = Path("report")
BASELINE_TRADES = REPORT / "baseline" / "trades.csv"
OUT = REPORT / "reentry_diagnostics"

def main():
    bid, ask = bt.load_side("bid"), bt.load_side("ask")
    ix = bid.index.intersection(ask.index)
    bid, ask = bid.loc[ix], ask.loc[ix]
    bid = bid.loc[(bid.index >= pd.Timestamp(bt.DOWNLOAD_START, tz="UTC")) & (bid.index < pd.Timestamp(bt.END, tz="UTC"))]
    ask = ask.loc[bid.index]
    b5, b15, b1, b4 = [bt.candles(bid, x) for x in ("5min", "15min", "1h", "4h")]
    a5 = bt.candles(ask, "5min")
    baseline = pd.read_csv(BASELINE_TRADES)
    baseline["signal_time"] = pd.to_datetime(baseline["signal_time"], utc=True)
    baseline["exit_time"] = pd.to_datetime(baseline["exit_time"], utc=True)
    events = []
    last_m15_signal = None

    for k in range(220, len(b5)-1):
        signal_close = b5.index[k] + pd.Timedelta(minutes=5)
        if signal_close < pd.Timestamp(bt.START, tz="UTC"):
            continue
        h4 = b4.loc[b4.index + pd.Timedelta(hours=4) <= signal_close].tail(300)
        h1 = b1.loc[b1.index + pd.Timedelta(hours=1) <= signal_close].tail(300)
        m15 = b15.loc[b15.index + pd.Timedelta(minutes=15) <= signal_close].tail(300)
        m5 = b5.iloc[:k+1].tail(300)
        if min(len(h4), len(h1), len(m15), len(m5)) < 220:
            continue
        if not bt.session_ok(signal_close):
            continue
        bar_start = signal_close - pd.Timedelta(minutes=5)
        if bar_start not in a5.index:
            continue
        spread = float(a5.loc[bar_start, "close"] - b5.iloc[k].close)
        av = bt.atr(m15).iloc[-1]
        if not pd.notna(av) or av <= 0 or spread < 0 or spread > av * .10:
            continue

        setup = bt.evaluate(h4, h1, m15, m5)
        if not setup:
            continue
        m15_signal = m15.index[-1]
        if m15_signal == last_m15_signal:
            continue
        last_m15_signal = m15_signal

        same = baseline[baseline.signal_time == signal_close]
        if not same.empty:
            status = "executed_baseline"
        else:
            overlapping = baseline[(baseline.signal_time < signal_close) & (baseline.exit_time >= signal_close)]
            if not overlapping.empty:
                status = "blocked_existing_trade"
            else:
                day = signal_close.tz_convert("Africa/Johannesburg").date()
                day_trades = baseline[baseline.signal_time.dt.tz_convert("Africa/Johannesburg").dt.date == day]
                # Count losses completed before this signal, in chronological order.
                completed = day_trades[day_trades.exit_time < signal_close].sort_values("exit_time")
                losses = 0
                for _, trade in completed.iterrows():
                    if float(trade["pnl_usd_gross"]) < 0:
                        losses += 1
                    else:
                        losses = 0
                status = "daily_loss_pause_candidate" if losses >= 3 else "not_explained_by_open_trade"
        events.append({
            "signal_time_utc": signal_close.isoformat(),
            "m15_candle_time_utc": m15_signal.isoformat(),
            "side": setup["side"],
            "entry_reference": setup["signal_entry"],
            "stop": setup["stop"],
            "target": setup["target"],
            "status": status,
        })

    OUT.mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame(events)
    df.to_csv(OUT / "candidate_signals.csv", index=False)
    counts = df.status.value_counts().to_dict() if not df.empty else {}
    summary = {
        "description": "Unchanged baseline signal rules scanned at every eligible M5 close; diagnostic only.",
        "candidate_signals": len(df),
        "status_counts": counts,
        "baseline_executed_trades": int((df.status == "executed_baseline").sum()) if not df.empty else 0,
        "signals_blocked_by_open_trade": int((df.status == "blocked_existing_trade").sum()) if not df.empty else 0,
        "signals_with_daily_loss_pause": int((df.status == "daily_loss_pause_candidate").sum()) if not df.empty else 0,
        "signals_not_explained_by_open_trade": int((df.status == "not_explained_by_open_trade").sum()) if not df.empty else 0,
        "caution": "This scanner counts baseline-rule signals that occur during an existing trade. It does not change trade execution or prove those signals would have reached their targets."
    }
    (OUT / "summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))

if __name__ == "__main__":
    main()
