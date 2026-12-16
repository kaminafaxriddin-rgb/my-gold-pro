import os
import io
import gc
import time
import json
import threading
import urllib.request
import traceback
from datetime import datetime, timezone, timedelta
from concurrent.futures import ThreadPoolExecutor
from flask import Flask, render_template, request, jsonify, send_file
from gtts import gTTS

import strategy  # ✅ YANGI TIZIM

app = Flask(__name__)

TG_TOKEN = os.environ.get("TELEGRAM_TOKEN") or os.environ.get("BOT_TOKEN") or ""
TG_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID") or "7809152940"
RENDER_URL = os.environ.get("RENDER_EXTERNAL_URL") or ""

CACHE_DATA = {"timestamp": 0, "assets": []}
MACRO_CACHE = {"timestamp": 0, "dxy_dir": "NEUTRAL", "us10y_dir": "NEUTRAL", "desc": "Makro tahlil yuklanmoqda..."}
TRADER_TIMERS = {}
SIGNAL_TIMERS = {}
SENT_TG_KEYS = {}
LAST_CLEANUP_TS = time.time()
COOLDOWN = {}
HISTORY = []
CANDLE_CACHE = {}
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

def record_result(name, s, now_price, pip_size, reason, now_ts):
    entry, side = s["entry"], s["sig"]
    if reason == "TP":
        pips = int(s["tp_pips"])
    elif reason == "SL":
        pips = -int(s["sl_pips"])
    elif side == "BUY":
        pips = int((now_price - entry) / pip_size)
    else:
        pips = int((entry - now_price) / pip_size)
    rec = {"name": name, "side": side, "strategy": s.get("menu_type", ""), "entry": entry,
           "reason": reason, "pips": pips, "ts": int(now_ts)}
    HISTORY.append(rec)
    del HISTORY[:-300]
    save_history()
    return rec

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
        return "📈 <b>HAQIQIY STATISTIKA</b>\n\nHali yopilgan signal yo'q. Natijalar signal TP, SL yoki vaqt bilan yopilganda to'planadi."
    out = [
        "📈 <b>HAQIQIY STATISTIKA</b> (oxirgi signallar)",
        f"\nJami: <b>{st['total']}</b> | Foydali: <b>{st['wins']}</b> | Zararli: <b>{st['losses']}</b>",
        f"Yutuq foizi: <b>{st['winrate']}%</b>",
        f"TP: {st['tp']} | SL: {st['sl']} | Vaqt tugagan: {st['expired']}",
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

    dxy_dir = "NEUTRAL"
    us10y_dir = "NEUTRAL"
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
        desc = "🏛️
