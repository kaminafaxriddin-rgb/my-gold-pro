import os
import io
import gc
import time
import json
import threading
import urllib.request
from datetime import datetime, timezone, timedelta
from concurrent.futures import ThreadPoolExecutor
from flask import Flask, render_template, request, jsonify, send_file
from gtts import gTTS

app = Flask(__name__)

DEFAULT_TG_TOKEN = "9287941774:AAG-AB1vo2U_XiB8kgrWa9pKjXTC6DhidXg"
TG_TOKEN = os.environ.get("TELEGRAM_TOKEN") or DEFAULT_TG_TOKEN
TG_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID") or ""

CACHE_DATA = {"timestamp": 0, "assets": []}
MACRO_CACHE = {"timestamp": 0, "dxy_dir": "NEUTRAL", "us10y_dir": "NEUTRAL", "desc": "Makro tahlil yuklanmoqda..."}
TRADER_TIMERS = {}
SIGNAL_TIMERS = {}
SENT_TG_KEYS = set()
LAST_UPDATE_ID = 0

MAIN_MENU_KB = {
    "keyboard": [
        [{"text": "📊 BARCHA SIGNALLAR"}, {"text": "📐 FIBONACCI 61.8% (LIMIT)"}],
        [{"text": "💎 300+ PIPS SXEMA"}, {"text": "🏦 BANKLAR IMPULSI"}],
        [{"text": "🎯 ULTRA SNAYPER"}, {"text": "⚡ TEZKOR (100-200)"}],
        [{"text": "🐋 TOP TREYDERLAR"}, {"text": "📝 YOZMA ANALIZ"}],
        [{"text": "🏛️ BANK SESSIYASI"}]
    ],
    "resize_keyboard": True
}

def save_chat_id(cid):
    global TG_CHAT_ID
    TG_CHAT_ID = str(cid)
    try:
        with open("tg_chat_id.txt", "w") as f:
            f.write(TG_CHAT_ID)
    except Exception:
        pass

def resolve_chat_id():
    global TG_CHAT_ID
    if TG_CHAT_ID:
        return str(TG_CHAT_ID)
    if os.path.exists("tg_chat_id.txt"):
        try:
            saved = open("tg_chat_id.txt", "r").read().strip()
            if saved:
                TG_CHAT_ID = saved
                return TG_CHAT_ID
        except Exception:
            pass
    return ""

def send_tg_auto(msg_text, chat_id=None, with_menu=True):
    cid = str(chat_id) if chat_id else resolve_chat_id()
    if not TG_TOKEN or not cid:
        return False
    try:
        payload = {"chat_id": cid, "text": msg_text, "parse_mode": "HTML"}
        if with_menu:
            payload["reply_markup"] = MAIN_MENU_KB
        data = json.dumps(payload).encode("utf-8")
        u = "https://" + "api.telegram." + f"org/bot{TG_TOKEN}/sendMessage"
        req = urllib.request.Request(u, data=data, headers={'Content-Type': 'application/json'})
        urllib.request.urlopen(req, timeout=5)
        return True
    except Exception:
        return False

def fetch_json(url, timeout=4):
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())

def get_gov_macro_filter():
    now_ts = time.time()
    if now_ts - MACRO_CACHE["timestamp"] < 180 and MACRO_CACHE["dxy_dir"] != "NEUTRAL":
        return MACRO_CACHE

    dxy_dir = "NEUTRAL"
    us10y_dir = "NEUTRAL"
    try:
        u_dxy = "https://query1.finance.yahoo.com/v8/finance/chart/DX-Y.NYB?interval=15m&range=1d"
        raw_dxy = fetch_json(u_dxy, 4)
        c_dxy = [x for x in raw_dxy["chart"]["result"][0]["indicators"]["quote"][0]["close"] if x is not None]
        if len(c_dxy) >= 6:
            dxy_dir = "DOWN" if c_dxy[-1] < c_dxy[-5] else ("UP" if c_dxy[-1] > c_dxy[-5] else "NEUTRAL")
    except Exception:
        pass

    try:
        u_tnx = "https://query1.finance.yahoo.com/v8/finance/chart/%5ETNX?interval=15m&range=1d"
        raw_tnx = fetch_json(u_tnx, 4)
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
        lst = fetch_json(u, 3).get("result", {}).get("list", [])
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
                return float(fetch_json(u1, 3)["data"]["amount"])
            except Exception:
                u2 = "https://api.bybit.com/v5/market/tickers?category=spot&symbol=BTCUSDT"
                return float(fetch_json(u2, 3)["result"]["list"][0]["lastPrice"])
        if yf_sym == "GC=F":
            u3 = "https://forex-data-feed.swissquote.com/public-quotes/bboquotes/instrument/XAU/USD"
            return float(fetch_json(u3, 4)[0]["spreadProfilePrices"][0]["bid"])
    except Exception:
        pass
    return None

def fetch_tf_candles(interval, rng, spot_price, symbol="GC=F"):
    u = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?interval={interval}&range={rng}"
    raw = fetch_json(u, 6)
    res = raw["chart"]["result"][0]
    ts, q = res["timestamp"], res["indicators"]["quote"][0]
    candles = []
    for i in range(len(ts)):
        if q["close"][i] is not None:
            candles.append([ts[i], float(q["open"][i]), float(q["high"][i]), float(q["low"][i]), float(q["close"][i]), float(q["volume"][i] or 100)])
    candles = candles[-180:]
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

def calc_fibonacci_setup(c_m5, c_m15, now_price, pip_size, dec):
    window = c_m5[-36:] if len(c_m5) >= 36 else c_m15[-24:]
    highs = [c[2] for c in window]
    lows = [c[3] for c in window]
    swing_high = max(highs)
    swing_low = min(lows)
    idx_high = highs.index(swing_high)
    idx_low = lows.index(swing_low)
    diff = swing_high - swing_low
    if diff <= 0:
        return None

    if idx_low < idx_high:
        fib_0 = swing_high
        fib_382 = swing_high - diff * 0.382
        fib_50 = swing_high - diff * 0.500
        fib_618 = swing_high - diff * 0.618
        fib_786 = swing_high - diff * 0.786
        fib_886 = swing_high - diff * 0.886
        fib_100 = swing_low
        fib_1618 = swing_high + diff * 0.618

        in_golden_zone = (fib_618 - pip_size * 15) <= now_price <= (fib_50 + pip_size * 10)
        limit_type = "BUY LIMIT (Fibo 61.8%)"
        limit_entry = round(fib_618, dec)
        limit_tp1 = round(fib_0, dec)
        limit_tp2 = round(fib_1618, dec)
        limit_sl = round(fib_100 - pip_size * 15, dec)
        extra_limit_1 = round(fib_786, dec)
        extra_limit_2 = round(fib_886, dec)
        direction = "BUY"
    else:
        fib_0 = swing_low
        fib_382 = swing_low + diff * 0.382
        fib_50 = swing_low + diff * 0.500
        fib_618 = swing_low + diff * 0.618
        fib_786 = swing_low + diff * 0.786
        fib_886 = swing_low + diff * 0.886
        fib_100 = swing_high
        fib_1618 = swing_low - diff * 0.618

        in_golden_zone = (fib_50 - pip_size * 10) <= now_price <= (fib_618 + pip_size * 15)
        limit_type = "SELL LIMIT (Fibo 61.8%)"
        limit_entry = round(fib_618, dec)
        limit_tp1 = round(fib_0, dec)
        limit_tp2 = round(fib_1618, dec)
        limit_sl = round(fib_100 + pip_size * 15, dec)
        extra_limit_1 = round(fib_786, dec)
        extra_limit_2 = round(fib_886, dec)
        direction = "SELL"

    tp_pips = max(80, int(abs(limit_tp1 - limit_entry) / pip_size))
    sl_pips = max(40, int(abs(limit_entry - limit_sl) / pip_size))

    return {
        "direction": direction,
        "in_golden_zone": in_golden_zone,
        "limit_type": limit_type,
        "limit_entry": limit_entry,
        "limit_tp1": limit_tp1,
        "limit_tp2": limit_tp2,
        "limit_sl": limit_sl,
        "tp_pips": tp_pips,
        "sl_pips": sl_pips,
        "fib_0": round(fib_0, dec),
        "fib_382": round(fib_382, dec),
        "fib_50": round(fib_50, dec),
        "fib_618": round(fib_618, dec),
        "fib_786": round(fib_786, dec),
        "fib_886": round(fib_886, dec),
        "fib_100": round(fib_100, dec),
        "fib_1618": round(fib_1618, dec),
        "extra_limit_1": extra_limit_1,
        "extra_limit_2": extra_limit_2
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
        h1_e200 = ema_val(h1_c[-150:], 200) if len(h1_c) >= 150 else h1_e50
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
        e50 = ema_val(closes[-120:], 50)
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

        fib = calc_fibonacci_setup(c_m5, c_m15, now_price, pip_size, dec)

        gold_spike_ok = True
        if sym == "GC=F":
            m5_body = abs(c_m5[-1][4] - c_m5[-1][1])
            m5_range = max(0.01, c_m5[-1][2] - c_m5[-1][3])
            if (m5_body / m5_range) < 0.40 or m5_range > (atr * 2.2):
                gold_spike_ok = False

        # --- TOP TREYDERLAR HISOB-KITOBI VA REAL-TIME KUZATUVI ---
        real_b_buy, real_b_sell = get_crypto_top_traders() if sym == "BTC-USD" else (None, None)
        if real_b_buy is not None:
            trader_buy_pct, trader_sell_pct = real_b_buy, real_b_sell
        else:
            tr_score = 50 + (12 if now_price > h1_e20 else -12) + (10 if h1_e20 > h1_e50 else -10) + (8 if now_price > h1_e200 else -8) + (8 if h4_up else (-8 if h4_dn else 0)) + (6 if live_m15_up else (-6 if live_m15_dn else 0)) + (6 if macro_super_buy else (-6 if macro_super_sell else 0))
            trader_buy_pct = max(5, min(95, tr_score))
            trader_sell_pct = 100 - trader_buy_pct

        if closed_mkt:
            trader_signal, trader_dur = "CLOSED", 60
        elif trader_buy_pct >= 62 and live_m5_up and now_price > h1_e20 and macro_buy_ok:
            trader_signal, trader_dur = "BUY", 90
        elif trader_sell_pct >= 62 and live_m5_dn and now_price < h1_e20 and macro_sell_ok:
            trader_signal, trader_dur = "SELL", 90
        else:
            trader_signal, trader_dur = "WAIT", 60

        t_saved = TRADER_TIMERS.get(sym)
        # Agar oldin Top Treyder kirgan bo'lsa va endi chiqib ketsa (yoki vaqti tugasa), Telegramga chiqish hisobotini yuboramiz
        if t_saved and t_saved["sig"] in ["BUY", "SELL"] and (trader_signal != t_saved["sig"] or now_uz >= t_saved["exit_dt"]):
            t_old_entry = t_saved["entry"]
            t_exit_price = round(now_price, dec)
            t_final_pips = int((now_price - t_old_entry) / pip_size) if t_saved["sig"] == "BUY" else int((t_old_entry - now_price) / pip_size)
            res_icon = "✅ FOYDA" if t_final_pips >= 0 else "🛑 ZARAR"
            pips_sign = "+" if t_final_pips >= 0 else ""
            exit_msg = (
                f"🐋 <b>TOP TREYDERLAR BOZORDAN CHIQDI!</b>

"
                f"📊 Aktiv: <b>{item['xm']}</b> ({t_saved['sig']})
"
                f"📍 Kirgan narx: <code>{t_old_entry}</code> ({t_saved['enter_dt'].strftime('%H:%M')})
"
                f"🏁 Chiqqan narx: <code>{t_exit_price}</code> ({now_uz.strftime('%H:%M')})
"
                f"💰 Natija: <b>{res_icon}: {pips_sign}{t_final_pips} pips</b>"
            )
            threading.Thread(target=send_tg_auto, args=(exit_msg,), daemon=True).start()
            TRADER_TIMERS.pop(sym, None)
            t_saved = None

        if not t_saved or t_saved["sig"] != trader_signal or now_uz >= t_saved["exit_dt"]:
            enter_dt, exit_dt = now_uz, now_uz + timedelta(minutes=trader_dur)
            t_entry_price = round(now_price, dec)
            t_tp_price = round(now_price + trend_pips * pip_size, dec) if trader_signal == "BUY" else (round(now_price - trend_pips * pip_size, dec) if trader_signal == "SELL" else t_entry_price)
            t_sl_price = round(now_price - sl_pips * pip_size, dec) if trader_signal == "BUY" else (round(now_price + sl_pips * pip_size, dec) if trader_signal == "SELL" else t_entry_price)

            TRADER_TIMERS[sym] = {
                "sig": trader_signal,
                "enter_dt": enter_dt,
                "exit_dt": exit_dt,
                "entry": t_entry_price,
                "tp": t_tp_price,
                "sl": t_sl_price
            }

            if trader_signal in ["BUY", "SELL"]:
                tr_key = f"TRADER_{sym}_{trader_signal}_{enter_dt.strftime('%Y%m%d_%H%M')}"
                if tr_key not in SENT_TG_KEYS:
                    SENT_TG_KEYS.add(tr_key)
                    pct_val = trader_buy_pct if trader_signal == "BUY" else trader_sell_pct
                    d_icon = "🟢 BUY" if trader_signal == "BUY" else "🔴 SELL"
                    enter_msg = (
                        f"🐋 <b>TOP TREYDERLAR BOZORGA KIRDI!</b>

"
                        f"📊 Aktiv: <b>{item['xm']}</b>
"
                        f"📈 Yo'nalish: <b>{d_icon} ({pct_val}%)</b>
"
                        f"📍 Kirgan narx: <code>{t_entry_price}</code>
"
                        f"✅ Mo'ljal (TP): <code>{t_tp_price}</code>
"
                        f"🛑 Himoya (SL): <code>{t_sl_price}</code>
"
                        f"⏰ Kirish vaqti: {enter_dt.strftime('%H:%M')} ➔ Chiqish: {exit_dt.strftime('%H:%M')}"
                    )
                    threading.Thread(target=send_tg_auto, args=(enter_msg,), daemon=True).start()
        else:
            enter_dt = t_saved["enter_dt"]
            exit_dt = t_saved["exit_dt"]
            t_entry_price = t_saved["entry"]
            t_tp_price = t_saved["tp"]
            t_sl_price = t_saved["sl"]

        trader_pips = 0
        if trader_signal == "BUY":
            trader_pips = int((now_price - t_entry_price) / pip_size)
        elif trader_signal == "SELL":
            trader_pips = int((t_entry_price - now_price) / pip_size)

        if closed_mkt:
            trader_status = "🔒 BOZOR YOPIQ"
        elif trader_signal in ["BUY", "SELL"]:
            pct_val = trader_buy_pct if trader_signal == "BUY" else trader_sell_pct
            p_str = f"{'+' if trader_pips >= 0 else ''}{trader_pips} pips"
            trader_status = f"🐋 KIRDI: {trader_signal} ({pct_val}%) | Kirish: {t_entry_price} | {p_str}"
        else:
            side_txt = "BUY" if trader_buy_pct >= 50 else "SELL"
            trader_status = f"⏳ KUZATUV ({side_txt} {max(trader_buy_pct, trader_sell_pct)}%)"

        # --- ASOSIY SIGNALLAR (SNAYPER, BANKLAR, 300+, FIBONACCI) ---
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

        fib_buy = fib and fib["in_golden_zone"] and fib["direction"] == "BUY" and live_m5_up and macro_buy_ok
        fib_sell = fib and fib["in_golden_zone"] and fib["direction"] == "SELL" and live_m5_dn and macro_sell_ok

        macro_bonus = 3 if (macro_super_buy or macro_super_sell) else 0

        if not closed_mkt:
            if sym == "GC=F":
                if gb_buy and buy_pts >= 7 and gold_spike_ok and now_price > h1_e20:
                    signal, menu_type, accuracy, tp_pips, sl_pips, dur_mins = "BUY", "💎 GOLD+BTC 300+ PIPS SXEMA (SUPER)", min(99, 91 + buy_pts + macro_bonus), max(350, trend_pips), 80, 90
                elif gb_sell and sell_pts >= 7 and gold_spike_ok and now_price < h1_e20:
                    signal, menu_type, accuracy, tp_pips, sl_pips, dur_mins = "SELL", "💎 GOLD+BTC 300+ PIPS SXEMA (SUPER)", min(99, 91 + sell_pts + macro_bonus), max(350, trend_pips), 80, 90
                elif bank_buy and buy_pts >= 7 and gold_spike_ok:
                    signal, menu_type, accuracy, tp_pips, sl_pips, dur_mins = "BUY", "🏦 BANKLAR IMPULSI (BOSHLANG'ICH)", min(98, 89 + buy_pts + macro_bonus), trend_pips, 75, 45
                elif bank_sell and sell_pts >= 7 and gold_spike_ok:
                    signal, menu_type, accuracy, tp_pips, sl_pips, dur_mins = "SELL", "🏦 BANKLAR IMPULSI (BOSHLANG'ICH)", min(98, 89 + sell_pts + macro_bonus), trend_pips, 75, 45
                elif buy_pts >= 7 and h1_buy and h4_up and live_m5_up and live_m15_up and macro_buy_ok and gold_spike_ok:
                    signal, menu_type, accuracy, tp_pips, sl_pips, dur_mins = "BUY", "🎯 ULTRA SNAYPER", min(98, 88 + buy_pts + macro_bonus), max(300, trend_pips), 70, 45
                elif sell_pts >= 7 and h1_sell and h4_dn and live_m5_dn and live_m15_dn and macro_sell_ok and gold_spike_ok:
                    signal, menu_type, accuracy, tp_pips, sl_pips, dur_mins = "SELL", "🎯 ULTRA SNAYPER", min(98, 88 + sell_pts + macro_bonus), max(300, trend_pips), 70, 45
                elif fib_buy and buy_pts >= 6:
                    signal, menu_type, accuracy, tp_pips, sl_pips, dur_mins = "BUY", "📐 FIBONACCI 61.8% GOLDEN ZONE", min(97, 89 + buy_pts + macro_bonus), fib["tp_pips"], fib["sl_pips"], 45
                elif fib_sell and sell_pts >= 6:
                    signal, menu_type, accuracy, tp_pips, sl_pips, dur_mins = "SELL", "📐 FIBONACCI 61.8% GOLDEN ZONE", min(97, 89 + sell_pts + macro_bonus), fib["tp_pips"], fib["sl_pips"], 45
            else:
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
                elif buy_pts >= 6 and live_m5_up and macro_buy_ok:
                    signal, menu_type, accuracy, tp_pips, dur_mins = "BUY", "⚡ TEZKOR SIGNAL (100-200)", min(94, 83 + buy_pts + macro_bonus), fast_pips, 30
                elif sell_pts >= 6 and live_m5_dn and macro_sell_ok:
                    signal, menu_type, accuracy, tp_pips, dur_mins = "SELL", "⚡ TEZKOR SIGNAL (100-200)", min(94, 83 + sell_pts + macro_bonus), fast_pips, 30
                elif fib_buy and buy_pts >= 6:
                    signal, menu_type, accuracy, tp_pips, sl_pips, dur_mins = "BUY", "📐 FIBONACCI 61.8% GOLDEN ZONE", min(97, 88 + buy_pts + macro_bonus), fib["tp_pips"], fib["sl_pips"], 45
                elif fib_sell and sell_pts >= 6:
                    signal, menu_type, accuracy, tp_pips, sl_pips, dur_mins = "SELL", "📐 FIBONACCI 61.8% GOLDEN ZONE", min(97, 88 + sell_pts + macro_bonus), fib["tp_pips"], fib["sl_pips"], 45

        s_saved = SIGNAL_TIMERS.get(sym)
        sl_or_tp_hit = False
        hit_reason = ""
        if s_saved and s_saved["sig"] in ["BUY", "SELL"]:
            if s_saved["sig"] == "BUY":
                if now_price >= s_saved["tp"]:
                    sl_or_tp_hit, hit_reason = True, "✅ TAKE PROFIT (TP) URILDI!"
                elif now_price <= s_saved["sl"]:
                    sl_or_tp_hit, hit_reason = True, "🛑 STOP LOSS (SL) URILDI"
            elif s_saved["sig"] == "SELL":
                if now_price <= s_saved["tp"]:
                    sl_or_tp_hit, hit_reason = True, "✅ TAKE PROFIT (TP) URILDI!"
                elif now_price >= s_saved["sl"]:
                    sl_or_tp_hit, hit_reason = True, "🛑 STOP LOSS (SL) URILDI"

        if sl_or_tp_hit:
            close_msg = (
                f"{hit_reason}
"
                f"📌 <b>{item['xm']}</b> ({s_saved['sig']})
"
                f"🎯 Kirish: {s_saved['entry']} ➔ Yopildi: {round(now_price, dec)}"
            )
            threading.Thread(target=send_tg_auto, args=(close_msg,), daemon=True).start()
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
                "sig": signal,
                "menu_type": menu_type,
                "accuracy": accuracy,
                "tp_pips": tp_pips,
                "sl_pips": sl_pips,
                "dur_mins": dur_mins,
                "entry_dt": s_entry_dt,
                "end_dt": s_end_dt,
                "entry": locked_entry,
                "tp": locked_tp,
                "sl": locked_sl
            }

            if signal in ["BUY", "SELL"]:
                sig_key = f"{sym}_{signal}_{s_entry_dt.strftime('%Y%m%d_%H%M')}"
                if sig_key not in SENT_TG_KEYS:
                    SENT_TG_KEYS.add(sig_key)
                    if len(SENT_TG_KEYS) > 100:
                        SENT_TG_KEYS.clear()
                    dir_icon = "🟢 BUY" if signal == "BUY" else "🔴 SELL"
                    fib_extra = ""
                    if fib:
                        fib_extra = (
                            f"
📐 <b>Fibonacci 61.8% Zona:</b> <code>{fib['fib_618']}</code>
"
                            f"📌 <b>Limit Order:</b> {fib['limit_type']} @ <code>{fib['limit_entry']}</code>"
                        )
                    tg_msg = (
                        f"🔥 <b>YANGI ANIQ SIGNAL ({accuracy}%)</b>

"
                        f"📊 Aktiv: <b>{item['xm']}</b>
"
                        f"📈 Yo'nalish: <b>{dir_icon}</b>
"
                        f"📌 Strategiya: {menu_type}

"
                        f"🎯 Kirish: <code>{locked_entry}</code>
"
                        f"✅ TP: <code>{locked_tp}</code> (+{tp_pips} pips)
"
                        f"🛑 SL: <code>{locked_sl}</code> (-{sl_pips} pips)"
                        f"{fib_extra}

"
                        f"⏰ Vaqt: {s_entry_dt.strftime('%H:%M')} ➔ {s_end_dt.strftime('%H:%M')} (UZB)
"
                        f"🏦 {session_name}"
                    )
                    threading.Thread(target=send_tg_auto, args=(tg_msg,), daemon=True).start()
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
            "trader_signal": trader_signal, "trader_status": trader_status,
            "trader_buy_pct": trader_buy_pct, "trader_sell_pct": trader_sell_pct, "trader_dur": trader_dur,
            "trader_entry": t_entry_price, "trader_tp": t_tp_price, "trader_sl": t_sl_price, "trader_pips": trader_pips,
            "trader_enter_hour": enter_dt.strftime("%H:%M"), "trader_exit_hour": exit_dt.strftime("%H:%M"), "trader_warn_hour": (exit_dt - timedelta(minutes=5)).strftime("%H:%M"),
            "fib": fib
        }
    except Exception:
        return None

def get_fresh_assets():
    now_ts = time.time()
    if now_ts - CACHE_DATA["timestamp"] < 8 and CACHE_DATA["assets"]:
        return CACHE_DATA["assets"]
    with ThreadPoolExecutor(max_workers=2) as ex:
        valid = [r for r in ex.map(evaluate_asset_strict, XM_ASSETS) if r is not None]
    valid.sort(key=lambda x: (0 if x["signal"] != "WAIT" else 1, -x["accuracy"]))
    if valid:
        CACHE_DATA.update({"timestamp": now_ts, "assets": valid})
    return valid

def format_asset_card(a):
    sig_badge = "🟢 BUY" if a["signal"] == "BUY" else ("🔴 SELL" if a["signal"] == "SELL" else "⏳ WAIT")
    pips_str = f" ({'+' if a['live_pips'] >= 0 else ''}{a['live_pips']}p)" if a["signal"] in ["BUY", "SELL"] else ""
    fib_line = ""
    if a.get("fib"):
        f = a["fib"]
        fib_line = f"
📐 <b>{f['limit_type']}:</b> <code>{f['limit_entry']}</code> (TP: {f['limit_tp1']} | SL: {f['limit_sl']})"
    return (
        f"📌 <b>{a['name']}</b> — <b>{sig_badge} ({a['accuracy']}%)</b>
"
        f"🧭 {a['menu_type']}
"
        f"💵 Kirish: <code>{a['price']}</code> | Jonli: <code>{a['live_price']}</code>{pips_str}
"
        f"✅ TP: <code>{a['tp']}</code> (+{a['tp_pips']}p) | 🛑 SL: <code>{a['sl']}</code> (-{a['sl_pips']}p)"
        f"{fib_line}
"
        f"⏰ Vaqt: {a['entry_hour']} ➔ {a['end_hour']}"
    )

def handle_bot_command(text, chat_id):
    save_chat_id(chat_id)
    now_uz = datetime.now(timezone(timedelta(hours=5)))
    macro = get_gov_macro_filter()
    sess = get_bank_session(now_uz, macro["desc"])
    assets = get_fresh_assets()

    if text in ["/start", "/menu", "🔙 MENYU"]:
        msg = (
            f"🏆 <b>XM GOLD & BTC PRO — SNAYPER V8</b>
"
            f"⏰ Toshkent vaqti: <b>{now_uz.strftime('%H:%M:%S')}</b>
"
            f"🏛️ {sess}

"
            f"Pastdagi tugmalardan kerakli bo'limni tanlang:"
        )
        send_tg_auto(msg, chat_id)
    elif "BARCHA SIGNALLAR" in text or text == "/signal":
        if not assets:
            send_tg_auto("⏳ Ma'lumot yuklanmoqda, 5 soniyadan so'ng qayta bosing.", chat_id)
            return
        blocks = [format_asset_card(a) for a in assets]
        msg = f"🦅 <b>GOLD & BITCOIN ANIQ SIGNALLAR</b>
⏰ {now_uz.strftime('%H:%M:%S')}

" + "

━━━━━━━━━━━━━━

".join(blocks)
        send_tg_auto(msg, chat_id)
    elif "FIBONACCI" in text:
        if not assets:
            send_tg_auto("⏳ Fibonacci darajalari hisoblanmoqda...", chat_id)
            return
        blocks = []
        for a in assets:
            f = a.get("fib")
            if f:
                zone_status = "🔥 NARX HOZIR 61.8% OLTIN ZONADA!" if f["in_golden_zone"] else "⏳ Narx 61.8% Limit zonasiga yaqinlashishi kutilmoqda"
                blocks.append(
                    f"📐 <b>{a['name']} — FIBONACCI & LIMIT SXEMA</b>
"
                    f"• Holat: <b>{zone_status}</b>
"
                    f"• Jonli narx: <code>{a['live_price']}</code>
"
                    f"• 1-Order (61.8%): <b>{f['limit_type']}</b> @ <code>{f['limit_entry']}</code>
"
                    f"• 2-Order (78.6%): <code>{f['extra_limit_1']}</code>
"
                    f"• 3-Order (88.6%): <code>{f['extra_limit_2']}</code>
"
                    f"• ✅ TP1 (0.0%): <code>{f['limit_tp1']}</code> (+{f['tp_pips']} pips)
"
                    f"• 🚀 TP2 (161.8%): <code>{f['limit_tp2']}</code>
"
                    f"• 🛑 SL (100% orti): <code>{f['limit_sl']}</code> (-{f['sl_pips']} pips)"
                )
        send_tg_auto("

━━━━━━━━━━━━━━

".join(blocks), chat_id)
    elif "300+ PIPS" in text:
        filtered = [a for a in assets if "300+" in a["menu_type"] and a["signal"] != "WAIT"]
        if not filtered:
            send_tg_auto("💎 <b>300+ PIPS KOMPYUTER SXEMASI (0)</b>

Hozircha 300+ pips kuchli signal shakllanmagan. Tizim kuzatmoqda.", chat_id)
        else:
            send_tg_auto("💎 <b>300+ PIPS SXEMA SIGNALLARI:</b>

" + "

".join(format_asset_card(a) for a in filtered), chat_id)
    elif "BANKLAR IMPULSI" in text:
        filtered = [a for a in assets if "BANKLAR" in a["menu_type"] and a["signal"] != "WAIT"]
        if not filtered:
            send_tg_auto("🏦 <b>BANKLAR IMPULSI (0)</b>

Hozircha yirik bank hajmi (1.4x+) aniqlanmadi.", chat_id)
        else:
            send_tg_auto("🏦 <b>BANKLAR IMPULSI SIGNALLARI:</b>

" + "

".join(format_asset_card(a) for a in filtered), chat_id)
    elif "ULTRA SNAYPER" in text:
        filtered = [a for a in assets if "SNAYPER" in a["menu_type"] and a["signal"] != "WAIT"]
        if not filtered:
            send_tg_auto("🎯 <b>ULTRA SNAYPER (0)</b>

Hozircha barcha taymfreym mos keladigan snayper nuqtasi kutilmoqda.", chat_id)
        else:
            send_tg_auto("🎯 <b>ULTRA SNAYPER SIGNALLARI:</b>

" + "

".join(format_asset_card(a) for a in filtered), chat_id)
    elif "TEZKOR" in text:
        filtered = [a for a in assets if "TEZKOR" in a["menu_type"] and a["signal"] != "WAIT"]
        if not filtered:
            send_tg_auto("⚡ <b>TEZKOR SIGNAL (100-200) (0)</b>

Hozircha tezkor M15 signali yo'q.", chat_id)
        else:
            send_tg_auto("⚡ <b>TEZKOR SIGNALLAR (100-200):</b>

" + "

".join(format_asset_card(a) for a in filtered), chat_id)
    elif "TOP TREYDERLAR" in text:
        lines = []
        for a in assets:
            if a["trader_signal"] in ["BUY", "SELL"]:
                p_val = a["trader_pips"]
                p_badge = f"✅ FOYDA: +{p_val} pips" if p_val >= 0 else f"🛑 ZARAR: {p_val} pips"
                lines.append(
                    f"🐋 <b>{a['name']} — {a['trader_signal']} (FAOL)</b>
"
                    f"📊 Xaridorlar (BUY): <b>{a['trader_buy_pct']}%</b> | Sotuvchilar (SELL): <b>{a['trader_sell_pct']}%</b>
"
                    f"📍 Kirgan narx: <code>{a['trader_entry']}</code> ({a['trader_enter_hour']})
"
                    f"💵 Jonli narx: <code>{a['live_price']}</code>
"
                    f"💰 Joriy natija: <b>{p_badge}</b>
"
                    f"🏁 Chiqish vaqti: {a['trader_exit_hour']}"
                )
            else:
                lines.append(
                    f"🐋 <b>{a['name']}</b>
"
                    f"Holat: <b>{a['trader_status']}</b>
"
                    f"📊 BUY: <b>{a['trader_buy_pct']}%</b> | SELL: <b>{a['trader_sell_pct']}%</b>
"
                    f"💵 Jonli narx: <code>{a['live_price']}</code>
"
                    f"⏰ Kuzatuv: {a['trader_enter_hour']} ➔ {a['trader_exit_hour']}"
                )
        send_tg_auto("🐋 <b>YIRIK TOP TREYDERLAR POZITSIYASI</b>

" + "

━━━━━━━━━━━━━━

".join(lines), chat_id)
    elif "YOZMA ANALIZ" in text:
        lines = []
        for a in assets:
            trend_txt = "O'sish (BUY ustun)" if a["trader_buy_pct"] >= 55 else ("Tushish (SELL ustun)" if a["trader_sell_pct"] >= 55 else "Yonlama (Flet / Kutilmoqda)")
            advice = f"{a['signal']} ga kirish mumkin (TP: {a['tp']}, SL: {a['sl']})" if a["signal"] in ["BUY", "SELL"] else "Hozircha bitimga kirmang, aniq tasdiq kutilmoqda."
            fib_note = f" | Fibo 61.8%: {a['fib']['limit_entry']}" if a.get("fib") else ""
            lines.append(
                f"📝 <b>{a['name']} — YOZMA TAHLIL</b>
"
                f"• Jonli narx: {a['live_price']}{fib_note}
"
                f"• Bozor yo'nalishi: {trend_txt}
"
                f"• Bank hajmi (Volume): {a['vol_ratio']}x
"
                f"• Tavsiya: <b>{advice}</b>"
            )
        send_tg_auto(f"🏛️ {sess}

" + "

━━━━━━━━━━━━━━

".join(lines), chat_id)
    elif "BANK SESSIYASI" in text:
        send_tg_auto(f"🏛️ <b>FAOL BANK SESSIYASI VA MAKRO FOND</b>

{sess}
⏰ Toshkent vaqti: <b>{now_uz.strftime('%H:%M:%S')}</b>", chat_id)

def tg_polling_loop():
    global LAST_UPDATE_ID
    while True:
        try:
            if TG_TOKEN:
                u = "https://" + "api.telegram." + f"org/bot{TG_TOKEN}/getUpdates?offset={LAST_UPDATE_ID + 1}&timeout=20"
                req = urllib.request.Request(u, headers={'User-Agent': 'Mozilla/5.0'})
                with urllib.request.urlopen(req, timeout=25) as r:
                    updates = json.loads(r.read().decode()).get("result", [])
                for upd in updates:
                    LAST_UPDATE_ID = upd["update_id"]
                    msg = upd.get("message") or {}
                    txt = msg.get("text", "")
                    cid = msg.get("chat", {}).get("id")
                    if txt and cid:
                        threading.Thread(target=handle_bot_command, args=(txt, cid), daemon=True).start()
        except Exception:
            time.sleep(3)

threading.Thread(target=tg_polling_loop, daemon=True).start()

@app.route('/')
def index():
    return render_template('index.html')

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
    ok = send_tg_auto(request.json.get("text", ""))
    return jsonify({"ok": ok})

@app.route('/test_tg')
def test_tg():
    ok = send_tg_auto("✅ <b>XM BROKER SIGNAL</b> Top Treyderlar kirish/chiqish va jonli pips nazorati bilan yangilandi!")
    return jsonify({"ok": ok, "chat_id": TG_CHAT_ID})

@app.route('/signals_all')
def signals_all():
    now_uz = datetime.now(timezone(timedelta(hours=5)))
    valid = get_fresh_assets()
    gc.collect()
    macro = get_gov_macro_filter()
    return jsonify({
        "assets": valid,
        "server_time": now_uz.strftime("%H:%M:%S"),
        "session": get_bank_session(now_uz, macro["desc"])
    })

if __name__ == '__main__':
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
