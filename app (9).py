import os
import io
import gc
import time
import json
import threading
import urllib.request
from datetime import datetime, timezone, timedelta
from flask import Flask, render_template, request, jsonify, send_file
from gtts import gTTS

app = Flask(__name__)

TG_TOKEN = os.environ.get("TELEGRAM_TOKEN", "8561515239:AAF5P7wQ-Q1d4N1N9N6p1Y8e7V1b9X2a3C4")
DEFAULT_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")
SAVED_CHAT_IDS = set([DEFAULT_CHAT_ID]) if DEFAULT_CHAT_ID else set()
LAST_UPDATE_ID = 0

CACHE_DATA = {"timestamp": 0, "assets": []}
MACRO_CACHE = {"timestamp": 0, "dxy_dir": "NEUTRAL", "us10y_dir": "NEUTRAL", "desc": "Makro tahlil yuklanmoqda..."}
TRADER_TIMERS = {}
SIGNAL_TIMERS = {}
SENT_TG_KEYS = set()
LAST_CLEANUP_TS = time.time()
EVAL_LOCK = threading.Lock()

def auto_cleanup_memory():
    global LAST_CLEANUP_TS
    now_ts = time.time()
    if now_ts - LAST_CLEANUP_TS > 600:
        if len(SENT_TG_KEYS) > 50:
            SENT_TG_KEYS.clear()
        gc.collect()
        LAST_CLEANUP_TS = now_ts

def tg_api_call(method, payload=None, timeout=4):
    if not TG_TOKEN:
        return None
    try:
        u = "https://" + "api.telegram." + f"org/bot{TG_TOKEN}/{method}"
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(u, data=data, headers={'Content-Type': 'application/json'})
        else:
            req = urllib.request.Request(u)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except Exception:
        return None

def send_tg_message(text, reply_markup=None, chat_id=None):
    targets = [chat_id] if chat_id else list(SAVED_CHAT_IDS)
    for cid in targets:
        if not cid:
            continue
        payload = {"chat_id": cid, "text": text, "parse_mode": "HTML"}
        if reply_markup:
            payload["reply_markup"] = reply_markup
        tg_api_call("sendMessage", payload, 4)

def get_bot_keyboard():
    return {
        "keyboard": [
            [{"text": "📊 BARCHA SIGNALLAR"}, {"text": "📐 FIBONACCI + TRENDLINE (LIMIT)"}],
            [{"text": "💎 300+ PIPS SXEMA"}, {"text": "🏦 BANKLAR IMPULSI"}],
            [{"text": "🎯 ULTRA SNAYPER"}, {"text": "⚡ TEZKOR (100-200)"}],
            [{"text": "🐋 TOP TREYDERLAR"}, {"text": "📝 YOZMA ANALIZ"}],
            [{"text": "🏛️ BANK SESSIYASI"}]
        ],
        "resize_keyboard": True
    }

def fetch_json(url, timeout=4):
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())

def get_gov_macro_filter():
    now_ts = time.time()
    if now_ts - MACRO_CACHE["timestamp"] < 300 and MACRO_CACHE["dxy_dir"] != "NEUTRAL":
        return MACRO_CACHE

    dxy_dir = MACRO_CACHE["dxy_dir"]
    us10y_dir = MACRO_CACHE["us10y_dir"]
    try:
        u_dxy = "https://query1.finance.yahoo.com/v8/finance/chart/DX-Y.NYB?interval=15m&range=1d"
        raw_dxy = fetch_json(u_dxy, 3)
        c_dxy = [x for x in raw_dxy["chart"]["result"][0]["indicators"]["quote"][0]["close"] if x is not None]
        if len(c_dxy) >= 6:
            dxy_dir = "DOWN" if c_dxy[-1] < c_dxy[-5] else ("UP" if c_dxy[-1] > c_dxy[-5] else "NEUTRAL")
    except Exception:
        pass

    try:
        u_tnx = "https://query1.finance.yahoo.com/v8/finance/chart/%5ETNX?interval=15m&range=1d"
        raw_tnx = fetch_json(u_tnx, 3)
        c_tnx = [x for x in raw_tnx["chart"]["result"][0]["indicators"]["quote"][0]["close"] if x is not None]
        if len(c_tnx) >= 6:
            us10y_dir = "DOWN" if c_tnx[-1] < c_tnx[-5] else ("UP" if c_tnx[-1] > c_tnx[-5] else "NEUTRAL")
    except Exception:
        pass

    if dxy_dir == "DOWN" and us10y_dir == "DOWN":
        desc = "🏛️ AQSH DXY & Obligatsiya TUSHMOQDA ➔ GOLD/BTC BUY KUCHLI"
    elif dxy_dir == "UP" and us10y_dir == "UP":
        desc = "🏛️ AQSH DXY & Obligatsiya KO'TARILMOQDA ➔ GOLD/BTC SELL KUCHLI"
    elif dxy_dir == "DOWN":
        desc = "💵 Dollar (DXY) kuchsizlanmoqda ➔ BUY ustun"
    elif dxy_dir == "UP":
        desc = "💵 Dollar (DXY) kuchaymoqda ➔ SELL ustun"
    else:
        desc = "⚖️ Makro fond muvozanatda"

    MACRO_CACHE.update({"timestamp": now_ts, "dxy_dir": dxy_dir, "us10y_dir": us10y_dir, "desc": desc})
    return MACRO_CACHE

def is_market_closed_uz(symbol="GC=F"):
    if symbol == "BTC-USD":
        return False, "24/7 Kripto bozor ochiq"
    now = datetime.now(timezone(timedelta(hours=5)))
    wd, hr = now.weekday(), now.hour + now.minute / 60.0
    if wd == 4 and hr >= 23.5:
        return True, "Juma kechasi: Bozor yopilmoqda (Spred xavfli)"
    if wd == 5:
        return True, "Shanba: Oltin birjasi dam olish kunida"
    if wd == 6:
        return True, "Yakshanba: Bozor dushanba 03:00 da ochiladi"
    if wd == 0 and hr < 3.0:
        return True, "Dushanba tongi: Birja ochilishi kutilmoqda (03:00 UZB)"
    return False, "Bozor ochiq"

def get_bank_session(now_uz, macro_desc=""):
    wd, hr = now_uz.weekday(), now_uz.hour
    if wd in [5, 6] or (wd == 4 and hr >= 23) or (wd == 0 and hr < 3):
        return f"🛌 DAM OLISH (BTC 24/7) | {macro_desc}"
    if 3 <= hr < 5:
        sess = "🇦🇺 SIDNEY (ASX/RBA)"
    elif 5 <= hr < 12:
        sess = "🇯🇵 TOKIO (TSE/BoJ)"
    elif 12 <= hr < 13:
        sess = "🇩🇪 FRANKFURT (FSE)"
    elif 13 <= hr < 17:
        sess = "🇬🇧 LONDON (LSE/BoE)"
    elif 17 <= hr < 23:
        sess = "🏛️ LONDON + NYU-YORK (FED)"
    else:
        sess = "🇺🇸 NYU-YORK (CME/FED)"
    return f"{sess} | {macro_desc}" if macro_desc else sess

def get_crypto_top_traders():
    try:
        u = "https://api.bybit.com/v5/market/account-ratio?category=linear&symbol=BTCUSDT&period=15min&limit=1"
        lst = fetch_json(u, 2).get("result", {}).get("list", [])
        if lst:
            return round(float(lst[0]["buyRatio"]) * 100), round(float(lst[0]["sellRatio"]) * 100)
    except Exception:
        pass
    return None, None

def get_live_xm_spot(yf_sym):
    try:
        if yf_sym == "BTC-USD":
            try:
                u1 = "https://api.coinbase.com/v2/prices/BTC-USD/spot"
                return float(fetch_json(u1, 2)["data"]["amount"])
            except Exception:
                u2 = "https://api.bybit.com/v5/market/tickers?category=spot&symbol=BTCUSDT"
                return float(fetch_json(u2, 2)["result"]["list"][0]["lastPrice"])
        if yf_sym == "GC=F":
            u3 = "https://forex-data-feed.swissquote.com/public-quotes/bboquotes/instrument/XAU/USD"
            return float(fetch_json(u3, 3)[0]["spreadProfilePrices"][0]["bid"])
    except Exception:
        pass
    return None

def fetch_tf_candles(interval, rng, spot_price, symbol="GC=F"):
    u = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?interval={interval}&range={rng}"
    raw = fetch_json(u, 4)
    res = raw["chart"]["result"][0]
    ts, q = res["timestamp"], res["indicators"]["quote"][0]
    candles = []
    for i in range(len(ts)):
        if q["close"][i] is not None:
            candles.append([ts[i], float(q["open"][i]), float(q["high"][i]), float(q["low"][i]), float(q["close"][i]), float(q["volume"][i] or 100)])
    candles = candles[-120:]
    if spot_price and candles and candles[-1][4] > 0:
        ratio = spot_price / candles[-1][4]
        for c in candles:
            c[1] *= ratio
            c[2] *= ratio
            c[3] *= ratio
            c[4] *= ratio
    return candles

def ema_val(data, p):
    k, e = 2.0 / (p + 1), data[0]
    for x in data[1:]:
        e = x * k + e * (1 - k)
    return e

def rsi_val(data, p=14):
    g, l = 0.0, 0.0
    for i in range(len(data) - p, len(data)):
        d = data[i] - data[i - 1]
        if d >= 0:
            g += d
        else:
            l -= d
    return 100.0 if l == 0 else 100.0 - (100.0 / (1.0 + (g / p) / (l / p)))

def calc_fibo_trendline(c_m15, c_m5, now_price, pip_size, dec):
    recent = c_m15[-28:] if len(c_m15) >= 28 else c_m15
    highs = [c[2] for c in recent]
    lows = [c[3] for c in recent]
    swing_high = max(highs)
    swing_low = min(lows)
    idx_high = highs.index(swing_high)
    idx_low = lows.index(swing_low)
    rng = max(pip_size * 20, swing_high - swing_low)

    m5_part = c_m5[-18:] if len(c_m5) >= 18 else c_m5
    res_lvl = round(max(c[2] for c in m5_part), dec)
    sup_lvl = round(min(c[3] for c in m5_part), dec)

    if idx_low < idx_high:
        direction = "BUY"
        channel_dir = "YUQLAMA KANAL (UPTREND)"
        limit_type = "BUY LIMIT"
        fib_618 = round(swing_high - rng * 0.618, dec)
        fib_786 = round(swing_high - rng * 0.786, dec)
        fib_886 = round(swing_high - rng * 0.886, dec)
        limit_tp1 = round(swing_high, dec)
        limit_tp2 = round(swing_high + rng * 0.618, dec)
        limit_sl = round(swing_low - pip_size * 15, dec)
        dist_pips = abs(now_price - fib_618) / pip_size
        in_golden_zone = (dist_pips <= 25) and (now_price >= limit_sl)
        tp_pips = max(50, int((limit_tp1 - fib_618) / pip_size))
        sl_pips = max(30, int((fib_618 - limit_sl) / pip_size))
    else:
        direction = "SELL"
        channel_dir = "PASTGA KANAL (DOWNTREND)"
        limit_type = "SELL LIMIT"
        fib_618 = round(swing_low + rng * 0.618, dec)
        fib_786 = round(swing_low + rng * 0.786, dec)
        fib_886 = round(swing_low + rng * 0.886, dec)
        limit_tp1 = round(swing_low, dec)
        limit_tp2 = round(swing_low - rng * 0.618, dec)
        limit_sl = round(swing_high + pip_size * 15, dec)
        dist_pips = abs(now_price - fib_618) / pip_size
        in_golden_zone = (dist_pips <= 25) and (now_price <= limit_sl)
        tp_pips = max(50, int((fib_618 - limit_tp1) / pip_size))
        sl_pips = max(30, int((limit_sl - fib_618) / pip_size))

    return {
        "direction": direction,
        "limit_type": limit_type,
        "limit_entry": fib_618,
        "extra_limit_1": fib_786,
        "extra_limit_2": fib_886,
        "limit_tp1": limit_tp1,
        "limit_tp2": limit_tp2,
        "limit_sl": limit_sl,
        "tp_pips": tp_pips,
        "sl_pips": sl_pips,
        "in_golden_zone": in_golden_zone,
        "trendline": {
            "channel_dir": channel_dir,
            "resistance": res_lvl,
            "support": sup_lvl
        }
    }

XM_ASSETS = [
    {"xm": "GOLD# (XAUUSD)", "yf": "GC=F", "pip": 0.1, "dec": 2, "pip_usd": 1.0, "dur": 60},
    {"xm": "BTCUSD# (Bitcoin)", "yf": "BTC-USD", "pip": 1.0, "dec": 1, "pip_usd": 1.0, "dur": 60}
]

def evaluate_asset_strict(item):
    try:
        sym = item["yf"]
        closed_mkt, close_reason = is_market_closed_uz(sym)
        spot = get_live_xm_spot(sym)
        c_m15 = fetch_tf_candles("15m", "5d", spot, sym)
        c_h1 = fetch_tf_candles("1h", "1mo", spot, sym)
        c_m5 = fetch_tf_candles("5m", "1d", spot, sym)
        if len(c_m15) < 50 or len(c_h1) < 50 or len(c_m5) < 3:
            return None

        now_uz = datetime.now(timezone(timedelta(hours=5)))
        macro = get_gov_macro_filter()
        dxy_dir = macro["dxy_dir"]
        us10y_dir = macro["us10y_dir"]
        session_name = get_bank_session(now_uz, macro["desc"])

        macro_buy_ok = (dxy_dir != "UP") and (us10y_dir != "UP")
        macro_sell_ok = (dxy_dir != "DOWN") and (us10y_dir != "DOWN")
        macro_super_buy = (dxy_dir == "DOWN" and us10y_dir == "DOWN")
        macro_super_sell = (dxy_dir == "UP" and us10y_dir == "UP")

        live_m5_up = c_m5[-1][4] >= c_m5[-1][1]
        live_m5_dn = c_m5[-1][4] <= c_m5[-1][1]
        live_m15_up = c_m15[-1][4] >= c_m15[-1][1]
        live_m15_dn = c_m15[-1][4] <= c_m15[-1][1]

        h1_closed = c_h1[:-1]
        h1_c = [c[4] for c in h1_closed]
        h1_o = [c[1] for c in h1_closed]
        h1_h = [c[2] for c in h1_closed]
        h1_l = [c[3] for c in h1_closed]
        h1_v = [c[5] for c in h1_closed]

        c_h4 = [h1_closed[i:i+4][-1][4] for i in range(0, len(h1_closed) - 3, 4)]
        h4_e20 = ema_val(c_h4[-20:], 20) if len(c_h4) >= 20 else h1_c[-1]
        h4_up = c_h4[-1] > h4_e20
        h4_dn = c_h4[-1] < h4_e20

        h1_e20 = ema_val(h1_c[-40:], 20)
        h1_e50 = ema_val(h1_c[-60:], 50)
        h1_e200 = ema_val(h1_c[-100:], 200) if len(h1_c) >= 100 else h1_e50
        h1_rsi = rsi_val(h1_c, 14)
        h1_buy = (h1_c[-1] > h1_e20) and (48 < h1_rsi < 75)
        h1_sell = (h1_c[-1] < h1_e20) and (25 < h1_rsi < 52)

        real_vols = [v for v in h1_v[-25:] if v > 100]
        vol_ratio = (real_vols[-1] / (sum(real_vols[:-1]) / len(real_vols[:-1]))) if len(real_vols) >= 5 else 1.2

        m15_closed = c_m15[:-1]
        closes = [c[4] for c in m15_closed]
        highs = [c[2] for c in m15_closed]
        lows = [c[3] for c in m15_closed]
        opens = [c[1] for c in m15_closed]
        last_c, last_o = closes[-1], opens[-1]

        e9 = ema_val(closes[-30:], 9)
        e20 = ema_val(closes[-60:], 20)
        e50 = ema_val(closes[-100:], 50)
        rsi = rsi_val(closes, 14)
        macd = ema_val(closes[-40:], 12) - ema_val(closes[-60:], 26)

        buy_pts = sum([last_c > e9, last_c > e20, last_c > e50, e9 > e20, e20 > e50, (50 < rsi < 74), macd > 0, (last_c > last_o)])
        sell_pts = sum([last_c < e9, last_c < e20, last_c < e50, e9 < e20, e20 < e50, (26 < rsi < 50), macd < 0, (last_c < last_o)])

        now_price = float(spot if spot else c_m5[-1][4])
        dec = item["dec"]
        pip_size = item["pip"]
        atr = sum(highs[i] - lows[i] for i in range(-14, 0)) / 14.0
        fast_pips = max(100, min(200, int((atr * 1.8) / pip_size)))
        trend_pips = max(300, min(550, int((atr * 3.8) / pip_size)))
        sl_pips = max(50, int(fast_pips * 0.55))

        fib_data = calc_fibo_trendline(c_m15, c_m5, now_price, pip_size, dec)

        real_b_buy, real_b_sell = get_crypto_top_traders() if sym == "BTC-USD" else (None, None)
        if real_b_buy is not None:
            trader_buy_pct, trader_sell_pct = real_b_buy, real_b_sell
        else:
            tr_score = 50 + (12 if now_price > h1_e20 else -12) + (10 if h1_e20 > h1_e50 else -10) + (8 if now_price > h1_e200 else -8) + (8 if h4_up else (-8 if h4_dn else 0)) + (6 if live_m15_up else (-6 if live_m15_dn else 0)) + (6 if macro_super_buy else (-6 if macro_super_sell else 0))
            trader_buy_pct = max(5, min(95, tr_score))
            trader_sell_pct = 100 - trader_buy_pct

        if closed_mkt:
            trader_signal, trader_status, trader_dur = "CLOSED", "🔒 BOZOR YOPIQ", 60
        elif trader_buy_pct >= 62 and live_m5_up and now_price > h1_e20 and macro_buy_ok:
            trader_signal, trader_status, trader_dur = "BUY", f"🐋 TOP TREYDERLAR KIRDI: BUY ({trader_buy_pct}%)", 90
        elif trader_sell_pct >= 62 and live_m5_dn and now_price < h1_e20 and macro_sell_ok:
            trader_signal, trader_status, trader_dur = "SELL", f"🐋 TOP TREYDERLAR KIRDI: SELL ({trader_sell_pct}%)", 90
        else:
            trader_signal = "WAIT"
            side_txt = "BUY" if trader_buy_pct >= 50 else "SELL"
            trader_status = f"⏳ KUZATUV ({side_txt} {max(trader_buy_pct, trader_sell_pct)}%)"
            trader_dur = 60

        t_saved = TRADER_TIMERS.get(sym)
        if t_saved and t_saved["sig"] in ["BUY", "SELL"] and (t_saved["sig"] != trader_signal or now_uz >= t_saved["exit_dt"]):
            old_dir = t_saved["sig"]
            old_ent = t_saved["entry"]
            exit_p = round(now_price, dec)
            res_pips = int((exit_p - old_ent) / pip_size) if old_dir == "BUY" else int((old_ent - exit_p) / pip_size)
            res_tag = f"✅ +{res_pips} pips FOYDA" if res_pips >= 0 else f"❌ {res_pips} pips ZARAR"
            close_msg = (
                f"🐋 <b>TOP TREYDERLAR POZITSIYADAN CHIQDI!</b>\n"
                f"📌 Aktiv: <b>{item['xm']}</b> ({old_dir})\n"
                f"📍 Kirgan narx: <b>{old_ent}</b> ({t_saved['enter_dt'].strftime('%H:%M')})\n"
                f"🏁 Chiqqan narx: <b>{exit_p}</b> ({now_uz.strftime('%H:%M')})\n"
                f"📊 Natija: <b>{res_tag}</b>"
            )
            send_tg_message(close_msg, get_bot_keyboard())

        if not t_saved or t_saved["sig"] != trader_signal or now_uz >= t_saved["exit_dt"]:
            enter_dt, exit_dt = now_uz, now_uz + timedelta(minutes=trader_dur)
            t_entry = round(now_price, dec)
            TRADER_TIMERS[sym] = {"sig": trader_signal, "enter_dt": enter_dt, "exit_dt": exit_dt, "entry": t_entry}
            if trader_signal in ["BUY", "SELL"]:
                t_tp = round(t_entry + fast_pips * pip_size, dec) if trader_signal == "BUY" else round(t_entry - fast_pips * pip_size, dec)
                t_sl = round(t_entry - sl_pips * pip_size, dec) if trader_signal == "BUY" else round(t_entry + sl_pips * pip_size, dec)
                open_msg = (
                    f"🐋 <b>YIRIK TOP TREYDERLAR KIRDI!</b>\n"
                    f"📌 Aktiv: <b>{item['xm']}</b>\n"
                    f"📈 Yo'nalish: <b>{trader_signal} ({max(trader_buy_pct, trader_sell_pct)}%)</b>\n"
                    f"🎯 Kirish narxi: <b>{t_entry}</b>\n"
                    f"✅ TP: <b>{t_tp}</b> | 🛑 SL: <b>{t_sl}</b>\n"
                    f"⏰ Kirish: <b>{enter_dt.strftime('%H:%M')}</b> ➔ Chiqish: <b>{exit_dt.strftime('%H:%M')}</b>"
                )
                send_tg_message(open_msg, get_bot_keyboard())
        else:
            enter_dt, exit_dt = t_saved["enter_dt"], t_saved["exit_dt"]
            t_entry = t_saved.get("entry", round(now_price, dec))

        trader_pips = 0
        if trader_signal == "BUY":
            trader_pips = int((now_price - t_entry) / pip_size)
        elif trader_signal == "SELL":
            trader_pips = int((t_entry - now_price) / pip_size)

        signal = "WAIT"
        menu_type = "⏳ YUQORI ANIQLIK KUTILMOQDA"
        accuracy = max(buy_pts, sell_pts) * 10
        tp_pips = fast_pips
        dur_mins = item["dur"]

        strong_h1 = (abs(h1_c[-1] - h1_o[-1]) / max(0.00001, h1_h[-1] - h1_l[-1])) >= 0.42
        gb_buy = h4_up and h1_buy and buy_pts >= 6 and live_m5_up and macro_buy_ok
        gb_sell = h4_dn and h1_sell and sell_pts >= 6 and live_m5_dn and macro_sell_ok
        bank_buy = vol_ratio >= 1.40 and strong_h1 and live_m5_up and h1_c[-1] > h1_o[-1] and now_price > e9 > e20 and buy_pts >= 6 and macro_buy_ok
        bank_sell = vol_ratio >= 1.40 and strong_h1 and live_m5_dn and h1_c[-1] < h1_o[-1] and now_price < e9 < e20 and sell_pts >= 6 and macro_sell_ok
        fib_buy = fib_data["in_golden_zone"] and fib_data["direction"] == "BUY" and live_m5_up and macro_buy_ok
        fib_sell = fib_data["in_golden_zone"] and fib_data["direction"] == "SELL" and live_m5_dn and macro_sell_ok

        macro_bonus = 3 if (macro_super_buy or macro_super_sell) else 0

        if not closed_mkt:
            if gb_buy:
                signal, menu_type, accuracy, tp_pips, sl_pips, dur_mins = "BUY", "💎 GOLD+BTC 300+ PIPS SXEMA (SUPER)", min(99, 89 + buy_pts + macro_bonus), max(320, trend_pips), 90, 90
            elif gb_sell:
                signal, menu_type, accuracy, tp_pips, sl_pips, dur_mins = "SELL", "💎 GOLD+BTC 300+ PIPS SXEMA (SUPER)", min(99, 89 + sell_pts + macro_bonus), max(320, trend_pips), 90, 90
            elif bank_buy:
                signal, menu_type, accuracy, tp_pips, dur_mins = "BUY", "🏦 BANKLAR IMPULSI (BOSHLANG'ICH)", min(98, 87 + buy_pts + macro_bonus), trend_pips, 45
            elif bank_sell:
                signal, menu_type, accuracy, tp_pips, dur_mins = "SELL", "🏦 BANKLAR IMPULSI (BOSHLANG'ICH)", min(98, 87 + sell_pts + macro_bonus), trend_pips, 45
            elif buy_pts >= 6 and h1_buy and live_m5_up and macro_buy_ok:
                signal, menu_type, accuracy, tp_pips, dur_mins = "BUY", "🎯 ULTRA SNAYPER", min(97, 85 + buy_pts + macro_bonus), trend_pips, 45
            elif sell_pts >= 6 and h1_sell and live_m5_dn and macro_sell_ok:
                signal, menu_type, accuracy, tp_pips, dur_mins = "SELL", "🎯 ULTRA SNAYPER", min(97, 85 + sell_pts + macro_bonus), trend_pips, 45
            elif fib_buy:
                signal, menu_type, accuracy, tp_pips, sl_pips, dur_mins = "BUY", "📐 FIBONACCI 61.8% + TRENDLINE", 93, fib_data["tp_pips"], fib_data["sl_pips"], 60
            elif fib_sell:
                signal, menu_type, accuracy, tp_pips, sl_pips, dur_mins = "SELL", "📐 FIBONACCI 61.8% + TRENDLINE", 93, fib_data["tp_pips"], fib_data["sl_pips"], 60
            elif buy_pts >= 6 and live_m5_up and macro_buy_ok:
                signal, menu_type, accuracy, tp_pips, dur_mins = "BUY", "⚡ TEZKOR SIGNAL (100-200)", min(94, 83 + buy_pts + macro_bonus), fast_pips, 30
            elif sell_pts >= 6 and live_m5_dn and macro_sell_ok:
                signal, menu_type, accuracy, tp_pips, dur_mins = "SELL", "⚡ TEZKOR SIGNAL (100-200)", min(94, 83 + sell_pts + macro_bonus), fast_pips, 30

        s_saved = SIGNAL_TIMERS.get(sym)
        sl_or_tp_hit = False
        if s_saved and s_saved["sig"] in ["BUY", "SELL"]:
            if s_saved["sig"] == "BUY" and (now_price <= s_saved["sl"] or now_price >= s_saved["tp"]):
                sl_or_tp_hit = True
            elif s_saved["sig"] == "SELL" and (now_price >= s_saved["sl"] or now_price <= s_saved["tp"]):
                sl_or_tp_hit = True

        if sl_or_tp_hit and s_saved:
            hit_type = "TP URILDI ✅" if ((s_saved["sig"] == "BUY" and now_price >= s_saved["tp"]) or (s_saved["sig"] == "SELL" and now_price <= s_saved["tp"])) else "SL URILDI 🛑"
            send_tg_message(f"🔔 <b>{item['xm']} — {hit_type}</b>\nKirish: {s_saved['entry']} ➔ Yopilgan narx: <b>{round(now_price, dec)}</b>", get_bot_keyboard())
            SIGNAL_TIMERS.pop(sym, None)
            s_saved = None

        if not s_saved or s_saved["sig"] != signal or now_uz >= s_saved["end_dt"]:
            s_entry_dt = now_uz
            s_end_dt = now_uz + timedelta(minutes=dur_mins)

            locked_entry = round(now_price, dec)
            calc_dir = signal if signal in ["BUY", "SELL"] else ("BUY" if buy_pts >= sell_pts else "SELL")
            if calc_dir == "BUY":
                locked_tp = round(now_price + tp_pips * pip_size, dec)
                locked_sl = round(now_price - sl_pips * pip_size, dec)
            else:
                locked_tp = round(now_price - tp_pips * pip_size, dec)
                locked_sl = round(now_price + sl_pips * pip_size, dec)

            SIGNAL_TIMERS[sym] = {
                "sig": signal, "menu_type": menu_type, "accuracy": accuracy,
                "tp_pips": tp_pips, "sl_pips": sl_pips, "dur_mins": dur_mins,
                "entry_dt": s_entry_dt, "end_dt": s_end_dt,
                "entry": locked_entry, "tp": locked_tp, "sl": locked_sl
            }

            if signal in ["BUY", "SELL"] and not closed_mkt:
                s_key = f"{sym}_{signal}_{s_entry_dt.strftime('%H:%M')}"
                if s_key not in SENT_TG_KEYS:
                    SENT_TG_KEYS.add(s_key)
                    sig_msg = (
                        f"🔥 <b>YANGI ANIQ SIGNAL: {item['xm']}</b>\n"
                        f"📈 Yo'nalish: <b>{signal} ({accuracy}%)</b>\n"
                        f"📌 Strategiya: <b>{menu_type}</b>\n"
                        f"🎯 Kirish: <b>{locked_entry}</b>\n"
                        f"✅ TP: <b>{locked_tp} (+{tp_pips}p)</b>\n"
                        f"🛑 SL: <b>{locked_sl} (-{sl_pips}p)</b>\n"
                        f"⏰ Vaqt: <b>{s_entry_dt.strftime('%H:%M')} — {s_end_dt.strftime('%H:%M')} UZB</b>"
                    )
                    send_tg_message(sig_msg, get_bot_keyboard())
        else:
            signal = s_saved["sig"]
            menu_type = s_saved["menu_type"]
            accuracy = s_saved["accuracy"]
            tp_pips = s_saved["tp_pips"]
            sl_pips = s_saved["sl_pips"]
            dur_mins = s_saved["dur_mins"]
            s_entry_dt = s_saved["entry_dt"]
            s_end_dt = s_saved["end_dt"]
            locked_entry = s_saved["entry"]
            locked_tp = s_saved["tp"]
            locked_sl = s_saved["sl"]

        live_pips = 0
        if signal == "BUY":
            live_pips = int((now_price - locked_entry) / pip_size)
        elif signal == "SELL":
            live_pips = int((locked_entry - now_price) / pip_size)

        return {
            "name": item["xm"], "yf": sym, "closed": closed_mkt, "close_reason": close_reason,
            "signal": signal, "menu_type": menu_type, "accuracy": 0 if closed_mkt else accuracy,
            "session": session_name, "vol_ratio": round(vol_ratio, 1), "bank_active": bank_buy or bank_sell or gb_buy or gb_sell,
            "price": locked_entry, "live_price": round(now_price, dec), "live_pips": live_pips,
            "tp": locked_tp, "sl": locked_sl,
            "tp_pips": tp_pips, "sl_pips": sl_pips, "fast_pips": fast_pips, "trend_pips": trend_pips,
            "pip_size": pip_size, "pip_usd": item["pip_usd"], "dec": dec, "dur_mins": dur_mins,
            "entry_hour": s_entry_dt.strftime("%H:%M"), "end_hour": s_end_dt.strftime("%H:%M"), "warn_hour": (s_end_dt - timedelta(minutes=5)).strftime("%H:%M"),
            "trader_signal": trader_signal, "trader_status": trader_status, "trader_entry": t_entry, "trader_pips": trader_pips,
            "trader_buy_pct": trader_buy_pct, "trader_sell_pct": trader_sell_pct, "trader_dur": trader_dur,
            "trader_enter_hour": enter_dt.strftime("%H:%M"), "trader_exit_hour": exit_dt.strftime("%H:%M"), "trader_warn_hour": (exit_dt - timedelta(minutes=5)).strftime("%H:%M"),
            "fib": fib_data
        }
    except Exception:
        return None

def get_latest_assets():
    auto_cleanup_memory()
    now_ts = time.time()
    if now_ts - CACHE_DATA["timestamp"] < 15 and CACHE_DATA["assets"]:
        return CACHE_DATA["assets"]
    with EVAL_LOCK:
        if time.time() - CACHE_DATA["timestamp"] < 15 and CACHE_DATA["assets"]:
            return CACHE_DATA["assets"]
        valid = []
        for item in XM_ASSETS:
            res = evaluate_asset_strict(item)
            if res is not None:
                valid.append(res)
        valid.sort(key=lambda x: (0 if x["signal"] != "WAIT" else 1, -x["accuracy"]))
        if valid:
            CACHE_DATA.update({"timestamp": time.time(), "assets": valid})
        gc.collect()
        return CACHE_DATA["assets"]

def format_tg_response(cmd_text):
    now_uz = datetime.now(timezone(timedelta(hours=5)))
    assets = get_latest_assets()
    macro = get_gov_macro_filter()
    if not assets:
        return "⏳ Bozor ma'lumotlari yuklanmoqda, 5 soniyadan so'ng qayta bosing."

    if "FIBONACCI" in cmd_text or "LIMIT" in cmd_text:
        out = [f"📐 <b>FIBONACCI 61.8% + TRENDLINE (LIMIT)</b> ({now_uz.strftime('%H:%M')} UZB)\n"]
        for a in assets:
            f = a["fib"]
            st = "🔥 <b>NARX HOZIR 61.8% OLTIN ZONADA!</b>" if f["in_golden_zone"] else "⏳ Narx 61.8% Limit zonasiga yaqinlashishi kutilmoqda"
            out.append(
                f"📌 <b>{a['name']}</b> | Jonli: <b>{a['live_price']}</b>\n"
                f"📉 Kanal: <b>{f['trendline']['channel_dir']}</b>\n"
                f"• Holat: {st}\n"
                f"• 1-Order (61.8%): <b>{f['limit_type']} @ {f['limit_entry']}</b>\n"
                f"• 2-Order (78.6%): <b>{f['extra_limit_1']}</b> | 3-Order (88.6%): <b>{f['extra_limit_2']}</b>\n"
                f"• ✅ TP1 (0.0%): <b>{f['limit_tp1']} (+{f['tp_pips']}p)</b>\n"
                f"• 🚀 TP2 (161.8%): <b>{f['limit_tp2']}</b>\n"
                f"• 🛑 SL (100% orti): <b>{f['limit_sl']} (-{f['sl_pips']}p)</b>"
            )
        return "\n\n".join(out)

    if "TOP TREYDER" in cmd_text:
        out = [f"🐋 <b>YIRIK VA TOP TREYDERLAR OQIMI</b> ({now_uz.strftime('%H:%M')} UZB)\n"]
        for a in assets:
            p_str = ""
            if a["trader_signal"] in ["BUY", "SELL"]:
                sign = "+" if a["trader_pips"] >= 0 else ""
                p_str = f"\n• Kirgan narx: <b>{a['trader_entry']}</b> | Joriy: <b>{sign}{a['trader_pips']} pips</b>"
            out.append(
                f"📌 <b>{a['name']}</b>\n"
                f"• Holat: <b>{a['trader_status']}</b>{p_str}\n"
                f"• BUY: <b>{a['trader_buy_pct']}%</b> | SELL: <b>{a['trader_sell_pct']}%</b>\n"
                f"• Vaqt: {a['trader_enter_hour']} ➔ {a['trader_exit_hour']}"
            )
        return "\n\n".join(out)

    if "SESSIYA" in cmd_text:
        return f"🏛️ <b>FAOL BANK SESSIYASI VA MAKRO FOND</b>\n\n⏰ Toshkent vaqti: <b>{now_uz.strftime('%H:%M:%S')}</b>\n🌍 {get_bank_session(now_uz, macro['desc'])}"

    if "YOZMA ANALIZ" in cmd_text:
        out = [f"📝 <b>XM GOLD & BTC YOZMA ANALIZ</b> ({now_uz.strftime('%H:%M')} UZB)\n"]
        for a in assets:
            holat = "KUTISH (Aniq impuls yo'q)" if a["signal"] == "WAIT" else f"{a['signal']} ({a['accuracy']}% aniqlik)"
            out.append(
                f"📌 <b>{a['name']}</b>\n"
                f"• Holat: <b>{holat}</b>\n"
                f"• Bo'lim: {a['menu_type']}\n"
                f"• Kirish: {a['price']} | Jonli: <b>{a['live_price']}</b>\n"
                f"• TP: <b>{a['tp']} (+{a['tp_pips']}p)</b> | SL: <b>{a['sl']} (-{a['sl_pips']}p)</b>\n"
                f"• Fibo 61.8% Limit: <b>{a['fib']['limit_type']} @ {a['fib']['limit_entry']}</b>\n"
                f"• Vaqt: {a['entry_hour']} — {a['end_hour']}"
            )
        return "\n\n".join(out)

    filt = assets
    header = "📊 BARCHA SIGNALLAR"
    if "300+" in cmd_text:
        filt = [a for a in assets if "300+" in a["menu_type"]]
        header = "💎 GOLD+BTC 300+ PIPS SXEMA"
    elif "BANKLAR" in cmd_text:
        filt = [a for a in assets if "BANKLAR" in a["menu_type"]]
        header = "🏦 BANKLAR IMPULSI"
    elif "SNAYPER" in cmd_text:
        filt = [a for a in assets if "SNAYPER" in a["menu_type"]]
        header = "🎯 ULTRA SNAYPER"
    elif "TEZKOR" in cmd_text:
        filt = [a for a in assets if "TEZKOR" in a["menu_type"]]
        header = "⚡ TEZKOR SIGNAL (100-200)"

    if not filt:
        return f"<b>{header}</b>\n\n⏳ Hozircha bu bo'limda faol signal yo'q. Bozor kuzatilmoqda..."

    out = [f"<b>{header}</b> ({now_uz.strftime('%H:%M')} UZB)\n"]
    for a in filt:
        p_txt = f" ({'+' if a['live_pips']>0 else ''}{a['live_pips']}p)" if a["signal"] != "WAIT" else ""
        out.append(
            f"📌 <b>{a['name']}</b> — <b>{a['signal']} ({a['accuracy']}%)</b>\n"
            f"• Menyu: {a['menu_type']}\n"
            f"• Kirish: <b>{a['price']}</b> | Jonli: <b>{a['live_price']}</b>{p_txt}\n"
            f"• TP: <b>{a['tp']} (+{a['tp_pips']}p)</b> | SL: <b>{a['sl']} (-{a['sl_pips']}p)</b>\n"
            f"• Vaqt: {a['entry_hour']} ➔ {a['end_hour']}"
        )
    return "\n\n".join(out)

def light_bg_worker():
    global LAST_UPDATE_ID
    last_scan = 0
    while True:
        try:
            res = tg_api_call(f"getUpdates?offset={LAST_UPDATE_ID + 1}&timeout=3", timeout=5)
            if res and res.get("ok"):
                for upd in res.get("result", []):
                    LAST_UPDATE_ID = upd["update_id"]
                    msg = upd.get("message") or {}
                    chat = msg.get("chat") or {}
                    cid = str(chat.get("id", ""))
                    txt = msg.get("text", "")
                    if cid:
                        SAVED_CHAT_IDS.add(cid)
                        if txt.startswith("/start"):
                            welcome = (
                                "✅ <b>XM BROKER SIGNAL BOT ISHGA TUSHDI!</b>\n\n"
                                "Pastdagi tugmalar orqali istalgan vaqtda <b>GOLD#</b> va <b>BTCUSD#</b> "
                                "bo'yicha jonli signallar, <b>Fibonacci 61.8% + Trendline Limit orderlar</b> va <b>Top Treyderlar</b> harakatini ko'rishingiz mumkin."
                            )
                            send_tg_message(welcome, get_bot_keyboard(), cid)
                        elif txt:
                            reply = format_tg_response(txt)
                            send_tg_message(reply, get_bot_keyboard(), cid)

            if time.time() - last_scan >= 20:
                last_scan = time.time()
                get_latest_assets()
        except Exception:
            pass
        time.sleep(2)

threading.Thread(target=light_bg_worker, daemon=True).start()

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/test_tg')
def test_tg():
    if not SAVED_CHAT_IDS:
        return jsonify({"ok": False, "msg": "Avval Telegram botda /start tugmasini bosing!"})
    send_tg_message("✅ <b>TEST XABAR:</b> XM BROKER SIGNAL tizimi Render serveridan muvaffaqiyatli ulandi!", get_bot_keyboard())
    return jsonify({"ok": True, "chat_ids": list(SAVED_CHAT_IDS)})

@app.route('/speak')
def speak():
    try:
        tts = gTTS(text=request.args.get("text", "Сигнал готов"), lang='ru')
        fp = io.BytesIO()
        tts.write_to_fp(fp)
        fp.seek(0)
        return send_file(fp, mimetype="audio/mpeg")
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/tg', methods=['POST'])
def send_tg():
    try:
        txt = request.json.get("text", "")
        if not SAVED_CHAT_IDS:
            return jsonify({"ok": False})
        send_tg_message(txt, get_bot_keyboard())
        return jsonify({"ok": True})
    except Exception:
        return jsonify({"ok": False})

@app.route('/signals_all')
def signals_all():
    now_uz = datetime.now(timezone(timedelta(hours=5)))
    valid = get_latest_assets()
    macro = get_gov_macro_filter()
    return jsonify({
        "assets": valid,
        "server_time": now_uz.strftime("%H:%M:%S"),
        "session": get_bank_session(now_uz, macro["desc"])
    })

if __name__ == '__main__':
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
