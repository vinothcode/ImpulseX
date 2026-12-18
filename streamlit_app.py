from __future__ import annotations
import csv
import io
import threading
from datetime import datetime, timedelta
from collections import deque

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from orb_core import UpstoxData, ORBEngine, now_ist, IST

st.set_page_config(page_title="ImpulseX | ORB Upstox", page_icon="📈", layout="wide")
st.markdown("""
<style>
.block-container {padding-top: 1.3rem; padding-bottom: 2rem; max-width: 1500px;}
[data-testid="stMetric"] {background:#17243a; padding:14px 16px; border-radius:12px; border:1px solid #293b56;}
[data-testid="stMetricLabel"] {color:#a9bad0;}
[data-testid="stMetricValue"] {color:#f4f7fb;}
</style>
""", unsafe_allow_html=True)

st.title("📈 ImpulseX — ORB Intraday Monitor")
st.caption("Upstox Market Data Feed V3 · NSE cash equities · Paper trading only · Asia/Kolkata")

# All callbacks update plain Python state only; Streamlit rendering stays on the main script thread.
if "orb_logs" not in st.session_state:
    st.session_state.orb_logs = deque(maxlen=150)
if "orb_status_holder" not in st.session_state:
    st.session_state.orb_status_holder = {"status": "DISCONNECTED"}
if "orb_engine" not in st.session_state:
    st.session_state.orb_engine = ORBEngine()
if "orb_data" not in st.session_state:
    log_buffer = st.session_state.orb_logs
    st.session_state.orb_data = UpstoxData(lambda msg: log_buffer.appendleft(f"{now_ist():%H:%M:%S}  {msg}"))
if "orb_symbol" not in st.session_state:
    st.session_state.orb_symbol = "RELIANCE"
if "orb_backtest_rows" not in st.session_state:
    st.session_state.orb_backtest_rows = []
if "orb_backtest_summary" not in st.session_state:
    st.session_state.orb_backtest_summary = None

engine = st.session_state.orb_engine
data = st.session_state.orb_data

with st.sidebar:
    st.header("Connection")
    token = st.text_input("Upstox access token", type="password", help="Used only in this running session. Do not paste it into GitHub or share it.")
    symbol = st.text_input("NSE trading symbol", value=st.session_state.orb_symbol).strip().upper()
    st.session_state.orb_symbol = symbol or "RELIANCE"
    connect_col, disconnect_col = st.columns(2)
    connect_clicked = connect_col.button("Connect", type="primary", use_container_width=True, disabled=not bool(token.strip()))
    disconnect_clicked = disconnect_col.button("Disconnect", use_container_width=True)
    st.divider()
    st.subheader("Backtest")
    today = now_ist().date()
    default_from = today.replace(day=1)
    bt_from = st.date_input("From date", value=default_from)
    bt_to = st.date_input("To date", value=today)
    run_bt = st.button("Run historical backtest", use_container_width=True)
    st.caption("Maximum date range: 365 days. Results are downloadable as CSV.")
    st.divider()
    st.caption("This application generates signals and simulated P&L only. It never places orders.")

if disconnect_clicked:
    data.disconnect()
    st.session_state.orb_status_holder["status"] = "DISCONNECTED"
    st.session_state.orb_logs.appendleft(f"{now_ist():%H:%M:%S}  Disconnected by user")

if connect_clicked:
    try:
        data.disconnect()
        resolved, instrument_key = data.resolve(st.session_state.orb_symbol)
        st.session_state.orb_symbol = resolved
        seed = data.historical_today(token.strip(), instrument_key)
        engine.seed(seed)
        def on_tick(tick):
            engine.add_tick(tick)
        status_holder = st.session_state.orb_status_holder
        def on_status(message):
            status_holder["status"] = message
        data.connect(token.strip(), instrument_key, on_tick, on_status)
        st.session_state.orb_status_holder["status"] = "CONNECTING…"
        st.session_state.orb_logs.appendleft(f"{now_ist():%H:%M:%S}  Connected request: {resolved}")
        st.success(f"Loaded {len(seed)} one-minute candles for {resolved}; live feed connection started.")
    except Exception as exc:
        st.session_state.orb_status_holder["status"] = "CONNECTION FAILED"
        st.error(f"Connection failed: {exc}")

if run_bt:
    try:
        if not token.strip():
            raise ValueError("Enter your Upstox access token in the sidebar first.")
        if bt_from > bt_to:
            raise ValueError("From date must be on or before To date.")
        if (bt_to - bt_from).days > 365:
            raise ValueError("Select a date range of 365 days or less.")
        with st.spinner("Downloading 1-minute candles and evaluating sessions…"):
            resolved, key = data.resolve(st.session_state.orb_symbol)
            candles = data.historical_range(token.strip(), key, bt_from.isoformat(), bt_to.isoformat())
            sessions = {}
            for candle in candles:
                dt = candle["time"]
                hm = dt.strftime("%H:%M")
                if bt_from <= dt.date() <= bt_to and dt.weekday() < 5 and "09:15" <= hm <= "15:30":
                    sessions.setdefault(dt.date(), []).append(candle)
            rows = []
            for day, bars in sorted(sessions.items()):
                bars.sort(key=lambda x: x["time"])
                opening = [x for x in bars if "09:15" <= x["time"].strftime("%H:%M") <= "09:29"]
                if len(opening) != 15:
                    continue
                test_engine = ORBEngine()
                test_engine.seed(bars)
                if test_engine.entry is None:
                    rows.append({"date":day.isoformat(),"symbol":resolved,"signal":"NO TRADE","entry_time":"","entry":"","initial_sl":"","exit_time":"","exit":"","pnl_per_share":0.0,"exit_reason":test_engine.reason})
                    continue
                exit_px = test_engine.exit_price
                exit_dt = test_engine.exit_time
                reason = "TRAILING SL"
                if exit_px is None:
                    exit_px, exit_dt, reason = bars[-1]["c"], bars[-1]["time"], "END OF SESSION"
                pnl = (exit_px-test_engine.entry) * (1 if test_engine.direction == "BUY" else -1)
                entry_bar = next((b for b in bars if b["time"].strftime("%H:%M") >= "09:30" and abs(b["c"]-test_engine.entry)<1e-8 and ((test_engine.direction=="BUY" and b["c"]>test_engine.or_high) or (test_engine.direction=="SELL" and b["c"]<test_engine.or_low))), None)
                initial_sl = test_engine.or_low if test_engine.direction == "BUY" else test_engine.or_high
                rows.append({"date":day.isoformat(),"symbol":resolved,"signal":test_engine.direction,"entry_time":entry_bar["time"].strftime("%H:%M") if entry_bar else "","entry":round(test_engine.entry,2),"initial_sl":round(initial_sl,2),"exit_time":exit_dt.strftime("%H:%M") if exit_dt else "","exit":round(exit_px,2),"pnl_per_share":round(pnl,2),"exit_reason":reason})
            st.session_state.orb_backtest_rows = rows
            trades = [r for r in rows if r["signal"] in ("BUY","SELL")]
            wins = sum(r["pnl_per_share"] > 0 for r in trades)
            losses = sum(r["pnl_per_share"] < 0 for r in trades)
            st.session_state.orb_backtest_summary = {"symbol":resolved,"candles":len(candles),"trades":len(trades),"wins":wins,"losses":losses,"win_rate":(wins/len(trades)*100 if trades else 0),"net":sum(r["pnl_per_share"] for r in trades)}
            st.success(f"Backtest complete: {len(rows)} eligible sessions evaluated.")
    except Exception as exc:
        st.error(f"Backtest failed: {exc}")

@st.fragment(run_every="2s")
def live_dashboard():
    e = st.session_state.orb_engine
    status = st.session_state.orb_status_holder["status"]
    status_color = "🟢" if "CONNECTED" in status else ("🔴" if "DISCONNECTED" in status or "ERROR" in status else "🟠")
    st.markdown(f"**Feed status:** {status_color} {status} &nbsp;&nbsp; **Symbol:** `{st.session_state.orb_symbol}`")
    latest = e.candles[-1] if e.candles else None
    ltp = latest["c"] if latest else None
    # Current trend values are calculated on the available session bars.
    today_bars = [x for x in e.candles if latest and x["time"].date() == latest["time"].date()]
    trend5 = e.trend(e.resample_from(today_bars,5)) if today_bars else "WAIT"
    trend15 = e.trend(e.resample_from(today_bars,15)) if today_bars else "WAIT"
    pnl = e.live_pnl() if e.entry is not None else 0.0
    m1,m2,m3,m4,m5,m6 = st.columns(6)
    m1.metric("LTP", f"₹{ltp:,.2f}" if ltp is not None else "—")
    m2.metric("ORB HIGH", f"₹{e.or_high:,.2f}" if e.or_high is not None else "—")
    m3.metric("ORB LOW", f"₹{e.or_low:,.2f}" if e.or_low is not None else "—")
    m4.metric("5-MIN TREND", trend5)
    m5.metric("15-MIN TREND", trend15)
    m6.metric("PAPER P&L / SHARE", f"₹{pnl:+,.2f}")
    left,right = st.columns([1.7,1])
    with left:
        st.subheader("Live 1-minute chart")
        if e.candles:
            df = pd.DataFrame(e.candles[-150:])
            fig = go.Figure(data=[go.Candlestick(x=df["time"],open=df["o"],high=df["h"],low=df["l"],close=df["c"],name="1m")])
            if e.or_high is not None:
                fig.add_hline(y=e.or_high,line_dash="dash",line_color="#e6b84a",annotation_text="ORB High")
                fig.add_hline(y=e.or_low,line_dash="dash",line_color="#e6b84a",annotation_text="ORB Low")
            if e.entry is not None:
                fig.add_hline(y=e.entry,line_dash="dot",line_color="#4c9aff",annotation_text=f"Entry {e.direction}")
                if e.stop is not None:
                    fig.add_hline(y=e.stop,line_dash="dash",line_color="#ef6475",annotation_text="Stop")
            fig.update_layout(height=490,margin=dict(l=10,r=10,t=25,b=10),xaxis_rangeslider_visible=False,template="plotly_dark",paper_bgcolor="rgba(0,0,0,0)",plot_bgcolor="#101827")
            st.plotly_chart(fig,use_container_width=True,config={"displayModeBar":True})
        else:
            st.info("Connect with an Upstox token to load today's candles and start the live feed.")
    with right:
        st.subheader("Trade decision")
        st.metric("Signal / Status", e.status)
        st.write("**Direction:**", e.direction or "—")
        st.write("**Entry:**", f"₹{e.entry:.2f}" if e.entry is not None else "—")
        st.write("**Stop loss:**", f"₹{e.stop:.2f}" if e.stop is not None else "—")
        st.write("**Exit:**", f"₹{e.exit_price:.2f}" if e.exit_price is not None else "Open / —")
        st.write("**Reason:**", e.reason)
        st.caption("One signal maximum per session. Paper trading only; no orders are transmitted.")
    with st.expander("Activity log", expanded=False):
        log_text = "\n".join(list(st.session_state.orb_logs)[:60]) or "No activity yet."
        st.code(log_text,language=None)

live_dashboard()

if st.session_state.orb_backtest_summary is not None:
    st.divider()
    st.subheader("Historical backtest results")
    summary = st.session_state.orb_backtest_summary
    a,b,c,d,e,f = st.columns(6)
    a.metric("Candles downloaded",f"{summary['candles']:,}")
    b.metric("Trades",summary["trades"])
    c.metric("Wins",summary["wins"])
    d.metric("Losses",summary["losses"])
    e.metric("Win rate",f"{summary['win_rate']:.1f}%")
    f.metric("Net P&L / share",f"₹{summary['net']:+.2f}")
    results_df = pd.DataFrame(st.session_state.orb_backtest_rows)
    st.dataframe(results_df,use_container_width=True,hide_index=True)
    csv_bytes = results_df.to_csv(index=False).encode("utf-8-sig")
    st.download_button("⬇ Download backtest CSV",data=csv_bytes,file_name=f"ORB_{summary['symbol']}_backtest.csv",mime="text/csv")
