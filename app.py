import os
import io
import gc
import time
import json
import threading
import urllib.request
import html
import re
import traceback
from datetime import datetime, timezone, timedelta
from concurrent.futures import ThreadPoolExecutor
from flask import Flask, render_template, request, jsonify, send_file
from gtts import gTTS
from strategy import ema_val, rsi_val, decide_signal, decide_pro, get_mode, mode_params
import backtest as bt_mod

app = Flask(__name__)

TG_TOKEN = os.environ.get("TELEGRAM_TOKEN") or os.environ.get("BOT_TOKEN") or ""
TG_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID") or "7809152940"
# ntfy mavzusi: Render'dagi NTFY_TOPIC sozlamasi ustun. Bo'sh bo'lsa shu standart nom ishlatiladi.
# Standart nomni faqat PRIVATE (yopiq) GitHub repo'da qoldiring. "off" yozsangiz ntfy o'chadi.
DEFAULT_NTFY_TOPIC = "gold-btc-yxzle7y04cjgyd"
DEFAULT_SITE = "https://my-gold-pro.onrender.com"
_nt = (os.environ.get("NTFY_TOPIC") or "").strip()
NTFY_TOPIC = "" if _nt.lower() == "off" else (_nt or DEFAULT_NTFY_TOPIC)
NTFY_SERVER = (os.environ.get("NTFY_SERVER") or "https://ntfy.sh").rstrip("/")
RENDER_URL = os.environ.get("RENDER_EXTERNAL_URL") or ""

CACHE_DATA = {"timestamp": 0, "assets": []}
BOOT_TS = time.time()
DATA_STATUS = {"last_ok": 0, "last_error": "", "fails": 0, "alert_ts": 0, "alerted": False}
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
            [{"text": "📊 BARCHA SIGNALLAR"}, {"text": "⏱ SIGNAL QACHON KELADI"}],
            [{"text": "💎 KUCHLI TREND (SUPER)"}, {"text": "🏦 BANKLAR IMPULSI"}],
            [{"text": "🎯 ULTRA SNAYPER"}, {"text": "🏆 PRO TREYDERLAR"}],
            [{"text": "🐋 TOP TREYDERLAR"}, {"text": "📝 YOZMA ANALIZ"}],
            [{"text": "🏛️ BANK SESSIYASI"}, {"text": "📈 STATISTIKA"}],
            [{"text": "🧪 REAL SINOV (BACKTEST)"}]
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

def ntfy_send(text, priority=3, tags=None):
    """ntfy.sh orqali telefonga push-bildirishnoma (Telegram'siz ham ishlaydi)."""
    if not NTFY_TOPIC:
        return False
    plain = html.unescape(re.sub(r"<[^>]+>", "", text)).strip()
    parts = plain.split("\n", 1)
    title = parts[0].strip()[:120]
    body = (parts[1] if len(parts) > 1 else parts[0]).strip()[:900]
    payload = {"topic": NTFY_TOPIC, "title": title, "message": body or title,
               "priority": priority, "tags": tags or []}
    payload["click"] = RENDER_URL or DEFAULT_SITE
    data = json.dumps(payload).encode("utf-8")
    for attempt in range(2):
        try:
            req = urllib.request.Request(NTFY_SERVER, data=data, headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=8) as r:
                if 200 <= r.status < 300:
                    return True
        except Exception:
            if attempt == 1:
                traceback.print_exc()
            time.sleep(1)
    return False

def alert_send(text):
    """Muhim xabar: Telegram'ga ham, ntfy'ga ham yuboradi."""
    ok = tg_send(text)
    if NTFY_TOPIC:
        up = text.upper()
        if "YANGI SIGNAL" in up:
            prio, tags = 5, ["green_circle" if " BUY" in up else "red_circle"]
        elif "BITIM YOPILDI" in up:
            prio, tags = 4, ["checkered_flag"]
        elif "BITIM HOLATI" in up:
            prio, tags = 4, ["bell"]
        elif "YANGILANMAYAPTI" in up:
            prio, tags = 4, ["warning"]
        elif "TIKLANDI" in up:
            prio, tags = 3, ["white_check_mark"]
        elif "KUNLIK HIMOYA" in up:
            prio, tags = 4, ["octagonal_sign"]
        elif "KUNLIK HISOBOT" in up:
            prio, tags = 3, ["bar_chart"]
        else:
            prio, tags = 3, ["hourglass"]
        threading.Thread(target=ntfy_send, args=(text, prio, tags), daemon=True).start()
    return ok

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

# ---------- Saqlanadigan holat (Upstash Redis, bepul) ----------
UPSTASH_URL = (os.environ.get("UPSTASH_REDIS_REST_URL") or "").strip().rstrip("/")
UPSTASH_TOKEN = (os.environ.get("UPSTASH_REDIS_REST_TOKEN") or "").strip()
PERSIST_ON = bool(UPSTASH_URL and UPSTASH_TOKEN)
STATE_KEY = "snayper_v8_state"
STATE_LOCK = threading.Lock()
NEAR_SENT = {}
NEAR_ALERTS = os.environ.get("NEAR_ALERTS", "1") != "0"
try:
    DAILY_LOSS_R = float(os.environ.get("DAILY_LOSS_R", "3") or 3)
except Exception:
    DAILY_LOSS_R = 3.0
GUARD_DATE = {"d": ""}
SUMMARY_DATE = {"d": ""}
UZ_TZ = timezone(timedelta(hours=5))

def _upstash(cmd, timeout=6):
    if not PERSIST_ON:
        return None
    try:
        req = urllib.request.Request(UPSTASH_URL, data=json.dumps(cmd).encode("utf-8"),
                                     headers={"Authorization": "Bearer " + UPSTASH_TOKEN, "Content-Type": "application/json"},
                                     method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        traceback.print_exc()
        return None

def _state_snapshot():
    timers = {}
    for k, v in list(SIGNAL_TIMERS.items()):
        d = dict(v)
        for f in ("entry_dt", "end_dt"):
            if isinstance(d.get(f), datetime):
                d[f] = d[f].isoformat()
        timers[k] = d
    return {"history": list(HISTORY)[-300:], "cooldown": dict(COOLDOWN), "timers": timers, "saved": int(time.time())}

def _push_state():
    with STATE_LOCK:
        try:
            _upstash(["SET", STATE_KEY, json.dumps(_state_snapshot(), ensure_ascii=False)])
        except Exception:
            traceback.print_exc()

def save_state():
    """Tarix, ochiq signallar va sovutish vaqtlarini saqlaydi (Upstash bo'lsa tashqi xotiraga)."""
    save_history()
    if PERSIST_ON:
        threading.Thread(target=_push_state, daemon=True).start()

def load_state():
    global HISTORY
    if PERSIST_ON:
        res = _upstash(["GET", STATE_KEY], 8)
        raw = res.get("result") if isinstance(res, dict) else None
        if raw:
            try:
                snap = json.loads(raw)
                HISTORY = list(snap.get("history", []))[-300:]
                COOLDOWN.update({k: float(v) for k, v in snap.get("cooldown", {}).items()})
                for k, v in snap.get("timers", {}).items():
                    for f in ("entry_dt", "end_dt"):
                        if isinstance(v.get(f), str):
                            v[f] = datetime.fromisoformat(v[f])
                    SIGNAL_TIMERS[k] = v
                print("Holat tiklandi: %d natija, %d ochiq signal" % (len(HISTORY), len(SIGNAL_TIMERS)))
                return
            except Exception:
                traceback.print_exc()
    load_history()

def _today_start_ts():
    return datetime.now(UZ_TZ).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()

def get_today_r():
    t0 = _today_start_ts()
    return round(sum(r.get("r", 0) for r in HISTORY if r["ts"] >= t0), 2)

def check_daily_guard():
    """Kunlik zarar chegarasiga yetilsa, bir marta ogohlantiradi."""
    tr = get_today_r()
    if tr <= -DAILY_LOSS_R:
        d = datetime.now(UZ_TZ).strftime("%Y-%m-%d")
        if GUARD_DATE["d"] != d:
            GUARD_DATE["d"] = d
            alert_send(f"🛑 <b>KUNLIK HIMOYA YOQILDI</b>\n\nBugungi natija {tr:+.1f}R (chegara -{DAILY_LOSS_R:g}R). Bugun yangi signal berilmaydi, ertaga tiklanadi.")

def check_data_health():
    """Maʼlumot 10 daqiqadan ortiq yangilanmasa ogohlantiradi; tiklansa xabar beradi."""
    base = max(DATA_STATUS["last_ok"], BOOT_TS)
    age = time.time() - base
    if age > 600 and time.time() - DATA_STATUS["alert_ts"] > 3 * 3600:
        DATA_STATUS["alert_ts"] = time.time()
        DATA_STATUS["alerted"] = True
        alert_send(f"⚠️ <b>MA'LUMOT YANGILANMAYAPTI</b>\n\nNarx maʼlumoti {int(age // 60)} daqiqadan beri yangilanmayapti. Signallar to'xtab turibdi, eski narxga ishonmang. Sabab: {DATA_STATUS['last_error'] or 'manba javob bermayapti (Yahoo)'}")
    elif DATA_STATUS["alerted"] and age < 120:
        DATA_STATUS["alerted"] = False
        alert_send("✅ <b>MA'LUMOT TIKLANDI</b>\n\nNarx maʼlumoti yana yangilanmoqda, signallar qayta ishlayapti.")

def daily_summary_if_due():
    now = datetime.now(UZ_TZ)
    d = now.strftime("%Y-%m-%d")
    if now.hour == 23 and now.minute >= 50 and SUMMARY_DATE["d"] != d:
        SUMMARY_DATE["d"] = d
        t0 = _today_start_ts()
        rows = [r for r in HISTORY if r["ts"] >= t0]
        if rows:
            w = sum(1 for r in rows if r["pips"] > 0)
            lines = "\n".join(f"• {r['name']} {r['side']} → {r['reason']} ({r.get('r', 0):+.2f}R)" for r in rows[-8:])
            text = f"📊 <b>KUNLIK HISOBOT</b>\n\nBugun {len(rows)} ta signal yopildi: foydali {w}, zararli {len(rows) - w}.\nJami: {get_today_r():+.2f}R\n\n{lines}"
        else:
            text = "📊 <b>KUNLIK HISOBOT</b>\n\nBugun yopilgan signal bo'lmadi."
        alert_send(text)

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
    try:
        score = int(str(s.get("score", "0/10")).split("/")[0])
    except Exception:
        score = 0
    r_mult = round(pips / max(1, int(s["sl_pips"])), 2)
    rec = {"name": name, "side": side, "strategy": s.get("menu_type", ""), "entry": entry,
           "reason": reason, "pips": pips, "r": r_mult, "ts": int(now_ts), "score": score}
    HISTORY.append(rec)
    del HISTORY[:-300]
    save_history()
    return rec

def get_stats():
    n = len(HISTORY)
    wins = sum(1 for r in HISTORY if r["pips"] > 0)
    tp = sum(1 for r in HISTORY if r["reason"] == "TP")
    sl = sum(1 for r in HISTORY if r["reason"] == "SL")
    rr = [r["r"] for r in HISTORY if "r" in r]
    pos = sum(x for x in rr if x > 0)
    neg = -sum(x for x in rr if x < 0)

    def grp(rows):
        return {"n": len(rows), "wins": sum(1 for r in rows if r["pips"] > 0),
                "pips": sum(r["pips"] for r in rows), "r": round(sum(r.get("r", 0) for r in rows), 2)}
    by_type = {}
    for r in HISTORY:
        by_type.setdefault(r.get("strategy") or "-", []).append(r)
    scored = [r for r in HISTORY if r.get("score")]
    by_score = {
        "9-10 ball": [r for r in scored if r["score"] >= 9],
        "7-8 ball": [r for r in scored if 7 <= r["score"] <= 8],
        "6 va past": [r for r in scored if r["score"] <= 6],
    }
    by_asset = {
        "Oltin (GOLD)": [r for r in HISTORY if "GOLD" in r["name"]],
        "Bitcoin (BTC)": [r for r in HISTORY if "BTC" in r["name"]],
    }
    by_scheme = {
        "Asosiy sxema": [r for r in HISTORY if "PRO" not in r["name"]],
        "PRO sxema": [r for r in HISTORY if "PRO" in r["name"]],
    }
    return {
        "by_type": {k: grp(v) for k, v in by_type.items()},
        "by_score": {k: grp(v) for k, v in by_score.items() if v},
        "by_asset": {k: grp(v) for k, v in by_asset.items() if v},
        "by_scheme": {k: grp(v) for k, v in by_scheme.items() if v},
        "total": n, "wins": wins, "losses": n - wins, "tp": tp, "sl": sl, "expired": n - tp - sl,
        "winrate": round(wins * 100.0 / n, 1) if n else None,
        "total_pips": sum(r["pips"] for r in HISTORY),
        "r_n": len(rr), "total_r": round(sum(rr), 2),
        "avg_r": round(sum(rr) / len(rr), 2) if rr else None,
        "profit_factor": round(pos / neg, 2) if neg > 0 else None,
        "today_r": get_today_r(),
        "last": HISTORY[-30:][::-1]
    }

# ---------- Serverda avtomatik REAL sinov (backtest) ----------
BT = {"running": False, "started": 0, "updated": 0, "result": None, "error": "", "progress": ""}
BT_LOCK = threading.Lock()
BT_DAYS = 40

def _bt_best(rows):
    cands = [(k, v) for k, v in rows.items() if v["n"] >= 15 and v["total_r"] > 0 and (v["pf"] or 0) >= 1.1]
    return max(cands, key=lambda kv: kv[1]["total_r"])[0] if cands else None

def run_server_backtest():
    """Oxirgi ~40 kun real maʼlumotda barcha rejimlar va PRO sxemani sinaydi (fonda, sekin va ehtiyotkor)."""
    with BT_LOCK:
        if BT["running"]:
            return
        BT.update({"running": True, "started": time.time(), "error": "", "progress": "boshlanmoqda"})
    try:
        if DATA_STATUS["fails"] > 0:
            raise RuntimeError("Jonli maʼlumot manbasi hozir ishlamayapti, sinov keyinroq")
        bt_mod.FETCH_DELAY = 2.5          # Yahoo'ni bosmaslik uchun so'rovlar orasida pauza
        out = {}
        live_mode = get_mode()
        for key in ("gold", "btc"):
            cfg = bt_mod.ASSETS[key]
            BT["progress"] = f"{key}: maʼlumot yuklanmoqda"
            data = bt_mod.load_data(key)
            rows, blockers = {}, []
            for mode in ("strict", "normal", "relaxed"):
                BT["progress"] = f"{key}: {mode} sinalmoqda"
                stats = {} if mode == live_mode else None
                trades = bt_mod.run_backtest(cfg, data, BT_DAYS, "main", mode_params(mode), stats, 0.004)
                rows[mode] = bt_mod.summarize_r(trades)
                if stats and stats.get("steps"):
                    top = sorted(stats.get("why", {}).items(), key=lambda kv: -kv[1])[:6]
                    blockers = [{"n": k, "pct": round(100.0 * v / stats["steps"])} for k, v in top]
            BT["progress"] = f"{key}: PRO sinalmoqda"
            rows["pro"] = bt_mod.summarize_r(bt_mod.run_backtest(cfg, data, BT_DAYS, "pro", None, None, 0.004))
            out[key] = {"name": cfg["xm"], "rows": rows, "blockers": blockers, "best": _bt_best(rows)}
        BT["result"] = {"assets": out, "days": BT_DAYS, "live_mode": live_mode}
        BT["updated"] = time.time()
        BT["progress"] = "tugadi"
    except Exception as e:
        traceback.print_exc()
        BT["error"] = str(e)[:200]
    finally:
        BT["running"] = False

def bt_worker():
    time.sleep(150)
    while True:
        try:
            run_server_backtest()
        except Exception:
            traceback.print_exc()
        time.sleep(12 * 3600)

def format_bt_text():
    if BT["running"]:
        return f"🧪 <b>REAL SINOV</b>\n\nHozir ishlayapti: {BT['progress']}. Bir necha daqiqadan keyin qayta bosing."
    if not BT["result"]:
        return "🧪 <b>REAL SINOV</b>\n\nSinov hali bajarilmagan. Saytdagi tugma bilan ishga tushiring (3-10 daqiqa)." + (f"\nXato: {BT['error']}" if BT["error"] else "")
    res = BT["result"]
    out = [f"🧪 <b>REAL SINOV</b> (oxirgi {res['days']} kun, hozirgi rejim: {res['live_mode']})"]
    labels = {"strict": "Qattiq", "normal": "Normal", "relaxed": "Yumshoq", "pro": "PRO sxema"}
    for key, a in res["assets"].items():
        out.append(f"\n<b>{a['name']}</b>")
        for k, v in a["rows"].items():
            if v["n"]:
                out.append(f"• {labels[k]}: {v['n']} ta | yutuq {v['winrate']}% | {v['total_r']:+.1f}R | PF {v['pf'] if v['pf'] is not None else '-'}")
            else:
                out.append(f"• {labels[k]}: signal bo'lmadi")
        out.append(f"⭐ Eng yaxshi: {labels.get(a['best'], 'hech qaysi (ishonchli foyda ko‘rinmadi)')}")
        if a["blockers"]:
            out.append("Eng ko'p to'sgan: " + "; ".join(f"{b['n']} ({b['pct']}%)" for b in a["blockers"][:3]))
    out.append("\nBu o'tmish natijasi, kelajakni kafolatlamaydi.")
    return "\n".join(out)

def get_signal_rate():
    """Oxirgi 7 kundagi yopilgan signallar soni (taxminiy chastota)."""
    if not HISTORY:
        return None
    now = time.time()
    first = min(r["ts"] for r in HISTORY)
    days = max(1.0, min(7.0, (now - first) / 86400.0))
    n = sum(1 for r in HISTORY if r["ts"] >= now - 7 * 86400)
    return {"n": n, "days": round(days, 1), "per_day": round(n / days, 1)}

def format_stats_text():
    st = get_stats()
    if not st["total"]:
        return "📈 <b>HAQIQIY STATISTIKA</b>\n\nHali yopilgan signal yo'q. Natijalar signal TP, SL yoki vaqt bilan yopilganda to'planadi."
    out = [
        "📈 <b>HAQIQIY STATISTIKA</b>",
        f"\nJami: <b>{st['total']}</b> | Foydali: <b>{st['wins']}</b> | Zararli: <b>{st['losses']}</b>",
        f"Yutuq foizi: <b>{st['winrate']}%</b>",
        f"TP: {st['tp']} | SL: {st['sl']} | Vaqt tugagan: {st['expired']}",
    ]
    if st["r_n"]:
        pf = st["profit_factor"] if st["profit_factor"] is not None else "-"
        out.append(f"Jami natija: <b>{st['total_r']:+.2f}R</b> | O'rtacha: {st['avg_r']:+.2f}R | Profit factor: {pf}")
        out.append(f"Bugun: <b>{st['today_r']:+.2f}R</b> (himoya chegarasi -{DAILY_LOSS_R:g}R)")
    for title, key in (("Aktiv bo'yicha", "by_asset"), ("Sxema bo'yicha", "by_scheme"), ("Ball bo'yicha", "by_score")):
        if st[key]:
            out.append(f"\n<b>{title}:</b>")
            for k, g in st[key].items():
                out.append(f"• {k}: {g['n']} ta | yutuq {round(g['wins'] * 100 / g['n'])}% | {g['r']:+.2f}R")
    out.append("\n<b>Oxirgi 5 ta:</b>")
    for r in st["last"][:5]:
        out.append(f"• {r['name']} {r['side']} → {r['reason']} ({r.get('r', 0):+.2f}R)")
    return "\n".join(out)

load_state()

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

def _offset(yf_sym):
    try:
        return float(os.environ.get("XM_OFFSET_GOLD" if yf_sym == "GC=F" else "XM_OFFSET_BTC", "0") or 0)
    except Exception:
        return 0.0

def get_live_xm_spot(yf_sym):
    v = _get_live_xm_spot_raw(yf_sym)
    return (v + _offset(yf_sym)) if v is not None else None

def _get_live_xm_spot_raw(yf_sym):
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
            return float(fetch_json(u3, 3)[0]["spreadProfilePrices"][0]["bid"])
    except Exception:
        pass
    return None

CB_GRAN = {"5m": 300, "15m": 900, "1h": 3600, "1d": 86400}

def fetch_coinbase_candles(interval):
    """Yahoo ishlamasa, Bitcoin shamlarini Coinbase'dan oladi (zaxira)."""
    raw = fetch_json("https://api.exchange.coinbase.com/products/BTC-USD/candles?granularity=%d" % CB_GRAN[interval], 8)
    rows = sorted(raw, key=lambda r: r[0])          # [vaqt, low, high, open, close, hajm]
    return [[r[0], float(r[3]), float(r[2]), float(r[1]), float(r[4]), float(r[5] or 100)] for r in rows]

def fetch_tf_candles(interval, rng, spot_price, symbol="GC=F", keep=140):
    key = (symbol, interval, rng)
    now_ts = time.time()
    cached = CANDLE_CACHE.get(key)
    ttl = 900 if interval == "1d" else 15
    if cached and now_ts - cached[0] < ttl:
        candles = [c[:] for c in cached[1]]
    else:
        raw, last_err = None, None
        for host in ("query1", "query2"):
            try:
                raw = fetch_json(f"https://{host}.finance.yahoo.com/v8/finance/chart/{symbol}?interval={interval}&range={rng}", 5)
                break
            except Exception as e:
                last_err = e
        if raw is None:
            cb = None
            if symbol == "BTC-USD" and interval in CB_GRAN:
                try:
                    cb = fetch_coinbase_candles(interval)[-keep:]
                    CANDLE_CACHE[key] = (now_ts, [c[:] for c in cb])
                except Exception:
                    cb = None
            if cb:
                candles = cb
            elif cached:
                candles = [c[:] for c in cached[1]]
            else:
                raise last_err
        else:
            res = raw["chart"]["result"][0]
            ts, q = res["timestamp"], res["indicators"]["quote"][0]
            candles = []
            for i in range(len(ts)):
                if None not in (q["close"][i], q["open"][i], q["high"][i], q["low"][i]):
                    candles.append([ts[i], float(q["open"][i]), float(q["high"][i]), float(q["low"][i]), float(q["close"][i]), float((q["volume"][i] if q.get("volume") else 0) or 100)])
            candles = candles[-keep:]
            CANDLE_CACHE[key] = (now_ts, [c[:] for c in candles])
    if spot_price and candles and candles[-1][4] > 0:
        ratio = spot_price / candles[-1][4]
        for c in candles:
            c[1] *= ratio
            c[2] *= ratio
            c[3] *= ratio
            c[4] *= ratio
    return candles


XM_ASSETS = [
    {"xm": "GOLD# (XAUUSD)", "yf": "GC=F", "pip": 0.1, "dec": 2, "pip_usd": 1.0, "dur": 60, "min_sl": 60, "macro_gate": True},
    {"xm": "BTCUSD# (Bitcoin)", "yf": "BTC-USD", "pip": 1.0, "dec": 1, "pip_usd": 1.0, "dur": 60, "min_sl": 120, "macro_gate": False}
]
PRO_ASSETS = [dict(x, key=x["yf"] + "|PRO", scheme="pro", xm=x["xm"] + " 🏆PRO") for x in XM_ASSETS]

def evaluate_asset_strict(item):
    try:
        sym = item["yf"]
        tkey = item.get("key", sym)
        scheme = item.get("scheme", "main")
        closed_mkt, close_reason = is_market_closed_uz(sym)
        spot = get_live_xm_spot(sym)
        c_m15 = fetch_tf_candles("15m", "5d", spot, sym)
        c_h1 = fetch_tf_candles("1h", "1mo", spot, sym)
        c_m5 = fetch_tf_candles("5m", "5d", spot, sym)
        c_d1 = fetch_tf_candles("1d", "1y", spot, sym, keep=300) if scheme == "pro" else None
        if len(c_m15) < 40 or len(c_h1) < 40 or len(c_m5) < 3:
            return None

        now_uz = datetime.now(timezone(timedelta(hours=5)))
        now_ts = time.time()
        macro = get_gov_macro_filter()
        dxy_dir = macro["dxy_dir"]
        us10y_dir = macro["us10y_dir"]
        session_name = get_bank_session(now_uz, macro["desc"])

        macro_buy_ok = (dxy_dir != "UP") and (us10y_dir != "UP")
        macro_sell_ok = (dxy_dir != "DOWN") and (us10y_dir != "DOWN")
        macro_super_buy = (dxy_dir == "DOWN" and us10y_dir == "DOWN")
        macro_super_sell = (dxy_dir == "UP" and us10y_dir == "UP")

        def _tr_send(t):
            if scheme == "main":
                tg_send(t)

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
        h1_e200 = ema_val(h1_c[-120:], 200) if len(h1_c) >= 120 else h1_e50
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
        sl_pips = max(55, int(fast_pips * 0.55))

        real_b_buy, real_b_sell = get_crypto_top_traders() if sym == "BTC-USD" else (None, None)
        if real_b_buy is not None:
            trader_buy_pct, trader_sell_pct = real_b_buy, real_b_sell
        else:
            tr_score = 50 + (12 if now_price > h1_e20 else -12) + (10 if h1_e20 > h1_e50 else -10) + (8 if now_price > h1_e200 else -8) + (8 if h4_up else (-8 if h4_dn else 0)) + (6 if live_m15_up else (-6 if live_m15_dn else 0)) + (6 if macro_super_buy else (-6 if macro_super_sell else 0))
            trader_buy_pct = max(5, min(95, tr_score))
            trader_sell_pct = 100 - trader_buy_pct

        if closed_mkt:
            trader_signal, trader_status, trader_dur = "CLOSED", "🔒 BOZOR YOPIQ", 60
        elif real_b_buy is None:
            trader_signal, trader_dur = "WAIT", 60
            trader_status = f"ℹ️ Real treyder ma'lumoti yo'q (indikator: {'BUY' if trader_buy_pct >= 50 else 'SELL'} {max(trader_buy_pct, trader_sell_pct)}%)"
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
        if not t_saved or t_saved["sig"] != trader_signal or now_uz >= t_saved["exit_dt"]:
            if t_saved and t_saved["sig"] in ["BUY", "SELL"] and t_saved["sig"] != trader_signal:
                old_dir = t_saved["sig"]
                old_en = t_saved["entry"]
                tr_res_pips = int((now_price - old_en) / pip_size) if old_dir == "BUY" else int((old_en - now_price) / pip_size)
                res_lbl = f"✅ +{tr_res_pips} PIPS FOYDA" if tr_res_pips >= 0 else f"❌ {tr_res_pips} PIPS ZARAR"
                _tr_send(f"🐋 <b>TOP TREYDERLAR POZITSIYADAN CHIQDI!</b>\n\n📌 Aktiv: <b>{item['xm']}</b> ({old_dir})\n🎯 Kirgan narxi: <b>{old_en}</b>\n🏁 Chiqqan narxi: <b>{round(now_price, dec)}</b>\n💰 Natija: <b>{res_lbl}</b>")

            enter_dt, exit_dt = now_uz, now_uz + timedelta(minutes=trader_dur)
            t_entry = round(now_price, dec)
            TRADER_TIMERS[sym] = {"sig": trader_signal, "enter_dt": enter_dt, "exit_dt": exit_dt, "entry": t_entry}
            if trader_signal in ["BUY", "SELL"]:
                tk_key = f"TR_{sym}_{trader_signal}_{enter_dt.strftime('%H%M')}"
                if tk_key not in SENT_TG_KEYS:
                    SENT_TG_KEYS[tk_key] = now_ts
                    _tr_send(f"🐋 <b>TOP TREYDERLAR BOZORGA KIRDI!</b>\n\n📌 Aktiv: <b>{item['xm']}</b>\n📈 Yo'nalish: <b>{trader_signal} ({max(trader_buy_pct, trader_sell_pct)}%)</b>\n🎯 Kirish narxi: <b>{t_entry}</b>\n⏰ Kirish: {enter_dt.strftime('%H:%M')} ➔ Chiqish: {exit_dt.strftime('%H:%M')}")
        else:
            enter_dt, exit_dt = t_saved["enter_dt"], t_saved["exit_dt"]
            t_entry = t_saved.get("entry", round(now_price, dec))

        trader_pips = 0
        if trader_signal == "BUY":
            trader_pips = int((now_price - t_entry) / pip_size)
        elif trader_signal == "SELL":
            trader_pips = int((t_entry - now_price) / pip_size)

        if scheme == "pro":
            dres = decide_pro(item, c_h1, c_d1, now_price, now_uz, closed_mkt)
        else:
            dres = decide_signal(item, c_m5, c_m15, c_h1, now_price, macro, now_uz, closed_mkt)
        cd_hit, cd_exp = (7200, 3600) if scheme == "pro" else (1800, 900)
        signal = dres["signal"]
        menu_type = dres["menu_type"]
        tp_pips = dres["tp_pips"]
        sl_pips = dres["sl_pips"]
        dur_mins = dres["dur_mins"]
        why_txt = dres["why"]
        bank_active = dres["bank_active"]

        s_saved = SIGNAL_TIMERS.get(tkey)
        hit_reason = None
        if s_saved and s_saved["sig"] in ["BUY", "SELL"]:
            if s_saved["sig"] == "BUY":
                if now_price >= s_saved["tp"]:
                    hit_reason = f"✅ TAKE PROFIT (+{s_saved['tp_pips']} pips)"
                elif now_price <= s_saved["sl"]:
                    hit_reason = f"❌ STOP LOSS (-{s_saved['sl_pips']} pips)"
            elif s_saved["sig"] == "SELL":
                if now_price <= s_saved["tp"]:
                    hit_reason = f"✅ TAKE PROFIT (+{s_saved['tp_pips']} pips)"
                elif now_price >= s_saved["sl"]:
                    hit_reason = f"❌ STOP LOSS (-{s_saved['sl_pips']} pips)"

        if s_saved and s_saved["sig"] in ["BUY", "SELL"] and not hit_reason:
            _sgn = 1 if s_saved["sig"] == "BUY" else -1
            _pnl = (now_price - s_saved["entry"]) * _sgn / pip_size
            _tpp, _slp = s_saved["tp_pips"], s_saved["sl_pips"]
            _chg = False
            if _pnl >= _slp and not s_saved.get("n_1r"):
                s_saved["n_1r"] = _chg = True
                alert_send(f"🛡️ <b>BITIM HOLATI: {item['xm']} +1R foyda</b>\n\n{s_saved['sig']} bitimi {int(_pnl)} pips foydada. Xavfni kamaytirish uchun SL ni kirish narxiga ({s_saved['entry']}) surish mumkin. TARIX asl SL/TP bo'yicha yoziladi.")
            if _pnl >= 0.8 * _tpp and not s_saved.get("n_tp80"):
                s_saved["n_tp80"] = _chg = True
                alert_send(f"🎯 <b>BITIM HOLATI: {item['xm']} TP ga yaqin</b>\n\nNarx TP ({s_saved['tp']}) yo'lining 80% idan o'tdi. Foydaning bir qismini olishni o'ylab ko'ring.")
            if _pnl <= -0.8 * _slp and not s_saved.get("n_sl80"):
                s_saved["n_sl80"] = _chg = True
                alert_send(f"⚠️ <b>BITIM HOLATI: {item['xm']} SL ga yaqin</b>\n\nNarx SL ({s_saved['sl']}) ga yaqinlashdi (80%). Reja bo'yicha harakat qiling.")
            if _chg:
                save_state()

        if hit_reason:
            close_key = f"CLOSE_{tkey}_{s_saved['entry_dt'].strftime('%H%M')}"
            if close_key not in SENT_TG_KEYS:
                SENT_TG_KEYS[close_key] = now_ts
                alert_send(f"🏁 <b>BITIM YOPILDI: {item['xm']}</b>\n\nNatija: <b>{hit_reason}</b>\nKirish: <b>{s_saved['entry']}</b> ➔ Yopilish: <b>{round(now_price, dec)}</b>")
            record_result(item["xm"], s_saved, now_price, pip_size, "TP" if "TAKE PROFIT" in hit_reason else "SL", now_ts)
            COOLDOWN[tkey] = now_ts + cd_hit
            SIGNAL_TIMERS.pop(tkey, None)
            s_saved = None
            check_daily_guard()
            save_state()
        elif s_saved and s_saved["sig"] in ["BUY", "SELL"] and now_uz >= s_saved["end_dt"]:
            rec = record_result(item["xm"], s_saved, now_price, pip_size, "VAQT", now_ts)
            alert_send(f"⌛ <b>SIGNAL MUDDATI TUGADI: {item['xm']}</b>\n\nKirish: <b>{s_saved['entry']}</b> ➔ Joriy: <b>{round(now_price, dec)}</b>\nNatija: <b>{rec['pips']:+d} pips</b>")
            COOLDOWN[tkey] = now_ts + cd_exp
            SIGNAL_TIMERS.pop(tkey, None)
            s_saved = None
            check_daily_guard()
            save_state()

        if signal in ["BUY", "SELL"] and now_ts < COOLDOWN.get(tkey, 0):
            signal, menu_type = "WAIT", "⏳ SOVUTISH (yangi signal kutilmoqda)"
            why_txt = "Oxirgi signal yopildi, yangi signal oldidan sovutish"

        if signal in ["BUY", "SELL"] and get_today_r() <= -DAILY_LOSS_R:
            signal, menu_type = "WAIT", "🛑 KUNLIK HIMOYA (yangi signal to'xtatildi)"
            why_txt = f"Kunlik zarar chegarasi (-{DAILY_LOSS_R:g}R) yetdi, bugun yangi signal berilmaydi"

        pts = dres["score10"]
        accuracy = pts * 10
        score_txt = f"{pts}/10"

        saved_active = bool(s_saved and s_saved["sig"] in ["BUY", "SELL"])
        if (signal == "WAIT" and NEAR_ALERTS and NTFY_TOPIC and not closed_mkt and not saved_active
                and dres["ready"] >= 90 and dres.get("need") and now_ts >= COOLDOWN.get(tkey, 0)
                and get_today_r() > -DAILY_LOSS_R and now_ts - NEAR_SENT.get(tkey, 0) > 4 * 3600):
            NEAR_SENT[tkey] = now_ts
            threading.Thread(target=ntfy_send, daemon=True, args=(
                f"👀 Signal yaqin: {item['xm']} ({dres['bias']})\nTayyorlik {dres['ready']}%. {dres['need']}", 2, ["eyes"])).start()
        if not s_saved or (not saved_active and (s_saved["sig"] != signal or signal == "WAIT" or now_uz >= s_saved["end_dt"])):
            s_entry_dt = now_uz
            s_end_dt = now_uz + timedelta(minutes=dur_mins)
            locked_entry = round(now_price, dec)
            calc_dir = signal if signal in ["BUY", "SELL"] else dres["bias"]
            if calc_dir == "BUY":
                locked_tp = round(now_price + tp_pips * pip_size, dec)
                locked_sl = round(now_price - sl_pips * pip_size, dec)
            else:
                locked_tp = round(now_price - tp_pips * pip_size, dec)
                locked_sl = round(now_price + sl_pips * pip_size, dec)

            SIGNAL_TIMERS[tkey] = {
                "sig": signal, "menu_type": menu_type, "accuracy": accuracy, "score": score_txt,
                "tp_pips": tp_pips, "sl_pips": sl_pips, "dur_mins": dur_mins,
                "entry_dt": s_entry_dt, "end_dt": s_end_dt,
                "entry": locked_entry, "tp": locked_tp, "sl": locked_sl
            }

            if signal in ["BUY", "SELL"]:
                save_state()
                open_key = f"OPEN_{tkey}_{signal}_{s_entry_dt.strftime('%H%M')}"
                if open_key not in SENT_TG_KEYS:
                    SENT_TG_KEYS[open_key] = now_ts
                    emoji = "🟢" if signal == "BUY" else "🔴"
                    alert_send(
                        f"{emoji} <b>YANGI SIGNAL: {item['xm']} — {signal} (ball {score_txt})</b>\n\n"
                        f"📌 Strategiya: <b>{menu_type}</b>\n"
                        f"🎯 Kirish: <b>{locked_entry}</b>\n"
                        f"✅ TP: <b>{locked_tp}</b> (+{tp_pips} pips)\n"
                        f"🛑 SL: <b>{locked_sl}</b> (-{sl_pips} pips)\n"
                        f"⚖️ R:R = 1:{round(tp_pips / max(1, sl_pips), 1)}\n"
                        f"⏰ Vaqt: <b>{s_entry_dt.strftime('%H:%M')}</b> ➔ <b>{s_end_dt.strftime('%H:%M')}</b> UZB"
                    )
        else:
            signal = s_saved["sig"]
            menu_type = s_saved["menu_type"]
            accuracy = s_saved["accuracy"]
            score_txt = s_saved.get("score", score_txt)
            if signal in ["BUY", "SELL"]:
                why_txt = "Faol signal kuzatilmoqda (TP/SL/vaqt)"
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
            "signal": signal, "menu_type": menu_type, "accuracy": 0 if closed_mkt else accuracy, "score": score_txt, "why": why_txt, "rr": round(tp_pips / max(1, sl_pips), 2),
            "checks": dres["checks"], "bias": dres["bias"], "ready": dres["ready"], "zone": round(dres["zone"], dec),
            "sup": round(dres["sup"], dec), "res": round(dres["res"], dec),
            "need": dres["need"], "trigger": round(dres["trigger"], dec), "trigger_dist": dres["trigger_dist"],
            "scheme": scheme, "key": tkey,
            "session": session_name, "vol_ratio": round(vol_ratio, 1), "bank_active": bank_active,
            "price": locked_entry, "live_price": round(now_price, dec), "live_pips": live_pips,
            "tp": locked_tp, "sl": locked_sl,
            "tp_pips": tp_pips, "sl_pips": sl_pips, "fast_pips": fast_pips, "trend_pips": trend_pips,
            "pip_size": pip_size, "pip_usd": item["pip_usd"], "dec": dec, "dur_mins": dur_mins,
            "entry_hour": s_entry_dt.strftime("%H:%M"), "end_hour": s_end_dt.strftime("%H:%M"), "warn_hour": (s_end_dt - timedelta(minutes=5)).strftime("%H:%M"),
            "trader_signal": trader_signal, "trader_status": trader_status,
            "trader_buy_pct": trader_buy_pct, "trader_sell_pct": trader_sell_pct, "trader_dur": trader_dur,
            "trader_entry": t_entry, "trader_pips": trader_pips,
            "trader_enter_hour": enter_dt.strftime("%H:%M"), "trader_exit_hour": exit_dt.strftime("%H:%M"), "trader_warn_hour": (exit_dt - timedelta(minutes=5)).strftime("%H:%M")
        }
    except Exception:
        traceback.print_exc()
        try:
            DATA_STATUS["last_error"] = (str(item.get("key", "?")) + ": " + traceback.format_exc().strip().splitlines()[-1])[:200]
        except Exception:
            pass
        return None

def get_latest_assets(force=False):
    cleanup_memory()
    now_ts = time.time()
    if not force and now_ts - CACHE_DATA["timestamp"] < 15 and CACHE_DATA["assets"]:
        return CACHE_DATA["assets"]
    with ThreadPoolExecutor(max_workers=2) as ex:
        valid = [r for r in ex.map(evaluate_asset_strict, XM_ASSETS) if r is not None]
        valid += [r for r in ex.map(evaluate_asset_strict, PRO_ASSETS) if r is not None]
    valid.sort(key=lambda x: (0 if x["signal"] != "WAIT" else 1, -x["accuracy"]))
    if valid:
        CACHE_DATA.update({"timestamp": now_ts, "assets": valid})
        DATA_STATUS.update({"last_ok": now_ts, "fails": 0})
    else:
        DATA_STATUS["fails"] += 1
    return valid if valid else CACHE_DATA["assets"]

def format_tg_menu_reply(cmd):
    now_uz = datetime.now(timezone(timedelta(hours=5)))
    if "STATISTIKA" in cmd:
        return format_stats_text()
    assets = get_latest_assets()
    macro = get_gov_macro_filter()
    sess = get_bank_session(now_uz, macro["desc"])

    if not assets:
        return "⏳ Bozor ma'lumotlari yuklanmoqda, 5 soniyadan so'ng qayta bosing..."

    if "SESSIYA" in cmd:
        return f"🏛️ <b>FAOL BANK SESSIYASI VA MAKRO</b>\n\n⏰ Vaqt: <b>{now_uz.strftime('%H:%M:%S')}</b> UZB\n{sess}"

    if "PRO TREYDER" in cmd or "🏆" in cmd:
        out = [f"🏆 <b>PRO TREYDERLAR SXEMASI</b>\n<i>Turtle breakout (R. Dennis) + 200 kunlik MA (P.T. Jones)</i>\n⏰ {now_uz.strftime('%H:%M:%S')} UZB"]
        for a in [x for x in assets if x.get("scheme") == "pro"]:
            em = "🟢" if a["signal"] == "BUY" else ("🔴" if a["signal"] == "SELL" else "⏳")
            if a["signal"] == "WAIT":
                out.append(f"\n{em} <b>{a['name']}</b>\nTayyorlik: <b>{a['ready']}%</b> | Yo'nalish: {a['bias']}")
                if a.get("why"):
                    out.append(f"Sabab: {a['why']}")
                if a.get("need"):
                    out.append(f"📍 {a['need']}")
            else:
                p_live = f"{'+' if a['live_pips'] >= 0 else ''}{a['live_pips']}p"
                out.append(
                    f"\n{em} <b>{a['name']} — {a['signal']} (ball {a['score']})</b>\n"
                    f"• Menyu: {a['menu_type']}\n"
                    f"• Kirish: <b>{a['price']}</b> | Jonli: <b>{a['live_price']}</b> ({p_live})\n"
                    f"• TP: <b>{a['tp']}</b> (+{a['tp_pips']}p) | SL: <b>{a['sl']}</b> (-{a['sl_pips']}p) | R:R 1:{a['rr']}\n"
                    f"• Vaqt: {a['entry_hour']} ➔ {a['end_hour']}"
                )
        out.append("\nSignal 24 soat amal qiladi. Natija TARIX/STATISTIKA'ga yoziladi.")
        return "\n".join(out)

    if "TREYDER" in cmd:
        out = [f"🐋 <b>TOP TREYDERLAR OQIMI</b>\n⏰ {now_uz.strftime('%H:%M:%S')} UZB"]
        for a in [x for x in assets if x.get("scheme") != "pro"]:
            p_txt = f" ({'+' if a['trader_pips']>=0 else ''}{a['trader_pips']} pips)" if a["trader_signal"] in ["BUY", "SELL"] else ""
            out.append(
                f"\n📌 <b>{a['name']}</b>\n"
                f"• {a['trader_status']}{p_txt}\n"
                f"• Kirgan narx: <b>{a['trader_entry']}</b> | Jonli: <b>{a['live_price']}</b>\n"
                f"• BUY: <b>{a['trader_buy_pct']}%</b> | SELL: <b>{a['trader_sell_pct']}%</b>\n"
                f"• Vaqt: {a['trader_enter_hour']} ➔ {a['trader_exit_hour']}"
            )
        return "\n".join(out)

    if "SINOV" in cmd or "BACKTEST" in cmd:
        return format_bt_text()

    if "RADAR" in cmd or "QACHON" in cmd:
        out = ["⏱ <b>SIGNAL QACHON KELADI</b>"]
        rate = get_signal_rate()
        if rate:
            out.append(f"📊 Oxirgi {rate['days']} kunda {rate['n']} ta signal yopilgan (taxminan kuniga {rate['per_day']} ta). Aniq vaqtni oldindan bilib bo'lmaydi.")
        else:
            out.append("📊 Signal chastotasi hali yig'ilmoqda. Aniq vaqtni oldindan bilib bo'lmaydi, shartlar bajarilganda signal chiqadi.")
        for a in assets:
            holat = "KUTISH" if a["signal"] == "WAIT" else a["signal"]
            out.append(f"\n<b>{a['name']}</b>\nHolat: {holat} | Tayyorlik: <b>{a['ready']}%</b> | Qaraydigan tomon: {a['bias']}")
            for c in a.get("checks", []):
                mark = "➖" if c.get("na") else ("✅" if c["ok"] else "❌")
                out.append(f"{mark} {c['n']}")
            if a["signal"] == "WAIT" and a.get("need"):
                out.append(f"📍 Kerak: {a['need']}")
            if a["signal"] == "WAIT" and a.get("trigger_dist"):
                out.append(f"📏 Trigger darajasigacha: ~{a['trigger_dist']} pips")
            if a.get("sup") or a.get("res"):
                out.append(f"📏 Eng yaqin daraja: tayanch {a.get('sup') or '-'} | qarshilik {a.get('res') or '-'}")
        out.append("\nHammasi ✅ bo'lsa signal chiqadi.")
        return "\n".join(out)

    if "YOZMA" in cmd:
        out = [f"📝 <b>XM GOLD & BTC YOZMA ANALIZ</b>\n⏰ {now_uz.strftime('%H:%M:%S')} UZB"]
        for a in assets:
            st = "KUTISH (Aniq impuls yo'q)" if a["signal"] == "WAIT" else f"{a['signal']} (ball {a['score']})"
            out.append(
                f"\n📌 <b>{a['name']}</b>\n"
                f"• Holat: <b>{st}</b>\n"
                f"• Bo'lim: {a['menu_type']}\n"
                f"• Kirish: <b>{a['price']}</b> | Jonli: <b>{a['live_price']}</b>\n"
                f"• TP: <b>{a['tp']}</b> (+{a['tp_pips']}p) | SL: <b>{a['sl']}</b> (-{a['sl_pips']}p)\n"
                f"• Hajm (Volume): {a['vol_ratio']}x"
            )
        return "\n".join(out)

    filtered = [x for x in assets if not (x.get("scheme") == "pro" and x["signal"] == "WAIT")]
    header = "📊 <b>BARCHA SIGNALLAR HOLATI</b>"
    if "SUPER" in cmd:
        filtered = [a for a in assets if "SUPER" in a["menu_type"]]
        header = "💎 <b>KUCHLI TREND SXEMASI (SUPER)</b>"
    elif "BANKLAR" in cmd:
        filtered = [a for a in assets if "BANKLAR" in a["menu_type"]]
        header = "🏦 <b>BANKLAR IMPULSI</b>"
    elif "SNAYPER" in cmd:
        filtered = [a for a in assets if "SNAYPER" in a["menu_type"]]
        header = "🎯 <b>ULTRA SNAYPER</b>"

    if not filtered:
        return f"{header}\n\n⏳ Hozircha bu bo'limda faol signal yo'q. Bozor kuzatilmoqda..."

    out = [f"{header}\n⏰ {now_uz.strftime('%H:%M:%S')} UZB"]
    for a in filtered:
        em = "🟢" if a["signal"] == "BUY" else ("🔴" if a["signal"] == "SELL" else "⏳")
        p_live = f" ({'+' if a['live_pips']>=0 else ''}{a['live_pips']}p)" if a["signal"] != "WAIT" else ""
        out.append(
            f"\n{em} <b>{a['name']} — {a['signal']} (ball {a['score']})</b>\n"
            f"• Menyu: {a['menu_type']}\n"
            + (f"• Sabab: {a['why']}\n" if a["signal"] == "WAIT" and a.get("why") else "") +
            f"• Kirish: <b>{a['price']}</b> | Jonli: <b>{a['live_price']}</b>{p_live}\n"
            f"• TP: <b>{a['tp']}</b> (+{a['tp_pips']}p) | R:R 1:{a['rr']}\n"
            f"• SL: <b>{a['sl']}</b> (-{a['sl_pips']}p)\n"
            f"• Vaqt: {a['entry_hour']} ➔ {a['end_hour']}"
        )
    return "\n".join(out)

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
            "Endi <b>GOLD#</b>, <b>BTCUSD#</b>, <b>Pro Treyderlar</b> va <b>Top Treyderlar</b> signallari avtomatik keladi.\n\n"
            "Pastdagi tugmalardan birini tanlang 👇",
            chat_id=cid,
            with_menu=True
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
    if NTFY_TOPIC:   # ntfy ulanganini darrov tasdiqlash (past darajali, ovozsiz)
        ntfy_send("✅ Snayper V8 ishga tushdi\nBildirishnomalar ulangan. Yangi signal chiqqanda shu yerga xabar keladi.", 2, ["rocket"])
    tick = 0
    while True:
        try:
            get_latest_assets()
        except Exception:
            traceback.print_exc()
            DATA_STATUS["fails"] += 1
            DATA_STATUS["last_error"] = "get_latest_assets xatosi"
        try:
            check_data_health()
            daily_summary_if_due()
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
        f = DATA_STATUS["fails"]
        time.sleep(20 if f < 2 else min(240, 20 * 2 ** (f - 1)))     # xato bo'lsa sekinlashamiz, manbani bosmaymiz

threading.Thread(target=bg_worker, daemon=True).start()
if os.environ.get("AUTO_BACKTEST", "0") == "1":
    threading.Thread(target=bt_worker, daemon=True).start()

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
    return jsonify({"ok": True, "fails": DATA_STATUS["fails"], "last_error": DATA_STATUS["last_error"], "bt_running": BT["running"], "persist": PERSIST_ON, "ntfy": bool(NTFY_TOPIC), "telegram": bool(TG_TOKEN), "mode": get_mode(), "data_age": int(time.time() - CACHE_DATA["timestamp"]) if CACHE_DATA["timestamp"] else None})

@app.route('/test_tg')
def test_tg():
    ensure_webhook()
    ok = tg_send("🔔 <b>TEST XABAR:</b> Webhook ulandi, bot va veb-ilova 24/7 faol!", with_menu=True)
    return jsonify({"ok": ok, "chat_id": TG_CHAT_ID})

@app.route('/backtest')
def backtest_api():
    return jsonify({"running": BT["running"], "progress": BT["progress"], "updated": int(BT["updated"]),
                    "error": BT["error"], "result": BT["result"]})

@app.route('/run_backtest')
def run_backtest_route():
    if BT["running"]:
        return jsonify({"ok": False, "msg": "Sinov allaqachon ishlayapti"})
    if time.time() - BT["started"] < 1800:
        return jsonify({"ok": False, "msg": "Sinovni 30 daqiqada bir martadan ortiq ishga tushirib bo'lmaydi"})
    threading.Thread(target=run_server_backtest, daemon=True).start()
    return jsonify({"ok": True, "msg": "Sinov boshlandi"})

@app.route('/test_ntfy')
def test_ntfy():
    ok = ntfy_send("🔔 TEST: ntfy ulandi\nBu sinov xabari. Signal chiqqanda shunday keladi.", 4, ["white_check_mark"])
    return jsonify({"ok": ok, "topic_set": bool(NTFY_TOPIC)})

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
    valid = get_latest_assets()
    macro = get_gov_macro_filter()
    return jsonify({
        "assets": valid,
        "stats": get_stats(),
        "mode": get_mode(),
        "notify": {"ntfy": bool(NTFY_TOPIC), "telegram": bool(TG_TOKEN), "persist": PERSIST_ON},
        "today_r": get_today_r(),
        "rate": get_signal_rate(),
        "data_age": int(time.time() - CACHE_DATA["timestamp"]) if CACHE_DATA["timestamp"] else None,
        "stale": (not CACHE_DATA["timestamp"]) or (time.time() - CACHE_DATA["timestamp"] > 180),
        "last_error": DATA_STATUS["last_error"] if (time.time() - CACHE_DATA["timestamp"] > 180) else "",
        "server_time": now_uz.strftime("%H:%M:%S"),
        "session": get_bank_session(now_uz, macro["desc"])
    })

if __name__ == '__main__':
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
