from __future__ import annotations
import gzip, json, threading, time
from datetime import datetime
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo
import requests
import upstox_client

IST = ZoneInfo("Asia/Kolkata")
NSE_MASTER_URL = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"
API_ROOT = "https://api.upstox.com"

def now_ist():
    return datetime.now(IST)

def parse_ts(value):
    if isinstance(value, (int, float)):
        # Upstox LTT is epoch milliseconds.
        return datetime.fromtimestamp(value / 1000, IST)
    if isinstance(value, str):
        try:
            d = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return d.astimezone(IST) if d.tzinfo else d.replace(tzinfo=IST)
        except Exception:
            try:
                return datetime.fromtimestamp(float(value) / 1000, IST)
            except Exception:
                pass
    return now_ist()

def minute_key(dt):
    return dt.replace(second=0, microsecond=0)

class UpstoxData:
    def __init__(self, log):
        self.log = log
        self.instruments = {}
        self.streamer = None
        self.running = False
        self.tick_callback = None
        self.status_callback = None
        self.lock = threading.Lock()

    def load_master(self):
        cache = Path("NSE_instruments.json")
        try:
            if cache.exists() and time.time() - cache.stat().st_mtime < 86400:
                data = json.loads(cache.read_text(encoding="utf-8"))
            else:
                self.log("Downloading Upstox NSE instrument master…")
                r = requests.get(NSE_MASTER_URL, timeout=45)
                r.raise_for_status()
                raw = r.content
                try:
                    raw = gzip.decompress(raw)
                except OSError:
                    pass
                data = json.loads(raw.decode("utf-8"))
                cache.write_text(json.dumps(data), encoding="utf-8")
            if isinstance(data, dict):
                data = data.get("data", data.get("instruments", []))
            for item in data:
                if item.get("segment") == "NSE_EQ" and item.get("instrument_type") == "EQ":
                    sym = str(item.get("trading_symbol", "")).upper()
                    key = item.get("instrument_key")
                    if sym and key:
                        self.instruments[sym] = {"key": key, "name": item.get("name", sym)}
            self.log(f"Loaded {len(self.instruments):,} NSE equity instruments.")
            return True
        except Exception as e:
            self.log(f"Instrument master error: {e}")
            return False

    def resolve(self, symbol):
        symbol = symbol.strip().upper()
        if not self.instruments and not self.load_master():
            raise RuntimeError("Could not load Upstox NSE instrument master.")
        if symbol not in self.instruments:
            matches = [x for x in self.instruments if symbol in x]
            if len(matches) == 1:
                symbol = matches[0]
            elif matches:
                raise RuntimeError("Symbol not exact. Possible matches: " + ", ".join(matches[:12]))
            else:
                raise RuntimeError(f"{symbol} not found as an NSE cash equity in Upstox master.")
        return symbol, self.instruments[symbol]["key"]

    def historical_today(self, token, instrument_key):
        url = f"{API_ROOT}/v3/historical-candle/intraday/{quote(instrument_key, safe='')}/minutes/1"
        r = requests.get(url, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"}, timeout=20)
        r.raise_for_status()
        data = r.json()
        candles = data.get("data", {}).get("candles", [])
        out = []
        for row in candles:
            dt = parse_ts(row[0])
            out.append({"time": minute_key(dt), "o": float(row[1]), "h": float(row[2]),
                        "l": float(row[3]), "c": float(row[4]), "v": float(row[5] or 0)})
        out.sort(key=lambda x: x["time"])
        return out

    def historical_daily(self, token, instrument_key, from_date, to_date):
        """Fetch daily OHLC candles used to derive prior-session support/resistance."""
        url = (f"{API_ROOT}/v3/historical-candle/{quote(instrument_key, safe='')}"
               f"/days/1/{to_date}/{from_date}")
        r = requests.get(url, headers={"Authorization": f"Bearer {token}",
                                      "Accept": "application/json"}, timeout=30)
        r.raise_for_status()
        rows = r.json().get("data", {}).get("candles", [])
        candles = []
        for row in rows:
            dt = parse_ts(row[0])
            candles.append({"time": dt, "o": float(row[1]), "h": float(row[2]),
                            "l": float(row[3]), "c": float(row[4]), "v": float(row[5] or 0)})
        candles.sort(key=lambda x: x["time"])
        return candles

    def historical_range(self, token, instrument_key, from_date, to_date):
        url = (f"{API_ROOT}/v3/historical-candle/{quote(instrument_key, safe='')}"
               f"/minutes/1/{to_date}/{from_date}")
        r = requests.get(url, headers={"Authorization": f"Bearer {token}",
                                      "Accept": "application/json"}, timeout=60)
        r.raise_for_status()
        rows = r.json().get("data", {}).get("candles", [])
        candles = []
        for row in rows:
            dt = parse_ts(row[0])
            candles.append({"time": minute_key(dt), "o": float(row[1]), "h": float(row[2]),
                            "l": float(row[3]), "c": float(row[4]), "v": float(row[5] or 0)})
        candles.sort(key=lambda x: x["time"])
        return candles

    def connect(self, token, instrument_key, on_tick, on_status):
        self.disconnect()
        self.tick_callback, self.status_callback = on_tick, on_status
        try:
            cfg = upstox_client.Configuration()
            cfg.access_token = token
            api = upstox_client.ApiClient(cfg)
            self.streamer = upstox_client.MarketDataStreamerV3(api, [instrument_key], "full")

            def opened():
                on_status("CONNECTED — live Upstox V3 feed")
                self.log("WebSocket connected; subscribed to " + instrument_key)

            def message(msg):
                try:
                    tick = self.extract_tick(msg, instrument_key)
                    if tick and self.tick_callback:
                        self.tick_callback(tick)
                except Exception as e:
                    self.log("Tick parse warning: " + str(e))

            def error(err):
                on_status("FEED ERROR: " + str(err))
                self.log("WebSocket error: " + str(err))

            def closed(*args):
                on_status("FEED CLOSED")
                self.log("WebSocket closed: " + str(args))

            self.streamer.on("open", opened)
            self.streamer.on("message", message)
            self.streamer.on("error", error)
            self.streamer.on("close", closed)
            try:
                self.streamer.auto_reconnect(True, 5, 20)
            except Exception:
                pass
            self.running = True
            threading.Thread(target=self.streamer.connect, daemon=True).start()
        except Exception:
            self.running = False
            raise

    def extract_tick(self, msg, key):
        if isinstance(msg, bytes):
            return None
        if isinstance(msg, str):
            msg = json.loads(msg)
        if not isinstance(msg, dict):
            return None
        feeds = msg.get("feeds", {})
        feed = feeds.get(key)
        if feed is None and len(feeds) == 1:
            feed = next(iter(feeds.values()))
        if not isinstance(feed, dict):
            return None
        def find(obj, name):
            if isinstance(obj, dict):
                if name in obj:
                    return obj[name]
                for v in obj.values():
                    got = find(v, name)
                    if got is not None:
                        return got
            elif isinstance(obj, list):
                for v in obj:
                    got = find(v, name)
                    if got is not None:
                        return got
            return None
        ltp = find(feed, "ltp")
        if ltp is None:
            return None
        ltt = find(feed, "ltt") or msg.get("currentTs") or int(time.time()*1000)
        volume = find(feed, "vtt") or find(feed, "volume") or 0
        return {"time": parse_ts(ltt), "price": float(ltp), "volume": float(volume or 0)}

    def disconnect(self):
        self.running = False
        if self.streamer:
            try:
                self.streamer.disconnect()
            except Exception:
                pass
            self.streamer = None

class ORBEngine:
    def __init__(self):
        self.candles = []
        self.or_high = None
        self.or_low = None
        self.entry = None
        self.stop = None
        self.target = None
        self.initial_risk = None
        self.reward_risk = None
        self.support_levels = []
        self.resistance_levels = []
        self.direction = None
        self.status = "WAITING FOR OPENING RANGE"
        self.reason = "Waiting for 09:15–09:29 candles."
        self.exit_price = None
        self.exit_time = None
        self.trade_log = []
        self.last_signal_bar = None

    def seed(self, candles):
        self.candles = list(candles)
        self.recalculate()

    def set_daily_levels(self, daily_candles):
        """Derive confirmed swing support/resistance from completed daily candles."""
        bars = sorted(daily_candles, key=lambda x: x["time"])[-90:]
        supports, resistances = [], []
        for i in range(2, len(bars) - 2):
            window = bars[i-2:i+3]
            bar = bars[i]
            if bar["h"] >= max(x["h"] for x in window):
                resistances.append(float(bar["h"]))
            if bar["l"] <= min(x["l"] for x in window):
                supports.append(float(bar["l"]))
        # Include the recent 20-session extremes as major reference levels.
        recent = bars[-20:]
        if recent:
            resistances.append(max(float(x["h"]) for x in recent))
            supports.append(min(float(x["l"]) for x in recent))
        self.resistance_levels = sorted(set(round(x, 2) for x in resistances))
        self.support_levels = sorted(set(round(x, 2) for x in supports))
        self.recalculate()


    def add_tick(self, tick):
        dt = tick["time"].astimezone(IST)
        if dt.time() < datetime.strptime("09:15", "%H:%M").time() or dt.time() > datetime.strptime("15:30", "%H:%M").time():
            return
        key = minute_key(dt)
        if not self.candles or key > self.candles[-1]["time"]:
            self.candles.append({"time": key, "o": tick["price"], "h": tick["price"],
                                 "l": tick["price"], "c": tick["price"], "v": tick.get("volume", 0)})
        elif key == self.candles[-1]["time"]:
            c = self.candles[-1]
            c["h"] = max(c["h"], tick["price"])
            c["l"] = min(c["l"], tick["price"])
            c["c"] = tick["price"]
            c["v"] = max(c["v"], tick.get("volume", 0))
        self.recalculate()

    def resample(self, n):
        out = []
        for i in range(0, len(self.candles), n):
            group = self.candles[i:i+n]
            if not group: continue
            out.append({"time": group[0]["time"], "o": group[0]["o"],
                        "h": max(x["h"] for x in group), "l": min(x["l"] for x in group),
                        "c": group[-1]["c"], "v": sum(x["v"] for x in group)})
        return out

    def trend(self, bars):
        if len(bars) < 3: return "WAIT"
        # Simple, explicit structure trend: last close vs prior swing and EMA-3 slope.
        closes = [x["c"] for x in bars]
        ema = closes[0]
        alpha = 2 / 4
        values = [ema]
        for x in closes[1:]:
            ema = alpha*x + (1-alpha)*ema
            values.append(ema)
        if closes[-1] > values[-1] and values[-1] > values[-2]: return "UP"
        if closes[-1] < values[-1] and values[-1] < values[-2]: return "DOWN"
        return "SIDEWAYS"

    def recalculate(self):
        self.or_high = self.or_low = None
        self.entry = self.stop = self.target = self.initial_risk = self.reward_risk = None
        self.direction = None
        self.exit_price = self.exit_time = None
        self.status = "WAITING FOR OPENING RANGE"
        self.reason = "Waiting for 15 completed opening-range candles."
        if not self.candles:
            return

        today = self.candles[-1]["time"].date()
        day = [c for c in self.candles
               if c["time"].date() == today and "09:15" <= c["time"].strftime("%H:%M") <= "15:30"]
        opening = [c for c in day if "09:15" <= c["time"].strftime("%H:%M") <= "09:29"]
        if len(opening) < 15:
            self.reason = f"Opening range forming: {len(opening)}/15 one-minute candles."
            return

        self.or_high = max(c["h"] for c in opening)
        self.or_low = min(c["l"] for c in opening)
        post = [c for c in day if c["time"].strftime("%H:%M") >= "09:30"]
        if not post:
            self.status = "ORB READY"
            self.reason = "Opening range fixed. Waiting for a confirmed breakout."
            return

        entry_index = None
        trend5 = trend15 = "WAIT"
        # Evaluate each candle using only data available up to that candle (no look-ahead).
        for idx, candle in enumerate(post):
            cutoff = candle["time"]
            available = [x for x in day if x["time"] <= cutoff]
            five = self.trend(self.resample_from(available, 5))
            fifteen = self.trend(self.resample_from(available, 15))
            trend5, trend15 = five, fifteen
            if candle["c"] > self.or_high and five == "UP" and fifteen == "UP":
                candidate_entry, candidate_stop = candle["c"], self.or_low
                risk = candidate_entry - candidate_stop
                targets = [x for x in self.resistance_levels if x > candidate_entry]
                candidate_target = min(targets) if targets else None
                rr = ((candidate_target - candidate_entry) / risk) if candidate_target is not None and risk > 0 else 0
                if rr >= 3.0:
                    self.entry, self.direction, self.stop = candidate_entry, "BUY", candidate_stop
                    self.target, self.reward_risk = candidate_target, rr
                    entry_index = idx
                    self.reason = f"ORB breakout + aligned trends; nearest historical resistance target gives {rr:.2f}:1 RR."
                    break
                self.reason = f"BUY skipped: nearest historical resistance offers only {rr:.2f}:1 RR (minimum 3:1)."
            if candle["c"] < self.or_low and five == "DOWN" and fifteen == "DOWN":
                candidate_entry, candidate_stop = candle["c"], self.or_high
                risk = candidate_stop - candidate_entry
                targets = [x for x in self.support_levels if x < candidate_entry]
                candidate_target = max(targets) if targets else None
                rr = ((candidate_entry - candidate_target) / risk) if candidate_target is not None and risk > 0 else 0
                if rr >= 3.0:
                    self.entry, self.direction, self.stop = candidate_entry, "SELL", candidate_stop
                    self.target, self.reward_risk = candidate_target, rr
                    entry_index = idx
                    self.reason = f"ORB breakdown + aligned trends; nearest historical support target gives {rr:.2f}:1 RR."
                    break
                self.reason = f"SELL skipped: nearest historical support offers only {rr:.2f}:1 RR (minimum 3:1)."

        if entry_index is None:
            self.status = "NO ENTRY"
            if self.reason.startswith(("BUY skipped:", "SELL skipped:")):
                self.reason += f" Latest 5m={trend5}, 15m={trend15}."
            else:
                self.reason = f"No aligned breakout. Latest 5m={trend5}, 15m={trend15}."
            return

        self.initial_risk = abs(self.entry - self.stop)
        self.status = "PAPER BUY" if self.direction == "BUY" else "PAPER SELL"
        # Check each subsequent candle against the stop that existed before that candle.
        # Any newly ratcheted stop applies from the next candle onward.
        for candle in post[entry_index + 1:]:
            if self.initial_risk <= 0:
                break
            if self.direction == "BUY":
                if candle["l"] <= self.stop:
                    self.exit_price, self.exit_time = self.stop, candle["time"]
                    self.status = "PAPER EXIT — SL"
                    break
                if self.target is not None and candle["h"] >= self.target:
                    self.exit_price, self.exit_time = self.target, candle["time"]
                    self.status = "PAPER EXIT — TARGET"
                    break
                achieved_r = (candle["h"] - self.entry) / self.initial_risk
                locked_r = int(achieved_r)
                if locked_r >= 1:
                    self.stop = max(self.stop, self.entry + (locked_r - 1) * self.initial_risk)
            else:
                if candle["h"] >= self.stop:
                    self.exit_price, self.exit_time = self.stop, candle["time"]
                    self.status = "PAPER EXIT — SL"
                    break
                if self.target is not None and candle["l"] <= self.target:
                    self.exit_price, self.exit_time = self.target, candle["time"]
                    self.status = "PAPER EXIT — TARGET"
                    break
                achieved_r = (self.entry - candle["l"]) / self.initial_risk
                locked_r = int(achieved_r)
                if locked_r >= 1:
                    self.stop = min(self.stop, self.entry - (locked_r - 1) * self.initial_risk)

    def resample_from(self, candles, n):
        out = []
        if not candles:
            return out
        # Align bars to the NSE session open (09:15), not midnight.
        groups = {}
        for candle in candles:
            minutes = candle["time"].hour * 60 + candle["time"].minute
            offset = minutes - (9 * 60 + 15)
            if offset < 0:
                continue
            bucket = offset // n
            groups.setdefault(bucket, []).append(candle)
        for _, group in sorted(groups.items()):
            out.append({"time": group[0]["time"], "o": group[0]["o"],
                        "h": max(x["h"] for x in group), "l": min(x["l"] for x in group),
                        "c": group[-1]["c"], "v": sum(x["v"] for x in group)})
        return out

    def live_pnl(self):
        if self.entry is None or not self.candles: return 0.0
        px = self.exit_price if self.exit_price is not None else self.candles[-1]["c"]
        return (px-self.entry) * (1 if self.direction == "BUY" else -1)
