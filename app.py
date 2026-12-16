import os, io, time, json, threading, traceback
from datetime import datetime, timezone, timedelta
from flask import Flask, render_template, request, jsonify, send_file
from gtts import gTTS
import strategy, database

app = Flask(__name__)
CACHE = {"ts": 0, "data": None}

def get_latest_data(force=False):
    now_ts = time.time()
    if not force and now_ts - CACHE["ts"] < 15 and CACHE["data"]:
        return CACHE["data"]
    try:
        res = strategy.run_sniper_engine(balance=1000.0)
        CACHE.update({"ts": now_ts, "data": res})
        return res
    except Exception as e:
        traceback.print_exc()
        return {"assets": [], "session": "XATO", "session_power": 0, "server_time": datetime.now(timezone(timedelta(hours=5))).strftime("%H:%M:%S")}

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
    try:
        return render_template('index.html')
    except:
        return "<h1>SNAYPER V9 PRO</h1><p>Server faol!</p>"

@app.route('/health')
def health():
    return jsonify({"ok": True})

@app.route('/sw.js')
def sw_js():
    return send_file('sw.js', mimetype='application/javascript')

@app.route('/signals_all')
def signals_all():
    data = get_latest_data(force=False)
    stats = database.get_stats()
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
