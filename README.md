# ORB Upstox Desktop — v1.1

Windows desktop application for monitoring an NSE equity's 15-minute Opening Range Breakout (ORB) using Upstox market data.

## Features
- Tkinter desktop interface
- Upstox Market Data Feed V3 WebSocket
- Automatic NSE equity instrument-master download and symbol resolution
- Today's 1-minute candle backfill and live tick-to-candle updates
- 15-minute opening range (09:15–09:29 IST)
- 5-minute and 15-minute trend filters
- Paper BUY/SELL signals, ORB-boundary initial stop-loss and R-multiple trailing stop
- Live chart, OR levels, entry/stop, unrealized P&L and activity log
- Historical backtest with CSV export and automatic local CSV saving

## Safety
This is a paper-trading/monitoring application only. It does not place, modify or cancel orders. No API token is embedded in the source; enter it at runtime and keep it private. The strategy is not a profitability guarantee. Validate with paper trading.

## Requirements
- Windows
- Python 3.11 recommended
- Internet connection
- Upstox market-data access/token

## Run
1. Download or extract the project.
2. Double-click `RUN_WINDOWS.bat`.
3. Paste your Upstox token, enter an NSE symbol (for example RELIANCE, SBIN or ICICIBANK), and connect.

The batch file creates a local virtual environment, installs dependencies from `requirements.txt`, and launches the app.

## Backtest
Enter dates as YYYY-MM-DD, paste your token, select an NSE equity symbol, and run the backtest. It downloads 1-minute candles, evaluates each complete session, and reports trades, wins/losses, win rate and net P&L per share. Results are exported to CSV.

Assumptions:
- Maximum one signal/trade per trading day.
- ORB uses 09:15–09:29 (15 one-minute candles).
- Entry is a 1-minute close outside the ORB when 5-minute and 15-minute trends align.
- Initial stop is the opposite ORB boundary.
- Trailing stop advances at +1R to breakeven, +2R to +1R, and so on.
- If no stop is reached, position is marked to the last available candle of the session.
- P&L is per share and excludes brokerage, taxes, slippage and market impact.
- Historical data availability depends on Upstox API access and retention.

Backtest CSV files are saved locally in a `Backtest_Results` folder beside the Python script. Each run gets a timestamped filename and includes eligible sessions, including NO TRADE sessions.

## Files
- `orb_upstox_desktop.py` — application source
- `requirements.txt` — Python dependencies
- `RUN_WINDOWS.bat` — Windows launcher
- `ORB_Upstox_Desktop_App_v1.1.zip` — packaged application
