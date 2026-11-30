#!/usr/bin/env python3
"""Approximate, no-lookahead XAUUSD backtest for Gold Hunter AI core strategy.
Inputs: Dukascopy M1 bid and ask CSVs. Output: JSON and CSV report.
"""
from pathlib import Path
from zoneinfo import ZoneInfo
import json, math, os
import numpy as np
import pandas as pd

START = "2025-11-29"
DOWNLOAD_START = "2025-10-01"  # warm-up for 220 completed H4 bars
END = "2026-11-29"  # exclusive
LOT = 0.01
CONTRACT_OZ_PER_LOT = 100.0  # standard XAUUSD assumption; Deriv contract must be verified
OZ = LOT * CONTRACT_OZ_PER_LOT
MIN_RR = float(os.getenv("MIN_RR", "2.0"))
ATR_BUFFER = float(os.getenv("ATR_BUFFER", "0.2"))
PULLBACK_BARS = int(os.getenv("PULLBACK_BARS", "12"))
REQUIRE_M5_CONFIRMATION = os.getenv("REQUIRE_M5_CONFIRMATION", "1") == "1"
TRAIL_START_R = float(os.getenv("TRAIL_START_R", "999"))
TRAIL_GAP_R = float(os.getenv("TRAIL_GAP_R", "0.5"))
STRATEGY_MODE = os.getenv("STRATEGY_MODE", "pullback")
BREAKOUT_LOOKBACK = int(os.getenv("BREAKOUT_LOOKBACK", "20"))
REPORT_DIR = Path(os.getenv("REPORT_DIR", "report"))
ROOT = Path("data")

def load_side(side):
    files = sorted(ROOT.glob(f"*{side}*.csv"))
    if not files:
        files = sorted(ROOT.glob(f"xauusd-m1-{side}-*.csv"))
    if not files:
        raise FileNotFoundError(f"No {side} M1 CSV downloaded")
    frames = [pd.read_csv(f) for f in files]
    d = pd.concat(frames, ignore_index=True)
    d["time"] = pd.to_datetime(d["timestamp"], unit="ms", utc=True)
    d = d.drop_duplicates("time").set_index("time").sort_index()
    return d[["open","high","low","close"]].astype(float)

def candles(df, rule):
    return df.resample(rule, label="left", closed="left").agg(
        {"open":"first","high":"max","low":"min","close":"last"}
    ).dropna()

def ema(s, n):
    return s.ewm(span=n, adjust=False, min_periods=n).mean()

def atr(df, n=14):
    prev = df.close.shift(1)
    tr = pd.concat([df.high-df.low, (df.high-prev).abs(), (df.low-prev).abs()], axis=1).max(axis=1)
    return tr.rolling(n).mean()

def swings(df, side, wing=2):
    vals = df.high.to_numpy() if side=="high" else df.low.to_numpy()
    out=[]
    for i in range(wing, len(vals)-wing):
        w=vals[i-wing:i+wing+1]
        if side=="high" and vals[i] > np.max(np.r_[w[:wing],w[wing+1:]]): out.append((i,vals[i]))
        if side=="low" and vals[i] < np.min(np.r_[w[:wing],w[wing+1:]]): out.append((i,vals[i]))
    return out

def trend(df):
    if len(df)<220: return "unknown"
    hi,lo=swings(df,"high"),swings(df,"low")
    if len(hi)<2 or len(lo)<2: return "unknown"
    fast,slow=ema(df.close,50).iloc[-1],ema(df.close,200).iloc[-1]
    c=df.close.iloc[-1]
    if hi[-1][1]>hi[-2][1] and lo[-1][1]>lo[-2][1] and fast>slow and c>fast: return "buy"
    if hi[-1][1]<hi[-2][1] and lo[-1][1]<lo[-2][1] and fast<slow and c<fast: return "sell"
    return "sideways"

def session_ok(ts):
    # Same broad London/NY local daytime windows; DST is handled by zoneinfo.
    x=ts.to_pydatetime()
    lon=x.astimezone(ZoneInfo("Europe/London"))
    ny=x.astimezone(ZoneInfo("America/New_York"))
    return (8 <= lon.hour < 17) or (8 <= ny.hour < 17)

def evaluate(h4,h1,m15,m5):
    t4,t1=trend(h4),trend(h1)
    if t4 not in ("buy","sell") or t4!=t1: return None
    side=t4
    a=atr(m15).iloc[-1]
    if not np.isfinite(a) or a<=0: return None
    highs,lows=swings(m15,"high"),swings(m15,"low")
    if len(highs)<2 or len(lows)<2: return None
    last,prior=m15.iloc[-1],m15.iloc[-2]
    e50=ema(m15.close,50).iloc[-1]
    pull=m15.iloc[-(PULLBACK_BARS+1):-1]
    if side=="buy":
        pb=((pull.low<=e50+a*.25)&(pull.high>=e50-a*.75)).any()
        level=highs[-1][1]
        broke=last.close>level and prior.close<=level
    else:
        pb=((pull.high>=e50-a*.25)&(pull.low<=e50+a*.75)).any()
        level=lows[-1][1]
        broke=last.close<level and prior.close>=level
    if not pb or not broke: return None
    ml,mp=m5.iloc[-1],m5.iloc[-2]
    confirm=(ml.close>mp.high and ml.close>ml.open) if side=="buy" else (ml.close<mp.low and ml.close<ml.open)
    if REQUIRE_M5_CONFIRMATION and not confirm: return None
    entry=float(ml.close)
    stop=float(lows[-1][1]-a*ATR_BUFFER) if side=="buy" else float(highs[-1][1]+a*ATR_BUFFER)
    dist=entry-stop if side=="buy" else stop-entry
    if not np.isfinite(dist) or dist<=0 or dist>a*3: return None
    target=entry+dist*MIN_RR if side=="buy" else entry-dist*MIN_RR
    return {"side":side,"signal_entry":entry,"stop":stop,"target":target,"risk":dist,"atr":float(a)}


def evaluate_breakout(h4, h1, m15, m5):
    """Donchian-style M15 close breakout in the H4/H1 prevailing trend."""
    t4, t1 = trend(h4), trend(h1)
    if t4 not in ("buy", "sell") or t4 != t1:
        return None
    side = t4
    a = atr(m15).iloc[-1]
    if not np.isfinite(a) or a <= 0 or len(m15) < BREAKOUT_LOOKBACK + 15:
        return None
    # Compare the latest completed M15 close with the preceding range only.
    current = m15.iloc[-1]
    prior = m15.iloc[-(BREAKOUT_LOOKBACK+1):-1]
    upper = float(prior.high.max())
    lower = float(prior.low.min())
    if side == "buy":
        if not (current.close > upper and m15.iloc[-2].close <= upper):
            return None
        structural = float(m15.low.iloc[-11:-1].min())
        stop = min(structural, float(current.close - 1.5*a))
        risk = float(current.close - stop)
    else:
        if not (current.close < lower and m15.iloc[-2].close >= lower):
            return None
        structural = float(m15.high.iloc[-11:-1].max())
        stop = max(structural, float(current.close + 1.5*a))
        risk = float(stop - current.close)
    if not np.isfinite(risk) or risk <= 0 or risk > 3.0*a:
        return None
    ml, mp = m5.iloc[-1], m5.iloc[-2]
    confirm = (ml.close > mp.high and ml.close > ml.open) if side == "buy" else (ml.close < mp.low and ml.close < ml.open)
    if REQUIRE_M5_CONFIRMATION and not confirm:
        return None
    entry = float(ml.close)
    # Recalculate the stop distance from the actual simulated entry.
    actual_risk = entry - stop if side == "buy" else stop - entry
    if actual_risk <= 0 or actual_risk > 3.0*a:
        return None
    target = entry + actual_risk*MIN_RR if side == "buy" else entry - actual_risk*MIN_RR
    return {"side":side,"signal_entry":entry,"stop":stop,"target":target,"risk":actual_risk,"atr":float(a)}



def h1_ema_direction(df):
    """Less restrictive H1 confirmation: EMA alignment and price location, no swing-pivot requirement."""
    if len(df) < 220:
        return "unknown"
    e50, e200 = ema(df.close, 50).iloc[-1], ema(df.close, 200).iloc[-1]
    close = df.close.iloc[-1]
    if e50 > e200 and close > e50:
        return "buy"
    if e50 < e200 and close < e50:
        return "sell"
    return "sideways"


def evaluate_h4_regime_pullback(h4, h1, m15, m5):
    """H4 structure defines direction; H1 EMA regime confirms; M15 EMA-zone pullback + micro-break triggers."""
    side = trend(h4)
    if side not in ("buy", "sell") or h1_ema_direction(h1) != side:
        return None
    a = atr(m15).iloc[-1]
    if not np.isfinite(a) or a <= 0 or len(m15) < 60:
        return None
    e20, e50 = ema(m15.close, 20).iloc[-1], ema(m15.close, 50).iloc[-1]
    pull = m15.iloc[-(PULLBACK_BARS+1):-1]
    prior = m15.iloc[-4:-1]
    current = m15.iloc[-1]
    if side == "buy":
        zone_low, zone_high = min(e20, e50)-a*.35, max(e20, e50)+a*.35
        touched = ((pull.low <= zone_high) & (pull.high >= zone_low)).any()
        level = float(prior.high.max())
        broke = current.close > level and m15.iloc[-2].close <= level
        structural = float(m15.low.iloc[-11:-1].min())
        stop = structural-a*.2
    else:
        zone_low, zone_high = min(e20, e50)-a*.35, max(e20, e50)+a*.35
        touched = ((pull.high >= zone_low) & (pull.low <= zone_high)).any()
        level = float(prior.low.min())
        broke = current.close < level and m15.iloc[-2].close >= level
        structural = float(m15.high.iloc[-11:-1].max())
        stop = structural+a*.2
    if not touched or not broke:
        return None
    ml, mp = m5.iloc[-1], m5.iloc[-2]
    confirm = (ml.close > mp.high and ml.close > ml.open) if side == "buy" else (ml.close < mp.low and ml.close < ml.open)
    if REQUIRE_M5_CONFIRMATION and not confirm:
        return None
    entry = float(ml.close)
    risk = entry-stop if side == "buy" else stop-entry
    if not np.isfinite(risk) or risk <= 0 or risk > a*3:
        return None
    target = entry+risk*MIN_RR if side == "buy" else entry-risk*MIN_RR
    return {"side":side,"signal_entry":entry,"stop":stop,"target":target,"risk":risk,"atr":float(a)}


def evaluate_h4_regime_breakout(h4, h1, m15, m5):
    """H4 structure defines direction; H1 EMA regime confirms; M15 Donchian close breakout triggers."""
    side = trend(h4)
    if side not in ("buy", "sell") or h1_ema_direction(h1) != side:
        return None
    a = atr(m15).iloc[-1]
    if not np.isfinite(a) or a <= 0 or len(m15) < BREAKOUT_LOOKBACK+15:
        return None
    current = m15.iloc[-1]
    prior = m15.iloc[-(BREAKOUT_LOOKBACK+1):-1]
    if side == "buy":
        level = float(prior.high.max())
        if not (current.close > level and m15.iloc[-2].close <= level):
            return None
        stop = min(float(m15.low.iloc[-11:-1].min()), float(current.close-1.5*a))
    else:
        level = float(prior.low.min())
        if not (current.close < level and m15.iloc[-2].close >= level):
            return None
        stop = max(float(m15.high.iloc[-11:-1].max()), float(current.close+1.5*a))
    ml, mp = m5.iloc[-1], m5.iloc[-2]
    confirm = (ml.close > mp.high and ml.close > ml.open) if side == "buy" else (ml.close < mp.low and ml.close < ml.open)
    if REQUIRE_M5_CONFIRMATION and not confirm:
        return None
    entry = float(ml.close)
    risk = entry-stop if side == "buy" else stop-entry
    if not np.isfinite(risk) or risk <= 0 or risk > 3*a:
        return None
    target = entry+risk*MIN_RR if side == "buy" else entry-risk*MIN_RR
    return {"side":side,"signal_entry":entry,"stop":stop,"target":target,"risk":risk,"atr":float(a)}


def main():
    bid,ask=load_side("bid"),load_side("ask")
    ix=bid.index.intersection(ask.index)
    bid,ask=bid.loc[ix],ask.loc[ix]
    bid,ask=bid.loc[(bid.index>=pd.Timestamp(DOWNLOAD_START,tz="UTC"))&(bid.index<pd.Timestamp(END,tz="UTC"))],ask.loc[(ask.index>=pd.Timestamp(DOWNLOAD_START,tz="UTC"))&(ask.index<pd.Timestamp(END,tz="UTC"))]
    if len(ix)<10000: raise RuntimeError("Historical dataset unexpectedly small")
    b5,b15,b1,b4=[candles(bid,x) for x in ("5min","15min","1h","4h")]
    a5,a15=candles(ask,"5min"),candles(ask,"15min")
    m1=pd.concat({"bid":bid,"ask":ask},axis=1).dropna()
    actual_end_exclusive = min(pd.Timestamp(END, tz="UTC"), m1.index.max() + pd.Timedelta(minutes=1))
    trades=[]; active=None; daily_losses={}; last_m15_signal=None; next_allowed_signal_time=pd.Timestamp(START,tz="UTC")
    # Evaluate only after a completed M5 candle. Orders enter on the next available M1 open.
    for k in range(220, len(b5)-1):
        signal_close=b5.index[k]+pd.Timedelta(minutes=5)
        if signal_close < pd.Timestamp(START,tz="UTC"): continue
        h4=b4.loc[b4.index+pd.Timedelta(hours=4)<=signal_close].tail(300)
        h1=b1.loc[b1.index+pd.Timedelta(hours=1)<=signal_close].tail(300)
        m15=b15.loc[b15.index+pd.Timedelta(minutes=15)<=signal_close].tail(300)
        m5=b5.iloc[:k+1].tail(300)
        if len(h4)<220 or len(h1)<220 or len(m15)<220 or len(m5)<220: continue
        if active or signal_close<=next_allowed_signal_time:
            continue
        if not session_ok(signal_close): continue
        # Approximate spread guard using the completed M5 close quote.
        signal_bar_start=signal_close-pd.Timedelta(minutes=5)
        if signal_bar_start not in a5.index: continue
        spr=float(a5.loc[signal_bar_start,"close"]-b5.iloc[k].close)
        av=atr(m15).iloc[-1]
        if not np.isfinite(av) or spr<0 or spr>av*.10: continue
        if STRATEGY_MODE == "donchian_breakout":
            setup = evaluate_breakout(h4,h1,m15,m5)
        elif STRATEGY_MODE == "h4_regime_pullback":
            setup = evaluate_h4_regime_pullback(h4,h1,m15,m5)
        elif STRATEGY_MODE == "h4_regime_breakout":
            setup = evaluate_h4_regime_breakout(h4,h1,m15,m5)
        else:
            setup = evaluate(h4,h1,m15,m5)
        if not setup: continue
        sig_m15=m15.index[-1]
        if sig_m15==last_m15_signal: continue
        last_m15_signal=sig_m15
        day=signal_close.tz_convert("Africa/Johannesburg").date().isoformat()
        if daily_losses.get(day,0)>=3: continue
        # Next available M1 bar after signal; execute at ask for buys and bid for sells.
        future=m1.loc[m1.index>=signal_close]
        if future.empty: break
        et=future.index[0]
        row=future.iloc[0]
        entry=float(row[("ask" if setup["side"]=="buy" else "bid")]["open"])
        stop=setup["stop"]
        risk=entry-stop if setup["side"]=="buy" else stop-entry
        if risk<=0: continue
        target=entry+risk*MIN_RR if setup["side"]=="buy" else entry-risk*MIN_RR
        active={"time":et,"side":setup["side"],"entry":entry,"stop":stop,"target":target,"risk":risk,
                "signal_time":signal_close,"exit_time":None,"exit":None,"reason":None,
                "trail_activated":False,"trail_start_r":TRAIL_START_R,"trail_gap_r":TRAIL_GAP_R}
        best_favourable=entry
        # Conservative M1 handling: test the stop already in force first. A newly
        # tightened trailing stop becomes active on the NEXT M1 bar, avoiding
        # optimistic same-candle assumptions about price order.
        for xt,xr in future.iloc[1:].iterrows():
            if active["side"]=="buy":
                bar_low=float(xr["bid"]["low"]); bar_high=float(xr["bid"]["high"])
                if bar_low<=stop:
                    active["exit_time"]=xt; active["exit"]=stop
                    active["reason"]="TRAIL_SL" if active["trail_activated"] else "SL"; break
                if not active["trail_activated"] and bar_high>=entry+risk*TRAIL_START_R:
                    active["trail_activated"]=True
                    best_favourable=bar_high
                    stop=max(stop,best_favourable-risk*TRAIL_GAP_R)
                    active["stop"]=stop
                    continue
                if not active["trail_activated"] and bar_high>=target:
                    active["exit_time"]=xt; active["exit"]=target
                    active["reason"]="TP"; break
                if active["trail_activated"] and bar_high>best_favourable:
                    best_favourable=bar_high
                    stop=max(stop,best_favourable-risk*TRAIL_GAP_R)
                    active["stop"]=stop
            else:
                bar_high=float(xr["ask"]["high"]); bar_low=float(xr["ask"]["low"])
                if bar_high>=stop:
                    active["exit_time"]=xt; active["exit"]=stop
                    active["reason"]="TRAIL_SL" if active["trail_activated"] else "SL"; break
                if not active["trail_activated"] and bar_low<=entry-risk*TRAIL_START_R:
                    active["trail_activated"]=True
                    best_favourable=bar_low
                    stop=min(stop,best_favourable+risk*TRAIL_GAP_R)
                    active["stop"]=stop
                    continue
                if not active["trail_activated"] and bar_low<=target:
                    active["exit_time"]=xt; active["exit"]=target
                    active["reason"]="TP"; break
                if active["trail_activated"] and bar_low<best_favourable:
                    best_favourable=bar_low
                    stop=min(stop,best_favourable+risk*TRAIL_GAP_R)
                    active["stop"]=stop
        if active["exit_time"] is None:
            # Do not silently discard a trade that remains open at the data boundary.
            xr=future.iloc[-1]
            active["exit_time"]=future.index[-1]
            active["exit"]=float(xr[("bid" if active["side"]=="buy" else "ask")]["close"])
            active["reason"]="END_OF_DATA"
        pnl=(active["exit"]-entry)*OZ*(1 if active["side"]=="buy" else -1)
        active["pnl_usd_gross"]=pnl
        active["r_multiple"]=pnl/(risk*OZ)
        trades.append(active)
        if pnl<0: daily_losses[day]=daily_losses.get(day,0)+1
        else: daily_losses[day]=0
        next_allowed_signal_time=active["exit_time"]
        active=None
    if not trades: raise RuntimeError("No trades found; inspect data and strategy alignment before drawing conclusions")
    df=pd.DataFrame(trades)
    df["month"]=pd.to_datetime(df.exit_time,utc=True).dt.strftime("%Y-%m")
    df["equity"]=df.pnl_usd_gross.cumsum()
    df["peak"]=df.equity.cummax().clip(lower=0)
    df["drawdown"]=df.equity-df.peak
    monthly=df.groupby("month").agg(trades=("pnl_usd_gross","size"),net_pnl_usd=("pnl_usd_gross","sum"),
      win_rate=("pnl_usd_gross",lambda s:float((s>0).mean()*100)),avg_r=("r_multiple","mean")).reset_index()
    wins=df.loc[df.pnl_usd_gross>0,"pnl_usd_gross"]; losses=df.loc[df.pnl_usd_gross<0,"pnl_usd_gross"]
    gross_profit=float(wins.sum()); gross_loss=float(-losses.sum())
    calendar_months = max(1, len(pd.period_range(pd.Timestamp(START), (actual_end_exclusive - pd.Timedelta(seconds=1)).tz_localize(None), freq="M")))
    summary={"data_provider":"Dukascopy XAUUSD M1 bid/ask mirror dataset (GitHub mirror)","period_start":START,"requested_period_end_exclusive":END,"actual_data_end_exclusive":actual_end_exclusive.isoformat(),"trades":len(df),
      "lot_size":LOT,"assumed_contract_oz_per_lot":CONTRACT_OZ_PER_LOT,"assumed_exposure_oz":OZ,
      "gross_pnl_usd":float(df.pnl_usd_gross.sum()),"average_monthly_gross_pnl_usd":float(df.pnl_usd_gross.sum()/calendar_months), "calendar_months_in_data":calendar_months, "active_months":int(monthly.month.nunique()),
      "win_rate_pct":float((df.pnl_usd_gross>0).mean()*100),"profit_factor":gross_profit/gross_loss if gross_loss else None,
      "max_drawdown_usd":float(-df.drawdown.min()),"max_drawdown_pct_of_peak":None,
      "average_r":float(df.r_multiple.mean()),"longest_losing_streak":int(max_streak(df.pnl_usd_gross.tolist())),
      "gross_profit_usd":gross_profit,"gross_loss_usd":gross_loss,
      "costs":"Bid/ask spread included from separate M1 feeds; commission, swap, slippage and historical news blackout not modelled.",
      "filters":f"H4/H1 structure+EMA, M15 pullback+break, M5 confirmation, ATR stop, planned {MIN_RR}R target, strategy={STRATEGY_MODE}, trailing activates at {TRAIL_START_R}R with {TRAIL_GAP_R}R gap when configured, one position, 3-loss daily pause, broad London/NY daytime window, spread <=10% M15 ATR.",
      "important":"Approximation, not Deriv cTrader verified. 100 oz/standard-lot contract assumed; actual 0.01-lot cash P&L depends on Deriv contract metadata."}
    summary["experiment"]={"min_rr":MIN_RR,"atr_buffer":ATR_BUFFER,"pullback_bars":PULLBACK_BARS,"require_m5_confirmation":REQUIRE_M5_CONFIRMATION,"trail_start_r":TRAIL_START_R,"trail_gap_r":TRAIL_GAP_R,"strategy_mode":STRATEGY_MODE,"breakout_lookback":BREAKOUT_LOOKBACK}
    REPORT_DIR.mkdir(parents=True,exist_ok=True)
    df.to_csv(REPORT_DIR/"trades.csv",index=False)
    monthly.to_csv(REPORT_DIR/"monthly.csv",index=False)
    (REPORT_DIR/"summary.json").write_text(json.dumps(summary,indent=2))
    print(json.dumps(summary,indent=2))
    print("\nMONTHLY\n"+monthly.to_string(index=False))

def max_streak(values):
    best=cur=0
    for v in values:
        if v<0: cur+=1; best=max(best,cur)
        else: cur=0
    return best

if __name__=="__main__": main()
