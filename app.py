import os
import io
import gc
import time
import json
import threading
import urllib.request
import traceback
from datetime import datetime, timezone, timedelta
from flask import Flask, render_template, request, jsonify, send_file
from gtts import gTTS

import strategy

app = Flask(__name__)

TG_TOKEN = os.environ.get("TELEGRAM_TOKEN") or os.environ.get("BOT_TOKEN") or ""
TG_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID") or "7809152940"
RENDER_URL = os.environ.get("RENDER_EXTERNAL_URL") or ""

CACHE_DATA = {"timestamp": 0, "assets": []}
MACRO_CACHE = {"timestamp": 0, "dxy_dir": "NEUTRAL", "us10y_dir": "NEUTRAL", "desc": "Makro tahlil yuklanmoqda..."}
SENT_TG_KEYS = {}
LAST_CLEANUP_TS = time.time()
HISTORY = []
LAST_TG_API_SEND = 0
STATS_FILE = os.environ.get("STATS_FILE", "/tmp/stats.json")

def fetch_json(url, timeout=4):
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())

def tg_api_call(method, payload=None, timeout=5):
    if not TG_TOKEN:
        return None
    try:
        u = f"https://api.telegram.org/bot{TG_TOKEN}/{method}"
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(u, data=data, headers={'Content-Type': 'application/json'})
        else:
            req = urllib.request.Request(u)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except Exception:
        return None

def get_tg_keyboard():
    return {
        "keyboard": [
            [{"text": "📊 BARCHA SIGNALLAR"}, {"text": "📐 FIBONACCI + TRENDLINE (LIMIT)"}],
            [{"text": "💎 300+ PIPS SXEMA"}, {"text": "🏦 BANKLAR IMPULSI"}],
            [{"text": "🎯 ULTRA SNAYPER"}, {"text": "⚡ TEZKOR (100-200)"}],
            [{"text": "🐋 TOP TREYDERLAR"}, {"text": "📝 YOZMA ANALIZ"}],
            [{"text": "🏛️ BANK SESSIYASI"}, {"text": "📈 STATISTIKA"}]
        ],
        "resize_keyboard": True
    }

def tg_send(text, chat_id=None, with_menu=False):
    cid = str(chat_id or TG_CHAT_ID or "").strip()
    if not TG_TOKEN or not cid:
        return False
    payload = {"chat_id": cid, "text": text, "parse_mode": "HTML"}
    if with_menu:
        payload["reply_markup"] = get_tg_keyboard()
    res = tg_api_call("sendMessage", payload, timeout=5)
    return bool(res and res.get("ok"))

def cleanup_memory():
    global LAST_CLEANUP_TS, SENT_TG_KEYS
    now_ts = time.time()
    if now_ts - LAST_CLEANUP_TS > 600:
        cutoff = now_ts - 7200
        SENT_TG_KEYS = {k: v for k, v in SENT_TG_KEYS.items() if v > cutoff}
        LAST_CLEANUP_TS = now_ts
        gc.collect()

def load_history():
    global HISTORY
    try:
        with open(STATS_FILE, "r", encoding="utf-8") as f:
            HISTORY = json.load(f)[-300:]
    except Exception:
        HISTORY = []

def save_history():
    try:
        with open(STATS_FILE, "w", encoding="utf-8") as f:
            json.dump(HISTORY[-300:], f, ensure_ascii=False)
    except Exception:
        pass

def get_stats():
    n = len(HISTORY)
    wins = sum(1 for r in HISTORY if r["pips"] > 0)
    tp = sum(1 for r in HISTORY if r["reason"] == "TP")
    sl = sum(1 for r in HISTORY if r["reason"] == "SL")
    return {
        "total": n, "wins": wins, "losses": n - wins, "tp": tp, "sl": sl, "expired": n - tp - sl,
        "winrate": round(wins * 100.0 / n, 1) if n else None,
        "total_pips": sum(r["pips"] for r in HISTORY),
        "last": HISTORY[-10:][::-1]
    }

def format_stats_text():
    st = get_stats()
    if not st["total"]:
        return "📈 <b>HAQIQIY STATISTIKA</b>\n\nHali yopilgan signal yo'q."
    out = [
        "📈 <b>HAQIQIY STATISTIKA</b>",
        f"\nJami: <b>{st['total']}</b> | Foydali: <b>{st['wins']}</b> | Zararli: <b>{st['losses']}</b>",
        f"Yutuq foizi: <b>{st['winrate']}%</b>",
        f"TP: {st['tp']} | SL: {st['sl']} | Vaqt: {st['expired']}",
        f"Jami natija: <b>{st['total_pips']:+d} pips</b>",
        "\n<b>Oxirgi 5 ta:</b>"
    ]
    for r in st["last"][:5]:
        out.append(f"• {r['name']} {r['side']} → {r['reason']} ({r['pips']:+d}p)")
    return "\n".join(out)

load_history()

def get_gov_macro_filter():
    now_ts = time.time()
    if now_ts - MACRO_CACHE["timestamp"] < 180:
        return MACRO_CACHE
    dxy_dir, us10y_dir = "NEUTRAL", "NEUTRAL"
    try:
        raw_dxy = fetch_json("https://query1.finance.yahoo.com/v8/finance/chart/DX-Y.NYB?interval=15m&range=1d", 3)
        c_dxy = [x for x in raw_dxy["chart"]["result"][0]["indicators"]["quote"][0]["close"] if x is not None]
        if len(c_dxy) >= 6:
            dxy_dir = "DOWN" if c_dxy[-1] < c_dxy[-5] else ("UP" if c_dxy[-1] > c_dxy[-5] else "NEUTRAL")
    except Exception:
        pass
    try:
        raw_tnx = fetch_json("https://query1.finance.yahoo.com/v8/finance/chart/%5ETNX?interval=15m&range=1d", 3)
        c_tnx = [x for x in raw_tnx["chart"]["result"][0]["indicators"]["quote"][0]["close"] if x is not None]
        if len(c_tnx) >= 6:
            us10y_dir = "DOWN" if c_tnx[-1] < c_tnx[-5] else ("UP" if c_tnx[-1] > c_tnx[-5] else "NEUTRAL")
    except Exception:
        pass
    if dxy_dir == "DOWN" and us10y_dir == "DOWN":
        desc = "🏛️ AQSH DXY & Obligatsiya TUSHMOQDA ➔ GOLD BUY KUCHLI"
    elif dxy_dir == "UP" and us10y_dir == "UP":
        desc = "🏛️ AQSH DXY & Obligatsiya KO'TARILMOQDA ➔ GOLD SELL KUCHLI"
    elif dxy_dir == "DOWN":
        desc = "💵 Dollar kuchsizlanmoqda ➔ BUY ustun"
    elif dxy_dir == "UP":
        desc = "💵 Dollar kuchaymoqda ➔ SELL ustun"
    else:
        desc = "⚖️ Makro fond muvozanatda"
    MACRO_CACHE.update({"timestamp": now_ts, "dxy_dir": dxy_dir, "us10y_dir": us10y_dir, "desc": desc})
    return MACRO_CACHE

def get_bank_session(now_uz, macro_desc=""):
    wd, hr = now_uz.weekday(), now_uz.hour
    if wd in [5, 6] or (wd == 4 and hr >= 23) or (wd == 0 and hr < 3):
        return f"🛌 DAM OLISH | {macro_desc}"
    if 3 <= hr < 5:
        sess = "🇦🇺 SIDNEY"
    elif 5 <= hr < 12:
        sess = "🇯🇵 TOKIO"
    elif 12 <= hr < 13:
        sess = "🇩🇪 FRANKFURT"
    elif 13 <= hr < 17:
        sess = "🇬🇧 LONDON"
    elif 17 <= hr < 23:
        sess = "🏛️ LONDON + NYU-YORK"
    else:
        sess = "🇺🇸 NYU-YORK"
    return f"{sess} | {macro_desc}" if macro_desc else sess

def get_latest_assets(force=False):
    cleanup_memory()
    now_ts = time.time()
    if not force and now_ts - CACHE_DATA["timestamp"] < 10 and CACHE_DATA["assets"]:
        return CACHE_DATA["assets"]

    now_uz = datetime.now(timezone(timedelta(hours=5)))
    macro = get_gov_macro_filter()
    session_name = get_bank_session(now_uz, macro["desc"])

    try:
        res = strategy.run_sniper_engine(balance=1000.0)
    except Exception:
        traceback.print_exc()
        res = {
            "signal": "WAIT", "mode": "ERROR", "tier": 0, "accuracy": 0,
            "report": "Tizim xatosi", "written": "Tizim xatosi",
            "price": 0, "sess": session_name, "trend": "WAIT"
        }

    sig = res.get("signal", "WAIT")
    mode = res.get("mode", "WAIT")
    tier = res.get("tier", 0)
    price = res.get("price", 0)
    entry = res.get("entry", price)
    tp = res.get("tp", 0)
    sl = res.get("sl", 0)

    if mode == "CLOSED" or sig == "WAIT":
        display_sig = "WAIT"
    else:
        display_sig = sig

    menu_map = {
        "NEW": f"🎯 ULTRA SNAYPER ({tier} PIPS)",
        "HOLD": f"🎯 ULTRA SNAYPER ({tier} PIPS)",
        "PRE_5M": "⏳ 5 DAQIQA OLDIN OGOHLANTIRISH",
        "WARN_5M": "⚠️ 5 DAQIQA QOLDI",
        "WARN_10M": "⏳ 10 DAQIQA QOLDI",
        "CLOSE_NOW": "🚨 YOPILISH VAQTI",
        "CLOSED": "🛌 BOZOR YOPIQ",
        "WAIT": "⏳ KUZATUVDA",
        "ERROR": "❌ XATO"
    }
    menu_type = menu_map.get(mode, f"🎯 ULTRA SNAYPER ({mode})")

    if display_sig == "WAIT":
        score_txt = "KUZATUV"
        accuracy = 0
    else:
        accuracy = res.get("accuracy", 0)
        score_txt = f"{accuracy}%"

    now_min = now_uz.minute
    mins_left = 15 - (now_min % 15)
    end_dt = now_uz + timedelta(minutes=mins_left)

    asset = {
        "name": "GOLD# (XAUUSD)",
        "yf": "GC=F",
        "closed": mode == "CLOSED",
        "close_reason": res.get("report", ""),
        "signal": display_sig,
        "menu_type": menu_type,
        "accuracy": accuracy,
        "score": score_txt,
        "session": session_name,
        "vol_ratio": 1.0,
        "bank_active": mode in ["NEW", "HOLD", "WARN_5M", "WARN_10M", "CLOSE_NOW"],
        "price": entry,
        "live_price": price,
        "live_pips": res.get("live_pips", 0),
        "tp": tp,
        "sl": sl,
        "tp_pips": tier,
        "sl_pips": 60,
        "fast_pips": tier,
        "trend_pips": tier,
        "pip_size": 0.1,
        "pip_usd": 1.0,
        "dec": 2,
        "dur_mins": 15,
        "entry_hour": now_uz.strftime("%H:%M"),
        "end_hour": end_dt.strftime("%H:%M"),
        "warn_hour": (end_dt - timedelta(minutes=5)).strftime("%H:%M"),
        "trader_signal": "WAIT",
        "trader_status": "—",
        "trader_buy_pct": 50,
        "trader_sell_pct": 50,
        "trader_dur": 60,
        "trader_entry": price,
        "trader_pips": 0,
        "trader_enter_hour": now_uz.strftime("%H:%M"),
        "trader_exit_hour": now_uz.strftime("%H:%M"),
        "trader_warn_hour": now_uz.strftime("%H:%M"),
        "fib": {},
        "report": res.get("report", ""),
        "written": res.get("written", ""),
    }

    assets = [asset]
    CACHE_DATA.update({"timestamp": now_ts, "assets": assets})
    return assets

def format_tg_menu_reply(cmd):
    now_uz = datetime.now(timezone(timedelta(hours=5)))
    if "STATISTIKA" in cmd:
        return format_stats_text()
    assets = get_latest_assets()
    macro = get_gov_macro_filter()
    sess = get_bank_session(now_uz, macro["desc"])

    if not assets:
        return "⏳ Ma'lumot yuklanmoqda..."

    if "SESSIYA" in cmd:
        return f"🏛️ <b>FAOL BANK SESSIYASI</b>\n\n⏰ {now_uz.strftime('%H:%M:%S')} UZB\n{sess}"

    a = assets[0]
    if "YOZMA" in cmd:
        return f"📝 <b>YOZMA ANALIZ</b>\n\n{a.get('written', '')}"

    if "FIBONACCI" in cmd or "LIMIT" in cmd:
        return "📐 Fibonacci 61.8% + Trendline\n\nHozircha Fibo limit orderlar faol emas. Asosiy tizim ULTRA SNAYPER."

    if "TREYDER" in cmd:
        return "🐋 Top treyderlar\n\nHozircha ma'lumot yo'q."

    em = "🟢" if a["signal"] == "BUY" else ("🔴" if a["signal"] == "SELL" else "⏳")
    return (
        f"{em} <b>{a['name']} — {a['signal']}</b>\n\n"
        f"📌 {a['menu_type']}\n"
        f"🎯 Kirish: <b>{a['price']}</b>\n"
        f"✅ TP: <b>{a['tp']}</b> (+{a['tp_pips']}p)\n"
        f"🛑 SL: <b>{a['sl']}</b> (-{a['sl_pips']}p)\n"
        f"⏰ {a['entry_hour']} ➔ {a['end_hour']}\n\n"
        f"<b>Hisobot:</b>\n{a.get('report', '')}"
    )

def process_tg_update(upd):
    global TG_CHAT_ID
    msg = upd.get("message") or upd.get("edited_message")
    if not msg:
        return
    cid = str(msg["chat"]["id"])
    if TG_CHAT_ID and cid != str(TG_CHAT_ID):
        return
    if not TG_CHAT_ID:
        TG_CHAT_ID = cid
    txt = (msg.get("text") or "").strip()
    if txt.startswith("/start"):
        tg_send(
            "✅ <b>TREDING SIGNAL BOT ISHGA TUSHDI!</b>\n\n"
            "Endi <b>ULTRA SNAYPER</b> (8/8 filtr) signallari avtomatik keladi.\n\n"
            "Pastdagi tugmalardan birini tanlang 👇",
            chat_id=cid, with_menu=True
        )
    else:
        reply = format_tg_menu_reply(txt)
        tg_send(reply, chat_id=cid, with_menu=True)

def ensure_webhook():
    if TG_TOKEN and RENDER_URL:
        wh_url = f"{RENDER_URL.rstrip('/')}/tg_webhook/{TG_TOKEN}"
        tg_api_call("setWebhook", {"url": wh_url, "drop_pending_updates": False}, timeout=5)

def bg_worker():
    time.sleep(2)
    ensure_webhook()
    tick = 0
    while True:
        try:
            get_latest_assets(force=True)
        except Exception:
            traceback.print_exc()
        tick += 1
        if tick % 12 == 0:
            ensure_webhook()
        if RENDER_URL and tick % 18 == 0:
            try:
                fetch_json(RENDER_URL.rstrip("/") + "/health", 10)
            except Exception:
                pass
        time.sleep(20)

threading.Thread(target=bg_worker, daemon=True).start()

@app.route(f'/tg_webhook/{TG_TOKEN}', methods=['POST'])
def tg_webhook():
    try:
        upd = request.get_json(silent=True) or {}
        if upd:
            threading.Thread(target=process_tg_update, args=(upd,), daemon=True).start()
    except Exception:
        pass
    return jsonify({"ok": True})

@app.route('/')
def index():
    try:
        return render_template('index.html')
    except Exception:
        return "<h1>XM GOLD & BTC PRO — SNAYPER V8</h1><p>Server 24/7 faol!</p>"

SW_JS = """
self.addEventListener('install', function(e) { self.skipWaiting(); });
self.addEventListener('activate', function(e) { e.waitUntil(self.clients.claim()); });
self.addEventListener('notificationclick', function(e) {
  e.notification.close();
  e.waitUntil(self.clients.matchAll({type: 'window', includeUncontrolled: true}).then(function(list) {
    for (var i = 0; i < list.length; i++) { if ('focus' in list[i]) return list[i].focus(); }
    if (self.clients.openWindow) return self.clients.openWindow('/');
  }));
});
"""

@app.route('/sw.js')
def service_worker():
    resp = app.response_class(SW_JS, mimetype="application/javascript")
    resp.headers["Cache-Control"] = "no-cache"
    return resp

@app.route('/health')
def health():
    return jsonify({"ok": True, "data_age": int(time.time() - CACHE_DATA["timestamp"]) if CACHE_DATA["timestamp"] else None})

@app.route('/test_tg')
def test_tg():
    ensure_webhook()
    ok = tg_send("🔔 <b>TEST XABAR:</b> Bot va veb-ilova faol!", with_menu=True)
    return jsonify({"ok": ok, "chat_id": TG_CHAT_ID})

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
    global LAST_TG_API_SEND
    try:
        if time.time() - LAST_TG_API_SEND < 10:
            return jsonify({"ok": False, "error": "rate_limited"}), 429
        LAST_TG_API_SEND = time.time()
        ok = tg_send(str((request.get_json(silent=True) or {}).get("text", ""))[:1000])
        return jsonify({"ok": ok})
    except Exception:
        return jsonify({"ok": False})

@app.route('/signals_all')
def signals_all():
    now_uz = datetime.now(timezone(timedelta(hours=5)))
    valid = get_latest_assets(force=True)
    macro = get_gov_macro_filter()
    return jsonify({
        "assets": valid,
        "stats": get_stats(),
        "data_age": 0,
        "server_time": now_uz.strftime("%H:%M:%S"),
        "session": get_bank_session(now_uz, macro["desc"])
    })

if __name__ == '__main__':
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
