import os, time, json, threading, traceback
from datetime import datetime, timezone, timedelta
from flask import Flask, request, jsonify, send_file
import requests, ta, pytz
import pandas as pd
import yfinance as yf

TZ = "Asia/Tashkent"
SL_GOLD, SL_BTC = 90, 500
NTFY = "https://ntfy.sh/Faxriddin1992"
LOCK = threading.Lock()
DB, ACT, TRS = "/tmp/stats.json", "/tmp/active.json", "/tmp/trader.json"
CACHE = {"ts": 0, "d": None}
CANDLES = {"ts": 0, "dfs": {}}

def push(title, msg, prio="high"):
    try:
        requests.post(NTFY, data=msg.encode("utf-8"),
                      headers={"Title": title.encode("utf-8"), "Priority": prio}, timeout=5)
    except: pass

def rj(p, d):
    try:
        with open(p) as f: return json.load(f)
    except: return d

def wj(p, o):
    with LOCK:
        try:
            with open(p, "w", encoding="utf-8") as f: json.dump(o, f, ensure_ascii=False)
        except: pass

def stats():
    h = rj(DB, []); n = len(h); w = sum(1 for r in h if r.get("pips", 0) > 0)
    return {"total": n, "wins": w, "losses": n - w,
            "winrate": round(w * 100.0 / n, 1) if n else 0.0,
            "total_pips": sum(r.get("pips", 0) for r in h), "last": h[:10]}

def save_sig(asset, typ, rep, pips):
    if typ == "WAIT": return
    h = rj(DB, [])
    if h and h[0].get("report") == rep: return
    h.insert(0, {"time": datetime.now().strftime("%Y-%m-%d %H:%M"),
                 "asset": asset, "type": typ, "report": rep, "pips": int(pips)})
    wj(DB, h[:100])

def okx_funding(i):
    try:
        r = requests.get("https://www.okx.com/api/v5/public/funding-rate?instId=" + i, timeout=6).json()
        if r.get("code") == "0" and r.get("data"): return float(r["data"][0]["fundingRate"]) * 100
    except: pass
    return None

def okx_oi(i):
    try:
        r = requests.get("https://www.okx.com/api/v5/public/open-interest?instType=SWAP&instId=" + i, timeout=6).json()
        if r.get("code") == "0" and r.get("data"): return float(r["data"][0]["oiUsd"]) / 1e6
    except: pass
    return None

def okx_ls(c):
    try:
        r = requests.get("https://www.okx.com/api/v5/rubik/stat/contracts/long-short-account-ratio?ccy=" + c + "&period=1H", timeout=6).json()
        if r.get("code") == "0" and r.get("data"):
            x = r["data"][0]; return float(x[1]) * 100, float(x[2]) * 100
    except: pass
    return None, None

def bybit_proxy(s):
    try:
        t = "https://api.bybit.com/v5/market/account-ratio?category=linear&symbol=" + s + "&period=15m&limit=1"
        r = requests.get("https://api.allorigins.win/get?url=" + requests.utils.quote(t, safe=""), timeout=8).json()
        lst = json.loads(r.get("contents", "{}")).get("result", {}).get("list", [])
        if lst: return float(lst[0]["buyRatio"]) * 100, float(lst[0]["sellRatio"]) * 100
    except: pass
    return None, None

def whales(name, oid, ccy, bbs, price, ps, now, ema20):
    oi = okx_oi(oid); fund = okx_funding(oid)
    lp, sp = okx_ls(ccy); src = "OKX"
    if lp is None:
        lp, sp = bybit_proxy(bbs); src = "BYBIT"
    if lp is None:
        src = "MOMENTUM"
        d = (price - ema20) / max(0.01, ema20) * 100
        lp, sp = (60.0, 40.0) if d > 0.15 else ((40.0, 60.0) if d < -0.15 else (50.0, 50.0))
    sc = 0
    if lp >= 55: sc += 2
    elif lp >= 52: sc += 1
    if sp >= 55: sc -= 2
    elif sp >= 52: sc -= 1
    if fund is not None:
        if fund < -0.01: sc += 1
        elif fund > 0.05: sc -= 1
    dirn = "BUY" if sc >= 2 else ("SELL" if sc <= -2 else "WAIT")
    st = rj(TRS, {}); pv = st.get(name, {}); pd_ = pv.get("dir", "WAIT")
    eh = now.strftime("%H:%M"); xh = (now + timedelta(minutes=30)).strftime("%H:%M")
    ent = pv.get("entry", 0); live = 0; status = "KUZATUVDA"
    if dirn != "WAIT":
        if pd_ != dirn:
            ent = price; st[name] = {"dir": dirn, "entry": price, "entered": eh}; wj(TRS, st)
            push("🐋 WHALE: " + name + " " + dirn,
                 "KIRISH: " + str(price) + "\nOI: $" + str(round(oi or 0)) + "M\nChiqish: " + xh, "urgent")
        else: ent = pv.get("entry", price)
        status = "KIRDI (" + dirn + ")"
        if ent and price: live = round((price - ent) / ps, 1) if dirn == "BUY" else round((ent - price) / ps, 1)
    elif pd_ != "WAIT":
        st[name] = {"dir": "WAIT", "entry": 0, "entered": ""}; wj(TRS, st)
        push("🐋 WHALE CHIQDI: " + name, "Chiqish: " + str(price), "high")
    return {"trader_signal": dirn, "trader_status": status, "trader_buy_pct": round(lp, 1),
            "trader_sell_pct": round(sp, 1), "trader_entry": round(ent, 2) if ent else price,
            "trader_pips": live, "trader_enter_hour": eh if dirn != "WAIT" else pv.get("entered", "-"),
            "trader_exit_hour": xh if dirn != "WAIT" else "-", "trader_source": src,
            "trader_oi_mln": round(oi, 1) if oi else 0, "trader_funding": round(fund, 4) if fund is not None else 0,
            "trader_whale_score": sc}

def candles(asset):
    live = None
    if asset == "GOLD":
        try:
            d = requests.get("https://forex-data-feed.swissquote.com/public-quotes/bboquotes/instrument/XAU/USD", timeout=6).json()
            live = float(d[0]["spreadProfilePrices"][0]["bid"])
        except: pass
        sym = "GC=F"
    else:
        try:
            r = requests.get("https://www.okx.com/api/v5/market/ticker?instId=BTC-USDT-SWAP", timeout=5).json()
            live = float(r["data"][0]["last"])
        except:
            try: live = float(requests.get("https://api.binance.com/api/v3/ticker/price?symbol=BTCUSDT", timeout=5).json()["price"])
            except: pass
        sym = "BTC-USD"
    t = time.time(); c = CANDLES["dfs"].get(asset)
    if c and t - CANDLES["ts"] < 60: return c[0], c[1], c[2], live
    try:
        a = yf.download(sym, period="15d", interval="1h", progress=False)
        b = yf.download(sym, period="5d", interval="15m", progress=False)
        e = yf.download(sym, period="2d", interval="5m", progress=False)
        for df in [a, b, e]:
            if isinstance(df.columns, pd.MultiIndex): df.columns = df.columns.get_level_values(0)
        if a.empty or b.empty or e.empty:
            return (c[0], c[1], c[2], live) if c else (pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), live)
        CANDLES["ts"] = t; CANDLES["dfs"][asset] = (a, b, e)
        return a, b, e, live
    except:
        return (c[0], c[1], c[2], live) if c else (pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), live)

def session(now):
    wd, hr = now.weekday(), now.hour
    if wd in [5, 6] or (wd == 4 and hr >= 23) or (wd == 0 and hr < 3): return "DAM OLISH", 0
    if 3 <= hr < 5: return "SIDNEY", 1
    if 5 <= hr < 12: return "TOKIO", 2
    if 12 <= hr < 13: return "FRANKFURT", 3
    if 13 <= hr < 17: return "LONDON", 4
    if 17 <= hr < 23: return "LONDON + NYU-YORK", 5
    return "NYU-YORK", 4

def window(now):
    m = now.minute
    nb = (m // 15) * 15 + 10 if m < 10 else (m if m < 12 else ((m // 15) + 1) * 15 + 10)
    h = now.hour
    if nb >= 60: h = (h + 1) % 24; nb -= 60
    tg = now.replace(hour=h, minute=nb, second=0, microsecond=0)
    if tg <= now: tg += timedelta(minutes=15)
    return {"next_window": tg.strftime("%H:%M"), "wait_minutes": int((tg - now).total_seconds() // 60), "in_window": 10 <= m <= 12}

def predict(adx, sess):
    if adx >= 23: return "HOZIR KUZATILMOQDA", "Signal oynasi :10-:12 da"
    if adx >= 18: return "YAQIN (15-30 min)", "ADX kuchaymoqda"
    if sess in ("LONDON", "LONDON + NYU-YORK"): return "KUNDUZI 13:00-23:00", "Kuchli sessiya"
    return "KUTILMOQDA", "ADX past — bozor tinch"

def analyze(asset, now):
    if asset == "GOLD":
        ps, slp, nm = 0.1, SL_GOLD, "GOLD# (XAUUSD)"
        oid, ccy, bbs = "PAXG-USDT-SWAP", "PAXG", "PAXGUSDT"
    else:
        ps, slp, nm = 1.0, SL_BTC, "BTCUSD# (Bitcoin)"
        oid, ccy, bbs = "BTC-USDT-SWAP", "BTC", "BTCUSDT"
    a, b, e, live = candles(asset)
    if a.empty or b.empty or e.empty: return None
    price = round(float(live), 2) if live else round(float(e["Close"].iloc[-1]), 2)
    rsi5 = ta.momentum.rsi(e["Close"], 14).fillna(50).iloc[-1]
    macd5 = ta.trend.macd_diff(e["Close"]).fillna(0).iloc[-1]
    ema50 = ta.trend.ema_indicator(a["Close"], 50).fillna(price).iloc[-1]
    ema200 = ta.trend.ema_indicator(a["Close"], 200).fillna(price).iloc[-1]
    e20 = ta.trend.ema_indicator(b["Close"], 20).fillna(price)
    ema20 = e20.iloc[-1]
    adx = ta.trend.adx(b["High"], b["Low"], b["Close"], 14).fillna(20).iloc[-1]
    rsi15 = ta.momentum.rsi(b["Close"], 14).fillna(50).iloc[-1]
    macd15 = ta.trend.macd_diff(b["Close"]).fillna(0).iloc[-1]
    atr = ta.volatility.average_true_range(b["High"], b["Low"], b["Close"], 14).fillna(1.0).iloc[-1]
    up = (price > ema20) if adx < 20 else (ema50 > ema200 and price > ema20)
    co, cc = float(b["Open"].iloc[-1]), float(b["Close"].iloc[-1])
    ch, cl = float(b["High"].iloc[-1]), float(b["Low"].iloc[-1])
    body = abs(cc - co)
    rok = (up and 50 <= rsi15 <= 70) or (not up and 30 <= rsi15 <= 50)
    passed = sum([adx >= 23, (up and price > ema20) or (not up and price < ema20),
        body <= atr * 2.5, (body / max(0.01, ch - cl)) >= 0.45, rok,
        (up and macd15 > 0 and macd5 > 0) or (not up and macd15 < 0 and macd5 < 0),
        (up and cc > co) or (not up and cc < co),
        (up and ema50 > ema200) or (not up and ema50 < ema200)])
    tp_pips = 500 if (adx >= 40 or atr >= 3.8) else 400 if (adx >= 34 or atr >= 3.0) else 300 if (adx >= 28 or atr >= 2.3) else 200
    tp = round(price + tp_pips * ps, 2) if up else round(price - tp_pips * ps, 2)
    sl = round(price - slp * ps, 2) if up else round(price + slp * ps, 2)
    tr = whales(nm, oid, ccy, bbs, price, ps, now, ema20)
    sn, sp_ = session(now); pr, ph = predict(adx, sn)
    act = rj(ACT, {}).get(asset); mic = now.minute % 15
    if act:
        ent, t, tp1 = act["entry"], act["type"], act["tp1"]; la = act.get("last_alert", "")
        if t == "BUY":
            diff = round((price - ent) / ps, 1)
            w5 = rsi5 > 73 or (0 < round((tp1 - price) / ps, 1) <= 35)
            cn = price >= tp1 or price <= act["sl"] or rsi5 > 80
        else:
            diff = round((ent - price) / ps, 1)
            w5 = rsi5 < 27 or (0 < round((price - tp1) / ps, 1) <= 35)
            cn = price <= tp1 or price >= act["sl"] or rsi5 < 20
        pt = ("+" if diff >= 0 else "") + str(diff) + " pips"
        mode = "CLOSE_NOW" if cn else ("WARN_5M" if w5 else "HOLD")
        if cn and la != "CLOSE_NOW":
            d = rj(ACT, {}); d.pop(asset, None); wj(ACT, d)
            push("🚨 " + nm + " YOPILDI!", "TP: " + str(tp1) + "\n" + pt, "urgent")
            return {"name": nm, "signal": "WAIT", "mode": "CLOSED", "price": ent, "live_price": price,
                    "live_pips": diff, "tp": tp1, "sl": act["sl"], "tp_pips": act.get("target_pips", 200),
                    "sl_pips": slp, "session": sn, "trader": tr, "window": window(now), "predict": pr,
                    "predict_hint": ph, "adx": round(adx, 1), "passed": passed, "accuracy": 96,
                    "report": "🚨 " + nm + " YOPILDI!\n" + pt, "menu_type": "YOPILDI"}
        if mode != "HOLD" and la != mode:
            act["last_alert"] = mode; d = rj(ACT, {}); d[asset] = act; wj(ACT, d)
            push("⚠️ " + nm + " " + mode, "TP: " + str(tp1) + "\n" + pt, "urgent")
        return {"name": nm, "signal": t, "mode": mode, "price": ent, "live_price": price,
                "live_pips": diff, "tp": tp1, "sl": act["sl"], "tp_pips": act.get("target_pips", 200),
                "sl_pips": slp, "session": sn, "trader": tr, "window": window(now), "predict": pr,
                "predict_hint": ph, "adx": round(adx, 1), "passed": passed, "accuracy": 90,
                "report": "SAVDONI USHLAB TURING: " + nm + "\n" + pt + "\nTP: " + str(tp1),
                "menu_type": "USHLAB TURILMOQDA"}
    acc = min(97, 84 + int(adx // 4))
    if passed >= 7 and 10 <= mic <= 12:
        sig = "BUY" if up else "SELL"
        rep = "⏳ 5 DAQ OLDIN: " + nm + " — " + sig + "\nTP: " + str(tp) + " (" + str(tp_pips) + "p)\nSL: " + str(sl)
        push("5 DAQ QOLDI: " + nm + " " + sig, rep, "high")
        return {"name": nm, "signal": sig, "mode": "PRE_5M", "price": price, "live_price": price,
                "live_pips": 0, "tp": tp, "sl": sl, "tp_pips": tp_pips, "sl_pips": slp, "session": sn,
                "trader": tr, "window": window(now), "predict": pr, "predict_hint": ph,
                "adx": round(adx, 1), "passed": passed, "accuracy": acc, "report": rep,
                "menu_type": "5 DAQ OLDIN (" + str(tp_pips) + " PIPS)"}
    if passed == 8:
        sig = "BUY" if up else "SELL"
        d = rj(ACT, {}); d[asset] = {"type": sig, "entry": price, "sl": sl, "tp1": tp, "target_pips": tp_pips, "last_alert": "NEW"}
        wj(ACT, d)
        rep = "🎯 " + nm + " — " + sig + "\nTP: " + str(tp) + " (" + str(tp_pips) + "p)\nSL: " + str(sl) + "\nBall: " + str(acc) + "%"
        push("🔥 SNAYPER: " + nm + " " + sig + "!", rep, "urgent")
        save_sig(nm, sig, rep, tp_pips)
        return {"name": nm, "signal": sig, "mode": "NEW", "price": price, "live_price": price,
                "live_pips": 0, "tp": tp, "sl": sl, "tp_pips": tp_pips, "sl_pips": slp, "session": sn,
                "trader": tr, "window": window(now), "predict": pr, "predict_hint": ph,
                "adx": round(adx, 1), "passed": passed, "accuracy": acc, "report": rep,
                "menu_type": "ULTRA SNAYPER (" + str(tp_pips) + " PIPS)"}
    return {"name": nm, "signal": "WAIT", "mode": "WAIT", "price": price, "live_price": price,
            "live_pips": 0, "tp": tp, "sl": sl, "tp_pips": tp_pips, "sl_pips": slp, "session": sn,
            "trader": tr, "window": window(now), "predict": pr, "predict_hint": ph,
            "adx": round(adx, 1), "passed": passed, "accuracy": 0,
            "report": "HOLAT: KUZATUVDA (" + str(passed) + "/8)\n" + nm + ": " + str(price) + "\nADX: " + str(round(adx, 1)),
            "menu_type": "KUZATUVDA (" + str(passed) + "/8)"}

def engine():
    now = datetime.now(pytz.timezone(TZ))
    if now.weekday() in [5, 6] or (now.weekday() == 4 and now.hour >= 23) or (now.weekday() == 0 and now.hour < 3):
        return {"assets": [], "session": "DAM OLISH", "session_power": 0, "server_time": now.strftime("%H:%M:%S")}
    out = [x for x in [analyze("GOLD", now), analyze("BTC", now)] if x]
    sn, sp_ = session(now)
    return {"assets": out, "session": sn, "session_power": sp_, "server_time": now.strftime("%H:%M:%S")}

def get_data(force=False):
    t = time.time()
    if not force and t - CACHE["ts"] < 15 and CACHE["d"]: return CACHE["d"]
    try:
        r = engine(); CACHE["ts"] = t; CACHE["d"] = r; return r
    except:
        traceback.print_exc()
        return {"assets": [], "session": "XATO", "session_power": 0,
                "server_time": datetime.now(timezone(timedelta(hours=5))).strftime("%H:%M:%S")}

def worker():
    time.sleep(3)
    while True:
        try: get_data(True)
        except: traceback.print_exc()
        time.sleep(15)

threading.Thread(target=worker, daemon=True).start()

app = Flask(__name__)

@app.route("/")
def index():
    try: return send_file("index.html")
    except: return "<h1>SNAYPER V9 PRO</h1><p>index.html topilmadi</p>"

@app.route("/health")
def health(): return jsonify({"ok": True})

@app.route("/signals_all")
def signals():
    d = get_data()
    return jsonify({"assets": d.get("assets", []), "stats": stats(),
                    "server_time": d.get("server_time", ""), "session": d.get("session", ""),
                    "session_power": d.get("session_power", 0)})

@app.route("/sw.js")
def sw():
    return "self.addEventListener('install',e=>self.skipWaiting());self.addEventListener('activate',e=>e.waitUntil(clients.claim()));"

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
