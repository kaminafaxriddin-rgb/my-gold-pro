import os, io, time, json, threading, traceback
from datetime import datetime, timezone, timedelta
from flask import Flask, request, jsonify, send_file, Response
from gtts import gTTS
import requests, ta, pytz
import pandas as pd
import yfinance as yf

# ═══════════════════════════════════════════════════════════
#  SOZLAMALAR
# ═══════════════════════════════════════════════════════════
TIMEZONE = "Asia/Tashkent"
STOP_LOSS_PIPS_GOLD = 90
STOP_LOSS_PIPS_BTC = 500
RISK_PERCENT = 1.0
NTFY_TOPIC = "Faxriddin1992"
MARKET_CLOSED_DAYS = [5, 6]

# ═══════════════════════════════════════════════════════════
#  BAZA
# ═══════════════════════════════════════════════════════════
DB_FILE = "/tmp/stats.json"
ACTIVE_FILE = "/tmp/active_trades.json"
TRADER_STATE_FILE = "/tmp/trader_state.json"
file_lock = threading.Lock()

def get_active_trades():
    if not os.path.exists(ACTIVE_FILE):
        return {}
    try:
        with open(ACTIVE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except:
        return {}

def save_active_trade(asset, trade):
    with file_lock:
        trades = get_active_trades()
        trades[asset] = trade
        with open(ACTIVE_FILE, "w", encoding="utf-8") as f:
            json.dump(trades, f, ensure_ascii=False, indent=2)

def close_active_trade(asset):
    with file_lock:
        trades = get_active_trades()
        if asset in trades:
            del trades[asset]
            with open(ACTIVE_FILE, "w", encoding="utf-8") as f:
                json.dump(trades, f, ensure_ascii=False, indent=2)

def get_history():
    if not os.path.exists(DB_FILE):
        return []
    try:
        with open(DB_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except:
        return []

def get_stats():
    with file_lock:
        history = get_history()
    n = len(history)
    wins = sum(1 for r in history if r.get("pips", 0) > 0)
    losses = sum(1 for r in history if r.get("pips", 0) < 0)
    return {
        "total": n, "wins": wins, "losses": losses,
        "winrate": round(wins * 100.0 / n, 1) if n else 0.0,
        "total_pips": sum(r.get("pips", 0) for r in history),
        "last": history[:10]
    }

def save_signal(asset, signal_type, report, pips=0):
    if signal_type == "WAIT":
        return
    with file_lock:
        history = get_history()
        now = datetime.now().strftime("%Y-%m-%d %H:%M")
        if history and history[0].get("report") == report:
            return
        history.insert(0, {"time": now, "asset": asset, "type": signal_type, "report": report, "pips": int(pips)})
        with open(DB_FILE, "w", encoding="utf-8") as f:
            json.dump(history[:100], f, ensure_ascii=False, indent=2)

# ═══════════════════════════════════════════════════════════
#  STRATEGIYA
# ═══════════════════════════════════════════════════════════
_CANDLES_CACHE = {"ts": 0, "dfs": {}}

def send_phone_push(title, message, priority="high"):
    try:
        url = "https://ntfy.sh/" + NTFY_TOPIC
        requests.post(url, data=message.encode("utf-8"),
                      headers={"Title": title.encode("utf-8"), "Priority": priority}, timeout=5)
    except:
        pass

def _load_trader_state():
    try:
        with open(TRADER_STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except:
        return {}

def _save_trader_state(st):
    try:
        with open(TRADER_STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False, indent=2)
    except:
        pass

def _okx_funding(inst_id):
    try:
        u = "https://www.okx.com/api/v5/public/funding-rate?instId=" + inst_id
        r = requests.get(u, timeout=6).json()
        if r.get("code") == "0" and r.get("data"):
            return float(r["data"][0]["fundingRate"]) * 100
    except:
        pass
    return None

def _okx_open_interest(inst_id):
    try:
        u = "https://www.okx.com/api/v5/public/open-interest?instType=SWAP&instId=" + inst_id
        r = requests.get(u, timeout=6).json()
        if r.get("code") == "0" and r.get("data"):
            return float(r["data"][0]["oiUsd"]) / 1_000_000
    except:
        pass
    return None

def _okx_long_short(ccy):
    try:
        u = "https://www.okx.com/api/v5/rubik/stat/contracts/long-short-account-ratio?ccy=" + ccy + "&period=1H"
        r = requests.get(u, timeout=6).json()
        if r.get("code") == "0" and r.get("data"):
            last = r["data"][0]
            return float(last[1]) * 100, float(last[2]) * 100
    except:
        pass
    return None, None

def _bybit_ratio_proxy(symbol):
    try:
        target = "https://api.bybit.com/v5/market/account-ratio?category=linear&symbol=" + symbol + "&period=15m&limit=1"
        u = "https://api.allorigins.win/get?url=" + requests.utils.quote(target, safe="")
        r = requests.get(u, timeout=8).json()
        inner = json.loads(r.get("contents", "{}"))
        lst = inner.get("result", {}).get("list", [])
        if lst:
            return float(lst[0]["buyRatio"]) * 100, float(lst[0]["sellRatio"]) * 100
    except:
        pass
    return None, None

def get_world_trader_flow(asset_name, okx_inst, okx_ccy, bybit_sym, price, pip_size, now_uz, ema20_val):
    oi_mln = _okx_open_interest(okx_inst)
    funding = _okx_funding(okx_inst)
    long_pct, short_pct = _okx_long_short(okx_ccy)
    source = "OKX"
    if long_pct is None:
        long_pct, short_pct = _bybit_ratio_proxy(bybit_sym)
        source = "BYBIT"
    if long_pct is None:
        source = "MOMENTUM"
        diff = (price - ema20_val) / max(0.01, ema20_val) * 100
        if diff > 0.15: long_pct, short_pct = 60.0, 40.0
        elif diff < -0.15: long_pct, short_pct = 40.0, 60.0
        else: long_pct, short_pct = 50.0, 50.0

    whale_score = 0
    if long_pct >= 55: whale_score += 2
    elif long_pct >= 52: whale_score += 1
    if short_pct >= 55: whale_score -= 2
    elif short_pct >= 52: whale_score -= 1
    if funding is not None:
        if funding < -0.01: whale_score += 1
        elif funding > 0.05: whale_score -= 1

    if whale_score >= 2: direction = "BUY"
    elif whale_score <= -2: direction = "SELL"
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
            msg = f"KIRISH: {price}\nOqim: {round(long_pct,1)}% BUY / {round(short_pct,1)}% SELL\nOI: ${round(oi_mln,0)}M\nFunding: {round(funding,4) if funding else '-'}%\nManba: {source}\nChiqish: {exit_hour}"
            send_phone_push(f"🐋 WHALE: {asset_name} {direction}!", msg, "urgent")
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
            send_phone_push(f"🐋 WHALE CHIQDI: {asset_name}", f"Chiqish: {price}\nNatija: {exit_pips} pips", "high")
        status = "KUZATUVDA"

    return {
        "trader_signal": direction, "trader_status": status,
        "trader_buy_pct": round(long_pct, 1), "trader_sell_pct": round(short_pct, 1),
        "trader_entry": round(entry, 2) if entry else price,
        "trader_pips": live_pips,
        "trader_enter_hour": enter_hour if direction != "WAIT" else prev.get("entered", "-"),
        "trader_exit_hour": exit_hour if direction != "WAIT" else "-",
        "trader_source": source,
        "trader_oi_mln": round(oi_mln, 1) if oi_mln else 0,
        "trader_funding": round(funding, 4) if funding is not None else 0,
        "trader_whale_score": whale_score
    }

def get_live_spot_candles(asset):
    live_price = None
    if asset == "GOLD":
        try:
            u1 = "https://forex-data-feed.swissquote.com/public-quotes/bboquotes/instrument/XAU/USD"
            data = requests.get(u1, timeout=6).json()
            live_price = float(data[0]["spreadProfilePrices"][0]["bid"])
        except:
            pass
        symbol = "GC=F"
    else:
        try:
            u2 = "https://www.okx.com/api/v5/market/ticker?instId=BTC-USDT-SWAP"
            r = requests.get(u2, timeout=5).json()
            live_price = float(r["data"][0]["last"])
        except:
            try:
                u2b = "https://api.binance.com/api/v3/ticker/price?symbol=BTCUSDT"
                live_price = float(requests.get(u2b, timeout=5).json()["price"])
            except:
                pass
        symbol = "BTC-USD"

    now_ts = time.time()
    cached = _CANDLES_CACHE["dfs"].get(asset)
    if cached and (now_ts - _CANDLES_CACHE["ts"] < 60):
        return cached[0], cached[1], cached[2], live_price
    try:
        df_h1 = yf.download(symbol, period="15d", interval="1h", progress=False)
        df_m15 = yf.download(symbol, period="5d", interval="15m", progress=False)
        df_m5 = yf.download(symbol, period="2d", interval="5m", progress=False)
        for df in [df_h1, df_m15, df_m5]:
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(0)
            df["t"] = [int(ts.timestamp()) for ts in df.index]
        if df_h1.empty or df_m15.empty or df_m5.empty:
            if cached:
                return cached[0], cached[1], cached[2], live_price
            return pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), live_price
        _CANDLES_CACHE["ts"] = now_ts
        _CANDLES_CACHE["dfs"][asset] = (df_h1, df_m15, df_m5)
        return df_h1, df_m15, df_m5, live_price
    except:
        if cached:
            return cached[0], cached[1], cached[2], live_price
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

def get_next_signal_window(now_uz):
    mins = now_uz.minute
    if mins < 10:
        next_base = (mins // 15) * 15 + 10
    elif mins < 12:
        next_base = mins
    else:
        next_base = ((mins // 15) + 1) * 15 + 10
    if next_base >= 60:
        next_hour = (now_uz.hour + 1) % 24
        next_min = next_base - 60
    else:
        next_hour = now_uz.hour
        next_min = next_base
    target = now_uz.replace(hour=next_hour, minute=next_min, second=0, microsecond=0)
    if target <= now_uz:
        target += timedelta(minutes=15)
    wait_min = int((target - now_uz).total_seconds() // 60)
    return {
        "next_window": target.strftime("%H:%M"),
        "wait_minutes": wait_min,
        "in_window": (10 <= mins <= 12)
    }

def predict_signal_time(adx_val, session_name):
    if adx_val >= 23:
        return "HOZIR KUZATILMOQDA", "Signal oynasi :10-:12 da"
    if adx_val >= 18:
        return "YAQIN (15-30 min)", "ADX kuchaymoqda"
    if session_name in ["LONDON", "LONDON + NYU-YORK"]:
        return "KUNDUZI 13:00-23:00", "Kuchli sessiya — ADX tez ko'tariladi"
    return "KUTILMOQDA", "ADX past — bozor tinch"

def detect_signal_tier(adx_val, atr_val):
    if adx_val >= 40 or atr_val >= 3.8: return 500, "500 PIPSLIK ULTRA SNAYPER"
    if adx_val >= 34 or atr_val >= 3.0: return 400, "400 PIPSLIK SUPER IMPULS"
    if adx_val >= 28 or atr_val >= 2.3: return 300, "300 PIPSLIK KUCHLI TREND"
    return 200, "200 PIPSLIK IMPULS"

def analyze_asset(asset, now_uz):
    if asset == "GOLD":
        pip_size, sl_pips, name = 0.1, STOP_LOSS_PIPS_GOLD, "GOLD# (XAUUSD)"
        okx_inst, okx_ccy, bybit_sym = "PAXG-USDT-SWAP", "PAXG", "PAXGUSDT"
    else:
        pip_size, sl_pips, name = 1.0, STOP_LOSS_PIPS_BTC, "BTCUSD# (Bitcoin)"
        okx_inst, okx_ccy, bybit_sym = "BTC-USDT-SWAP", "BTC", "BTCUSDT"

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

    trader = get_world_trader_flow(name, okx_inst, okx_ccy, bybit_sym, price, pip_size, now_uz, ema20_m15)
    window = get_next_signal_window(now_uz)
    session_name, session_power = get_bank_session(now_uz)
    predict_txt, predict_hint = predict_signal_time(adx, session_name)

    active_trades = get_active_trades()
    active = active_trades.get(asset)
    min_in_candle = now_uz.minute % 15

    if active:
        entry, t_type, t_pips, target_tp = active["entry"], active["type"], active.get("target_pips", 200), active["tp1"]
        last_alert = active.get("last_alert", "")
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
                        close_active_trade(asset)
                        return {"asset": asset, "name": name, "signal": "WAIT", "mode": "CLOSED", "tier": t_pips,
                                "accuracy": acc, "price": entry, "live_price": price, "live_pips": pips_diff,
                                "tp": target_tp, "sl": active["sl"], "tp_pips": t_pips,
                                "sl_pips": round(abs(entry - active["sl"]) / pip_size, 1),
                                "pip_size": pip_size, "dec": 2, "session": session_name, "session_power": session_power,
                                "trader": trader, "window": window, "predict": predict_txt, "predict_hint": predict_hint,
                                "adx": round(adx, 1), "passed": passed, "report": rep, "menu_type": f"YOPILDI ({t_pips} PIPS)"}
                    active["last_alert"] = mode_name
                    save_active_trade(asset, active)
                return {"asset": asset, "name": name, "signal": t_type, "mode": mode_name, "tier": t_pips,
                        "accuracy": acc, "price": entry, "live_price": price, "live_pips": pips_diff,
                        "tp": target_tp, "sl": active["sl"], "tp_pips": t_pips,
                        "sl_pips": round(abs(entry - active["sl"]) / pip_size, 1),
                        "pip_size": pip_size, "dec": 2, "session": session_name, "session_power": session_power,
                        "trader": trader, "window": window, "predict": predict_txt, "predict_hint": predict_hint,
                        "adx": round(adx, 1), "passed": passed, "report": rep, "menu_type": f"USHLAB TURILMOQDA ({t_pips} PIPS)"}
        return {"asset": asset, "name": name, "signal": t_type, "mode": "HOLD", "tier": t_pips, "accuracy": 90,
                "price": entry, "live_price": price, "live_pips": pips_diff, "tp": target_tp, "sl": active["sl"],
                "tp_pips": t_pips, "sl_pips": round(abs(entry - active["sl"]) / pip_size, 1),
                "pip_size": pip_size, "dec": 2, "session": session_name, "session_power": session_power,
                "trader": trader, "window": window, "predict": predict_txt, "predict_hint": predict_hint,
                "adx": round(adx, 1), "passed": passed,
                "report": f"5 DAQIQALIK NAZORAT: {name}\n{pips_txt}\nTP: {target_tp}",
                "menu_type": f"USHLAB TURILMOQDA ({t_pips} PIPS)"}

    acc_score = min(97, 84 + int(adx // 4))
    if passed >= 7 and 10 <= min_in_candle <= 12:
        sig = "BUY" if is_up else "SELL"
        sl = round(price - (sl_pips * pip_size), 2) if is_up else round(price + (sl_pips * pip_size), 2)
        rep = f"⏳ 5 DAQIQA OLDIN OGOHLANTIRISH!\n{name} — {sig} KELADI\nTP: {max_target} ({target_pips} pips)\nSL: {sl}"
        send_phone_push(f"5 DAQIQA QOLDI: {name} {sig}", rep, "high")
        return {"asset": asset, "name": name, "signal": sig, "mode": "PRE_5M", "tier": target_pips, "accuracy": acc_score,
                "price": price, "live_price": price, "live_pips": 0, "tp": max_target, "sl": sl,
                "tp_pips": target_pips, "sl_pips": sl_pips, "pip_size": pip_size, "dec": 2,
                "session": session_name, "session_power": session_power, "trader": trader, "window": window,
                "predict": predict_txt, "predict_hint": predict_hint, "adx": round(adx, 1), "passed": passed,
                "report": rep, "menu_type": f"5 DAQIQA OLDIN ({target_pips} PIPS)"}

    if passed == 8:
        sig = "BUY" if is_up else "SELL"
        sl = round(price - (sl_pips * pip_size), 2) if is_up else round(price + (sl_pips * pip_size), 2)
        tp = max_target
        trade_data = {"asset": asset, "type": sig, "entry": price, "sl": sl, "tp1": tp,
                      "target_pips": target_pips, "last_alert": "NEW", "entered": now_uz.strftime("%H:%M")}
        save_active_trade(asset, trade_data)
        rep = f"🎯 YANGI SIGNAL: {name}\n{tier_title}\n{sig}\nKIRISH: {price}\nTP: {tp} ({target_pips} pips)\nSL: {sl}"
        send_phone_push(f"🔥 SNAYPER: {name} {sig}!", rep, "urgent")
        save_signal(name, sig, rep, pips=target_pips)
        return {"asset": asset, "name": name, "signal": sig, "mode": "NEW", "tier": target_pips, "accuracy": acc_score,
                "price": price, "live_price": price, "live_pips": 0, "tp": tp, "sl": sl,
                "tp_pips": target_pips, "sl_pips": sl_pips, "pip_size": pip_size, "dec": 2,
                "session": session_name, "session_power": session_power, "trader": trader, "window": window,
                "predict": predict_txt, "predict_hint": predict_hint, "adx": round(adx, 1), "passed": passed,
                "report": rep, "menu_type": f"{tier_title} ({target_pips} PIPS)"}

    return {"asset": asset, "name": name, "signal": "WAIT", "mode": "WAIT", "tier": 0, "accuracy": 0,
            "price": price, "live_price": price, "live_pips": 0, "tp": 0, "sl": 0,
            "tp_pips": 0, "sl_pips": sl_pips, "pip_size": pip_size, "dec": 2,
            "session": session_name, "session_power": session_power, "trader": trader, "window": window,
            "predict": predict_txt, "predict_hint": predict_hint, "adx": round(adx, 1), "passed": passed,
            "report": f"HOLAT: KUZATUVDA ({passed}/8)\n{name}: {price}\nTrend: {'BUY' if is_up else 'SELL'}\nADX: {round(adx,1)}",
            "menu_type": f"KUZATUVDA ({passed}/8)"}

def run_sniper_engine(balance=1000.0):
    now_uz = datetime.now(pytz.timezone(TIMEZONE))
    if now_uz.weekday() in MARKET_CLOSED_DAYS or (now_uz.weekday() == 4 and now_uz.hour >= 23) or (now_uz.weekday() == 0 and now_uz.hour < 3):
        return {"assets": [], "session": "DAM OLISH", "session_power": 0,
                "server_time": now_uz.strftime("%H:%M:%S")}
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

# ═══════════════════════════════════════════════════════════
#  HTML SAHIFA (ichida)
# ═══════════════════════════════════════════════════════════
HTML_PAGE = """<!DOCTYPE html>
<html lang="uz">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
<title>SNAYPER V9 PRO — GOLD & BTC</title>
<style>
  :root {
    --bg: #0a0e17; --card: #131a27; --card2: #1a2332; --border: #2a3548;
    --gold: #f5b942; --green: #00d27a; --red: #ff4757; --blue: #3b82f6; --purple: #a855f7;
    --text: #e2e8f0; --muted: #94a3b8;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
  body { background: var(--bg); color: var(--text); padding: 10px; padding-bottom: 40px; }
  .header { display: flex; justify-content: space-between; align-items: center; background: linear-gradient(135deg, #1a2332, #0f1623); border: 1px solid var(--gold); border-radius: 12px; padding: 12px; margin-bottom: 10px; }
  .title { color: var(--gold); font-weight: 900; font-size: 16px; letter-spacing: 0.5px; }
  .title small { display: block; color: var(--muted); font-size: 10px; font-weight: 600; margin-top: 2px; }
  .voice-btn { background: #261a20; border: 1px solid var(--red); color: #fff; padding: 7px 11px; border-radius: 8px; font-size: 11px; font-weight: 700; cursor: pointer; margin-left: 5px; }
  .voice-btn.on { background: #102a20; border-color: var(--green); color: var(--green); }
  .info-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; margin-bottom: 10px; }
  .info-card { background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 10px; text-align: center; }
  .info-lbl { font-size: 9px; color: var(--muted); font-weight: 700; text-transform: uppercase; margin-bottom: 4px; letter-spacing: 0.5px; }
  .info-val { font-size: 13px; font-weight: 800; color: #fff; }
  .info-val.green { color: var(--green); }
  .info-val.gold { color: var(--gold); }
  .session-bar { background: linear-gradient(90deg, #1a2332, #0f1623); border: 1px solid var(--border); border-radius: 10px; padding: 10px; margin-bottom: 10px; display: flex; justify-content: space-between; align-items: center; }
  .session-name { font-size: 13px; font-weight: 800; color: var(--gold); }
  .session-dots { display: flex; gap: 3px; }
  .session-dot { width: 8px; height: 8px; border-radius: 50%; background: var(--border); }
  .session-dot.active { background: var(--green); box-shadow: 0 0 8px var(--green); }
  .window-banner { background: linear-gradient(135deg, #1a1f3a, #0f1623); border: 1.5px solid var(--purple); border-radius: 12px; padding: 12px; margin-bottom: 10px; text-align: center; }
  .window-title { font-size: 10px; color: var(--muted); font-weight: 700; text-transform: uppercase; letter-spacing: 1px; margin-bottom: 6px; }
  .window-time { font-size: 22px; font-weight: 900; color: var(--purple); }
  .window-sub { font-size: 11px; color: var(--muted); margin-top: 4px; }
  .window-bar { height: 4px; background: var(--border); border-radius: 2px; margin-top: 8px; overflow: hidden; }
  .window-fill { height: 100%; background: linear-gradient(90deg, var(--purple), var(--gold)); border-radius: 2px; transition: width 1s linear; }
  .asset-card { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 12px; margin-bottom: 10px; }
  .asset-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; }
  .asset-name { font-size: 14px; font-weight: 800; color: #fff; }
  .asset-badge { padding: 4px 8px; border-radius: 6px; font-size: 10px; font-weight: 800; }
  .badge-buy { background: rgba(0,210,122,0.2); color: var(--green); border: 1px solid var(--green); }
  .badge-sell { background: rgba(255,71,87,0.2); color: var(--red); border: 1px solid var(--red); }
  .badge-wait { background: rgba(148,163,184,0.15); color: var(--muted); border: 1px solid var(--border); }
  .badge-new { background: rgba(245,185,66,0.2); color: var(--gold); border: 1px solid var(--gold); animation: pulse 2s infinite; }
  @keyframes pulse { 0%,100% { opacity: 1; } 50% { opacity: 0.6; } }
  .price-row { display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 6px; margin-bottom: 8px; }
  .price-box { background: var(--card2); border: 1px solid var(--border); border-radius: 8px; padding: 8px; text-align: center; }
  .price-lbl { font-size: 9px; color: var(--muted); font-weight: 700; margin-bottom: 3px; }
  .price-val { font-size: 12px; font-weight: 800; }
  .price-val.green { color: var(--green); }
  .price-val.red { color: var(--red); }
  .price-val.gold { color: var(--gold); }
  .pips-row { display: flex; gap: 6px; margin-bottom: 8px; }
  .pips-chip { flex: 1; background: var(--card2); border: 1px solid var(--border); color: var(--muted); padding: 6px; border-radius: 7px; font-size: 10px; font-weight: 700; text-align: center; }
  .trader-bar { background: var(--card2); border: 1px solid var(--border); border-radius: 8px; padding: 8px; margin-bottom: 8px; }
  .trader-title { font-size: 10px; color: var(--muted); font-weight: 700; margin-bottom: 5px; }
  .trader-row { display: flex; justify-content: space-between; align-items: center; }
  .trader-pct { font-size: 12px; font-weight: 800; }
  .trader-bar-bg { flex: 1; height: 6px; background: var(--border); border-radius: 3px; margin: 0 8px; overflow: hidden; }
  .trader-bar-fill { height: 100%; background: linear-gradient(90deg, var(--green), var(--gold)); border-radius: 3px; }
  .predict-box { background: linear-gradient(135deg, #1a1f3a, #0f1623); border: 1px solid var(--purple); border-radius: 8px; padding: 8px; margin-bottom: 8px; }
  .predict-label { font-size: 9px; color: var(--muted); font-weight: 700; }
  .predict-value { font-size: 12px; color: var(--purple); font-weight: 800; margin-top: 2px; }
  .predict-hint { font-size: 10px; color: var(--muted); margin-top: 2px; }
  .timer-row { display: flex; justify-content: space-between; align-items: center; background: var(--card2); border: 1px solid var(--border); border-radius: 8px; padding: 8px; font-size: 11px; }
  .timer-label { color: var(--muted); font-weight: 600; }
  .timer-value { color: #fff; font-weight: 800; }
  .report-box { background: #0f131a; border: 1px solid var(--gold); border-radius: 8px; padding: 10px; font-size: 11px; line-height: 1.5; white-space: pre-line; color: var(--text); margin-top: 8px; max-height: 200px; overflow-y: auto; }
  .section-title { font-size: 12px; font-weight: 800; color: var(--gold); margin: 12px 0 8px 0; display: flex; justify-content: space-between; align-items: center; }
  .section-title .live { font-size: 9px; color: var(--green); font-weight: 700; }
  .history-item { background: var(--card2); border-left: 3px solid var(--green); border-radius: 8px; padding: 10px; margin-bottom: 6px; }
  .history-item.sell { border-left-color: var(--red); }
  .history-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 4px; }
  .history-asset { font-size: 12px; font-weight: 800; color: #fff; }
  .history-time { font-size: 10px; color: var(--muted); }
  .history-details { font-size: 11px; color: var(--muted); white-space: pre-line; }
  .stats-grid { display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 6px; margin-bottom: 10px; }
  .stat-box { background: var(--card); border: 1px solid var(--border); border-radius: 8px; padding: 8px; text-align: center; }
  .stat-val { font-size: 16px; font-weight: 900; color: var(--gold); }
  .stat-lbl { font-size: 9px; color: var(--muted); font-weight: 700; margin-top: 2px; }
  .tv-section { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 10px; margin-top: 10px; }
  .tv-tabs { display: flex; gap: 6px; margin-bottom: 8px; }
  .tv-btn { flex: 1; background: var(--card2); border: 1px solid var(--border); color: var(--muted); padding: 8px; border-radius: 8px; font-size: 11px; font-weight: 800; cursor: pointer; }
  .tv-btn.active { border-color: var(--gold); color: var(--gold); background: #231f16; }
  .empty-state { text-align: center; color: var(--muted); font-size: 12px; padding: 20px; }
  .alert-banner { background: linear-gradient(135deg, #102a20, #1a2332); border: 1.5px solid var(--green); border-radius: 10px; padding: 10px; margin-bottom: 10px; animation: pulse 2s infinite; }
  .alert-banner.sell { background: linear-gradient(135deg, #2a151b, #1a2332); border-color: var(--red); }
  .alert-title { font-size: 13px; font-weight: 800; color: #fff; margin-bottom: 4px; }
  .alert-details { font-size: 11px; color: var(--muted); }
</style>
</head>
<body>

<div class="header">
  <div class="title">SNAYPER V9 PRO<small>GOLD & BTC — SMART MONEY</small></div>
  <div>
    <button id="notifyBtn" class="voice-btn" onclick="toggleNotify()">🔕</button>
    <button id="voiceBtn" class="voice-btn" onclick="toggleVoice()">🔇</button>
  </div>
</div>

<div class="session-bar">
  <div>
    <div class="info-lbl">BANK SESSIYASI</div>
    <div class="session-name" id="sessionName">Yuklanmoqda...</div>
  </div>
  <div class="session-dots">
    <div class="session-dot"></div><div class="session-dot"></div><div class="session-dot"></div>
    <div class="session-dot"></div><div class="session-dot"></div><div class="session-dot"></div>
  </div>
</div>

<div class="window-banner" id="windowBanner">
  <div class="window-title">⏰ KEYINGI SIGNAL OYNASI</div>
  <div class="window-time" id="windowTime">--:--</div>
  <div class="window-sub" id="windowSub">Yuklanmoqda...</div>
  <div class="window-bar"><div class="window-fill" id="windowFill" style="width:0%"></div></div>
</div>

<div class="info-grid">
  <div class="info-card">
    <div class="info-lbl">TOSHKENT VAQTI</div>
    <div class="info-val green" id="clockTxt">--:--:--</div>
  </div>
  <div class="info-card">
    <div class="info-lbl">FAOL SIGNALLAR</div>
    <div class="info-val gold" id="activeCount">0</div>
  </div>
</div>

<div class="stats-grid">
  <div class="stat-box">
    <div class="stat-val" id="statTotal">0</div>
    <div class="stat-lbl">JAMI</div>
  </div>
  <div class="stat-box">
    <div class="stat-val" id="statWinrate" style="color:var(--green)">0%</div>
    <div class="stat-lbl">WINRATE</div>
  </div>
  <div class="stat-box">
    <div class="stat-val" id="statPips" style="color:var(--green)">0</div>
    <div class="stat-lbl">TOTAL PIPS</div>
  </div>
</div>

<div id="alertContainer"></div>
<div id="assetsContainer"></div>

<div class="section-title">📜 TARIX <span class="live" id="historyCount">0 ta bitim</span></div>
<div id="historyContainer"></div>

<div class="tv-section">
  <div class="section-title" style="margin:0 0 8px 0">🕯️ TRADINGVIEW <span class="live">● JONLI</span></div>
  <div class="tv-tabs">
    <button class="tv-btn active" onclick="switchTV('OANDA:XAUUSD', this)">🥇 GOLD</button>
    <button class="tv-btn" onclick="switchTV('COINBASE:BTCUSD', this)">₿ BTC</button>
  </div>
  <div id="tvContainer" style="height:320px; border-radius:8px; overflow:hidden; border:1px solid var(--border);"></div>
</div>

<script>
var allAssets = [];
var stats = {};
var voiceOn = false;
var notifyOn = false;
var windowData = null;
var historyList = [];
try { historyList = JSON.parse(localStorage.getItem("sniper_hist_v9") || "[]"); } catch(e) {}

function toggleVoice() {
  voiceOn = !voiceOn;
  var btn = document.getElementById("voiceBtn");
  btn.textContent = voiceOn ? "🔊" : "🔇";
  btn.classList.toggle("on", voiceOn);
}

function toggleNotify() {
  notifyOn = !notifyOn;
  var btn = document.getElementById("notifyBtn");
  btn.textContent = notifyOn ? "🔔" : "🔕";
  btn.classList.toggle("on", notifyOn);
  if (notifyOn && "Notification" in window && Notification.permission === "default") {
    Notification.requestPermission();
  }
  if (notifyOn) {
    alert("🔔 Bildirishnoma yoqildi!\\n\\n⚠️ MUHIM: Ilova yopiq bo'lsa ham xabar kelishi uchun ntfy ilovasini o'rnating:\\n1. Play Store → ntfy\\n2. Topic: Faxriddin1992\\n3. Subscribe");
  }
}

function switchTV(sym, el) {
  var btns = document.querySelectorAll(".tv-btn");
  for (var i = 0; i < btns.length; i++) btns[i].classList.remove("active");
  if (el) el.classList.add("active");
  var box = document.getElementById("tvContainer");
  var tvUrl = "https://s.tradingview.com/widgetembed/?symbol=" + encodeURIComponent(sym) + "&interval=15&theme=dark&style=1&timezone=Asia%2FTashkent&hide_top_toolbar=0&save_image=0";
  box.innerHTML = '<iframe src="' + tvUrl + '" style="width:100%; height:100%; border:none;"></iframe>';
}

function renderSession(session, power) {
  document.getElementById("sessionName").textContent = session;
  var dots = document.querySelectorAll(".session-dot");
  for (var i = 0; i < dots.length; i++) {
    dots[i].classList.toggle("active", i <= power);
  }
}

function renderStats() {
  document.getElementById("statTotal").textContent = stats.total || 0;
  document.getElementById("statWinrate").textContent = (stats.winrate || 0) + "%";
  document.getElementById("statPips").textContent = (stats.total_pips || 0);
}

function renderWindow() {
  if (!windowData) return;
  var banner = document.getElementById("windowBanner");
  var timeEl = document.getElementById("windowTime");
  var subEl = document.getElementById("windowSub");
  var fillEl = document.getElementById("windowFill");

  if (windowData.in_window) {
    banner.style.borderColor = "var(--green)";
    timeEl.textContent = "🔥 HOZIR OYNADA!";
    timeEl.style.color = "var(--green)";
    subEl.textContent = "Signal tekshirilmoqda... 8/8 filtr kuzatilmoqda";
    fillEl.style.width = "100%";
    fillEl.style.background = "var(--green)";
  } else {
    banner.style.borderColor = "var(--purple)";
    timeEl.textContent = windowData.next_window;
    timeEl.style.color = "var(--purple)";
    subEl.textContent = "Keyingi signal oynasiga " + windowData.wait_minutes + " daqiqa qoldi";
    var pct = Math.max(5, Math.min(95, (15 - windowData.wait_minutes) / 15 * 100));
    fillEl.style.width = pct + "%";
    fillEl.style.background = "linear-gradient(90deg, var(--purple), var(--gold))";
  }
}

function renderAssets() {
  var container = document.getElementById("assetsContainer");
  var alertContainer = document.getElementById("alertContainer");
  container.innerHTML = "";
  alertContainer.innerHTML = "";
  var activeCount = 0;

  for (var i = 0; i < allAssets.length; i++) {
    var a = allAssets[i];
    if (a.signal !== "WAIT" && a.mode !== "CLOSED") activeCount++;

    var badgeClass = "badge-wait";
    var badgeText = "KUZATUVDA";
    if (a.mode === "NEW") { badgeClass = "badge-new"; badgeText = "🔥 YANGI SIGNAL"; }
    else if (a.signal === "BUY") { badgeClass = "badge-buy"; badgeText = "BUY"; }
    else if (a.signal === "SELL") { badgeClass = "badge-sell"; badgeText = "SELL"; }
    else if (a.mode === "HOLD" || a.mode === "WARN_5M" || a.mode === "WARN_10M") { badgeClass = a.signal === "BUY" ? "badge-buy" : "badge-sell"; badgeText = a.mode; }
    else if (a.mode === "CLOSE_NOW") { badgeClass = "badge-sell"; badgeText = "YOPILDI"; }

    var pipsColor = (a.live_pips || 0) >= 0 ? "green" : "red";
    var pipsSign = (a.live_pips || 0) > 0 ? "+" : "";

    var html = '<div class="asset-card">';
    html += '<div class="asset-header"><div class="asset-name">' + a.name + '</div><div class="asset-badge ' + badgeClass + '">' + badgeText + '</div></div>';

    html += '<div class="price-row">';
    html += '<div class="price-box"><div class="price-lbl">KIRISH</div><div class="price-val gold">' + a.price + '</div></div>';
    html += '<div class="price-box"><div class="price-lbl">TP</div><div class="price-val green">' + a.tp + '</div></div>';
    html += '<div class="price-box"><div class="price-lbl">SL</div><div class="price-val red">' + a.sl + '</div></div>';
    html += '</div>';

    html += '<div class="pips-row">';
    html += '<div class="pips-chip">Filtr: <b style="color:var(--gold)">' + (a.passed || 0) + '/8</b></div>';
    html += '<div class="pips-chip">ADX: <b style="color:' + (a.adx >= 23 ? 'var(--green)' : 'var(--red)') + '">' + (a.adx || 0) + '</b></div>';
    html += '<div class="pips-chip">Jonli: <b style="color:var(--' + pipsColor + ')">' + pipsSign + (a.live_pips || 0) + 'p</b></div>';
    html += '</div>';

    if (a.trader && a.trader.trader_buy_pct) {
      var tr = a.trader;
      var oiTxt = tr.trader_oi_mln > 0 ? '$' + Math.round(tr.trader_oi_mln) + 'M' : '-';
      var fundTxt = (tr.trader_funding !== undefined && tr.trader_funding !== null) ? (tr.trader_funding >= 0 ? '+' : '') + tr.trader_funding + '%' : '-';
      var fundColor = tr.trader_funding > 0 ? 'var(--green)' : 'var(--red)';
      var wsColor = tr.trader_whale_score >= 2 ? 'var(--green)' : (tr.trader_whale_score <= -2 ? 'var(--red)' : 'var(--muted)');
      var wsLabel = tr.trader_whale_score >= 2 ? '🐋 WHALE BUY' : (tr.trader_whale_score <= -2 ? '🐋 WHALE SELL' : '⚖️ BALANS');
      html += '<div class="trader-bar">';
      html += '<div class="trader-title">🐋 DUNYO TREYDERLARI (' + tr.trader_source + ')</div>';
      html += '<div class="trader-row">';
      html += '<div class="trader-pct" style="color:var(--green)">' + tr.trader_buy_pct + '%</div>';
      html += '<div class="trader-bar-bg"><div class="trader-bar-fill" style="width:' + tr.trader_buy_pct + '%"></div></div>';
      html += '<div class="trader-pct" style="color:var(--red)">' + tr.trader_sell_pct + '%</div>';
      html += '</div>';
      html += '<div style="display:flex; justify-content:space-between; margin-top:6px; font-size:10px;">';
      html += '<div>📊 OI: <b style="color:var(--gold)">' + oiTxt + '</b></div>';
      html += '<div>💰 Funding: <b style="color:' + fundColor + '">' + fundTxt + '</b></div>';
      html += '<div style="color:' + wsColor + '; font-weight:800;">' + wsLabel + '</div>';
      html += '</div>';
      if (tr.trader_status !== "KUZATUVDA") {
        html += '<div style="font-size:11px; color:var(--gold); margin-top:5px; font-weight:800; text-align:center; border-top:1px solid var(--border); padding-top:5px;">' + tr.trader_status + ' @ ' + tr.trader_entry + ' → ' + tr.trader_exit_hour + ' | ' + (tr.trader_pips > 0 ? '+' : '') + tr.trader_pips + 'p</div>';
      }
      html += '</div>';
    }

    if (a.predict) {
      html += '<div class="predict-box">';
      html += '<div class="predict-label">🎯 SIGNAL QACHON KELADI?</div>';
      html += '<div class="predict-value">' + a.predict + '</div>';
      html += '<div class="predict-hint">' + (a.predict_hint || '') + '</div>';
      if (a.window && a.window.next_window) {
        html += '<div class="predict-hint" style="color:var(--purple); font-weight:700; margin-top:3px;">⏰ Keyingi oyna: ' + a.window.next_window + ' (' + a.window.wait_minutes + ' daq qoldi)</div>';
      }
      html += '</div>';
    }

    html += '<div class="timer-row">';
    html += '<div><span class="timer-label">Sessiya:</span> <span class="timer-value">' + a.session + '</span></div>';
    html += '<div><span class="timer-label">Ball:</span> <span class="timer-value" style="color:var(--gold)">' + (a.accuracy || 0) + '%</span></div>';
    html += '</div>';

    if (a.report) {
      html += '<div class="report-box">' + a.report + '</div>';
    }
    html += '</div>';
    container.innerHTML += html;

    if (a.mode === "NEW" || a.mode === "PRE_5M") {
      var alertClass = a.signal === "BUY" ? "" : "sell";
      alertContainer.innerHTML += '<div class="alert-banner ' + alertClass + '"><div class="alert-title">🔥 ' + a.name + ' — ' + badgeText + '</div><div class="alert-details">' + a.menu_type + ' | TP: ' + a.tp + ' | SL: ' + a.sl + '</div></div>';
    }
  }
  document.getElementById("activeCount").textContent = activeCount;
}

function renderHistory() {
  var container = document.getElementById("historyContainer");
  document.getElementById("historyCount").textContent = historyList.length + " ta bitim";
  if (!historyList.length) {
    container.innerHTML = '<div class="empty-state">Hali bitimlar yo\\'q. Signal kelganda avtomatik saqlanadi.</div>';
    return;
  }
  var html = "";
  for (var i = 0; i < historyList.length; i++) {
    var h = historyList[i];
    var cls = h.type === "SELL" ? "sell" : "";
    html += '<div class="history-item ' + cls + '">';
    html += '<div class="history-header"><div class="history-asset">' + h.asset + ' — ' + h.type + '</div><div class="history-time">' + h.time + '</div></div>';
    html += '<div class="history-details">' + h.report + '</div>';
    html += '</div>';
  }
  container.innerHTML = html;
}

function fetchSignals() {
  fetch("/signals_all")
    .then(function(res) { return res.json(); })
    .then(function(data) {
      allAssets = data.assets || [];
      stats = data.stats || {};
      if (allAssets.length && allAssets[0].window) {
        windowData = allAssets[0].window;
      }
      document.getElementById("clockTxt").textContent = data.server_time || "--:--:--";
      renderSession(data.session || "YUKLANMOQDA", data.session_power || 0);
      renderStats();
      renderWindow();
      renderAssets();
      renderHistory();
    })
    .catch(function() {});
}

switchTV('OANDA:XAUUSD', document.querySelector('.tv-btn'));
fetchSignals();
setInterval(fetchSignals, 5000);
setInterval(renderWindow, 1000);
</script>
</body>
</html>"""

SW_JS = """self.addEventListener('install', function(e) { self.skipWaiting(); });
self.addEventListener('activate', function(e) { e.waitUntil(clients.claim()); });
self.addEventListener('push', function(e) {
  var data = {};
  try { data = e.data ? e.data.json() : {}; } catch (err) { data = { title: 'Signal', body: e.data ? e.data.text() : '' }; }
  e.waitUntil(self.registration.showNotification(data.title || '🦅 SNAYPER SIGNAL', {
    body: data.body || '', tag: data.tag || 'signal', renotify: true,
    vibrate: [300, 150, 300, 150, 500]
  }));
});
self.addEventListener('notificationclick', function(e) {
  e.notification.close();
  e.waitUntil(clients.matchAll({ type: 'window' }).then(function(list) {
    for (var i = 0; i < list.length; i++) { if ('focus' in list[i]) return list[i].focus(); }
    return clients.openWindow('/');
  }));
});"""

# ═══════════════════════════════════════════════════════════
#  FLASK SERVER
# ═══════════════════════════════════════════════════════════
app = Flask(__name__)
CACHE = {"ts": 0, "data": None}

def get_latest_data(force=False):
    now_ts = time.time()
    if not force and now_ts - CACHE["ts"] < 15 and CACHE["data"]:
        return CACHE["data"]
    try:
        res = run_sniper_engine(balance=1000.0)
        CACHE.update({"ts": now_ts, "data": res})
        return res
    except Exception as e:
        traceback.print_exc()
        return {"assets": [], "session": "XATO", "session_power": 0,
                "server_time": datetime.now(timezone(timedelta(hours=5))).strftime("%H:%M:%S")}

def bg_worker():
    time.sleep(3)
    while True:
        try:
            get_latest_data(force=True)
        except:
            traceback.print_exc()
        time.sleep(15)

threading.Thread(target=bg_worker, daemon=True).start()

@app.route('/')
def index():
    return HTML_PAGE

@app.route('/health')
def health():
    return jsonify({"ok": True})

@app.route('/sw.js')
def sw_js():
    return Response(SW_JS, mimetype='application/javascript')

@app.route('/signals_all')
def signals_all():
    data = get_latest_data(force=False)
    stats = get_stats()
    return jsonify({
        "assets": data.get("assets", []),
        "stats": stats,
        "server_time": data.get("server_time", ""),
        "session": data.get("session", ""),
        "session_power": data.get("session_power", 0)
    })

@app.route('/speak')
def speak():
    try:
        tts = gTTS(text=request.args.get("text", "Signal"), lang='ru')
        fp = io.BytesIO()
        tts.write_to_fp(fp)
        fp.seek(0)
        return send_file(fp, mimetype="audio/mpeg")
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/tg', methods=['POST'])
def send_tg():
    return jsonify({"ok": True})

if __name__ == '__main__':
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
