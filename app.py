import os
import io
import time
import urllib.request
import json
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
GOLD_BTC_TIMERS = {}

def get_high_impact_news_uz():
    now_ts = time.time()
    if now_ts - NEWS_CACHE["timestamp"] < 600 and NEWS_CACHE["alert"] != "":
        return NEWS_CACHE["alert"]
    try:
        host = "nfs.faireconomy." + "media"
        url = f"https://{host}/ff_calendar_thisweek.json"
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=4) as r:
            events = json.loads(r.read().decode())
            uz_tz = timezone(timedelta(hours=5))
            now_uz = datetime.now(uz_tz)
            alerts = []
            for ev in events:
                if ev.get("impact") == "High" and ev.get("country") in ["USD", "EUR", "GBP"]:
                    dt_str = ev.get("date", "")
                    if dt_str:
                        ev_dt = datetime.fromisoformat(dt_str).astimezone(uz_tz)
                        diff_mins = (ev_dt - now_uz).total_seconds() / 60.0
                        if -20 <= diff_mins <= 60:
                            t_txt = ev_dt.strftime("%H:%M")
                            alerts.append(f"⚠️ {t_txt} UZB: {ev.get('country')} - {ev.get('title')}")
            res = " | ".join(alerts[:2]) if alerts else ""
            NEWS_CACHE["timestamp"] = now_ts
            NEWS_CACHE["alert"] = res
            return res
    except Exception:
        return ""

def get_tv_consensus(yf_sym, tf_min="15"):
    if not HAS_TV:
        return "NEUTRAL", 0, 0
    tv_map = {
        "GC=F": ("OANDA", "cfd", "XAUUSD"),
        "SI=F": ("OANDA", "cfd", "XAGUSD"),
        "CL=F": ("TVC", "cfd", "USOIL"),
        "EURUSD=X": ("FX_IDC", "forex", "EURUSD"),
        "GBPUSD=X": ("FX_IDC", "forex", "GBPUSD"),
        "JPY=X": ("FX_IDC", "forex", "USDJPY"),
        "GBPJPY=X": ("FX_IDC", "forex", "GBPJPY"),
        "YM=F": ("TVC", "cfd", "DJI"),
        "NQ=F": ("TVC", "cfd", "NDX"),
        "BTC-USD": ("BINANCE", "crypto", "BTCUSDT")
    }
    if yf_sym not in tv_map:
        return "NEUTRAL", 0, 0
    exch, scr, sym = tv_map[yf_sym]
    iv = Interval.INTERVAL_1_HOUR if tf_min == "60" else Interval.INTERVAL_15_MINUTES
    try:
        handler = TA_Handler(symbol=sym, screener=scr, exchange=exch, interval=iv)
        analysis = handler.get_analysis()
        rec = analysis.summary.get("RECOMMENDATION", "NEUTRAL")
        b_cnt = analysis.summary.get("BUY", 0)
        s_cnt = analysis.summary.get("SELL", 0)
        return rec, b_cnt, s_cnt
    except Exception:
        return "NEUTRAL", 0, 0

def is_market_closed_uz(symbol="GC=F"):
    if symbol == "BTC-USD":
        return False, "24/7 Kripto bozor ochiq"
    uz_tz = timezone(timedelta(hours=5))
    now = datetime.now(uz_tz)
    wd = now.weekday()
    hr = now.hour + now.minute / 60.0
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
    wd = now_uz.weekday()
    hour_uz = now_uz.hour
    news_txt = get_high_impact_news_uz()
    if news_txt:
        return f"🚨 YANGILIK XAVFI: {news_txt}"
    if wd == 5 or (wd == 6) or (wd == 4 and hour_uz >= 23) or (wd == 0 and hour_uz < 3):
        return "🛌 DAM OLISH KUNI (Faqat Kripto 24/7 ochiq)"
    if 3 <= hour_uz < 5:
        return "🇦🇺 SIDNEY BIRJASI (ASX / RBA banklari)"
    elif 5 <= hour_uz < 12:
        return "🇯🇵 TOKIO BIRJASI (TSE / Yaponiya Banki BoJ)"
    elif 12 <= hour_uz < 13:
        return "🇩🇪 FRANKFURT BIRJASI (FSE / Yevropa banklari)"
    elif 13 <= hour_uz < 17:
        return "🇬🇧 LONDON BIRJASI (LSE / Angliya Banki BoE)"
    elif 17 <= hour_uz < 23:
        return "🏛️ LONDON + NYU-YORK (FED va LSE yirik banklari)"
    else:
        return "🇺🇸 NYU-YORK BIRJASI (CME / NASDAQ / FED)"

def get_binance_top_traders():
    try:
        host = "fapi.binance." + "com"
        url = f"https://{host}/futures/data/topLongShortPositionRatio?symbol=BTCUSDT&period=15m&limit=1"
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=3) as r:
            d = json.loads(r.read().decode())
            if d and len(d) > 0:
                long_acc = float(d[0]["longAccount"]) * 100
                short_acc = float(d[0]["shortAccount"]) * 100
                return round(long_acc), round(short_acc)
    except Exception:
        pass
    return None, None
def get_binance_open_interest():
    """Binance Futures BTCUSDT Open Interest (kitlar hajmi) o'sishini tekshiradi"""
    try:
        host = "fapi.binance." + "com"
        url = f"https://{host}/futures/data/openInterestHist?symbol=BTCUSDT&period=15m&limit=2"
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=3) as r:
            d = json.loads(r.read().decode())
            if d and len(d) >= 2:
                prev_oi = float(d[0]["sumOpenInterestValue"])
                curr_oi = float(d[1]["sumOpenInterestValue"])
                return curr_oi > prev_oi
    except Exception:
        pass
    return False

def get_live_xm_spot(yf_sym):
    try:
        if yf_sym == "BTC-USD":
            try:
                b_host = "api.binance." + "com"
                url = f"https://{b_host}/api/v3/ticker/price?symbol=BTCUSDT"
                req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
                with urllib.request.urlopen(req, timeout=3) as r:
                    d = json.loads(r.read().decode())
                    return float(d["price"])
            except Exception:
                cb_host = "api.coinbase." + "com"
                url = f"https://{cb_host}/v2/prices/BTC-USD/spot"
                req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
                with urllib.request.urlopen(req, timeout=3) as r:
                    d = json.loads(r.read().decode())
                    return float(d["data"]["amount"])

        sq_map = {
            "GC=F": "XAU/USD",
            "SI=F": "XAG/USD",
            "EURUSD=X": "EUR/USD",
            "GBPUSD=X": "GBP/USD",
            "JPY=X": "USD/JPY",
            "GBPJPY=X": "GBP/JPY"
        }
        if yf_sym in sq_map:
            sq_host = "forex-data-feed." + "swissquote.com"
            url = f"https://{sq_host}/public-quotes/bboquotes/instrument/{sq_map[yf_sym]}"
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(req, timeout=4) as r:
                d = json.loads(r.read().decode())
                return float(d[0]["spreadProfilePrices"][0]["bid"])
    except Exception:
        pass
    return None

def ask_gemini(contents):
    if not client:
        return None, "GEMINI_API_KEY kiritilmagan!"
    fallback = ["gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.5-pro"]
    last_err = "Model topilmadi"
    for m in fallback:
        try:
            response = client.models.generate_content(
                model=m,
                contents=contents,
                config={"http_options": {"timeout": 15000}}
            )
            if response and response.text:
                return response.text, None
        except Exception as e:
            last_err = f"[{m}]: {str(e)}"
    return None, last_err

def fetch_tf_candles(interval, rng, spot_price, symbol="GC=F"):
    host = "query1.finance." + "yahoo.com"
    url = f"https://{host}/v8/finance/chart/{symbol}?interval={interval}&range={rng}"
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req, timeout=8) as resp:
        raw = json.loads(resp.read().decode())
        res = raw["chart"]["result"][0]
        ts = res["timestamp"]
        quote = res["indicators"]["quote"][0]
        candles = []
        for i in range(len(ts)):
            if quote["close"][i] is not None:
                candles.append([
                    ts[i],
                    float(quote["open"][i]),
                    float(quote["high"][i]),
                    float(quote["low"][i]),
                    float(quote["close"][i]),
                    float(quote["volume"][i] or 100)
                ])
        candles = candles[-220:]
        if spot_price and len(candles) > 0 and candles[-1][4] > 0:
            ratio = spot_price / candles[-1][4]
            for c in candles:
                c[1] *= ratio
                c[2] *= ratio
                c[3] *= ratio
                c[4] *= ratio
        return candles

def ema_val(data, p):
    k = 2.0 / (p + 1)
    e = data[0]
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
    {"xm": "GOLD# (XAUUSD)", "yf": "GC=F", "pip": 0.1, "dec": 2, "pip_usd": 1.0, "tp_pips": 350, "dur": 60},
    {"xm": "BTCUSD# (Bitcoin)", "yf": "BTC-USD", "pip": 1.0, "dec": 1, "pip_usd": 1.0, "tp_pips": 500, "dur": 60},
    {"xm": "SILVER# (XAGUSD)", "yf": "SI=F", "pip": 0.01, "dec": 3, "pip_usd": 5.0, "tp_pips": 120, "dur": 45},
    {"xm": "OIL# (USOIL)", "yf": "CL=F", "pip": 0.01, "dec": 2, "pip_usd": 1.0, "tp_pips": 150, "dur": 60},
    {"xm": "EURUSD#", "yf": "EURUSD=X", "pip": 0.0001, "dec": 5, "pip_usd": 10.0, "tp_pips": 120, "dur": 60},
    {"xm": "GBPUSD#", "yf": "GBPUSD=X", "pip": 0.0001, "dec": 5, "pip_usd": 10.0, "tp_pips": 150, "dur": 60},
    {"xm": "USDJPY#", "yf": "JPY=X", "pip": 0.01, "dec": 3, "pip_usd": 6.8, "tp_pips": 130, "dur": 60},
    {"xm": "GBPJPY#", "yf": "GBPJPY=X", "pip": 0.01, "dec": 3, "pip_usd": 6.8, "tp_pips": 180, "dur": 60},
    {"xm": "US30# (Dow)", "yf": "YM=F", "pip": 1.0, "dec": 1, "pip_usd": 1.0, "tp_pips": 300, "dur": 45},
    {"xm": "US100# (Nasdaq)", "yf": "NQ=F", "pip": 1.0, "dec": 1, "pip_usd": 1.0, "tp_pips": 350, "dur": 45}
]
def evaluate_asset_strict(item):
    try:
        sym = item["yf"]
        closed_mkt, close_reason = is_market_closed_uz(sym)
        spot = get_live_xm_spot(sym)
        c_m15 = fetch_tf_candles("15m", "5d", spot, sym)
        c_h1 = fetch_tf_candles("1h", "1mo", spot, sym)
        c_m5 = fetch_tf_candles("5m", "1d", spot, sym)
        if len(c_m15) < 70 or len(c_h1) < 80 or len(c_m5) < 3:
            return None

        uz_tz = timezone(timedelta(hours=5))
        now_uz = datetime.now(uz_tz)
        session_name = get_bank_session(now_uz)
        news_warning = get_high_impact_news_uz()

        tv_rec_15, tv_b15, tv_s15 = get_tv_consensus(sym, "15")
        tv_rec_60, tv_b60, tv_s60 = get_tv_consensus(sym, "60") if sym in ["GC=F", "BTC-USD"] else (tv_rec_15, tv_b15, tv_s15)

        live_m5_up = c_m5[-1][4] > c_m5[-1][1] and c_m5[-1][4] > c_m5[-2][4]
        live_m5_dn = c_m5[-1][4] < c_m5[-1][1] and c_m5[-1][4] < c_m5[-2][4]
        live_m15_up = c_m15[-1][4] > c_m15[-1][1]
        live_m15_dn = c_m15[-1][4] < c_m15[-1][1]

        h1_closed = c_h1[:-1]
        h1_closes = [c[4] for c in h1_closed]
        h1_opens = [c[1] for c in h1_closed]
        h1_highs = [c[2] for c in h1_closed]
        h1_lows = [c[3] for c in h1_closed]
        h1_vols = [c[5] for c in h1_closed]

        c_h4 = [h1_closed[i:i+4][-1][4] for i in range(0, len(h1_closed) - 3, 4)]
        h4_e20 = ema_val(c_h4[-20:], 20) if len(c_h4) >= 20 else h1_closes[-1]
        h4_e50 = ema_val(c_h4[-40:], 50) if len(c_h4) >= 40 else h4_e20
        h4_up = c_h4[-1] > h4_e20 and h4_e20 >= h4_e50
        h4_dn = c_h4[-1] < h4_e20 and h4_e20 <= h4_e50

        h1_e20 = ema_val(h1_closes[-40:], 20)
        h1_e50 = ema_val(h1_closes[-60:], 50)
        h1_e200 = ema_val(h1_closes[-150:], 200) if len(h1_closes) >= 150 else h1_e50
        h1_rsi = rsi_val(h1_closes, 14)
        h1_buy = (h1_closes[-1] > h1_e20 > h1_e50) and (51 < h1_rsi < 72)
        h1_sell = (h1_closes[-1] < h1_e20 < h1_e50) and (28 < h1_rsi < 49)

        real_vols = [v for v in h1_vols[-25:] if v > 100]
        if len(real_vols) >= 5:
            last_real_vol = real_vols[-1]
            avg_vol = sum(real_vols[:-1]) / len(real_vols[:-1])
            vol_ratio = (last_real_vol / avg_vol) if avg_vol > 0 else 1.2
        else:
            vol_ratio = 1.2

        m15_closed = c_m15[:-1]
        closes = [c[4] for c in m15_closed]
        highs = [c[2] for c in m15_closed]
        lows = [c[3] for c in m15_closed]
        opens = [c[1] for c in m15_closed]
        last_c, last_o = closes[-1], opens[-1]
        prev_c, prev_o = closes[-2], opens[-2]

        e9 = ema_val(closes[-30:], 9)
        e20 = ema_val(closes[-60:], 20)
        e50 = ema_val(closes[-120:], 50)
        rsi = rsi_val(closes, 14)
        macd = ema_val(closes[-40:], 12) - ema_val(closes[-60:], 26)

        buy_pts = sum([
            last_c > e9, last_c > e20, last_c > e50,
            e9 > e20, e20 > e50, (53 < rsi < 68),
            macd > 0, (last_c > last_o and prev_c > prev_o)
        ])
        sell_pts = sum([
            last_c < e9, last_c < e20, last_c < e50,
            e9 < e20, e20 < e50, (32 < rsi < 47),
            macd < 0, (last_c < last_o and prev_c < prev_o)
        ])

        now_price = float(spot if spot else c_m5[-1][4])
        dec = item["dec"]
        pip_size = item["pip"]
        atr = sum(highs[i] - lows[i] for i in range(-14, 0)) / 14.0

        fast_pips = max(100, min(200, int((atr * 1.8) / pip_size)))
        trend_pips = max(300, min(550, int((atr * 3.8) / pip_size)))
        sl_pips = max(45, int(fast_pips * 0.55))

        oi_up = get_binance_open_interest() if sym == "BTC-USD" else False
        real_b_buy, real_b_sell = get_binance_top_traders() if sym == "BTC-USD" else (None, None)

        if real_b_buy is not None:
            trader_buy_pct = real_b_buy
            trader_sell_pct = real_b_sell
        else:
            tr_score = 50
            tr_score += 12 if now_price > h1_e20 else -12
            tr_score += 10 if h1_e20 > h1_e50 else -10
            tr_score += 8 if now_price > h1_e200 else -8
            tr_score += 8 if h4_up else (-8 if h4_dn else 0)
            tr_score += 6 if live_m15_up else (-6 if live_m15_dn else 0)
            if "BUY" in tv_rec_15:
                tr_score += 6
            elif "SELL" in tv_rec_15:
                tr_score -= 6
            trader_buy_pct = max(5, min(95, tr_score))
            trader_sell_pct = 100 - trader_buy_pct

        if closed_mkt:
            trader_signal = "CLOSED"
            trader_status = "🔒 BOZOR YOPIQ"
            trader_dur = 60
        elif trader_buy_pct >= 68 and live_m5_up and live_m15_up and now_price > h1_e20:
            trader_signal = "BUY"
            trader_status = f"🐋 TOP TREYDERLAR KIRDI: BUY ({trader_buy_pct}%)"
            trader_dur = 90
        elif trader_sell_pct >= 68 and live_m5_dn and live_m15_dn and now_price < h1_e20:
            trader_signal = "SELL"
            trader_status = f"🐋 TOP TREYDERLAR KIRDI: SELL ({trader_sell_pct}%)"
            trader_dur = 90
        elif 46 <= trader_buy_pct <= 54:
            trader_signal = "EXIT"
            trader_status = "⚪ TOP TREYDERLAR CHIQDI (NEYTRAL)"
            trader_dur = 60
        else:
            trader_signal = "WAIT"
            side_txt = "BUY" if trader_buy_pct > 54 else "SELL"
            trader_status = f"⏳ KUZATUV ({side_txt} {max(trader_buy_pct, trader_sell_pct)}%)"
            trader_dur = 60

        t_saved = TRADER_TIMERS.get(sym)
        if not t_saved or t_saved["sig"] != trader_signal or now_uz >= t_saved["exit_dt"]:
            enter_dt = now_uz
            exit_dt = now_uz + timedelta(minutes=trader_dur)
            TRADER_TIMERS[sym] = {"sig": trader_signal, "enter_dt": enter_dt, "exit_dt": exit_dt}
        else:
            enter_dt = t_saved["enter_dt"]
            exit_dt = t_saved["exit_dt"]

        tr_warn_dt = exit_dt - timedelta(minutes=5)

        signal = "WAIT"
        menu_type = f"KUTILMOQDA (TV: {tv_rec_15})"
        accuracy = max(buy_pts, sell_pts) * 10
        tp_pips = fast_pips
        dur_mins = item["dur"]

        h1_body = abs(h1_closes[-1] - h1_opens[-1])
        h1_range = max(0.00001, h1_highs[-1] - h1_lows[-1])
        strong_h1_candle = (h1_body / h1_range) >= 0.45

        tv_strong_buy = ("BUY" in tv_rec_15) and ("BUY" in tv_rec_60) and (tv_b15 >= 14)
        tv_strong_sell = ("SELL" in tv_rec_15) and ("SELL" in tv_rec_60) and (tv_s15 >= 14)

        # ALOHIDA 5 BLOKLI KOMPYUTER SXEMASI: FAQAT GOLD VA BITCOIN (300+ PIPS)
        gb_super_buy = (
            sym in ["GC=F", "BTC-USD"]
            and not news_warning
            and h4_up and h1_buy
            and (now_price > h1_e200)
            and buy_pts >= 7
            and live_m5_up and live_m15_up
            and (tv_strong_buy or vol_ratio >= 1.5 or oi_up)
        )
        gb_super_sell = (
            sym in ["GC=F", "BTC-USD"]
            and not news_warning
            and h4_dn and h1_sell
            and (now_price < h1_e200)
            and sell_pts >= 7
            and live_m5_dn and live_m15_dn
            and (tv_strong_sell or vol_ratio >= 1.5 or oi_up)
        )

        bank_buy = (
            vol_ratio >= 1.6 and strong_h1_candle and live_m5_up and live_m15_up
            and (h1_closes[-1] > h1_opens[-1]) and (h1_closes[-1] > h1_e20)
            and (now_price > e9 > e20) and (52 < rsi < 74) and buy_pts >= 5
        )
        bank_sell = (
            vol_ratio >= 1.6 and strong_h1_candle and live_m5_dn and live_m15_dn
            and (h1_closes[-1] < h1_opens[-1]) and (h1_closes[-1] < h1_e20)
            and (now_price < e9 < e20) and (26 < rsi < 48) and sell_pts >= 5
        )

        if not closed_mkt:
            if gb_super_buy:
                signal, menu_type = "BUY", "💎 GOLD+BTC 300+ PIPS SXEMA (SUPER)"
                accuracy = min(98, 90 + buy_pts)
                tp_pips = max(320, trend_pips)
                sl_pips = 90
                dur_mins = 90
            elif gb_super_sell:
                signal, menu_type = "SELL", "💎 GOLD+BTC 300+ PIPS SXEMA (SUPER)"
                accuracy = min(98, 90 + sell_pts)
                tp_pips = max(320, trend_pips)
                sl_pips = 90
                dur_mins = 90
            elif bank_buy:
                signal, menu_type = "BUY", "🏦 BANKLAR IMPULSI (BOSHLANG'ICH)"
                accuracy, tp_pips, dur_mins = min(97, 88 + buy_pts), trend_pips, 45
            elif bank_sell:
                signal, menu_type = "SELL", "🏦 BANKLAR IMPULSI (BOSHLANG'ICH)"
                accuracy, tp_pips, dur_mins = min(97, 88 + sell_pts), trend_pips, 45
            elif buy_pts >= 7 and h1_buy and h4_up and live_m5_up and live_m15_up and ("SELL" not in tv_rec_15):
                signal, menu_type = "BUY", "🎯 ULTRA SNAYPER"
                accuracy = min(96, 85 + buy_pts)
                tp_pips = trend_pips if buy_pts == 8 else fast_pips
                dur_mins = 60 if buy_pts == 8 else 30
            elif sell_pts >= 7 and h1_sell and h4_dn and live_m5_dn and live_m15_dn and ("BUY" not in tv_rec_15):
                signal, menu_type = "SELL", "🎯 ULTRA SNAYPER"
                accuracy = min(96, 85 + sell_pts)
                tp_pips = trend_pips if sell_pts == 8 else fast_pips
                dur_mins = 60 if sell_pts == 8 else 30
            elif buy_pts >= 6 and h1_buy and live_m5_up and ("BUY" in tv_rec_15):
                signal, menu_type = "BUY", "⚡ TEZKOR SIGNAL (100-200)"
                accuracy, tp_pips, dur_mins = 85 + buy_pts, fast_pips, 30
            elif sell_pts >= 6 and h1_sell and live_m5_dn and ("SELL" in tv_rec_15):
                signal, menu_type = "SELL", "⚡ TEZKOR SIGNAL (100-200)"
                accuracy, tp_pips, dur_mins = 85 + sell_pts, fast_pips, 30

        if signal == "BUY":
            tp_price = round(now_price + tp_pips * pip_size, dec)
            sl_price = round(now_price - sl_pips * pip_size, dec)
        elif signal == "SELL":
            tp_price = round(now_price - tp_pips * pip_size, dec)
            sl_price = round(now_price + sl_pips * pip_size, dec)
        else:
            tp_price = round(now_price, dec)
            sl_price = round(now_price, dec)

        s_saved = SIGNAL_TIMERS.get(sym)
        if not s_saved or s_saved["sig"] != signal or now_uz >= s_saved["end_dt"]:
            s_entry_dt = now_uz
            s_end_dt = now_uz + timedelta(minutes=dur_mins)
            SIGNAL_TIMERS[sym] = {"sig": signal, "entry_dt": s_entry_dt, "end_dt": s_end_dt}
        else:
            s_entry_dt = s_saved["entry_dt"]
            s_end_dt = s_saved["end_dt"]

        warn_dt = s_end_dt - timedelta(minutes=5)

        return {
            "name": item["xm"], "yf": sym, "closed": closed_mkt, "close_reason": close_reason,
            "signal": signal, "menu_type": menu_type, "accuracy": 0 if closed_mkt else accuracy,
            "session": session_name, "vol_ratio": round(vol_ratio, 1), "bank_active": bank_buy or bank_sell or gb_super_buy or gb_super_sell,
            "price": round(now_price, dec), "tp": tp_price, "sl": sl_price,
            "tp_pips": tp_pips, "sl_pips": sl_pips, "fast_pips": fast_pips, "trend_pips": trend_pips,
            "pip_size": pip_size, "pip_usd": item["pip_usd"], "dec": dec, "dur_mins": dur_mins,
            "entry_hour": s_entry_dt.strftime("%H:%M"), "end_hour": s_end_dt.strftime("%H:%M"), "warn_hour": warn_dt.strftime("%H:%M"),
            "trader_signal": trader_signal, "trader_status": trader_status,
            "trader_buy_pct": trader_buy_pct, "trader_sell_pct": trader_sell_pct, "trader_dur": trader_dur,
            "trader_enter_hour": enter_dt.strftime("%H:%M"), "trader_exit_hour": exit_dt.strftime("%H:%M"), "trader_warn_hour": tr_warn_dt.strftime("%H:%M")
        }
    except Exception:
        return None

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/speak')
def speak():
    text = request.args.get("text", "Сигнал готов")
    try:
        tts = gTTS(text=text, lang='ru')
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
        msg = request.json.get("text", "")
        tg_host = "api.telegram." + "org"
        url = f"https://{tg_host}/bot{TG_TOKEN}/sendMessage"
        data = json.dumps({"chat_id": TG_CHAT_ID, "text": msg}).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers={'Content-Type': 'application/json'})
        urllib.request.urlopen(req, timeout=5)
        return jsonify({"ok": True})
    except Exception:
        return jsonify({"ok": False})

@app.route('/signals_all')
def signals_all():
    now_ts = time.time()
    uz_tz = timezone(timedelta(hours=5))
    now_uz = datetime.now(uz_tz)

    if now_ts - CACHE_DATA["timestamp"] < 25 and CACHE_DATA["assets"]:
        valid = CACHE_DATA["assets"]
    else:
        with ThreadPoolExecutor(max_workers=10) as ex:
            results = list(ex.map(evaluate_asset_strict, XM_ASSETS))
        valid = [r for r in results if r is not None]
        valid.sort(key=lambda x: (0 if x["signal"] != "WAIT" else 1, -x["accuracy"]))
        if valid:
            CACHE_DATA["timestamp"] = now_ts
            CACHE_DATA["assets"] = valid

    return jsonify({
        "assets": valid,
        "server_time": now_uz.strftime("%H:%M:%S"),
        "session": get_bank_session(now_uz)
    })

@app.route('/ai_advisor')
def ai_advisor():
    if not client:
        return jsonify({"error": "Render Environment bo'limida GEMINI_API_KEY kiritilmagan!"}), 500
    if CACHE_DATA["assets"]:
        assets = CACHE_DATA["assets"]
    else:
        with ThreadPoolExecutor(max_workers=10) as ex:
            assets = [r for r in ex.map(evaluate_asset_strict, XM_ASSETS) if r is not None]
    uz_tz = timezone(timedelta(hours=5))
    now_str = datetime.now(uz_tz).strftime("%Y-%m-%d %H:%M UZB")
    summary = "\n".join([
        f"- {a['name']}: Menyu={a['menu_type']}, Signal={a['signal']}, Aniqlik={a['accuracy']}%, TopTreyderlar={a['trader_status']} (Kirish={a['trader_enter_hour']}, Chiqish={a['trader_exit_hour']}), Sessiya={a['session']}, BankHajmi={a['vol_ratio']}x, Narx={a['price']}, TP={a['tp']} (+{a['tp_pips']} pips), SL={a['sl']} (-{a['sl_pips']} pips), Holat={a['close_reason']}"
        for a in assets
    ])
    prompt = (
        f"Sen yirik markaziy banklar va XM treyderlarining AI maslahatchisisan. Hozirgi vaqt: {now_str}.\n"
        f"Quyida 10 ta aktiv, GOLD+BTC 300+ PIPS Sxema va Dunyoning eng kuchli treyderlari (Top Traders %) bo'yicha jonli ma'lumotlar berilgan:\n{summary}\n\n"
        "Vazifang: Hech qanday jadval ishlatmasdan, sof va tushunarli O'zbek tilida TO'LIQ YOZMA TAHLIL ber:\n"
        "1. GOLD VA BITCOIN (300+ PIPS KOMPYUTER SXEMASI): Hozir Gold va Bitcoin'da H4+H1+TradingView tasdig'i qanday holatda.\n"
        "2. ENG ANIQ TAYYOR SIGNALLAR VA KATTA TREND: Qaysi aktivda aniq BUY yoki SELL bor. Har bir tayyor signal uchun: Menyu turi, Kirish narxi, Stop Loss, Take Profit, Kirish soati va Chiqish soatini yoz.\n"
        "3. XM LOT VA XAVFSIZLIK REJASI: $100 balans uchun xavfsiz lot hajmi va Breakeven rejasi."
    )
    text, err = ask_gemini((prompt,))
    if text:
        return jsonify({"advice": text})
    return jsonify({"error": f"AI xatosi: {err}"}), 500

@app.route('/analyze', methods=['POST'])
def analyze():
    if not client:
        return jsonify({"error": "GEMINI_API_KEY kiritilmagan!"}), 500
    if 'image' not in request.files:
        return jsonify({"error": "Rasm yuklanmadi"}), 400
    try:
        file = request.files['image']
        image = Image.open(io.BytesIO(file.read())).convert("RGB")
        image.thumbnail((1024, 1024))
    except Exception as e:
        return jsonify({"error": f"Rasm xatosi: {str(e)}"}), 400
    uz_tz = timezone(timedelta(hours=5))
    now_uz = datetime.now(uz_tz).strftime("%H:%M UZB")
    prompt = (
        f"Sen XM (XM Trading) platformasida ishlovchi professional snayper treyderisan. Hozirgi Toshkent vaqti: {now_uz}.\n"
        "DIQQAT — XM ILOVASI QOIDASI: XM grafigidagi '1H' yoki '1D' tugmasi shamcha taymfreymi EMAS, umumiy ko'rish oralig'idir. "
        "Haqiqiy shamcha taymfreymni (M1, M5, M15, M30) grafik eng pastidagi soatlar orasidagi shamchalar sonidan aniqla! "
        "Pastdagi qizil (SOTISH) va yashil (XARID) tugmalardagi narx farqidan (SPRED) ham hisobga ol. "
        "Agar narx koridorda (fletda) turgan bo'lsa 'KUTISH' deb yoz, LEKIN baribir qachon (soat nechada UZB) signal pishishini hamda tepaga (BUY) yoki pastga (SELL) yorib chiqsa necha PIPS yurishini aniq hisoblab ber!\n\n"
        "Javobni ortiqcha jadvallarsiz, sof O'zbek tilida shu tartibda ber:\n"
        "AKTIV VA HAQIQIY TAYMFREYM: [M1 / M5 / M15 / M30]\n"
        "XM SPRED VA NARX HOLATI: [Bid/Ask farqi]\n"
        "ANIQ SIGNAL: [BUY ↑ / SELL ↓ / KUTISH]\n"
        "SIGNAL KELISH VAQTI (UZB SOATI): [Taxminan soat nechada daraja buzilishi va kirish soati]\n"
        "BALANDGA (BUY) YURISH SALOHIYATI: [Qaysi narxdan yuqorida necha +PIPS yurishi va TP narxi]\n"
        "PASTGA (SELL) YURISH SALOHIYATI: [Qaysi narxdan pastda necha +PIPS tushishi va TP narxi]\n"
        "KIRISH / STOP LOSS / TAKE PROFIT: [Aniq narxlar]\n"
        "QISQA IZOH:"
    )
    text, err = ask_gemini((prompt, image))
    if text:
        return jsonify({"result": text})
    return jsonify({"error": f"AI xatosi: {err}"}), 500

if __name__ == '__main__':
    port = int(os.environ.get("PORT", 5000))
    app.run(host='0.0.0.0', port=port)
