# ImpulseX — ORB Upstox Desktop + Streamlit

ImpulseX includes the original Windows Tkinter desktop application and a browser-based Streamlit dashboard for monitoring NSE Opening Range Breakout (ORB) signals with Upstox market data.

## Features
- Upstox Market Data Feed V3 WebSocket and today's 1-minute candle backfill.
- 15-minute opening range (09:15–09:29 IST).
- 5-minute and 15-minute trend filters.
- Paper BUY/SELL signals, ORB-boundary initial stop-loss and R-multiple trailing stop.
- Live 1-minute candlestick chart, ORB levels, entry/stop and paper P&L per share.
- Historical backtest with summary metrics, trade table and downloadable CSV.
- Original Windows Tkinter desktop application is retained.

## Run the desktop app (Windows)
1. Install Python 3.11 or newer.
2. Extract the project.
3. Run `RUN_WINDOWS.bat`.
4. Enter your Upstox token and NSE symbol.

## Run the Streamlit web app
1. Install dependencies: `python -m pip install -r requirements.txt`
2. From the project root, run: `python -m streamlit run app.py`
3. Open the local URL shown by Streamlit (normally `http://localhost:8501`).
4. Enter your Upstox access token in the password field, enter an NSE symbol and click Connect.
5. Use the Backtest panel in the sidebar to select dates and download the results CSV.

The Streamlit entry point is `app.py`. Its implementation and shared ORB engine are packaged in `streamlit_source.zip`, which the launcher extracts automatically on startup.

## Deploy on Streamlit Community Cloud
Connect this GitHub repository, select branch `main`, set the app file path to `app.py`, and deploy. Keep `streamlit_source.zip` in the repository root. The app prompts for the Upstox token at runtime; never commit tokens or credentials.

## Safety and strategy assumptions
This is a paper-trading/monitoring application only. It does not place, modify or cancel orders. The strategy is not a profitability guarantee. P&L is per share and excludes brokerage, taxes, slippage and market impact. Historical data availability depends on Upstox API access and retention.

## Main files
- `orb_upstox_desktop.py` — Windows desktop application.
- `app.py` — Streamlit web app launcher.
- `streamlit_source.zip` — Streamlit dashboard and shared ORB engine source.
- `requirements.txt` — desktop and Streamlit dependencies.
- `RUN_WINDOWS.bat` — Windows desktop launcher.
- `Procfile` — web process command for compatible hosts.
- `ORB_Upstox_Desktop_App_v1.1.zip` — original desktop package.
