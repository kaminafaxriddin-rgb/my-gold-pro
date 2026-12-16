import os, io, time, json, threading, traceback
from datetime import datetime, timezone, timedelta
from flask import Flask, render_template, request, jsonify, send_file
from gtts import gTTS
import strategy
import database

app = Flask(__name__)

CACHE = {"ts": 0, "assets": []}

def get_bank_session(now_uz):
    wd, hr = now_uz.weekday(), now_uz.hour
    if wd in [5, 6] or (wd == 4 and hr >= 23) or (wd == 0 and hr < 3):
        return "DAM OLISH"
    if 3 <= hr < 5: return "SIDNEY"
    if 5 <= hr < 12: return "TOKIO"
    if 12 <= hr < 13: return "FRANKFURT"
    if 13 <= hr < 17: return "LONDON"
    if 17 <= hr < 23: return "LONDON + NYU-YORK"
    return "NYU-YORK"

def build_asset():
    now_uz = datetime.now(timezone(timedelta(hours=5)))
    session = get_bank_session(now_uz)

    try:
        res = strategy.run_sniper_engine(balance=1000.0)
    except Exception:
        traceback.print_exc()
        res = {"signal": "WAIT", "mode": "ERROR", "tier": 200, "accuracy": 0,
               "price": 0, "report": "Xato", "written": ""}

    sig = res.get("signal", "WAIT")
    mode = res.get("mode", "WAIT")
    tier = res.get("tier") or 200
    price = float(res.get("price") or 0)
    entry = float(res.get("entry") or price)
    sl = float(res.get("sl") or 0)
    tp = float(res.get("tp") or 0)
    pip_size = 0.1

    if price <= 0:
        sig = "WAIT"
        mode = "WAIT"

    if sig == "BUY" and price > 0:
        if sl <= 0: sl = round(price - 9.0, 2)
        if tp <= 0: tp = round(price + tier * pip_size, 2)
    elif sig == "SELL" and price > 0:
        if sl <= 0: sl = round(price + 9.0, 2)
        if tp <= 0: tp = round(price - tier * pip_size, 2)

    if mode == "CLOSED":
        sig = "WAIT"

    display_sig = sig if sig in ("BUY", "SELL") else "WAIT"
    accuracy = int(res.get("accuracy") or 0) if display_sig != "WAIT" else 0
    score = f"{accuracy}%" if display_sig != "WAIT" else "KUZATUV"

    live_pips = 0
    if display_sig != "WAIT" and entry > 0 and price > 0:
        if display_sig == "BUY":
            live_pips = round((price - entry) / pip_size, 1)
        elif display_sig == "SELL":
            live_pips = round((entry - price) / pip_size, 1)

    menu_map = {
        "NEW": f"ULTRA SNAYPER ({tier} PIPS)",
        "HOLD": f"ULTRA SNAYPER ({tier} PIPS)",
        "PRE_5M": "5 DAQIQA OLDIN",
        "WARN_5M": "5 DAQIQA QOLDI",
        "WARN_10M": "10 DAQIQA QOLDI",
        "CLOSE_NOW": "YOPILISH VAQTI",
        "CLOSED": "BOZOR YOPIQ",
        "WAIT": "KUZATUVDA",
        "ERROR": "XATO"
    }
    menu_type = menu_map.get(mode, f"SNAYPER ({mode})")

    mins_left = 15 - (now_uz.minute % 15)
    end_dt = now_uz + timedelta(minutes=mins_left)

    # 🐋 TOP TREYDER ma'lumoti strategy'dan
    tr = res.get("trader", {}) or {}

    return {
        "name": "GOLD# (XAUUSD)",
        "yf": "GC=F",
        "closed": mode == "CLOSED",
        "signal": display_sig,
        "menu_type": menu_type,
        "accuracy": accuracy,
        "score": score,
        "session": session,
        "price": round(entry, 2),
        "live_price": round(price, 2),
        "live_pips": live_pips,
        "tp": round(tp, 2),
        "sl": round(sl, 2),
        "tp_pips": tier,
        "sl_pips": round(abs(entry - sl) / pip_size, 1) if entry > 0 and sl > 0 else 90,
        "pip_size": pip_size,
        "dec": 2,
        "entry_hour": now_uz.strftime("%H:%M"),
        "end_hour": end_dt.strftime("%H:%M"),
        "report": res.get("report", ""),
        "written": res.get("written", ""),
        "fib": {},
        "trader_signal": tr.get("trader_signal", "WAIT"),
        "trader_status": tr.get("trader_status", "-"),
        "trader_buy_pct": tr.get("trader_buy_pct", 50),
        "trader_sell_pct": tr.get("trader_sell_pct", 50),
        "trader_entry": tr.get("trader_entry", price),
        "trader_pips": tr.get("trader_pips", 0),
        "trader_enter_hour": tr.get("trader_enter_hour", now_uz.strftime("%H:%M")),
        "trader_exit_hour": tr.get("trader_exit_hour", end_dt.strftime("%H:%M"))
    }

def get_latest_assets(force=False):
    now_ts = time.time()
    if not force and now_ts - CACHE["ts"] < 10 and CACHE["assets"]:
        return CACHE["assets"]
    asset = build_asset()
    CACHE.update({"ts": now_ts, "assets": [asset]})
    return [asset]

def bg_worker():
    time.sleep(3)
    while True:
        try:
            get_latest_assets(force=True)
        except Exception:
            traceback.print_exc()
        time.sleep(15)

threading.Thread(target=bg_worker, daemon=True).start()

@app.route('/')
def index():
    try:
        return render_template('index.html')
    except Exception:
        return "<h1>SNAYPER V8</h1><p>Server faol!</p>"

@app.route('/health')
def health():
    return jsonify({"ok": True})

@app.route('/sw.js')
def sw_js():
    return send_file('sw.js', mimetype='application/javascript')

@app.route('/signals_all')
def signals_all():
    now_uz = datetime.now(timezone(timedelta(hours=5)))
    valid = get_latest_assets(force=False)
    stats = database.get_stats()
    return jsonify({
        "assets": valid,
        "stats": stats,
        "server_time": now_uz.strftime("%H:%M:%S"),
        "session": get_bank_session(now_uz)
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
