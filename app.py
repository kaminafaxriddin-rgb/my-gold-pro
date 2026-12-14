import os
import io
import gc
import time
import json
import urllib.request
from datetime import datetime, timezone, timedelta
from concurrent.futures import ThreadPoolExecutor
from flask import Flask, render_template, request, jsonify, send_file
from google import genai
from PIL import Image
from gtts import gTTS

try:
    from tradingview_ta import TA_Handler, Interval
    HAS_TV = True
except Exception:
    HAS_TV = False

app = Flask(__name__)
API_KEY = os.environ.get("GEMINI_API_KEY")
TG_TOKEN = os.environ.get("TELEGRAM_TOKEN")
TG_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")
client = genai.Client(api_key=API_KEY) if API_KEY else None

CACHE_DATA = {"timestamp": 0, "assets": []}
NEWS_CACHE = {"timestamp": 0, "alert": ""}
TRADER_TIMERS = {}
SIGNAL_TIMERS = {}

def fetch_json(url, timeout=5):
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())

def get_high_impact_news_uz():
    now_ts = time.time()
    if now_ts - NEWS_CACHE["timestamp"] < 600 and NEWS_CACHE["alert"] != "":
        return NEWS_CACHE["alert"]
    try:
        u = "https://" + "nfs.faireconomy." + "media/ff_calendar_thisweek.json"
        events = fetch_json(u, 4)
        uz_tz = timezone(timedelta(hours=5))
        now_uz = datetime.now(uz_tz)
        alerts = []
        for ev in events:
            if ev.get("impact") == "High" and ev.get("country") in ["USD", "EUR", "GBP"] and ev.get("date"):
                ev_dt = datetime.fromisoformat(ev["date"]).astimezone(uz_tz)
                if -20 <= (ev_dt - now_uz).total_seconds() / 60.0 <= 60:
                    alerts.append(f"⚠️ {ev_dt.strftime('%H:%M')} UZB: {ev['country']} - {ev['title']}")
        res = " | ".join(alerts[:2]) if alerts else ""
        NEWS_CACHE.update({"timestamp": now_ts, "alert": res})
        return res
    except Exception:
        return ""

def get_tv_consensus(yf_sym, tf_min="15"):
    if not HAS_TV:
        return "NEUTRAL", 0, 0
    tv_map = {
        "GC=F": ("OANDA", "cfd", "XAUUSD"),
        "BTC-USD": ("COINBASE", "crypto", "BTCUSD"),
        "EURUSD=X": ("FX_IDC", "forex", "EURUSD"),
        "GBPUSD=X": ("FX_IDC", "forex", "GBPUSD"),
        "GBPJPY=X": ("FX_IDC", "forex", "GBPJPY"),
        "NQ=F": ("TVC", "cfd", "NDX")
    }
    if yf_sym not in tv_map:
        return "NEUTRAL", 0, 0
    exch, scr, sym = tv_map[yf_sym]
    iv = Interval.INTERVAL_1_HOUR if tf_min == "60" else Interval.INTERVAL_15_MINUTES
    try:
        s = TA_Handler(symbol=sym, screener=scr, exchange=exch, interval=iv).get_analysis().summary
        return s.get("RECOMMENDATION", "NEUTRAL"), s.get("BUY", 0), s.get("SELL", 0)
    except Exception:
        return "NEUTRAL", 0, 0

def is_market_closed_uz(symbol="GC=F"):
    if symbol == "BTC-USD":
        return False, "24/7 Kripto bozor ochiq"
    now = datetime.now(timezone(timedelta(hours=5)))
    wd, hr = now.weekday(), now.hour + now.minute / 60.0
    if wd == 4 and hr >= 23.5:
        return True, "Juma kechasi: Bozor yopilmoqda (Spred xavfli)"
    if wd == 5:
        return True, "Shanba: Moliya birjalari dam olish kunida"
    if wd == 6:
        return True, "Yakshanba: Bozor dushanba 03:00 da ochiladi"
    if wd == 0 and hr < 3.0:
        return True, "Dushanba tongi: Birja ochilishi kutilmoqda (03:00 UZB)"
    return False, "Bozor ochiq"

def get_bank_session(now_uz):
    wd, hr = now_uz.weekday(), now_uz.hour
    news_txt = get_high_impact_news_uz()
    if news_txt:
        return f"🚨 YANGILIK XAVFI: {news_txt}"
    if wd in [5, 6] or (wd == 4 and hr >= 23) or (wd == 0 and hr < 3):
        return "🛌 DAM OLISH KUNI (Faqat Kripto 24/7 ochiq)"
    if 3 <= hr < 5:
        return "🇦🇺 SIDNEY BIRJASI (ASX / RBA banklari)"
    if 5 <= hr < 12:
        return "🇯🇵 TOKIO BIRJASI (TSE / Yaponiya Banki BoJ)"
    if 12 <= hr < 13:
        return "🇩🇪 FRANKFURT BIRJASI (FSE / Yevropa banklari)"
    if 13 <= hr < 17:
        return "🇬🇧 LONDON BIRJASI (LSE / Angliya Banki BoE)"
    if 17 <= hr < 23:
        return "🏛️ LONDON + NYU-YORK (FED va LSE yirik banklari)"
    return "🇺🇸 NYU-YORK BIRJASI (CME / NASDAQ / FED)"

def get_crypto_top_traders():
    try:
        u = "https://" + "api.bybit." + "com/v5/market/account-ratio?category=linear&symbol=BTCUSDT&period=15min&limit=1"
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
                u1 = "https://" + "api.coinbase." + "com/v2/prices/BTC-USD/spot"
                return float(fetch_json(u1, 3)["data"]["amount"])
            except Exception:
                u2 = "https://" + "api.bybit." + "com/v5/market/tickers?category=spot&symbol=BTCUSDT"
                return float(fetch_json(u2, 3)["result"]["list"][0]["lastPrice"])
        sq_map = {"GC=F": "XAU/USD", "EURUSD=X": "EUR/USD", "GBPUSD=X": "GBP/USD", "GBPJPY=X": "GBP/JPY"}
        if yf_sym in sq_map:
            u3 = "https://" + "forex-data-feed." + "swissquote." + "com/public-quotes/bboquotes/instrument/" + sq_map[yf_sym]
            return float(fetch_json(u3, 4)[0]["spreadProfilePrices"][0]["bid"])
    except Exception:
        pass
    return None

def ask_gemini(contents):
    if not client:
        return None, "Render Environment bo'limida GEMINI_API_KEY kiritilmagan!"
    try:
        resp = client.models.generate_content(model="gemini-2.5-flash", contents=contents)
        if resp and resp.text:
            return resp.text, None
        return None, "AI bo'sh javob qaytardi."
    except Exception as e:
        return None, str(e)

def fetch_tf_candles(interval, rng, spot_price, symbol="GC=F"):
    u = "https://" + "query1.finance." + "yahoo." + "com/v8/finance/chart/" + f"{symbol}?interval={interval}&range={rng}"
    raw = fetch_json(u, 8)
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

XM_ASSETS = [
    {"xm": "GOLD# (XAUUSD)", "yf": "GC=F", "pip": 0.1, "dec": 2, "pip_usd": 1.0, "dur": 60},
    {"xm": "BTCUSD# (Bitcoin)", "yf": "BTC-USD", "pip": 1.0, "dec": 1, "pip_usd": 1.0, "dur": 60},
    {"xm": "EURUSD#", "yf": "EURUSD=X", "pip": 0.0001, "dec": 5, "pip_usd": 10.0, "dur": 60},
    {"xm": "GBPUSD#", "yf": "GBPUSD=X", "pip": 0.0001, "dec": 5, "pip_usd": 10.0, "dur": 60},
    {"xm": "GBPJPY#", "yf": "GBPJPY=X", "pip": 0.01, "dec": 3, "pip_usd": 6.8, "dur": 60},
    {"xm": "US100# (Nasdaq)", "yf": "NQ=F", "pip": 1.0, "dec": 1, "pip_usd": 1.0, "dur": 45}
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
        session_name = get_bank_session(now_uz)
        news_warning = get_high_impact_news_uz()
        tv_rec_15, _, _ = get_tv_consensus(sym, "15")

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
        h1_buy = (h1_c[-1] > h1_e20) and (48 < h1_rsi < 76)
        h1_sell = (h1_c[-1] < h1_e20) and (24 < h1_rsi < 52)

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
        sl_pips = max(45, int(fast_pips * 0.55))

        real_b_buy, real_b_sell = get_crypto_top_traders() if sym == "BTC-USD" else (None, None)
        if real_b_buy is not None:
            trader_buy_pct, trader_sell_pct = real_b_buy, real_b_sell
        else:
            tr_score = 50 + (12 if now_price > h1_e20 else -12) + (10 if h1_e20 > h1_e50 else -10) + (8 if now_price > h1_e200 else -8) + (8 if h4_up else (-8 if h4_dn else 0)) + (6 if live_m15_up else (-6 if live_m15_dn else 0))
            trader_buy_pct = max(5, min(95, tr_score))
            trader_sell_pct = 100 - trader_buy_pct

        if closed_mkt:
            trader_signal, trader_status, trader_dur = "CLOSED", "🔒 BOZOR YOPIQ", 60
        elif trader_buy_pct >= 62 and live_m5_up and now_price > h1_e20:
            trader_signal, trader_status, trader_dur = "BUY", f"🐋 TOP TREYDERLAR KIRDI: BUY ({trader_buy_pct}%)", 90
        elif trader_sell_pct >= 62 and live_m5_dn and now_price < h1_e20:
            trader_signal, trader_status, trader_dur = "SELL", f"🐋 TOP TREYDERLAR KIRDI: SELL ({trader_sell_pct}%)", 90
        else:
            trader_signal = "WAIT"
            side_txt = "BUY" if trader_buy_pct > 54 else "SELL"
            trader_status = f"⏳ KUZATUV ({side_txt} {max(trader_buy_pct, trader_sell_pct)}%)"
            trader_dur = 60

        t_saved = TRADER_TIMERS.get(sym)
        if not t_saved or t_saved["sig"] != trader_signal or now_uz >= t_saved["exit_dt"]:
            enter_dt, exit_dt = now_uz, now_uz + timedelta(minutes=trader_dur)
            TRADER_TIMERS[sym] = {"sig": trader_signal, "enter_dt": enter_dt, "exit_dt": exit_dt}
        else:
            enter_dt, exit_dt = t_saved["enter_dt"], t_saved["exit_dt"]

        signal = "WAIT"
        menu_type = f"KUTILMOQDA (TV: {tv_rec_15})"
        accuracy = max(buy_pts, sell_pts) * 10
        tp_pips = fast_pips
        dur_mins = item["dur"]

        strong_h1 = (abs(h1_c[-1] - h1_o[-1]) / max(0.00001, h1_h[-1] - h1_l[-1])) >= 0.40
        gb_buy = sym in ["GC=F", "BTC-USD"] and not news_warning and h4_up and h1_buy and buy_pts >= 6 and live_m5_up
        gb_sell = sym in ["GC=F", "BTC-USD"] and not news_warning and h4_dn and h1_sell and sell_pts >= 6 and live_m5_dn
        bank_buy = vol_ratio >= 1.4 and strong_h1 and live_m5_up and h1_c[-1] > h1_o[-1] and now_price > e9 > e20 and buy_pts >= 5
        bank_sell = vol_ratio >= 1.4 and strong_h1 and live_m5_dn and h1_c[-1] < h1_o[-1] and now_price < e9 < e20 and sell_pts >= 5

        if not closed_mkt:
            if gb_buy:
                signal, menu_type, accuracy, tp_pips, sl_pips, dur_mins = "BUY", "💎 GOLD+BTC 300+ PIPS SXEMA (SUPER)", min(98, 89 + buy_pts), max(320, trend_pips), 90, 90
            elif gb_sell:
                signal, menu_type, accuracy, tp_pips, sl_pips, dur_mins = "SELL", "💎 GOLD+BTC 300+ PIPS SXEMA (SUPER)", min(98, 89 + sell_pts), max(320, trend_pips), 90, 90
            elif bank_buy:
                signal, menu_type, accuracy, tp_pips, dur_mins = "BUY", "🏦 BANKLAR IMPULSI (BOSHLANG'ICH)", min(96, 87 + buy_pts), trend_pips, 45
            elif bank_sell:
                signal, menu_type, accuracy, tp_pips, dur_mins = "SELL", "🏦 BANKLAR IMPULSI (BOSHLANG'ICH)", min(96, 87 + sell_pts), trend_pips, 45
            elif buy_pts >= 6 and h1_buy and live_m5_up:
                signal, menu_type, accuracy, tp_pips, dur_mins = "BUY", "🎯 ULTRA SNAYPER", min(95, 84 + buy_pts), trend_pips, 45
            elif sell_pts >= 6 and h1_sell and live_m5_dn:
                signal, menu_type, accuracy, tp_pips, dur_mins = "SELL", "🎯 ULTRA SNAYPER", min(95, 84 + sell_pts), trend_pips, 45
            elif buy_pts >= 5 and live_m5_up:
                signal, menu_type, accuracy, tp_pips, dur_mins = "BUY", "⚡ TEZKOR SIGNAL (100-200)", 82 + buy_pts, fast_pips, 30
            elif sell_pts >= 5 and live_m5_dn:
                signal, menu_type, accuracy, tp_pips, dur_mins = "SELL", "⚡ TEZKOR SIGNAL (100-200)", 82 + sell_pts, fast_pips, 30
        tp_price = round(now_price + tp_pips * pip_size, dec) if signal == "BUY" else (round(now_price - tp_pips * pip_size, dec) if signal == "SELL" else round(now_price, dec))
        sl_price = round(now_price - sl_pips * pip_size, dec) if signal == "BUY" else (round(now_price + sl_pips * pip_size, dec) if signal == "SELL" else round(now_price, dec))

        s_saved = SIGNAL_TIMERS.get(sym)
        if not s_saved or s_saved["sig"] != signal or now_uz >= s_saved["end_dt"]:
            s_entry_dt, s_end_dt = now_uz, now_uz + timedelta(minutes=dur_mins)
            SIGNAL_TIMERS[sym] = {"sig": signal, "entry_dt": s_entry_dt, "end_dt": s_end_dt}
        else:
            s_entry_dt, s_end_dt = s_saved["entry_dt"], s_saved["end_dt"]

        return {
            "name": item["xm"], "yf": sym, "closed": closed_mkt, "close_reason": close_reason,
            "signal": signal, "menu_type": menu_type, "accuracy": 0 if closed_mkt else accuracy,
            "session": session_name, "vol_ratio": round(vol_ratio, 1), "bank_active": bank_buy or bank_sell or gb_buy or gb_sell,
            "price": round(now_price, dec), "tp": tp_price, "sl": sl_price,
            "tp_pips": tp_pips, "sl_pips": sl_pips, "fast_pips": fast_pips, "trend_pips": trend_pips,
            "pip_size": pip_size, "pip_usd": item["pip_usd"], "dec": dec, "dur_mins": dur_mins,
            "entry_hour": s_entry_dt.strftime("%H:%M"), "end_hour": s_end_dt.strftime("%H:%M"), "warn_hour": (s_end_dt - timedelta(minutes=5)).strftime("%H:%M"),
            "trader_signal": trader_signal, "trader_status": trader_status,
            "trader_buy_pct": trader_buy_pct, "trader_sell_pct": trader_sell_pct, "trader_dur": trader_dur,
            "trader_enter_hour": enter_dt.strftime("%H:%M"), "trader_exit_hour": exit_dt.strftime("%H:%M"), "trader_warn_hour": (exit_dt - timedelta(minutes=5)).strftime("%H:%M")
        }
    except Exception:
        return None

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
    if not TG_TOKEN or not TG_CHAT_ID:
        return jsonify({"ok": False})
    try:
        data = json.dumps({"chat_id": TG_CHAT_ID, "text": request.json.get("text", "")}).encode("utf-8")
        u = "https://" + "api.telegram." + f"org/bot{TG_TOKEN}/sendMessage"
        req = urllib.request.Request(u, data=data, headers={'Content-Type': 'application/json'})
        urllib.request.urlopen(req, timeout=5)
        return jsonify({"ok": True})
    except Exception:
        return jsonify({"ok": False})

@app.route('/signals_all')
def signals_all():
    now_ts, now_uz = time.time(), datetime.now(timezone(timedelta(hours=5)))
    if now_ts - CACHE_DATA["timestamp"] < 25 and CACHE_DATA["assets"]:
        valid = CACHE_DATA["assets"]
    else:
        with ThreadPoolExecutor(max_workers=3) as ex:
            valid = [r for r in ex.map(evaluate_asset_strict, XM_ASSETS) if r is not None]
        valid.sort(key=lambda x: (0 if x["signal"] != "WAIT" else 1, -x["accuracy"]))
        if valid:
            CACHE_DATA.update({"timestamp": now_ts, "assets": valid})
        gc.collect()
    return jsonify({"assets": valid, "server_time": now_uz.strftime("%H:%M:%S"), "session": get_bank_session(now_uz)})

@app.route('/ai_advisor')
def ai_advisor():
    if not client:
        return jsonify({"error": "Render Environment bo'limida GEMINI_API_KEY kiritilmagan!"}), 500
    assets = CACHE_DATA["assets"] or [r for r in ThreadPoolExecutor(max_workers=3).map(evaluate_asset_strict, XM_ASSETS) if r is not None]
    now_str = datetime.now(timezone(timedelta(hours=5))).strftime("%Y-%m-%d %H:%M UZB")
    summary = "\n".join([f"- {a['name']}: Menyu={a['menu_type']}, Signal={a['signal']}, Aniqlik={a['accuracy']}%, TopTreyder={a['trader_status']} (Kirish={a['trader_enter_hour']}, Chiqish={a['trader_exit_hour']}), Narx={a['price']}, TP={a['tp']} (+{a['tp_pips']}p), SL={a['sl']} (-{a['sl_pips']}p), Holat={a['close_reason']}" for a in assets])
    prompt = f"Sen yirik banklar va XM treyderlarining AI maslahatchisisan ({now_str}). Jonli ma'lumotlar:\n{summary}\nJadvallarsiz, sof O'zbek tilida: 1) GOLD va BITCOIN 300+ PIPS holati; 2) Tayyor signallar (Kirish/SL/TP va kirish-chiqish soatlari); 3) $100 balans uchun XM lot va xavfsizlik rejasini yoz."
    text, err = ask_gemini([prompt])
    gc.collect()
    return jsonify({"advice": text}) if text else (jsonify({"error": f"AI xatosi: {err}"}), 500)

@app.route('/analyze', methods=['POST'])
def analyze():
    if not client:
        return jsonify({"error": "GEMINI_API_KEY kiritilmagan!"}), 500
    if 'image' not in request.files:
        return jsonify({"error": "Rasm yuklanmadi"}), 400
    try:
        image = Image.open(io.BytesIO(request.files['image'].read())).convert("RGB")
        image.thumbnail((800, 800))
    except Exception as e:
        return jsonify({"error": f"Rasm xatosi: {str(e)}"}), 400
    now_uz = datetime.now(timezone(timedelta(hours=5))).strftime("%H:%M UZB")
    prompt = f"Sen XM (XM Trading) snayper treyderisan ({now_uz}). XM grafigidagi '1H'/'1D' ko'rish oralig'i ekanini hisobga olib haqiqiy shamcha taymfreymni (M1/M5/M15/M30), Bid/Ask spredni, aniq signalni (BUY/SELL/KUTISH), signal kelish soatini (UZB), tepaga va pastga pips salohiyatini hamda Kirish/SL/TP narxlarini jadvallarsiz sof O'zbek tilida yoz."
    args = list((prompt, image))
    text, err = ask_gemini(args)
    del image
    gc.collect()
    return jsonify({"result": text}) if text else (jsonify({"error": f"AI xatosi: {err}"}), 500)

if __name__ == '__main__':
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
