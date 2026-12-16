import json, requests, ta, pytz, time
import pandas as pd
import yfinance as yf
from datetime import datetime, timedelta
import settings, database

_CANDLES_CACHE = {"ts": 0, "dfs": {}}
_TRADER_STATE_FILE = "/tmp/trader_state.json"

def send_phone_push(title, message, priority="high"):
    try:
        s, d = chr(47), chr(46)
        url = "https:" + s + s + "ntfy" + d + "sh" + s + settings.NTFY_TOPIC
        requests.post(url, data=message.encode("utf-8"),
                      headers={"Title": title.encode("utf-8"), "Priority": priority}, timeout=5)
    except:
        pass

def _load_trader_state():
    try:
        with open(_TRADER_STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except:
        return {}

def _save_trader_state(st):
    try:
        with open(_TRADER_STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False, indent=2)
    except:
        pass

def _bybit_ratio(symbol):
    try:
        s, d = chr(47), chr(46)
        u = "https:" + s + s + "api" + d + "bybit" + d + "com" + s + "v5" + s + "market" + s + "account-ratio?category=linear&symbol=" + symbol + "&period=15m&limit=1"
        r = requests.get(u, timeout=6).json()
        lst = r.get("result", {}).get("list", [])
        if lst:
            return float(lst[0]["buyRatio"]) * 100, float(lst[0]["sellRatio"]) * 100
    except:
        pass
    return None, None

def _binance_ratio(symbol):
    try:
        s, d = chr(47), chr(46)
        base = "https:" + s + s + "fapi" + d + "binance" + d + "com"
        r = requests.get(base + "/futures/data/globalLongShortAccountRatio?symbol=" + symbol + "&period=15m&limit=1", timeout=5).json()
        if isinstance(r, list) and r:
            return float(r[0]["longAccount"]) * 100, float(r[0]["shortAccount"]) * 100
    except:
        pass
    return None, None

def get_trader_flow(asset_name, symbol, price, pip_size, now_uz, ema20_val):
    long_pct, short_pct = _bybit_ratio(symbol)
    source = "BYBIT"
    if long_pct is None:
        long_pct, short_pct = _binance_ratio(symbol)
        source = "BINANCE"
    if long_pct is None:
        source = "MOMENTUM"
        diff = (price - ema20_val) / max(0.01, ema20_val) * 100
        if diff > 0.15: long_pct, short_pct = 60.0, 40.0
        elif diff < -0.15: long_pct, short_pct = 40.0, 60.0
        else: long_pct, short_pct = 50.0, 50.0

    if long_pct >= 55: direction = "BUY"
    elif short_pct >= 55: direction = "SELL"
    else: direction = "WAIT"

    state = _load_trader_state()
    key = asset_name
    prev = state.get(key, {})
    prev_dir = prev.get("dir", "WAIT")
    enter_hour = now_uz.strftime("%H:%M")
    exit_dt = now_uz + timedelta(minutes=30)
    exit_hour = exit_dt.strftime("%H:%M")
    entry = prev.get("entry", 0)
    status = "-"
    live_pips = 0

    if direction != "WAIT":
        if prev_dir != direction:
            entry = price
            state[key] = {"dir": direction, "entry": price, "entered": enter_hour}
            _save_trader_state(state)
            msg = f"KIRISH: {price}\nOqim: {round(long_pct,1)}% BUY / {round(short_pct,1)}% SELL\nManba: {source}\nChiqish: {exit_hour}"
            send_phone_push(f"🐋 TOP TREYDER: {asset_name} {direction}!", msg, "urgent")
        else:
            entry = prev.get("entry", price)
        status = f"KIRDI ({direction})"
        if entry and price:
            live_pips = round((price - entry) / pip_size, 1) if direction == "BUY" else round((entry - price) / pip_size, 1)
    else:
        if prev_dir != "WAIT":
            exit_pips = round((price - entry) / pip_size, 1) if prev_dir == "BUY" else round((entry - price) / pip_size, 1)
            state[key] = {"dir": "WAIT", "entry": 0, "entered": ""}
            _save_trader_state(state)
            send_phone_push(f"🐋 TOP TREYDER CHIQDI: {asset_name}", f"Chiqish: {price}\nNatija: {exit_pips} pips", "high")
        status = "KUZATUVDA"

    return {
        "trader_signal": direction, "trader_status": status,
        "trader_buy_pct": round(long_pct, 1), "trader_sell_pct": round(short_pct, 1),
        "trader_entry": round(entry, 2) if entry else price,
        "trader_pips": live_pips,
        "trader_enter_hour": enter_hour if direction != "WAIT" else prev.get("entered", "-"),
        "trader_exit_hour": exit_hour if direction != "WAIT" else "-",
        "trader_source": source
    }

def get_live_spot_candles(asset):
    live_price = None
    s, d = chr(47), chr(46)
    if asset == "GOLD":
        try:
            u1 = "https:" + s + s + "forex-data-feed" + d + "swissquote" + d + "com" + s + "public-quotes" + s + "bboquotes" + s + "instrument" + s + "XAU" + s + "USD"
            data = requests.get(u1, timeout=6).json()
            live_price = float(data[0]["spreadProfilePrices"][0]["bid"])
        except:
            pass
        symbol = "GC=F"
    else:
        try:
            u2 = "https:" + s + s + "api" + d + "binance" + d + "com" + s + "api" + s + "v3" + s + "ticker" + s + "price?symbol=BTCUSDT"
            live_price = float(requests.get(u2, timeout=5).json()["price"])
        except:
            pass
        symbol = "BTC-USD"

    now_ts = time.time()
    if _CANDLES_CACHE["dfs"].get(asset) and (now_ts - _CANDLES_CACHE["ts"] < 60):
        return _CANDLES_CACHE["dfs"][asset][0], _CANDLES_CACHE["dfs"][asset][1], _CANDLES_CACHE["dfs"][asset][2], live_price

    try:
        df_h1 = yf.download(symbol, period="15d", interval="1h", progress=False)
        df_m15 = yf.download(symbol, period="5d", interval="15m", progress=False)
        df_m5 = yf.download(symbol, period="2d", interval="5m", progress=False)
        for df in [df_h1, df_m15, df_m5]:
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(0)
            df["t"] = [int(ts.timestamp()) for ts in df.index]
        if df_h1.empty or df_m15.empty or df_m5.empty:
            if _CANDLES_CACHE["dfs"].get(asset):
                return _CANDLES_CACHE["dfs"][asset]
            return pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), live_price
        _CANDLES_CACHE["ts"] = now_ts
        _CANDLES_CACHE["dfs"][asset] = (df_h1, df_m15, df_m5, live_price)
        return df_h1, df_m15, df_m5, live_price
    except:
        if _CANDLES_CACHE["dfs"].get(asset):
            return _CANDLES_CACHE["dfs"][asset]
        return pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), live_price

def get_bank_session(now_uz):
    wd, hr = now_uz.weekday(), now_uz.hour
    if wd in [5, 6] or (wd == 4 and hr >= 23) or (wd == 0 and hr < 3):
        return "DAM OLISH", 0
    if 3 <= hr < 5: return "SIDNEY", 1
    if 5 <= hr < 12: return "TOKIO", 2
    if 12 <= hr < 13: return "FRANKFURT", 3
    if 13 <= hr < 17: return "LONDON", 4
    if 17 <= hr < 23: return "LONDON + NYU-YORK", 5
    return "NYU-YORK", 4

def detect_signal_tier(adx_val, atr_val):
    if adx_val >= 40 or atr_val >= 3.8: return 500, "500 PIPSLIK ULTRA SNAYPER"
    if adx_val >= 34 or atr_val >= 3.0: return 400, "400 PIPSLIK SUPER IMPULS"
    if adx_val >= 28 or atr_val >= 2.3: return 300, "300 PIPSLIK KUCHLI TREND"
    return 200, "200 PIPSLIK IMPULS"

def analyze_asset(asset, now_uz):
    """Bitta asset uchun to'liq tahlil"""
    if asset == "GOLD":
        symbol, pip_size, sl_pips, name = "GC=F", 0.1, settings.STOP_LOSS_PIPS_GOLD, "GOLD# (XAUUSD)"
    else:
        symbol, pip_size, sl_pips, name = "BTCUSDT", 1.0, settings.STOP_LOSS_PIPS_BTC, "BTCUSD# (Bitcoin)"

    df_h1, df_m15, df_m5, live_price = get_live_spot_candles(asset)
    if df_h1.empty or df_m15.empty or df_m5.empty:
        return None

    price = round(float(live_price), 2) if live_price else round(float(df_m5['Close'].iloc[-1]), 2)

    rsi_m5 = ta.momentum.rsi(df_m5['Close'], window=14).fillna(50).iloc[-1]
    macd_m5 = ta.trend.macd_diff(df_m5['Close']).fillna(0).iloc[-1]
    ema50 = ta.trend.ema_indicator(df_h1['Close'], window=50).fillna(price).iloc[-1]
    ema200 = ta.trend.ema_indicator(df_h1['Close'], window=200).fillna(price).iloc[-1]
    ema20_series = ta.trend.ema_indicator(df_m15['Close'], window=20).fillna(price)
    ema20_m15 = ema20_series.iloc[-1]
    adx = ta.trend.adx(df_m15['High'], df_m15['Low'], df_m15['Close'], window=14).fillna(20).iloc[-1]
    rsi_m15 = ta.momentum.rsi(df_m15['Close'], window=14).fillna(50).iloc[-1]
    macd_m15 = ta.trend.macd_diff(df_m15['Close']).fillna(0).iloc[-1]
    atr = ta.volatility.average_true_range(df_m15['High'], df_m15['Low'], df_m15['Close'], window=14).fillna(1.0).iloc[-1]

    trend_up = ema50 > ema200
    momentum_up = price > ema20_m15
    is_up = momentum_up if adx < 20 else (trend_up and momentum_up)

    c_open, c_close = float(df_m15['Open'].iloc[-1]), float(df_m15['Close'].iloc[-1])
    c_high, c_low = float(df_m15['High'].iloc[-1]), float(df_m15['Low'].iloc[-1])
    body = abs(c_close - c_open)

    rsi_ok = (is_up and 50 <= rsi_m15 <= 70) or (not is_up and 30 <= rsi_m15 <= 50)
    passed = sum([
        adx >= 23,
        (is_up and price > ema20_m15) or (not is_up and price < ema20_m15),
        body <= (atr * 2.5),
        (body / max(0.01, c_high - c_low)) >= 0.45,
        rsi_ok,
        (is_up and macd_m15 > 0 and macd_m5 > 0) or (not is_up and macd_m15 < 0 and macd_m5 < 0),
        (is_up and c_close > c_open) or (not is_up and c_close < c_open),
        (is_up and ema50 > ema200) or (not is_up and ema50 < ema200)
    ])

    target_pips, tier_title = detect_signal_tier(adx, atr)
    max_target = round(price + (target_pips * pip_size), 2) if is_up else round(price - (target_pips * pip_size), 2)
    exit_zone = round(price + ((target_pips - 30) * pip_size), 2) if is_up else round(price - ((target_pips - 30) * pip_size), 2)

    # Smart money flow
    trader = get_trader_flow(name, symbol, price, pip_size, now_uz, ema20_m15)

    # Active trade management
    active_trades = database.get_active_trades()
    active = active_trades.get(asset)
    session_name, session_power = get_bank_session(now_uz)
    min_in_candle = now_uz.minute % 15

    if active:
        entry, t_type, t_pips, target_tp = active["entry"], active["type"], active.get("target_pips", 200), active["tp1"]
        last_alert = active.get("last_alert", "")
        safe_exit = round(target_tp - (2.5 * pip_size), 2) if t_type == "BUY" else round(target_tp + (2.5 * pip_size), 2)

        if t_type == "BUY":
            pips_diff = round((price - entry) / pip_size, 1)
            dist = round((target_tp - price) / pip_size, 1)
            w10 = (rsi_m5 > 68 and macd_m5 < 0.3) or (0 < dist <= 60)
            w5 = (rsi_m5 > 73 and macd_m5 < 0) or (0 < dist <= 35) or (pips_diff >= 90 and 10 <= min_in_candle <= 14)
            c_now = price >= target_tp or price <= active["sl"] or rsi_m5 > 80
        else:
            pips_diff = round((entry - price) / pip_size, 1)
            dist = round((price - target_tp) / pip_size, 1)
            w10 = (rsi_m5 < 32 and macd_m5 > -0.3) or (0 < dist <= 60)
            w5 = (rsi_m5 < 27 and macd_m5 > 0) or (0 < dist <= 35) or (pips_diff >= 90 and 10 <= min_in_candle <= 14)
            c_now = price <= target_tp or price >= active["sl"] or rsi_m5 < 20

        pips_txt = f"+{pips_diff} pips FOYDA" if pips_diff >= 0 else f"{pips_diff} pips ZARAR"
        be_note = "ESLATMA: +100 pipsdan oshdi, SL ni kirish narxiga suring!" if pips_diff >= 100 else ""

        for flag, mode_name, title_msg, acc, prio in [
            (c_now, "CLOSE_NOW", f"🚨 {name} YOPILDI! {target_tp} GA YETDI!", 96, "urgent"),
            (w5, "WARN_5M", f"⚠️ {name} 5 DAQIQADAN KEYIN YOPILADI!", 94, "urgent"),
            (w10, "WARN_10M", f"⏳ {name} 10 DAQIQA QOLDI!", 91, "high")
        ]:
            if flag:
                rep = f"{title_msg}\nSIGNAL: {t_pips} PIPSLIK {t_type}\nNATIJA: {pips_txt}\nTP: {target_tp}\nSL: {active['sl']}\nKIRISH: {entry} -> HOZIR: {price}"
                if last_alert != mode_name:
                    send_phone_push(title_msg, rep, prio)
                    if mode_name == "CLOSE_NOW":
                        database.close_active_trade(asset)
                        return {"asset": asset, "name": name, "signal": "WAIT", "mode": "CLOSED", "tier": t_pips,
                                "accuracy": acc, "price": entry, "live_price": price, "live_pips": pips_diff,
                                "tp": target_tp, "sl": active["sl"], "tp_pips": t_pips, "sl_pips": round(abs(entry - active["sl"]) / pip_size, 1),
                                "pip_size": pip_size, "dec": 2, "session": session_name, "session_power": session_power,
                                "trader": trader, "report": rep, "menu_type": f"YOPILDI ({t_pips} PIPS)"}
                    active["last_alert"] = mode_name
                    database.save_active_trade(asset, active)
                return {"asset": asset, "name": name, "signal": t_type, "mode": mode_name, "tier": t_pips,
                        "accuracy": acc, "price": entry, "live_price": price, "live_pips": pips_diff,
                        "tp": target_tp, "sl": active["sl"], "tp_pips": t_pips, "sl_pips": round(abs(entry - active["sl"]) / pip_size, 1),
                        "pip_size": pip_size, "dec": 2, "session": session_name, "session_power": session_power,
                        "trader": trader, "report": rep, "menu_type": f"USHLAB TURILMOQDA ({t_pips} PIPS)"}

        return {"asset": asset, "name": name, "signal": t_type, "mode": "HOLD", "tier": t_pips, "accuracy": 90,
                "price": entry, "live_price": price, "live_pips": pips_diff, "tp": target_tp, "sl": active["sl"],
                "tp_pips": t_pips, "sl_pips": round(abs(entry - active["sl"]) / pip_size, 1),
                "pip_size": pip_size, "dec": 2, "session": session_name, "session_power": session_power,
                "trader": trader, "report": f"5 DAQIQALIK NAZORAT: {name}\n{pips_txt}\nTP: {target_tp}\n{be_note}",
                "menu_type": f"USHLAB TURILMOQDA ({t_pips} PIPS)"}

    # Yangi signal tekshirish
    acc_score = min(97, 84 + int(adx // 4))
    if passed >= 7 and 10 <= min_in_candle <= 12:
        sig = "BUY" if is_up else "SELL"
        rep = f"⏳ 5 DAQIQA OLDIN OGOHLANTIRISH!\n{name} — {sig} KELADI\nTP: {max_target} ({target_pips} pips)\nSL: {round(price - (sl_pips * pip_size), 2) if is_up else round(price + (sl_pips * pip_size), 2)}"
        send_phone_push(f"5 DAQIQA QOLDI: {name} {sig}", rep, "high")
        return {"asset": asset, "name": name, "signal": sig, "mode": "PRE_5M", "tier": target_pips, "accuracy": acc_score,
                "price": price, "live_price": price, "live_pips": 0, "tp": max_target,
                "sl": round(price - (sl_pips * pip_size), 2) if is_up else round(price + (sl_pips * pip_size), 2),
                "tp_pips": target_pips, "sl_pips": sl_pips, "pip_size": pip_size, "dec": 2,
                "session": session_name, "session_power": session_power, "trader": trader, "report": rep,
                "menu_type": f"5 DAQIQA OLDIN ({target_pips} PIPS)"}

    if passed == 8:
        sig = "BUY" if is_up else "SELL"
        sl = round(price - (sl_pips * pip_size), 2) if is_up else round(price + (sl_pips * pip_size), 2)
        tp = max_target
        trade_data = {"asset": asset, "type": sig, "entry": price, "sl": sl, "tp1": tp, "target_pips": target_pips, "last_alert": "NEW", "entered": now_uz.strftime("%H:%M")}
        database.save_active_trade(asset, trade_data)
        rep = f"🎯 YANGI SIGNAL: {name}\n{tier_title}\n{sig}\nKIRISH: {price}\nTP: {tp} ({target_pips} pips)\nSL: {sl}\nLOT: 0.1"
        send_phone_push(f"🔥 SNAYPER: {name} {sig}!", rep, "urgent")
        database.save_signal(name, sig, rep, pips=target_pips)
        return {"asset": asset, "name": name, "signal": sig, "mode": "NEW", "tier": target_pips, "accuracy": acc_score,
                "price": price, "live_price": price, "live_pips": 0, "tp": tp, "sl": sl,
                "tp_pips": target_pips, "sl_pips": sl_pips, "pip_size": pip_size, "dec": 2,
                "session": session_name, "session_power": session_power, "trader": trader, "report": rep,
                "menu_type": f"{tier_title} ({target_pips} PIPS)"}

    return {"asset": asset, "name": name, "signal": "WAIT", "mode": "WAIT", "tier": 0, "accuracy": 0,
            "price": price, "live_price": price, "live_pips": 0, "tp": 0, "sl": 0,
            "tp_pips": 0, "sl_pips": sl_pips, "pip_size": pip_size, "dec": 2,
            "session": session_name, "session_power": session_power, "trader": trader,
            "report": f"HOLAT: KUZATUVDA ({passed}/8)\n{name}: {price}\nTrend: {'BUY' if is_up else 'SELL'}\nADX: {round(adx,1)}",
            "menu_type": f"KUZATUVDA ({passed}/8)"}

def run_sniper_engine(balance=1000.0):
    now_uz = datetime.now(pytz.timezone(settings.TIMEZONE))
    if now_uz.weekday() in settings.MARKET_CLOSED_DAYS or (now_uz.weekday() == 4 and now_uz.hour >= 23) or (now_uz.weekday() == 0 and now_uz.hour < 3):
        return {"assets": [], "session": "DAM OLISH", "session_power": 0, "server_time": now_uz.strftime("%H:%M:%S")}

    gold = analyze_asset("GOLD", now_uz)
    btc = analyze_asset("BTC", now_uz)
    assets = [a for a in [gold, btc] if a]
    session_name, session_power = get_bank_session(now_uz)

    return {
        "assets": assets,
        "session": session_name,
        "session_power": session_power,
        "server_time": now_uz.strftime("%H:%M:%S")
        }
