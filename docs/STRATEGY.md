# Gold Hunter AI — cTrader strategy specification

## Intended test market
XAUUSD gold CFD on a Deriv **cTrader DEMO** account. Resolve the exact broker symbol and verify its contract specifications before sizing or execution.

## Timeframe hierarchy
- H4: broad trend and market structure.
- H1: confirmation. If H4 and H1 disagree, no trade.
- M15: pullback, setup and closed-candle structure break.
- M5: entry confirmation.

## Direction and entry
Bullish structure requires higher highs and higher lows on H4 and H1; bearish structure requires lower highs and lower lows. EMA50/EMA200 alignment is supporting evidence, not a replacement for structure. The M15 pullback may develop over the previous 12 completed M15 candles and must retrace into the EMA50 area. A later completed M15 candle must close through the latest confirmed local swing structure in the higher-timeframe direction. M5 must then confirm the break before entry. A trendline touch and liquidity sweep are recorded as optional confluence only; neither is a mandatory entry condition. Sideways, unclear, stale or overextended conditions mean NO TRADE.

The strategy is currently configured and executed for XAUUSD only. The same trend/pullback/breakout concept can be researched on other markets, but it must not be enabled on every symbol unchanged. Each instrument needs its own verified contract sizing, spread/commission model, volatility thresholds, trading hours, news treatment and historical/forward demo validation. Synthetic indices require a separate market profile and validation; do not assume the gold session or USD-news filters are suitable for them.

## Structural stop and sizing
- BUY: stop below the confirmed previous swing low, with a volatility/ATR buffer.
- SELL: stop above the confirmed previous swing high, with a volatility/ATR buffer.
- Stop price is determined by market structure first and is never moved to accommodate volume.
- Use the owner's selected fixed lot size. Convert it using the broker's contract size and permitted volume minimum/maximum/step; never silently change the selected size.
- Keep the structural stop where market structure places it. Estimate the cash loss at that stop from the selected lots and show/log it; do not resize the trade to fit a cash-risk cap.
- Reject only a lot size the broker cannot accept. No martingale, grid, averaging down or recovery trades.

## Risk gates
No daily trade-count cap and no daily/weekly cash-loss caps. Take valid setups only, with one open position maximum and a pause after three consecutive losses in a South African trading day. The owner chooses the lot size. Initial minimum reward:risk is 1:2 after expected costs.

## Test protocol
1. Use Deriv cTrader DEMO only.
2. Verify exact gold symbol metadata and fresh price/candle data.
3. Backtest with realistic spread, commission, swaps and slippage where data permits; preserve untouched out-of-sample data.
4. Record trade count, expectancy in R, profit factor, maximum drawdown, average win/loss, consecutive losses, spread sensitivity and monthly results.
5. Forward-test for several weeks and verify every order's actual fill, cash risk and broker-side SL/TP.
6. Never infer future profitability from a small backtest or short winning streak.
