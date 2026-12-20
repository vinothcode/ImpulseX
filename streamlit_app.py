from __future__ import annotations
import csv
import io
import json
import re
import gzip
import threading
import requests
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

# Official Nifty Indices constituent files. Each file includes company and industry/sector data.
INDEX_CSV_URLS = {
    "NIFTY 50": "https://www.niftyindices.com/IndexConstituent/ind_nifty50list.csv",
    "NIFTY NEXT 50": "https://www.niftyindices.com/IndexConstituent/ind_niftynext50list.csv",
    "NIFTY 100": "https://www.niftyindices.com/IndexConstituent/ind_nifty100list.csv",
    "NIFTY 200": "https://www.niftyindices.com/IndexConstituent/ind_nifty200list.csv",
    "NIFTY 500": "https://www.niftyindices.com/IndexConstituent/ind_nifty500list.csv",
    "NIFTY MIDCAP 150": "https://www.niftyindices.com/IndexConstituent/ind_niftymidcap150list.csv",
    "NIFTY MIDCAP 100": "https://www.niftyindices.com/IndexConstituent/ind_niftymidcap100list.csv",
    "NIFTY MIDCAP 50": "https://www.niftyindices.com/IndexConstituent/ind_niftymidcap50list.csv",
    "NIFTY SMALLCAP 250": "https://www.niftyindices.com/IndexConstituent/ind_niftysmallcap250list.csv",
    "NIFTY SMALLCAP 100": "https://www.niftyindices.com/IndexConstituent/ind_niftysmallcap100list.csv",
    "NIFTY SMALLCAP 50": "https://www.niftyindices.com/IndexConstituent/ind_niftysmallcap50list.csv",
    "NIFTY BANK": "https://www.niftyindices.com/IndexConstituent/ind_niftybanklist.csv",
    "NIFTY FINANCIAL SERVICES": "https://www.niftyindices.com/IndexConstituent/ind_niftyfinancialserviceslist.csv",
    "NIFTY IT": "https://www.niftyindices.com/IndexConstituent/ind_niftyitlist.csv",
    "NIFTY AUTO": "https://www.niftyindices.com/IndexConstituent/ind_niftyautolist.csv",
    "NIFTY PHARMA": "https://www.niftyindices.com/IndexConstituent/ind_niftypharmalist.csv",
    "NIFTY FMCG": "https://www.niftyindices.com/IndexConstituent/ind_niftyfmcglist.csv",
    "NIFTY METAL": "https://www.niftyindices.com/IndexConstituent/ind_niftymetallist.csv",
    "NIFTY REALTY": "https://www.niftyindices.com/IndexConstituent/ind_niftyrealtylist.csv",
    "NIFTY MEDIA": "https://www.niftyindices.com/IndexConstituent/ind_niftymedialist.csv",
    "NIFTY ENERGY": "https://www.niftyindices.com/IndexConstituent/ind_niftyenergylist.csv",
    "NIFTY PSU BANK": "https://www.niftyindices.com/IndexConstituent/ind_niftypsubanklist.csv",
    "NIFTY PRIVATE BANK": "https://www.niftyindices.com/IndexConstituent/ind_niftyprivatebanklist.csv",
    "NIFTY HEALTHCARE": "https://www.niftyindices.com/IndexConstituent/ind_niftyhealthcarelist.csv",
    "NIFTY OIL & GAS": "https://www.niftyindices.com/IndexConstituent/ind_niftyoilgaslist.csv",
    "NIFTY CONSUMER DURABLES": "https://www.niftyindices.com/IndexConstituent/ind_niftyconsumerdurableslist.csv",
}

@st.cache_data(ttl=21600, show_spinner=False)
def load_nse_universe():
    """Download index members from Nifty Indices; return one row per NSE symbol."""
    records = {}
    errors = []
    headers = {"User-Agent": "Mozilla/5.0", "Accept": "text/csv,*/*"}
    for index_name, url in INDEX_CSV_URLS.items():
        try:
            response = requests.get(url, headers=headers, timeout=18)
            response.raise_for_status()
            frame = pd.read_csv(io.BytesIO(response.content))
            frame.columns = [str(c).strip() for c in frame.columns]
            symbol_col = next((c for c in frame.columns if c.lower() in ("symbol", "trading symbol")), None)
            name_col = next((c for c in frame.columns if "company" in c.lower() or c.lower() == "name"), None)
            sector_col = next((c for c in frame.columns if c.lower() in ("industry", "sector")), None)
            if not symbol_col:
                errors.append(f"{index_name}: no Symbol column")
                continue
            for _, row in frame.iterrows():
                sym = str(row.get(symbol_col, "")).strip().upper()
                if not sym or sym in ("NAN", "-", "NA"):
                    continue
                rec = records.setdefault(sym, {"Symbol": sym, "Company": sym, "Sector": "Unclassified", "Indices": set()})
                if name_col and pd.notna(row.get(name_col)):
                    rec["Company"] = str(row.get(name_col)).strip()
                if sector_col and pd.notna(row.get(sector_col)):
                    rec["Sector"] = str(row.get(sector_col)).strip()
                rec["Indices"].add(index_name)
        except Exception as exc:
            errors.append(f"{index_name}: {exc}")
    # Add the complete Upstox NSE cash-equity master as a catch-all, so
    # non-index NSE listings also appear (their sector stays Unclassified
    # unless an index constituent file provides an industry label).
    try:
        master_url = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"
        master_response = requests.get(master_url, headers=headers, timeout=30)
        master_response.raise_for_status()
        raw_master = master_response.content
        try:
            raw_master = gzip.decompress(raw_master)
        except OSError:
            pass
        master_data = json.loads(raw_master.decode("utf-8"))
        if isinstance(master_data, dict):
            master_data = master_data.get("data", master_data.get("instruments", []))
        for item in master_data:
            if item.get("segment") == "NSE_EQ" and item.get("instrument_type") == "EQ":
                sym = str(item.get("trading_symbol", "")).strip().upper()
                if not sym:
                    continue
                rec = records.setdefault(sym, {"Symbol": sym, "Company": str(item.get("name") or sym), "Sector": "Unclassified", "Indices": set()})
                if rec["Company"] == sym and item.get("name"):
                    rec["Company"] = str(item.get("name")).strip()
    except Exception as exc:
        errors.append(f"Upstox NSE equity master: {exc}")

    rows = []
    for rec in records.values():
        rec["Indices"] = ", ".join(sorted(rec["Indices"]))
        rows.append(rec)
    result = pd.DataFrame(rows, columns=["Symbol", "Company", "Sector", "Indices"])
    if not result.empty:
        result = result.sort_values(["Sector", "Symbol"]).reset_index(drop=True)
    return result, errors

def _bump_portfolio_widget_epoch():
    st.session_state["portfolio_widget_epoch"] = int(st.session_state.get("portfolio_widget_epoch", 0)) + 1


def _apply_group_selection(symbols, widget_key):
    """Update the canonical symbol set and recreate tree widgets on next rerun."""
    chosen = set(st.session_state.get("portfolio_selected_symbols", []))
    if bool(st.session_state.get(widget_key, False)):
        chosen.update(symbols)
    else:
        chosen.difference_update(symbols)
    st.session_state["portfolio_selected_symbols"] = sorted(chosen)
    _bump_portfolio_widget_epoch()


def _apply_stock_selection(symbol, widget_key):
    """Update one stock selection; epoch refresh keeps duplicate index entries in sync."""
    chosen = set(st.session_state.get("portfolio_selected_symbols", []))
    if bool(st.session_state.get(widget_key, False)):
        chosen.add(symbol)
    else:
        chosen.discard(symbol)
    st.session_state["portfolio_selected_symbols"] = sorted(chosen)
    _bump_portfolio_widget_epoch()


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
        level_to = (now_ist().date() - timedelta(days=1)).isoformat()
        level_from = (now_ist().date() - timedelta(days=180)).isoformat()
        daily_levels = data.historical_daily(token.strip(), instrument_key, level_from, level_to)
        engine.set_daily_levels(daily_levels)
        st.session_state.orb_logs.appendleft(
            f"{now_ist():%H:%M:%S}  Loaded {len(engine.support_levels)} support and "
            f"{len(engine.resistance_levels)} resistance levels from daily history."
        )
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
            level_from = (bt_from - timedelta(days=180)).isoformat()
            level_to = (bt_to - timedelta(days=1)).isoformat()
            daily_history = data.historical_daily(token.strip(), key, level_from, level_to) if bt_to > bt_from else []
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
                prior_daily = [x for x in daily_history if x["time"].date() < day]
                test_engine.set_daily_levels(prior_daily)
                if test_engine.entry is None:
                    rows.append({"date":day.isoformat(),"symbol":resolved,"signal":"NO TRADE","entry_time":"","entry":"","initial_sl":"","target":"","risk_reward":"","exit_time":"","exit":"","pnl_per_share":0.0,"exit_reason":test_engine.reason})
                    continue
                exit_px = test_engine.exit_price
                exit_dt = test_engine.exit_time
                reason = "TRAILING SL"
                if exit_px is None:
                    exit_px, exit_dt, reason = bars[-1]["c"], bars[-1]["time"], "END OF SESSION"
                pnl = (exit_px-test_engine.entry) * (1 if test_engine.direction == "BUY" else -1)
                entry_bar = next((b for b in bars if b["time"].strftime("%H:%M") >= "09:30" and abs(b["c"]-test_engine.entry)<1e-8 and ((test_engine.direction=="BUY" and b["c"]>test_engine.or_high) or (test_engine.direction=="SELL" and b["c"]<test_engine.or_low))), None)
                initial_sl = test_engine.or_low if test_engine.direction == "BUY" else test_engine.or_high
                rows.append({"date":day.isoformat(),"symbol":resolved,"signal":test_engine.direction,"entry_time":entry_bar["time"].strftime("%H:%M") if entry_bar else "","entry":round(test_engine.entry,2),"initial_sl":round(initial_sl,2),"target":round(test_engine.target,2) if test_engine.target is not None else "","risk_reward":round(test_engine.reward_risk,2) if test_engine.reward_risk is not None else "","exit_time":exit_dt.strftime("%H:%M") if exit_dt else "","exit":round(exit_px,2),"pnl_per_share":round(pnl,2),"exit_reason":reason})
            st.session_state.orb_backtest_rows = rows
            trades = [r for r in rows if r["signal"] in ("BUY","SELL")]
            wins = sum(r["pnl_per_share"] > 0 for r in trades)
            losses = sum(r["pnl_per_share"] < 0 for r in trades)
            st.session_state.orb_backtest_summary = {"symbol":resolved,"candles":len(candles),"trades":len(trades),"wins":wins,"losses":losses,"win_rate":(wins/len(trades)*100 if trades else 0),"net":sum(r["pnl_per_share"] for r in trades)}
            st.success(f"Backtest complete: {len(rows)} eligible sessions evaluated.")
    except Exception as exc:
        st.error(f"Backtest failed: {exc}")

# Multi-stock universe and capital allocation planner.
st.divider()
st.header("🧺 Stock Universe & Fund Allocation")
st.caption("Browse the NSE cash-equity master and Nifty index constituents by sector/index, select multiple symbols, and prepare a paper allocation plan. Non-index NSE listings are shown as Unclassified when no index industry label is available. This planner does not place orders or automatically subscribe the live feed to every selected stock.")
with st.spinner("Loading NSE index constituents and sector classifications…"):
    universe, universe_errors = load_nse_universe()
if universe.empty:
    st.error("Could not download the Nifty Indices constituent files. Check the app's internet access and retry.")
    if universe_errors:
        with st.expander("Data-source diagnostics"):
            st.write(universe_errors[:12])
else:
    search_text = st.text_input("Search company / symbol", placeholder="e.g. RELIANCE, HDFC, Tata", key="portfolio_tree_search")
    filtered = universe.copy()
    if search_text.strip():
        q = search_text.strip().lower()
        filtered = filtered[filtered["Symbol"].str.lower().str.contains(q, na=False) | filtered["Company"].str.lower().str.contains(q, na=False)]

    st.write(f"**{len(filtered):,} stocks** in current search · **{len(universe):,} unique NSE equities / index constituents** loaded")
    if "portfolio_selected_symbols" not in st.session_state:
        st.session_state.portfolio_selected_symbols = []
    selected_symbols = set(st.session_state.portfolio_selected_symbols)

    # Build independent index and sector trees. The same symbol may appear in
    # both trees; selection remains unique by symbol for allocation purposes.
    index_groups = {}
    sector_groups = {}
    for row in filtered.itertuples():
        memberships = [x.strip() for x in str(row.Indices).split(",") if x.strip()]
        if not memberships:
            memberships = ["Unclassified NSE Equities"]
        for index_name in memberships:
            index_groups.setdefault(index_name, []).append(row)
        sector_groups.setdefault(str(row.Sector or "Unclassified"), []).append(row)

    # Canonical selection is the symbol set. Epoch-based keys refresh the visible
    # checkboxes after parent/global actions, preventing stale Streamlit widget state.
    if "portfolio_widget_epoch" not in st.session_state:
        st.session_state.portfolio_widget_epoch = 0
    epoch = int(st.session_state.portfolio_widget_epoch)
    selected_symbols = set(st.session_state.portfolio_selected_symbols)
    all_filtered_symbols = sorted({str(r.Symbol) for rows in index_groups.values() for r in rows})

    control_cols = st.columns(2)
    if control_cols[0].button("☑ Select all filtered stocks", use_container_width=True, key=f"portfolio_select_all_filtered_{epoch}"):
        st.session_state.portfolio_selected_symbols = sorted(selected_symbols.union(all_filtered_symbols))
        _bump_portfolio_widget_epoch()
        st.rerun()
    if control_cols[1].button("Clear all selections", use_container_width=True, key=f"portfolio_clear_all_filtered_{epoch}"):
        st.session_state.portfolio_selected_symbols = []
        _bump_portfolio_widget_epoch()
        st.rerun()

    with st.container(border=True):
        st.markdown("**Stock selection tree**")
        st.caption("Index and sector lists are independent. Expanding an index shows its individual stocks directly; the same stock can also appear under its sector.")
        st.markdown("#### 📊 Index-wise stock list")
        for index_name in sorted(index_groups):
            rows = sorted(index_groups[index_name], key=lambda r: r.Symbol)
            symbols = sorted({str(r.Symbol) for r in rows})
            key_base = "portfolio_index_" + "".join(ch if ch.isalnum() else "_" for ch in index_name)
            parent_key = f"{key_base}_{epoch}"
            with st.expander(f"📁 {index_name} ({len(symbols)} stocks)", expanded=bool(search_text.strip())):
                index_all = bool(symbols) and all(sym in selected_symbols for sym in symbols)
                action_cols = st.columns([1, 1, 2])
                if action_cols[0].button("Select index", key=f"{key_base}_select_{epoch}", use_container_width=True):
                    st.session_state.portfolio_selected_symbols = sorted(selected_symbols.union(symbols))
                    _bump_portfolio_widget_epoch()
                    st.rerun()
                if action_cols[1].button("Clear index", key=f"{key_base}_clear_{epoch}", use_container_width=True):
                    st.session_state.portfolio_selected_symbols = sorted(selected_symbols.difference(symbols))
                    _bump_portfolio_widget_epoch()
                    st.rerun()
                action_cols[2].caption(f"{sum(sym in selected_symbols for sym in symbols)} / {len(symbols)} selected")
                cols = st.columns(2)
                for i, row in enumerate(rows):
                    symbol = str(row.Symbol)
                    stock_key = f"{key_base}_stock_{symbol}_{epoch}"
                    cols[i % 2].checkbox(
                        f"{symbol} — {row.Company}",
                        value=(symbol in selected_symbols),
                        key=stock_key,
                        on_change=_apply_stock_selection,
                        args=(symbol, stock_key),
                    )

        st.markdown("#### 🏭 Sector-wise stock list")
        for sector_name in sorted(sector_groups):
            rows = sorted(sector_groups[sector_name], key=lambda r: r.Symbol)
            symbols = sorted({str(r.Symbol) for r in rows})
            key_base = "portfolio_sector_" + "".join(ch if ch.isalnum() else "_" for ch in sector_name)
            parent_key = f"{key_base}_{epoch}"
            with st.expander(f"📂 {sector_name} ({len(symbols)} stocks)", expanded=bool(search_text.strip())):
                sector_all = bool(symbols) and all(sym in selected_symbols for sym in symbols)
                action_cols = st.columns([1, 1, 2])
                if action_cols[0].button("Select sector", key=f"{key_base}_select_{epoch}", use_container_width=True):
                    st.session_state.portfolio_selected_symbols = sorted(selected_symbols.union(symbols))
                    _bump_portfolio_widget_epoch()
                    st.rerun()
                if action_cols[1].button("Clear sector", key=f"{key_base}_clear_{epoch}", use_container_width=True):
                    st.session_state.portfolio_selected_symbols = sorted(selected_symbols.difference(symbols))
                    _bump_portfolio_widget_epoch()
                    st.rerun()
                action_cols[2].caption(f"{sum(sym in selected_symbols for sym in symbols)} / {len(symbols)} selected")
                cols = st.columns(2)
                for i, row in enumerate(rows):
                    symbol = str(row.Symbol)
                    stock_key = f"{key_base}_stock_{symbol}_{epoch}"
                    cols[i % 2].checkbox(
                        f"{symbol} — {row.Company}",
                        value=(symbol in selected_symbols),
                        key=stock_key,
                        on_change=_apply_stock_selection,
                        args=(symbol, stock_key),
                    )

    p1, p2, p3 = st.columns([1, 1, 1])
    with p1:
        total_funds = st.number_input("Total funds to allocate (₹)", min_value=0.0, value=100000.0, step=5000.0, format="%.2f")
    with p2:
        allocation_mode = st.radio("Allocation method", ["Equal allocation", "Custom percentage"], horizontal=False)
    with p3:
        st.metric("Selected stocks", len(st.session_state.portfolio_selected_symbols))

    selected = universe[universe["Symbol"].isin(st.session_state.portfolio_selected_symbols)].copy()
    if selected.empty:
        st.info("Choose one or more stocks above to prepare an allocation plan.")
    else:
        n = len(selected)
        if allocation_mode == "Equal allocation":
            selected["Allocation %"] = 100.0 / n
        else:
            if "portfolio_custom_weights" not in st.session_state:
                st.session_state.portfolio_custom_weights = {}
            selected["Allocation %"] = [float(st.session_state.portfolio_custom_weights.get(sym, 100.0/n)) for sym in selected["Symbol"]]
            weights_editor = selected[["Symbol", "Company", "Sector", "Allocation %"]].copy()
            edited = st.data_editor(weights_editor, key="portfolio_weights_editor", hide_index=True, use_container_width=True,
                                    disabled=["Symbol", "Company", "Sector"],
                                    column_config={"Allocation %": st.column_config.NumberColumn("Allocation %", min_value=0.0, max_value=100.0, step=0.5, format="%.2f%%")})
            st.session_state.portfolio_custom_weights = dict(zip(edited["Symbol"], edited["Allocation %"].fillna(0).astype(float)))
            selected["Allocation %"] = selected["Symbol"].map(st.session_state.portfolio_custom_weights).fillna(0.0)
        weight_total = float(selected["Allocation %"].sum())
        selected["Allocated Funds (₹)"] = selected["Allocation %"] * total_funds / 100.0
        selected["Unallocated / Overallocated (₹)"] = 0.0
        if allocation_mode == "Custom percentage":
            st.caption(f"Custom weights total: {weight_total:.2f}%")
        if weight_total > 100.0001:
            st.error(f"Allocation exceeds 100% by {weight_total-100:.2f}%. Reduce the weights before using this plan.")
        else:
            remaining = max(0.0, total_funds - float(selected["Allocated Funds (₹)"].sum()))
            st.success(f"Allocated: ₹{selected['Allocated Funds (₹)'].sum():,.2f} · Remaining: ₹{remaining:,.2f}")
        allocation_view = selected[["Symbol", "Company", "Sector", "Indices", "Allocation %", "Allocated Funds (₹)"]].copy()
        st.dataframe(allocation_view, use_container_width=True, hide_index=True)
        csv_out = allocation_view.to_csv(index=False).encode("utf-8-sig")
        st.download_button("⬇ Download allocation plan CSV", data=csv_out, file_name="ImpulseX_stock_fund_allocation.csv", mime="text/csv")
        st.caption("Allocation is a planning amount only. Share quantities, brokerage, taxes, liquidity checks and live prices are not included in this version.")
    if universe_errors:
        with st.expander(f"Index data warnings ({len(universe_errors)})"):
            st.write(universe_errors)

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
                if e.target is not None:
                    fig.add_hline(y=e.target,line_dash="dash",line_color="#35c78a",annotation_text="3R+ S/R Target")
            for level in e.support_levels[-5:]:
                fig.add_hline(y=level,line_dash="dot",line_color="#35a7a0",opacity=0.35,annotation_text="Historical support")
            for level in e.resistance_levels[-5:]:
                fig.add_hline(y=level,line_dash="dot",line_color="#d99b43",opacity=0.35,annotation_text="Historical resistance")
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
        st.write("**Historical S/R target:**", f"₹{e.target:.2f}" if e.target is not None else "—")
        st.write("**Risk : Reward:**", f"1 : {e.reward_risk:.2f}" if e.reward_risk is not None else "—")
        st.write("**Exit:**", f"₹{e.exit_price:.2f}" if e.exit_price is not None else "Open / —")
        st.write("**Reason:**", e.reason)
        st.caption(f"Daily history levels loaded: {len(e.support_levels)} supports · {len(e.resistance_levels)} resistances")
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
