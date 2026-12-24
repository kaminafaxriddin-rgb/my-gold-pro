import os
import io
import gc
import hmac
import time
import json
import threading
import urllib.request
import urllib.error
import html
import re
import traceback
from datetime import datetime, timezone, timedelta
from concurrent.futures import ThreadPoolExecutor
from flask import Flask, render_template, request, jsonify, send_file
from gtts import gTTS
from strategy import (
    ema_val, decide_signal, decide_pro, get_mode, mode_params,
    market_closed_at, is_gold_rollover, analyze_snr, find_prev_day_levels
)
import backtest as bt_mod

app = Flask(__name__)

TG_TOKEN = (os.environ.get("TELEGRAM_TOKEN") or os.environ.get("BOT_TOKEN") or "").strip()
TG_CHAT_ID = (os.environ.get("TELEGRAM_CHAT_ID") or "").strip()
ADMIN_KEY = (os.environ.get("ADMIN_KEY") or "").strip()

# Xavfsizlik: NTFY_TOPIC va TELEGRAM_CHAT_ID ni Render Environment'ga kiriting!
DEFAULT_SITE = "https://my-gold-pro.onrender.com"
_nt = (os.environ.get("NTFY_TOPIC") or "").strip()
NTFY_TOPIC = "" if _nt.lower() == "off" else _nt
NTFY_SERVER = (os.environ.get("NTFY_SERVER") or "https://ntfy.sh").rstrip("/")
RENDER_URL = os.environ.get("RENDER_EXTERNAL_URL") or ""
try:
    GOLD_MAX_SPREAD = float(os.environ.get("GOLD_MAX_SPREAD", "0.8") or 0.8)
except Exception:
    GOLD_MAX_SPREAD = 0.8

UZ_TZ = timezone(timedelta(hours=5))
BOOT_TS = time.time()
CACHE_DATA = {"timestamp": 0, "assets": []}
DATA_STATUS = {"last_ok": 0, "last_error": "", "fails": 0, "alert_ts": 0, "alerted": False}
MACRO_CACHE = {
    "timestamp": 0, "dxy_dir": "NEUTRAL", "us10y_dir": "NEUTRAL",
    "dxy_price": None, "dxy_chg": 0.0, "us10y_price": None, "us10y_chg": 0.0,
    "desc": "Makro tahlil yuklanmoqda..."
}
SPOT_CACHE = {}
BTC_META_CACHE = {"ts": 0, "buy_pct": None, "sell_pct": None, "funding": None, "chg24": None}
TRADER_TIMERS = {}
SIGNAL_TIMERS = {}
SENT_TG_KEYS = {}
LAST_CLEANUP_TS = time.time()
COOLDOWN = {}
LAST_SL = {}          # {tkey: {"side": "SELL", "until": ts}} — SL yo'nalish himoyasi
HISTORY = []
CANDLE_CACHE = {}
LAST_TG_API_SEND = 0
STATS_FILE = os.environ.get("STATS_FILE", "/tmp/stats.json")
STATE_MEM_LOCK = threading.RLock()
STATE_VER = {"n": 0, "pushed": 0}


def _esc(val):
    return html.escape(str(val if val is not None else ""))


def _check_admin():
    if not ADMIN_KEY:
        return True
    given = (request.args.get("key") or request.headers.get("X-Admin-Key") or "").strip()
    return hmac.compare_digest(given, ADMIN_KEY)


def fetch_json(url, timeout=4):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def tg_api_call(method, payload=None, timeout=5):
    if not TG_TOKEN:
        return None
    try:
        u = f"https://api.telegram.org/bot{TG_TOKEN}/{method}"
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(u, data=data, headers={"Content-Type": "application/json"})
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
    if len(text) > 3900:
        text = text[:3880] + "\n..."
    payload = {"chat_id": cid, "text": text, "parse_mode": "HTML"}
    if with_menu:
        payload["reply_markup"] = get_tg_keyboard()
    res = tg_api_call("sendMessage", payload, timeout=6)
    return bool(res and res.get("ok"))


def ntfy_send(text, priority=3, tags=None):
    if not NTFY_TOPIC:
        return False
    plain = html.unescape(re.sub(r"<[^>]+>", "", text)).strip()
    parts = plain.split("\n", 1)
    title = parts[0].strip()[:120]
    body = (parts[1] if len(parts) > 1 else parts[0]).strip()[:900]
    payload = {
        "topic": NTFY_TOPIC, "title": title, "message": body or title,
        "priority": priority, "tags": tags or [], "click": RENDER_URL or DEFAULT_SITE
    }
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
        cutoff = now_ts - 14400
        with STATE_MEM_LOCK:
            SENT_TG_KEYS = {k: v for k, v in SENT_TG_KEYS.items() if v > cutoff}
            LAST_CLEANUP_TS = now_ts
        gc.collect()


def load_history():
    global HISTORY
    try:
        with open(STATS_FILE, "r", encoding="utf-8") as f:
            with STATE_MEM_LOCK:
                HISTORY = json.load(f)[-300:]
    except Exception:
        with STATE_MEM_LOCK:
            HISTORY = []


def save_history():
    try:
        with STATE_MEM_LOCK:
            snap = list(HISTORY[-300:])
        with open(STATS_FILE, "w", encoding="utf-8") as f:
            json.dump(snap, f, ensure_ascii=False)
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


def _upstash(cmd, timeout=6):
    if not PERSIST_ON:
        return None
    try:
        req = urllib.request.Request(
            UPSTASH_URL, data=json.dumps(cmd).encode("utf-8"),
            headers={"Authorization": "Bearer " + UPSTASH_TOKEN, "Content-Type": "application/json"},
            method="POST"
        )
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        traceback.print_exc()
        return None


def _state_snapshot():
    with STATE_MEM_LOCK:
        timers = {}
        for k, v in SIGNAL_TIMERS.items():
            d = dict(v)
            for f in ("entry_dt", "end_dt"):
                if isinstance(d.get(f), datetime):
                    d[f] = d[f].isoformat()
            timers[k] = d
        cutoff = time.time() - 14400
        recent_keys = {k: v for k, v in SENT_TG_KEYS.items() if v > cutoff}
        return {
            "history": list(HISTORY)[-300:],
            "cooldown": dict(COOLDOWN),
            "last_sl": dict(LAST_SL),
            "timers": timers,
            "sent_keys": recent_keys,
            "saved": int(time.time()),
            "pro2y": PRO2.get("result"),
            "pro2y_updated": PRO2.get("updated", 0),
            "bt": BT.get("result"),
            "bt_updated": BT.get("updated", 0),
        }


def _push_state(ver, payload_str):
    with STATE_LOCK:
        if ver < STATE_VER["pushed"]:
            return
        try:
            res = _upstash(["SET", STATE_KEY, payload_str])
            if res is not None:
                STATE_VER["pushed"] = ver
        except Exception:
            traceback.print_exc()


def save_state():
    save_history()
    if PERSIST_ON:
        with STATE_MEM_LOCK:
            STATE_VER["n"] += 1
            ver = STATE_VER["n"]
            payload_str = json.dumps(_state_snapshot(), ensure_ascii=False)
        threading.Thread(target=_push_state, args=(ver, payload_str), daemon=True).start()


def load_state():
    global HISTORY
    if PERSIST_ON:
        res = _upstash(["GET", STATE_KEY], 8)
        raw = res.get("result") if isinstance(res, dict) else None
        if raw:
            try:
                snap = json.loads(raw)
                with STATE_MEM_LOCK:
                    HISTORY = list(snap.get("history", []))[-300:]
                    if snap.get("pro2y"):
                        PRO2["result"], PRO2["updated"] = snap["pro2y"], snap.get("pro2y_updated", 0)
                        _apply_validation(snap["pro2y"])
                    if snap.get("bt"):
                        BT["result"], BT["updated"] = snap["bt"], snap.get("bt_updated", 0)
                    if snap.get("sent_keys"):
                        SENT_TG_KEYS.update({k: float(v) for k, v in snap["sent_keys"].items()})
                    COOLDOWN.update({k: float(v) for k, v in snap.get("cooldown", {}).items()})
                    if snap.get("last_sl"):
                        LAST_SL.update(snap["last_sl"])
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
    with STATE_MEM_LOCK:
        return round(sum(r.get("r", 0) for r in HISTORY if r["ts"] >= t0), 2)


def check_daily_guard():
    tr = get_today_r()
    if tr <= -DAILY_LOSS_R:
        d = datetime.now(UZ_TZ).strftime("%Y-%m-%d")
        if GUARD_DATE["d"] != d:
            GUARD_DATE["d"] = d
            alert_send(
                f"🛑 <b>KUNLIK HIMOYA YOQILDI</b>\n\n"
                f"Bugungi natija {tr:+.1f}R (chegara -{DAILY_LOSS_R:g}R). Bugun yangi signal berilmaydi."
            )


def check_data_health():
    base = max(DATA_STATUS["last_ok"], BOOT_TS)
    age = time.time() - base
    if age > 600 and time.time() - DATA_STATUS["alert_ts"] > 3 * 3600:
        DATA_STATUS["alert_ts"] = time.time()
        DATA_STATUS["alerted"] = True
        err = _esc(DATA_STATUS["last_error"] or "manba javob bermayapti (Yahoo)")
        alert_send(
            f"⚠️ <b>MA'LUMOT YANGILANMAYAPTI</b>\n\n"
            f"Narx ma'lumoti {int(age // 60)} daqiqadan beri yangilanmayapti. Sabab: {err}"
        )
    elif DATA_STATUS["alerted"] and age < 120:
        DATA_STATUS["alerted"] = False
        alert_send("✅ <b>MA'LUMOT TIKLANDI</b>\n\nNarx ma'lumoti yana yangilanmoqda.")


def daily_summary_if_due():
    now = datetime.now(UZ_TZ)
    d = now.strftime("%Y-%m-%d")
    if now.hour == 23 and now.minute >= 50 and SUMMARY_DATE["d"] != d:
        SUMMARY_DATE["d"] = d
        t0 = _today_start_ts()
        with STATE_MEM_LOCK:
            rows = [r for r in HISTORY if r["ts"] >= t0]
        if rows:
            w = sum(1 for r in rows if r["pips"] > 0)
            lines = "\n".join(f"• {_esc(r['name'])} {r['side']} → {r['reason']} ({r.get('r', 0):+.2f}R)" for r in rows[-8:])
            text = f"📊 <b>KUNLIK HISOBOT</b>\n\nYopildi: {len(rows)} | Foydali: {w} | Zararli: {len(rows) - w}\nJami: {get_today_r():+.2f}R\n\n{lines}"
        else:
            text = "📊 <b>KUNLIK HISOBOT</b>\n\nBugun yopilgan signal bo'lmadi."
        alert_send(text)


def record_result(name, s, exit_price, pip_size, reason, now_ts, persist=True):
    """Real yopilish narxidan haqiqiy pips va R hisoblaydi; dublikat yozishdan himoyalangan."""
    entry, side = float(s["entry"]), s["sig"]
    exit_price = float(exit_price)
    if side == "BUY":
        pips = int(round((exit_price - entry) / pip_size))
    else:
        pips = int(round((entry - exit_price) / pip_size))
    try:
        score = int(str(s.get("score", "0/10")).split("/")[0])
    except Exception:
        score = 0
    entry_ts = int(s["entry_dt"].timestamp()) if isinstance(s.get("entry_dt"), datetime) else 0
    r_mult = round(pips / max(1, int(s["sl_pips"])), 2)
    rec = {
        "name": name, "side": side, "strategy": s.get("menu_type", ""), "entry": entry,
        "exit": round(exit_price, 2 if pip_size < 1 else 1),
        "reason": reason, "pips": pips, "r": r_mult, "ts": int(now_ts),
        "planned_sl_pips": int(s["sl_pips"]), "planned_tp_pips": int(s["tp_pips"]),
        "entry_ts": entry_ts, "score": score
    }
    with STATE_MEM_LOCK:
        for old in HISTORY[-30:]:
            if entry_ts and old.get("entry_ts") == entry_ts and old.get("name") == name and old.get("side") == side:
                return old
        HISTORY.append(rec)
        del HISTORY[:-300]
    if persist:
        save_history()
    return rec


def get_stats():
    with STATE_MEM_LOCK:
        hist = list(HISTORY)
    n = len(hist)
    wins = sum(1 for r in hist if r["pips"] > 0)
    tp = sum(1 for r in hist if r["reason"] == "TP")
    sl = sum(1 for r in hist if r["reason"] == "SL")
    rr = [r["r"] for r in hist if "r" in r]
    pos = sum(x for x in rr if x > 0)
    neg = -sum(x for x in rr if x < 0)

    eq, peak, max_dd = 0.0, 0.0, 0.0
    cur_w, max_w, cur_l, max_l = 0, 0, 0, 0
    for x in rr:
        eq += x
        peak = max(peak, eq)
        max_dd = max(max_dd, peak - eq)
        if x > 0:
            cur_w += 1; cur_l = 0; max_w = max(max_w, cur_w)
        else:
            cur_l += 1; cur_w = 0; max_l = max(max_l, cur_l)

    def grp(rows):
        gr = [r.get("r", 0) for r in rows]
        gp, gn = sum(x for x in gr if x > 0), -sum(x for x in gr if x < 0)
        return {"n": len(rows), "wins": sum(1 for r in rows if r["pips"] > 0),
                "pips": sum(r["pips"] for r in rows), "r": round(sum(gr), 2),
                "pf": round(gp / gn, 2) if gn > 0 else None}

    by_type = {}
    for r in hist:
        by_type.setdefault(r.get("strategy") or "-", []).append(r)
    scored = [r for r in hist if r.get("score")]
    by_score = {
        "9-10 ball": [r for r in scored if r["score"] >= 9],
        "7-8 ball": [r for r in scored if 7 <= r["score"] <= 8],
        "6 va past": [r for r in scored if r["score"] <= 6],
    }
    by_asset = {
        "Oltin (GOLD)": [r for r in hist if "GOLD" in r["name"]],
        "Bitcoin (BTC)": [r for r in hist if "BTC" in r["name"]],
    }
    by_scheme = {
        "Asosiy sxema": [r for r in hist if "PRO" not in r["name"]],
        "PRO sxema": [r for r in hist if "PRO" in r["name"]],
    }
    return {
        "by_type": {k: grp(v) for k, v in by_type.items()},
        "by_score": {k: grp(v) for k, v in by_score.items() if v},
        "by_asset": {k: grp(v) for k, v in by_asset.items() if v},
        "by_scheme": {k: grp(v) for k, v in by_scheme.items() if v},
        "total": n, "wins": wins, "losses": n - wins, "tp": tp, "sl": sl, "expired": n - tp - sl,
        "winrate": round(wins * 100.0 / n, 1) if n else None,
        "total_pips": sum(r["pips"] for r in hist),
        "r_n": len(rr), "total_r": round(sum(rr), 2),
        "avg_r": round(sum(rr) / len(rr), 2) if rr else None,
        "profit_factor": round(pos / neg, 2) if neg > 0 else None,
        "max_dd_r": round(max_dd, 2),
        "best_r": round(max(rr), 2) if rr else None,
        "worst_r": round(min(rr), 2) if rr else None,
        "max_win_streak": max_w, "max_loss_streak": max_l,
        "today_r": get_today_r(),
        "last": hist[-30:][::-1]
    }


# ---------- PRO sxemaning 2 yillik tekshiruvi ----------
PRO2 = {"running": False, "started": 0, "updated": 0, "result": None, "error": "", "progress": ""}
VALIDATION = {}
ONLY_VALIDATED = os.environ.get("ONLY_VALIDATED", "0") == "1"
PRO2_LOCK = threading.Lock()
PRO_KEYS = {"gold": "GC=F|PRO", "btc": "BTC-USD|PRO"}


def _validation_text(v):
    a = v["all"]
    pf = a["pf"] if a["pf"] is not None else "-"
    if v["status"] == "tasdiqlangan":
        return f"✅ {v['years']} yillik sinovdan o'tgan ({a['n']} ta, {a['total_r']:+.1f}R, PF {pf})"
    if v["status"] == "qisman":
        return f"⚠️ Qisman tasdiqlangan ({a['n']} ta, {a['total_r']:+.1f}R, PF {pf}): ishonchli emas"
    return f"❌ {v['years']} yillik sinovdan o'tmadi ({a['n']} ta, {a['total_r']:+.1f}R, PF {pf})"


def _apply_validation(result):
    for key, v in (result or {}).items():
        if key in PRO_KEYS:
            VALIDATION[PRO_KEYS[key]] = {"status": v["status"], "text": _validation_text(v)}


def trust_of(item):
    if item.get("scheme") == "pro":
        v = VALIDATION.get(item.get("key"))
        if not v:
            return "sinalmagan", "⏳ PRO: 2 yillik tekshiruv hali bajarilmagan"
        return v["status"], v["text"]
    return "dastlabki", "⏳ Faqat 40 kunlik sinov (jonli natija bilan tasdiqlanadi)"


def run_pro2y():
    with PRO2_LOCK:
        if PRO2["running"]:
            return
        PRO2.update({"running": True, "started": time.time(), "error": "", "progress": "boshlanmoqda"})
    try:
        if DATA_STATUS["fails"] > 0:
            raise RuntimeError("Jonli ma'lumot manbasi hozir ishlamayapti")
        bt_mod.FETCH_DELAY = 2.5
        out = {}
        for key in ("gold", "btc"):
            cfg = bt_mod.ASSETS[key]
            PRO2["progress"] = f"{key}: 2 yillik ma'lumot yuklanmoqda"
            h1 = bt_mod.fetch_candles(cfg["yf"], "1h", "2y")
            d1 = bt_mod.fetch_candles(cfg["yf"], "1d", "5y")
            PRO2["progress"] = f"{key}: tekshirilmoqda"
            out[key] = bt_mod.validate_pro(cfg, h1, d1)
        PRO2["result"] = out
        PRO2["updated"] = time.time()
        PRO2["progress"] = "tugadi"
        _apply_validation(out)
        save_state()
    except Exception as e:
        traceback.print_exc()
        PRO2["error"] = str(e)[:200]
    finally:
        PRO2["running"] = False


# ---------- Serverda avtomatik REAL sinov (backtest) ----------
BT = {"running": False, "started": 0, "updated": 0, "result": None, "error": "", "progress": ""}
BT_LOCK = threading.Lock()
BT_DAYS = 40


def _bt_best(rows):
    cands = [(k, v) for k, v in rows.items() if v["n"] >= 15 and v["total_r"] > 0 and (v["pf"] or 0) >= 1.1]
    return max(cands, key=lambda kv: kv[1]["total_r"])[0] if cands else None


def run_server_backtest():
    with BT_LOCK:
        if BT["running"]:
            return
        BT.update({"running": True, "started": time.time(), "error": "", "progress": "boshlanmoqda"})
    try:
        if DATA_STATUS["fails"] > 0:
            raise RuntimeError("Jonli ma'lumot manbasi hozir ishlamayapti")
        bt_mod.FETCH_DELAY = 2.5
        out = {}
        live_mode = get_mode()
        for key in ("gold", "btc"):
            cfg = bt_mod.ASSETS[key]
            BT["progress"] = f"{key}: ma'lumot yuklanmoqda"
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
        save_state()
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
        return f"🧪 <b>REAL SINOV</b>\n\nIshlayapti: {_esc(BT['progress'])}"
    if not BT["result"]:
        return "🧪 <b>REAL SINOV</b>\n\nHali bajarilmagan." + (f"\nXato: {_esc(BT['error'])}" if BT["error"] else "")
    res = BT["result"]
    out = [f"🧪 <b>REAL SINOV</b> ({res['days']} kun, rejim: {res['live_mode']})"]
    labels = {"strict": "Qattiq", "normal": "Normal", "relaxed": "Yumshoq", "pro": "PRO sxema"}
    for key, a in res["assets"].items():
        out.append(f"\n<b>{_esc(a['name'])}</b>")
        for k, v in a["rows"].items():
            if v["n"]:
                out.append(f"• {labels[k]}: {v['n']} ta | {v['winrate']}% | {v['total_r']:+.1f}R | PF {v['pf'] if v['pf'] is not None else '-'}")
            else:
                out.append(f"• {labels[k]}: signal yo'q")
        out.append(f"⭐ Eng yaxshi: {labels.get(a['best'], 'yo‘q')}")
        if a["blockers"]:
            out.append("To'sgan: " + "; ".join(f"{_esc(b['n'])} ({b['pct']}%)" for b in a["blockers"][:3]))
    if PRO2["result"]:
        out.append("\n<b>🏆 PRO 2 yillik:</b>")
        for key, v in PRO2["result"].items():
            out.append(f"• {_esc(bt_mod.ASSETS[key]['xm'])}: {_esc(_validation_text(v))}")
    return "\n".join(out)


def get_signal_rate():
    with STATE_MEM_LOCK:
        hist = list(HISTORY)
    if not hist:
        return None
    now = time.time()
    first = min(r["ts"] for r in hist)
    days = max(1.0, min(7.0, (now - first) / 86400.0))
    n = sum(1 for r in hist if r["ts"] >= now - 7 * 86400)
    return {"n": n, "days": round(days, 1), "per_day": round(n / days, 1)}


def format_stats_text():
    st = get_stats()
    if not st["total"]:
        return "📈 <b>HAQIQIY STATISTIKA</b>\n\nHali yopilgan signal yo'q."
    out = [
        "📈 <b>HAQIQIY STATISTIKA</b>",
        f"\nJami: <b>{st['total']}</b> | Foydali: <b>{st['wins']}</b> | Zararli: <b>{st['losses']}</b> | Yutuq: <b>{st['winrate']}%</b>",
        f"TP: {st['tp']} | SL: {st['sl']} | Vaqt: {st['expired']}",
    ]
    if st["r_n"]:
        pf = st["profit_factor"] if st["profit_factor"] is not None else "-"
        out.append(f"Jami: <b>{st['total_r']:+.2f}R</b> | O'rtacha: {st['avg_r']:+.2f}R | PF: {pf}")
        out.append(f"DD: <b>-{st['max_dd_r']:.2f}R</b> | Seriya: +{st['max_win_streak']} / -{st['max_loss_streak']} | Bugun: <b>{st['today_r']:+.2f}R</b>")
    for title, key in (("Aktiv", "by_asset"), ("Sxema", "by_scheme"), ("Ball", "by_score")):
        if st[key]:
            out.append(f"\n<b>{title}:</b>")
            for k, g in st[key].items():
                out.append(f"• {_esc(k)}: {g['n']} ta | {round(g['wins'] * 100 / g['n'])}% | {g['r']:+.2f}R")
    out.append("\n<b>Oxirgi 5 ta:</b>")
    for r in st["last"][:5]:
        out.append(f"• {_esc(r['name'])} {r['side']} → {r['reason']} ({r.get('r', 0):+.2f}R)")
    return "\n".join(out)


load_state()


def get_gov_macro_filter():
    now_ts = time.time()
    if now_ts - MACRO_CACHE["timestamp"] < 180:
        return MACRO_CACHE
    dxy_dir, dxy_price, dxy_chg = MACRO_CACHE["dxy_dir"], MACRO_CACHE["dxy_price"], MACRO_CACHE["dxy_chg"]
    us10y_dir, us10y_price, us10y_chg = MACRO_CACHE["us10y_dir"], MACRO_CACHE["us10y_price"], MACRO_CACHE["us10y_chg"]
    try:
        res = fetch_json("https://query1.finance.yahoo.com/v8/finance/chart/DX-Y.NYB?interval=15m&range=2d", 4)["chart"]["result"][0]
        c_dxy = [x for x in res["indicators"]["quote"][0]["close"] if x is not None]
        prev = res.get("meta", {}).get("chartPreviousClose") or (c_dxy[0] if c_dxy else None)
        if len(c_dxy) >= 6:
            dxy_dir = "DOWN" if c_dxy[-1] < c_dxy[-5] else ("UP" if c_dxy[-1] > c_dxy[-5] else "NEUTRAL")
            dxy_price = round(c_dxy[-1], 2)
            if prev:
                dxy_chg = round((c_dxy[-1] - prev) / prev * 100, 2)
    except Exception:
        pass
    try:
        res = fetch_json("https://query1.finance.yahoo.com/v8/finance/chart/%5ETNX?interval=15m&range=2d", 4)["chart"]["result"][0]
        c_tnx = [x for x in res["indicators"]["quote"][0]["close"] if x is not None]
        prev = res.get("meta", {}).get("chartPreviousClose") or (c_tnx[0] if c_tnx else None)
        if len(c_tnx) >= 6:
            us10y_dir = "DOWN" if c_tnx[-1] < c_tnx[-5] else ("UP" if c_tnx[-1] > c_tnx[-5] else "NEUTRAL")
            us10y_price = round(c_tnx[-1], 3)
            if prev:
                us10y_chg = round((c_tnx[-1] - prev) / prev * 100, 2)
    except Exception:
        pass

    if dxy_dir == "DOWN" and us10y_dir == "DOWN":
        desc = "🏛️ DXY & US10Y TUSHMOQDA ➔ BUY KUCHLI"
    elif dxy_dir == "UP" and us10y_dir == "UP":
        desc = "🏛️ DXY & US10Y O'SMOQDA ➔ SELL KUCHLI"
    elif dxy_dir == "DOWN":
        desc = "💵 DXY kuchsizlanmoqda ➔ BUY ustun"
    elif dxy_dir == "UP":
        desc = "💵 DXY kuchaymoqda ➔ SELL ustun"
    else:
        desc = "⚖️ Makro fond muvozanatda"
    MACRO_CACHE.update({
        "timestamp": now_ts, "dxy_dir": dxy_dir, "us10y_dir": us10y_dir,
        "dxy_price": dxy_price, "dxy_chg": dxy_chg,
        "us10y_price": us10y_price, "us10y_chg": us10y_chg, "desc": desc
    })
    return MACRO_CACHE


def is_market_closed_uz(symbol="GC=F"):
    now = datetime.now(UZ_TZ)
    if symbol == "BTC-USD":
        return False, ("24/7 Kripto (dam olish — likvidlik pastroq)" if now.weekday() in (5, 6) else "24/7 Kripto ochiq")
    if market_closed_at(symbol, now):
        return True, "Oltin bozori yopiq (AQSH jadvali bo'yicha)"
    if is_gold_rollover(now):
        return False, "Oltin rollover vaqti (spred keng)"
    return False, "Bozor ochiq"


def get_bank_session(now_uz, macro_desc=""):
    if market_closed_at("GC=F", now_uz):
        return f"🛌 DAM OLISH (BTC 24/7) | {macro_desc}"
    hr = now_uz.hour
    if is_gold_rollover(now_uz):
        sess = "⚠️ ROLLOVER (Oltin spred keng)"
    elif 3 <= hr < 5:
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


def get_crypto_market_meta():
    now_ts = time.time()
    if now_ts - BTC_META_CACHE["ts"] < 60:
        return BTC_META_CACHE
    buy_pct, sell_pct = BTC_META_CACHE["buy_pct"], BTC_META_CACHE["sell_pct"]
    funding, chg24 = BTC_META_CACHE["funding"], BTC_META_CACHE["chg24"]
    try:
        lst = fetch_json("https://api.bybit.com/v5/market/account-ratio?category=linear&symbol=BTCUSDT&period=15min&limit=1", 3).get("result", {}).get("list", [])
        if lst:
            buy_pct = round(float(lst[0]["buyRatio"]) * 100)
            sell_pct = round(float(lst[0]["sellRatio"]) * 100)
    except Exception:
        pass
    try:
        lst2 = fetch_json("https://api.bybit.com/v5/market/tickers?category=linear&symbol=BTCUSDT", 3).get("result", {}).get("list", [])
        if lst2:
            if lst2[0].get("fundingRate") is not None:
                funding = round(float(lst2[0]["fundingRate"]) * 100, 4)
            if lst2[0].get("price24hPcnt") is not None:
                chg24 = round(float(lst2[0]["price24hPcnt"]) * 100, 2)
    except Exception:
        pass
    BTC_META_CACHE.update({"ts": now_ts, "buy_pct": buy_pct, "sell_pct": sell_pct, "funding": funding, "chg24": chg24})
    return BTC_META_CACHE


def _offset(yf_sym):
    try:
        return float(os.environ.get("XM_OFFSET_GOLD" if yf_sym == "GC=F" else "XM_OFFSET_BTC", "0") or 0)
    except Exception:
        return 0.0


def get_live_spot_info(yf_sym):
    now_ts = time.time()
    with STATE_MEM_LOCK:
        cached = SPOT_CACHE.get(yf_sym)
    if cached and now_ts - cached[0] < 5:
        return cached[1]
    off = _offset(yf_sym)
    info = None
    try:
        if yf_sym == "BTC-USD":
            try:
                price = float(fetch_json("https://api.coinbase.com/v2/prices/BTC-USD/spot", 3)["data"]["amount"])
            except Exception:
                price = float(fetch_json("https://api.bybit.com/v5/market/tickers?category=spot&symbol=BTCUSDT", 3)["result"]["list"][0]["lastPrice"])
            if price > 0:
                info = {"price": price + off, "bid": price + off, "ask": price + off, "spread": 0.0}
        elif yf_sym == "GC=F":
            raw = fetch_json("https://forex-data-feed.swissquote.com/public-quotes/bboquotes/instrument/XAU/USD", 3)
            sp = raw[0]["spreadProfilePrices"][0]
            bid, ask = float(sp["bid"]), float(sp["ask"])
            if bid > 0 and ask >= bid:
                info = {"price": bid + off, "bid": bid + off, "ask": ask + off, "spread": round(max(0.0, ask - bid), 2)}
    except Exception:
        pass
    if info:
        with STATE_MEM_LOCK:
            SPOT_CACHE[yf_sym] = (now_ts, info)
        return info
    if cached and now_ts - cached[0] < 120:
        return cached[1]
    return None


CB_GRAN = {"5m": 300, "15m": 900, "1h": 3600, "1d": 86400}


def fetch_coinbase_candles(interval):
    raw = fetch_json("https://api.exchange.coinbase.com/products/BTC-USD/candles?granularity=%d" % CB_GRAN[interval], 8)
    return [[r[0], float(r[3]), float(r[2]), float(r[1]), float(r[4]), float(r[5] or 100)] for r in sorted(raw, key=lambda x: x[0])]


def fetch_tf_candles(interval, rng, spot_price, symbol="GC=F", keep=140):
    key = (symbol, interval, rng)
    now_ts = time.time()
    with STATE_MEM_LOCK:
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
                    with STATE_MEM_LOCK:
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
                    vol = (q["volume"][i] if q.get("volume") else 0) or 100
                    candles.append([ts[i], float(q["open"][i]), float(q["high"][i]), float(q["low"][i]), float(q["close"][i]), float(vol)])
            candles = candles[-keep:]
            with STATE_MEM_LOCK:
                CANDLE_CACHE[key] = (now_ts, [c[:] for c in candles])
    if spot_price and candles and candles[-1][4] > 0:
        diff = float(spot_price) - candles[-1][4]
        if abs(diff) / candles[-1][4] <= 0.05:
            for c in candles:
                c[1] += diff; c[2] += diff; c[3] += diff; c[4] += diff
    return candles


XM_ASSETS = [
    {"xm": "GOLD# (XAUUSD)", "yf": "GC=F", "pip": 0.1, "dec": 2, "pip_usd": 10.0, "dur": 60, "min_sl": 60, "macro_gate": True},
    {"xm": "BTCUSD# (Bitcoin)", "yf": "BTC-USD", "pip": 1.0, "dec": 1, "pip_usd": 1.0, "dur": 60, "min_sl": 120, "macro_gate": False}
]
PRO_ASSETS = [dict(x, key=x["yf"] + "|PRO", scheme="pro", xm=x["xm"] + " 🏆PRO") for x in XM_ASSETS]


def evaluate_asset_strict(item):
    try:
        sym = item["yf"]
        tkey = item.get("key", sym)
        scheme = item.get("scheme", "main")
        closed_mkt, close_reason = is_market_closed_uz(sym)
        spot_info = get_live_spot_info(sym)
        spot = spot_info["price"] if spot_info else None
        live_spread = spot_info["spread"] if spot_info else 0.0

        c_m15 = fetch_tf_candles("15m", "5d", spot, sym)
        c_h1 = fetch_tf_candles("1h", "1mo", spot, sym)
        c_m5 = fetch_tf_candles("5m", "5d", spot, sym)
        c_d1 = fetch_tf_candles("1d", "1y", spot, sym, keep=300) if scheme == "pro" else None
        if len(c_m15) < 64 or len(c_h1) < 55 or len(c_m5) < 36:
            return None

        now_uz = datetime.now(UZ_TZ)
        now_ts = time.time()
        macro = get_gov_macro_filter()
        dxy_dir, us10y_dir = macro["dxy_dir"], macro["us10y_dir"]
        session_name = get_bank_session(now_uz, macro["desc"])
        bid_price = float(spot_info["bid"] if (spot_info and spot_info.get("bid")) else c_m5[-1][4])
        ask_price = float(spot_info["ask"] if (spot_info and spot_info.get("ask")) else (bid_price + live_spread))
        now_price = bid_price
        dec, pip_size = item["dec"], item["pip"]

        trader_signal, trader_status, trader_dur = "WAIT", "", 60
        trader_buy_pct, trader_sell_pct = 50, 50
        t_entry, trader_pips = round(now_price, dec), 0
        enter_dt, exit_dt = now_uz, now_uz + timedelta(minutes=60)
        bm = get_crypto_market_meta() if sym == "BTC-USD" else None
        btc_funding = bm["funding"] if bm else None
        btc_chg24 = bm["chg24"] if bm else None

        if scheme == "main":
            macro_super_buy = (dxy_dir == "DOWN" and us10y_dir == "DOWN")
            macro_super_sell = (dxy_dir == "UP" and us10y_dir == "UP")
            live_m5_up = c_m5[-1][4] >= c_m5[-1][1]
            live_m5_dn = c_m5[-1][4] <= c_m5[-1][1]
            live_m15_up = c_m15[-1][4] >= c_m15[-1][1]
            live_m15_dn = c_m15[-1][4] <= c_m15[-1][1]
            h1_c = [c[4] for c in c_h1[:-1]]
            h1_e20 = ema_val(h1_c[-60:], 20)
            h1_e50 = ema_val(h1_c[-120:], 50)
            h1_e200 = ema_val(h1_c[-140:], 200) if len(h1_c) >= 120 else h1_e50
            real_b_buy = bm["buy_pct"] if bm else None
            real_b_sell = bm["sell_pct"] if bm else None
            if real_b_buy is not None:
                trader_buy_pct, trader_sell_pct = real_b_buy, real_b_sell
            else:
                tr_score = (50 + (12 if now_price > h1_e20 else -12) + (10 if h1_e20 > h1_e50 else -10)
                            + (8 if now_price > h1_e200 else -8) + (6 if live_m15_up else (-6 if live_m15_dn else 0))
                            + (6 if macro_super_buy else (-6 if macro_super_sell else 0)))
                trader_buy_pct = max(5, min(95, tr_score))
                trader_sell_pct = 100 - trader_buy_pct

            if closed_mkt:
                trader_signal, trader_status, trader_dur = "CLOSED", "🔒 BOZOR YOPIQ", 60
            elif real_b_buy is None:
                trader_signal, trader_dur = "WAIT", 60
                trader_status = f"ℹ️ Real treyder ma'lumoti yo'q (indikator: {'BUY' if trader_buy_pct >= 50 else 'SELL'} {max(trader_buy_pct, trader_sell_pct)}%)"
            elif trader_buy_pct >= 62 and live_m5_up and now_price > h1_e20:
                trader_signal, trader_status, trader_dur = "BUY", f"🐋 TOP TREYDERLAR KIRDI: BUY ({trader_buy_pct}%)", 90
            elif trader_sell_pct >= 62 and live_m5_dn and now_price < h1_e20:
                trader_signal, trader_status, trader_dur = "SELL", f"🐋 TOP TREYDERLAR KIRDI: SELL ({trader_sell_pct}%)", 90
            else:
                trader_signal = "WAIT"
                trader_status = f"⏳ KUZATUV ({'BUY' if trader_buy_pct >= 50 else 'SELL'} {max(trader_buy_pct, trader_sell_pct)}%)"
                trader_dur = 60

            with STATE_MEM_LOCK:
                t_saved = TRADER_TIMERS.get(sym)
                if not t_saved or t_saved["sig"] != trader_signal or now_uz >= t_saved["exit_dt"]:
                    if t_saved and t_saved["sig"] in ["BUY", "SELL"] and t_saved["sig"] != trader_signal:
                        old_dir, old_en = t_saved["sig"], t_saved["entry"]
                        tr_pips = int((now_price - old_en) / pip_size) if old_dir == "BUY" else int((old_en - now_price) / pip_size)
                        tg_send(f"🐋 <b>TOP TREYDERLAR CHIQDI</b>\n{_esc(item['xm'])} ({old_dir}): {old_en} ➔ {round(now_price, dec)} ({tr_pips:+d}p)")
                    enter_dt, exit_dt = now_uz, now_uz + timedelta(minutes=trader_dur)
                    t_entry = round(now_price, dec)
                    TRADER_TIMERS[sym] = {"sig": trader_signal, "enter_dt": enter_dt, "exit_dt": exit_dt, "entry": t_entry}
                    if trader_signal in ["BUY", "SELL"]:
                        tk_key = f"TR_{sym}_{trader_signal}_{enter_dt.strftime('%Y%m%d%H%M')}"
                        if tk_key not in SENT_TG_KEYS:
                            SENT_TG_KEYS[tk_key] = now_ts
                            tg_send(f"🐋 <b>TOP TREYDERLAR KIRDI</b>\n{_esc(item['xm'])}: <b>{trader_signal} ({max(trader_buy_pct, trader_sell_pct)}%)</b>\nKirish: {t_entry}")
                else:
                    enter_dt, exit_dt = t_saved["enter_dt"], t_saved["exit_dt"]
                    t_entry = t_saved.get("entry", round(now_price, dec))
            if trader_signal == "BUY":
                trader_pips = int((now_price - t_entry) / pip_size)
            elif trader_signal == "SELL":
                trader_pips = int((t_entry - now_price) / pip_size)

        if scheme == "pro":
            dres = decide_pro(item, c_h1, c_d1, now_price, now_uz, closed_mkt)
            if ONLY_VALIDATED and dres["signal"] in ("BUY", "SELL") and VALIDATION.get(tkey, {}).get("status") != "tasdiqlangan":
                dres = dict(dres, signal="WAIT", menu_type="⏳ PRO: tekshiruvdan o'tmagan",
                            why="PRO sxema 2 yillik tekshiruvdan o'tmagan (ONLY_VALIDATED=1)")
        else:
            dres = decide_signal(item, c_m5, c_m15, c_h1, now_price, macro, now_uz, closed_mkt)

        cd_hit, cd_exp = (14400, 3600) if scheme == "pro" else (10800, 1800)
        sl_dir_cd = 28800 if scheme == "pro" else 21600
        signal, menu_type = dres["signal"], dres["menu_type"]
        tp_pips, sl_pips, dur_mins = dres["tp_pips"], dres["sl_pips"], dres["dur_mins"]
        tp1_pips = dres.get("tp1_pips", max(1, int(tp_pips * 0.5)))
        why_txt, bank_active = dres["why"], dres["bank_active"]
        vol_ratio, adx = dres["vol_ratio"], dres.get("adx", 20.0)

        spread_warn = False
        if sym == "GC=F" and live_spread > 0 and live_spread >= GOLD_MAX_SPREAD:
            spread_warn = True
            if signal in ("BUY", "SELL"):
                signal, menu_type = "WAIT", "⚠️ OLTIN SPRED KENG"
                why_txt = f"Jonli spred yuqori (${live_spread:.2f} >= ${GOLD_MAX_SPREAD:.2f})"

        with STATE_MEM_LOCK:
            s_saved = SIGNAL_TIMERS.get(tkey)
            hit_reason = None
            hit_type = None
            exit_px = now_price

            if s_saved and s_saved["sig"] in ["BUY", "SELL"]:
                if s_saved["sig"] == "BUY":
                    exit_px = bid_price
                    if exit_px >= s_saved["tp"]:
                        real_p = int(round((exit_px - s_saved["entry"]) / pip_size))
                        hit_reason = f"✅ TAKE PROFIT ({real_p:+d} pips)"
                        hit_type = "TP"
                    elif exit_px <= s_saved["sl"]:
                        real_p = int(round((exit_px - s_saved["entry"]) / pip_size))
                        hit_reason = f"❌ STOP LOSS ({real_p:+d} pips)"
                        hit_type = "SL"
                elif s_saved["sig"] == "SELL":
                    exit_px = ask_price
                    if exit_px <= s_saved["tp"]:
                        real_p = int(round((s_saved["entry"] - exit_px) / pip_size))
                        hit_reason = f"✅ TAKE PROFIT ({real_p:+d} pips)"
                        hit_type = "TP"
                    elif exit_px >= s_saved["sl"]:
                        real_p = int(round((s_saved["entry"] - exit_px) / pip_size))
                        hit_reason = f"❌ STOP LOSS ({real_p:+d} pips)"
                        hit_type = "SL"

            state_changed = False
            if s_saved and s_saved["sig"] in ["BUY", "SELL"] and not hit_reason:
                _sgn = 1 if s_saved["sig"] == "BUY" else -1
                _pnl = (exit_px - s_saved["entry"]) * _sgn / pip_size
                _tpp, _slp = s_saved["tp_pips"], s_saved["sl_pips"]
                if _pnl >= _slp and not s_saved.get("n_1r"):
                    s_saved["n_1r"] = state_changed = True
                    alert_send(f"🛡️ <b>BITIM HOLATI: {_esc(item['xm'])} +1R foyda</b>\n\n{s_saved['sig']} {int(_pnl)}p foydada. SL ni kirish ({s_saved['entry']}) ga surish mumkin.")
                if _pnl >= 0.8 * _tpp and not s_saved.get("n_tp80"):
                    s_saved["n_tp80"] = state_changed = True
                    alert_send(f"🎯 <b>BITIM HOLATI: {_esc(item['xm'])} TP ga yaqin</b>\n\nNarx TP ({s_saved['tp']}) yo'lining 80% idan o'tdi.")
                if _pnl <= -0.8 * _slp and not s_saved.get("n_sl80"):
                    s_saved["n_sl80"] = state_changed = True
                    alert_send(f"⚠️ <b>BITIM HOLATI: {_esc(item['xm'])} SL ga yaqin</b>\n\nNarx SL ({s_saved['sl']}) ga yaqinlashdi (80%).")

            if hit_reason:
                close_key = f"CLOSE_{tkey}_{s_saved['entry_dt'].strftime('%Y%m%d%H%M')}"
                if close_key not in SENT_TG_KEYS:
                    SENT_TG_KEYS[close_key] = now_ts
                    record_result(item["xm"], s_saved, exit_px, pip_size, hit_type, now_ts, persist=False)
                    alert_send(f"🏁 <b>BITIM YOPILDI: {_esc(item['xm'])}</b>\n\n{hit_reason}\nKirish: <b>{s_saved['entry']}</b> ➔ Yopilish: <b>{round(exit_px, dec)}</b>")
                if hit_type == "SL":
                    LAST_SL[tkey] = {"side": s_saved["sig"], "until": now_ts + sl_dir_cd}
                elif hit_type == "TP":
                    LAST_SL.pop(tkey, None)
                COOLDOWN[tkey] = now_ts + cd_hit
                SIGNAL_TIMERS.pop(tkey, None)
                s_saved = None
                state_changed = True
                check_daily_guard()
            elif s_saved and s_saved["sig"] in ["BUY", "SELL"] and now_uz >= s_saved["end_dt"]:
                exp_key = f"EXPIRE_{tkey}_{s_saved['entry_dt'].strftime('%Y%m%d%H%M')}"
                if exp_key not in SENT_TG_KEYS:
                    SENT_TG_KEYS[exp_key] = now_ts
                    rec = record_result(item["xm"], s_saved, exit_px, pip_size, "VAQT", now_ts, persist=False)
                    alert_send(f"⌛ <b>SIGNAL MUDDATI TUGADI: {_esc(item['xm'])}</b>\n\nKirish: {s_saved['entry']} ➔ Joriy: {round(exit_px, dec)}\nNatija: <b>{rec['pips']:+d}p ({rec['r']:+.2f}R)</b>")
                COOLDOWN[tkey] = now_ts + cd_exp
                SIGNAL_TIMERS.pop(tkey, None)
                s_saved = None
                state_changed = True
                check_daily_guard()

            if signal in ["BUY", "SELL"] and now_ts < COOLDOWN.get(tkey, 0):
                left_m = max(1, int((COOLDOWN[tkey] - now_ts) // 60))
                signal, menu_type = "WAIT", "⏳ SOVUTISH"
                why_txt = f"Oxirgi signal yopildi, sovutish ({left_m} daqiqa qoldi)"
            last_sl_info = LAST_SL.get(tkey)
            if signal in ["BUY", "SELL"] and last_sl_info and last_sl_info.get("side") == signal and now_ts < last_sl_info.get("until", 0):
                left_m = max(1, int((last_sl_info["until"] - now_ts) // 60))
                signal, menu_type = "WAIT", "⏳ SL HIMOYA"
                why_txt = f"{signal} yo'nalishida SL yegan: {left_m} daqiqa kutiladi"
            if signal in ["BUY", "SELL"] and get_today_r() <= -DAILY_LOSS_R:
                signal, menu_type = "WAIT", "🛑 KUNLIK HIMOYA"
                why_txt = f"Kunlik zarar chegarasi (-{DAILY_LOSS_R:g}R) yetdi"

            pts = dres["score10"]
            accuracy, score_txt = pts * 10, f"{pts}/10"
            saved_active = bool(s_saved and s_saved["sig"] in ["BUY", "SELL"])

            if (signal == "WAIT" and NEAR_ALERTS and NTFY_TOPIC and not closed_mkt and not saved_active
                    and dres["ready"] >= 90 and dres.get("need") and now_ts >= COOLDOWN.get(tkey, 0)
                    and get_today_r() > -DAILY_LOSS_R and now_ts - NEAR_SENT.get(tkey, 0) > 4 * 3600):
                NEAR_SENT[tkey] = now_ts
                threading.Thread(target=ntfy_send, daemon=True,
                                 args=(f"👀 Signal yaqin: {item['xm']} ({dres['bias']})\nTayyorlik {dres['ready']}%. {dres['need']}", 2, ["eyes"])).start()

            if not s_saved or (not saved_active and (s_saved["sig"] != signal or signal == "WAIT" or now_uz >= s_saved["end_dt"])):
                s_entry_dt, s_end_dt = now_uz, now_uz + timedelta(minutes=dur_mins)
                locked_entry = round(now_price, dec)
                sgn = 1 if (signal if signal in ["BUY", "SELL"] else dres["bias"]) == "BUY" else -1
                locked_tp = round(now_price + sgn * tp_pips * pip_size, dec)
                locked_tp1 = round(now_price + sgn * tp1_pips * pip_size, dec)
                locked_sl = round(now_price - sgn * sl_pips * pip_size, dec)
                SIGNAL_TIMERS[tkey] = {
                    "sig": signal, "menu_type": menu_type, "accuracy": accuracy, "score": score_txt,
                    "tp_pips": tp_pips, "tp1_pips": tp1_pips, "sl_pips": sl_pips, "dur_mins": dur_mins,
                    "entry_dt": s_entry_dt, "end_dt": s_end_dt,
                    "entry": locked_entry, "tp": locked_tp, "tp1": locked_tp1, "sl": locked_sl
                }
                if signal in ["BUY", "SELL"]:
                    open_key = f"OPEN_{tkey}_{signal}_{s_entry_dt.strftime('%Y%m%d%H%M')}"
                    if open_key not in SENT_TG_KEYS:
                        SENT_TG_KEYS[open_key] = now_ts
                        em = "🟢" if signal == "BUY" else "🔴"
                        ex = (f"\n• Spred: ${live_spread:.2f}" if (sym == "GC=F" and live_spread > 0) else "") + \
                             (f"\n• Funding: {btc_funding:+.4f}%" if (sym == "BTC-USD" and btc_funding is not None) else "")
                        alert_send(
                            f"{em} <b>YANGI SIGNAL: {_esc(item['xm'])} — {signal} ({score_txt})</b>\n\n"
                            f"📌 <b>{_esc(menu_type)}</b>\n🎯 Kirish: <b>{locked_entry}</b>\n"
                            f"🥇 TP1 (BE): <b>{locked_tp1}</b> (+{tp1_pips}p)\n✅ TP2: <b>{locked_tp}</b> (+{tp_pips}p)\n"
                            f"🛑 SL: <b>{locked_sl}</b> (-{sl_pips}p)\n⚖️ R:R 1:{round(tp_pips / max(1, sl_pips), 2)} | ADX: {adx}{ex}\n"
                            f"🔎 {_esc(trust_of(item)[1])}\n⏰ {s_entry_dt.strftime('%H:%M')} ➔ {s_end_dt.strftime('%H:%M')} UZB"
                        )
                    state_changed = True
            else:
                signal, menu_type, accuracy = s_saved["sig"], s_saved["menu_type"], s_saved["accuracy"]
                score_txt = s_saved.get("score", score_txt)
                if signal in ["BUY", "SELL"]:
                    why_txt = "Faol signal kuzatilmoqda (TP/SL/vaqt)"
                tp_pips, sl_pips, dur_mins = s_saved["tp_pips"], s_saved["sl_pips"], s_saved["dur_mins"]
                tp1_pips = s_saved.get("tp1_pips", max(1, int(tp_pips * 0.5)))
                s_entry_dt, s_end_dt = s_saved["entry_dt"], s_saved["end_dt"]
                locked_entry, locked_tp, locked_sl = s_saved["entry"], s_saved["tp"], s_saved["sl"]
                locked_tp1 = s_saved.get("tp1", round(locked_entry + (tp1_pips if signal == "BUY" else -tp1_pips) * pip_size, dec))

        if state_changed:
            save_state()

        if signal == "BUY":
            live_pips = int(round((bid_price - locked_entry) / pip_size))
        elif signal == "SELL":
            live_pips = int(round((locked_entry - ask_price) / pip_size))
        else:
            live_pips = 0
        return {
            "name": item["xm"], "yf": sym, "closed": closed_mkt, "close_reason": close_reason,
            "signal": signal, "menu_type": menu_type, "accuracy": 0 if closed_mkt else accuracy,
            "score": score_txt, "why": why_txt, "rr": round(tp_pips / max(1, sl_pips), 2),
            "checks": dres["checks"], "bias": dres["bias"], "ready": dres["ready"],
            "zone": round(dres["zone"], dec), "sup": round(dres["sup"], dec), "res": round(dres["res"], dec),
            "pdh": dres.get("pdh", 0.0), "pdl": dres.get("pdl", 0.0), "adx": adx,
            "spread": live_spread, "spread_warn": spread_warn, "funding": btc_funding, "chg24": btc_chg24,
            "need": dres["need"], "trigger": round(dres["trigger"], dec), "trigger_dist": dres["trigger_dist"],
            "scheme": scheme, "key": tkey, "trust": trust_of(item)[0], "trust_text": trust_of(item)[1],
            "session": session_name, "vol_ratio": round(vol_ratio, 1), "bank_active": bank_active,
            "price": locked_entry, "live_price": round(now_price, dec), "live_pips": live_pips,
            "tp": locked_tp, "tp1": locked_tp1, "sl": locked_sl,
            "tp_pips": tp_pips, "tp1_pips": tp1_pips, "sl_pips": sl_pips,
            "pip_size": pip_size, "pip_usd": item["pip_usd"], "dec": dec, "dur_mins": dur_mins,
            "entry_ts": int(s_entry_dt.timestamp()), "end_ts": int(s_end_dt.timestamp()),
            "entry_hour": s_entry_dt.strftime("%H:%M"), "end_hour": s_end_dt.strftime("%H:%M"),
            "warn_hour": (s_end_dt - timedelta(minutes=5)).strftime("%H:%M"),
            "trader_signal": trader_signal, "trader_status": trader_status,
            "trader_buy_pct": trader_buy_pct, "trader_sell_pct": trader_sell_pct, "trader_dur": trader_dur,
            "trader_entry": t_entry, "trader_pips": trader_pips,
            "trader_enter_hour": enter_dt.strftime("%H:%M"), "trader_exit_hour": exit_dt.strftime("%H:%M"),
        }
    except Exception:
        traceback.print_exc()
        try:
            DATA_STATUS["last_error"] = (str(item.get("key", "?")) + ": " + traceback.format_exc().strip().splitlines()[-1])[:200]
        except Exception:
            pass
        return None


ASSETS_LOCK = threading.Lock()
BG = {"last_tick": 0}


def get_latest_assets(force=False, background=False):
    cleanup_memory()
    now_ts = time.time()
    if not force and now_ts - CACHE_DATA["timestamp"] < 15 and CACHE_DATA["assets"]:
        return CACHE_DATA["assets"]
    if not force and not background and CACHE_DATA["assets"] and now_ts - BG["last_tick"] < 300:
        return CACHE_DATA["assets"]
    with ASSETS_LOCK:
        now_ts = time.time()
        if not force and now_ts - CACHE_DATA["timestamp"] < 10 and CACHE_DATA["assets"]:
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
    now_uz = datetime.now(UZ_TZ)
    if "STATISTIKA" in cmd:
        return format_stats_text()
    assets = get_latest_assets()
    macro = get_gov_macro_filter()
    sess = get_bank_session(now_uz, macro["desc"])
    if not assets:
        return "⏳ Bozor ma'lumotlari yuklanmoqda, 5 soniyadan so'ng qayta bosing..."

    if "SESSIYA" in cmd:
        return (f"🏛️ <b>BANK SESSIYASI VA MAKRO</b>\n⏰ {now_uz.strftime('%H:%M:%S')} UZB\n{_esc(sess)}\n"
                f"DXY: <b>{macro['dxy_price'] or '-'}</b> ({macro['dxy_chg']:+.2f}%) | "
                f"US10Y: <b>{macro['us10y_price'] or '-'}</b> ({macro['us10y_chg']:+.2f}%)")

    if "PRO TREYDER" in cmd or "🏆" in cmd:
        out = [f"🏆 <b>PRO TREYDERLAR</b>\n⏰ {now_uz.strftime('%H:%M:%S')} UZB"]
        for a in [x for x in assets if x.get("scheme") == "pro"]:
            em = "🟢" if a["signal"] == "BUY" else ("🔴" if a["signal"] == "SELL" else "⏳")
            if a["signal"] == "WAIT":
                out.append(f"\n{em} <b>{_esc(a['name'])}</b> — {a['ready']}% ({a['bias']})\n{_esc(a.get('why') or a.get('need') or '')}")
            else:
                out.append(f"\n{em} <b>{_esc(a['name'])} — {a['signal']} ({a['score']})</b>\nKirish: {a['price']} | TP1: {a['tp1']} | TP2: {a['tp']} | SL: {a['sl']}")
        return "\n".join(out)

    if "TREYDER" in cmd:
        out = [f"🐋 <b>TOP TREYDERLAR</b>\n⏰ {now_uz.strftime('%H:%M:%S')} UZB"]
        for a in [x for x in assets if x.get("scheme") != "pro"]:
            p_txt = f" ({a['trader_pips']:+d}p)" if a["trader_signal"] in ["BUY", "SELL"] else ""
            extra = ""
            if a.get("funding") is not None:
                extra = f"\n• Funding: {a['funding']:+.4f}%"
                if a.get("chg24") is not None:
                    extra += f" | 24s: {a['chg24']:+.2f}%"
            out.append(f"\n📌 <b>{_esc(a['name'])}</b>\n• {_esc(a['trader_status'])}{p_txt}\n• BUY: {a['trader_buy_pct']}% | SELL: {a['trader_sell_pct']}%{extra}")
        return "\n".join(out)

    if "SINOV" in cmd or "BACKTEST" in cmd:
        return format_bt_text()

    if "RADAR" in cmd or "QACHON" in cmd:
        out = ["⏱ <b>SIGNAL QACHON KELADI</b>"]
        rate = get_signal_rate()
        out.append(f"📊 {rate['days']} kunda {rate['n']} ta (~{rate['per_day']}/kun)" if rate else "📊 Chastota yig'ilmoqda.")
        for a in assets:
            out.append(f"\n<b>{_esc(a['name'])}</b> — {a['ready']}% | ADX {a.get('adx', '-')} | {a['bias']}")
            for c in a.get("checks", []):
                out.append(f"{'➖' if c.get('na') else ('✅' if c['ok'] else '❌')} {_esc(c['n'])}")
            if a["signal"] == "WAIT" and a.get("need"):
                out.append(f"📍 {_esc(a['need'])}")
        return "\n".join(out)

    if "YOZMA" in cmd:
        out = [f"📝 <b>YOZMA ANALIZ</b>\n⏰ {now_uz.strftime('%H:%M:%S')} UZB"]
        for a in assets:
            st = "KUTISH" if a["signal"] == "WAIT" else f"{a['signal']} ({a['score']})"
            out.append(f"\n📌 <b>{_esc(a['name'])}</b> — {st} | ADX {a.get('adx', '-')}\nKirish: {a['price']} | TP1: {a['tp1']} | TP2: {a['tp']} | SL: {a['sl']}")
        return "\n".join(out)

    filtered = [x for x in assets if not (x.get("scheme") == "pro" and x["signal"] == "WAIT")]
    header = "📊 <b>BARCHA SIGNALLAR</b>"
    if "SUPER" in cmd:
        filtered = [a for a in assets if "SUPER" in a["menu_type"]]; header = "💎 <b>SUPER</b>"
    elif "BANKLAR" in cmd:
        filtered = [a for a in assets if "BANKLAR" in a["menu_type"]]; header = "🏦 <b>BANKLAR IMPULSI</b>"
    elif "SNAYPER" in cmd:
        filtered = [a for a in assets if "SNAYPER" in a["menu_type"]]; header = "🎯 <b>ULTRA SNAYPER</b>"
    if not filtered:
        return f"{header}\n\n⏳ Hozircha faol signal yo'q."
    out = [f"{header}\n⏰ {now_uz.strftime('%H:%M:%S')} UZB"]
    for a in filtered:
        em = "🟢" if a["signal"] == "BUY" else ("🔴" if a["signal"] == "SELL" else "⏳")
        out.append(f"\n{em} <b>{_esc(a['name'])} — {a['signal']} ({a['score']})</b>\nKirish: {a['price']} | Jonli: {a['live_price']}\nTP1: {a['tp1']} | TP2: {a['tp']} | SL: {a['sl']}")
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
        tg_send("✅ <b>TREDING SIGNAL BOT FAOL!</b>\nPastdagi tugmalardan birini tanlang 👇", chat_id=cid, with_menu=True)
    else:
        tg_send(format_tg_menu_reply(txt), chat_id=cid, with_menu=True)


def ensure_webhook():
    if TG_TOKEN and RENDER_URL:
        tg_api_call("setWebhook", {"url": f"{RENDER_URL.rstrip('/')}/tg_webhook/{TG_TOKEN}", "drop_pending_updates": False}, timeout=5)


def bg_worker():
    time.sleep(2)
    ensure_webhook()
    if NTFY_TOPIC:
        ntfy_send("✅ Snayper V8 ishga tushdi\nBildirishnomalar ulangan.", 2, ["rocket"])
    tick = 0
    while True:
        BG["last_tick"] = time.time()
        try:
            get_latest_assets(background=True)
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
        time.sleep(20 if f < 2 else min(240, 20 * 2 ** (f - 1)))


threading.Thread(target=bg_worker, daemon=True).start()
if os.environ.get("AUTO_BACKTEST", "0") == "1":
    threading.Thread(target=bt_worker, daemon=True).start()


@app.route('/tg_webhook/<token>', methods=['POST'])
def tg_webhook(token):
    if not TG_TOKEN or not hmac.compare_digest(token, TG_TOKEN):
        return jsonify({"ok": False}), 404
    upd = request.get_json(silent=True) or {}
    if upd:
        threading.Thread(target=process_tg_update, args=(upd,), daemon=True).start()
    return jsonify({"ok": True})


@app.route('/')
def index():
    return render_template('index.html')


MANIFEST = {
    "name": "XM Gold & BTC — Snayper V8", "short_name": "Snayper V8",
    "start_url": "/", "display": "standalone", "background_color": "#0b0e14", "theme_color": "#f5b942",
    "icons": [{"src": "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'%3E%3Crect width='100' height='100' rx='22' fill='%23151a23'/%3E%3Ctext x='50%25' y='67%25' text-anchor='middle' font-size='56'%3E%F0%9F%A6%85%3C/text%3E%3C/svg%3E", "sizes": "192x192", "type": "image/svg+xml"}]
}


@app.route('/manifest.json')
def manifest():
    return jsonify(MANIFEST)


SW_JS = """self.addEventListener('install',function(e){self.skipWaiting();});self.addEventListener('activate',function(e){e.waitUntil(self.clients.claim());});self.addEventListener('notificationclick',function(e){e.notification.close();e.waitUntil(self.clients.matchAll({type:'window',includeUncontrolled:true}).then(function(l){for(var i=0;i<l.length;i++){if('focus' in l[i])return l[i].focus();}if(self.clients.openWindow)return self.clients.openWindow('/');}));});"""


@app.route('/sw.js')
def service_worker():
    resp = app.response_class(SW_JS, mimetype="application/javascript")
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.route('/health')
def health():
    return jsonify({"ok": True, "fails": DATA_STATUS["fails"], "last_error": DATA_STATUS["last_error"],
                    "bt_running": BT["running"], "persist": PERSIST_ON, "ntfy": bool(NTFY_TOPIC),
                    "telegram": bool(TG_TOKEN), "mode": get_mode(),
                    "ai_ready": bool(GEMINI_API_KEY),
                    "ai_model": AI_MODEL_CACHE.get("model") or GEMINI_MODEL,
                    "data_age": int(time.time() - CACHE_DATA["timestamp"]) if CACHE_DATA["timestamp"] else None})


@app.route('/test_tg')
def test_tg():
    if not _check_admin():
        return jsonify({"ok": False, "error": "unauthorized"}), 403
    ensure_webhook()
    return jsonify({"ok": tg_send("🔔 <b>TEST XABAR:</b> Bot va veb-ilova faol!", with_menu=True), "chat_id": TG_CHAT_ID})


@app.route('/test_ntfy')
def test_ntfy():
    if not _check_admin():
        return jsonify({"ok": False, "error": "unauthorized"}), 403
    return jsonify({"ok": ntfy_send("🔔 TEST: ntfy ulandi", 4, ["white_check_mark"]), "topic_set": bool(NTFY_TOPIC)})


@app.route('/backtest')
def backtest_api():
    return jsonify({"running": BT["running"], "progress": BT["progress"], "updated": int(BT["updated"]), "error": BT["error"], "result": BT["result"]})


@app.route('/pro2y')
def pro2y_api():
    return jsonify({"running": PRO2["running"], "progress": PRO2["progress"], "updated": int(PRO2["updated"]),
                    "error": PRO2["error"], "result": PRO2["result"], "only_validated": ONLY_VALIDATED})


@app.route('/run_pro2y')
def run_pro2y_route():
    if not _check_admin():
        return jsonify({"ok": False, "msg": "Ruxsat yo'q"}), 403
    if PRO2["running"]:
        return jsonify({"ok": False, "msg": "Tekshiruv allaqachon ishlayapti"})
    if time.time() - PRO2["started"] < 1800:
        return jsonify({"ok": False, "msg": "30 daqiqada bir marta"})
    threading.Thread(target=run_pro2y, daemon=True).start()
    return jsonify({"ok": True, "msg": "Tekshiruv boshlandi (3-10 daqiqa)"})


@app.route('/run_backtest')
def run_backtest_route():
    if not _check_admin():
        return jsonify({"ok": False, "msg": "Ruxsat yo'q"}), 403
    if BT["running"]:
        return jsonify({"ok": False, "msg": "Sinov allaqachon ishlayapti"})
    if time.time() - BT["started"] < 1800:
        return jsonify({"ok": False, "msg": "30 daqiqada bir marta"})
    threading.Thread(target=run_server_backtest, daemon=True).start()
    return jsonify({"ok": True, "msg": "Sinov boshlandi"})


@app.route('/speak')
def speak():
    try:
        fp = io.BytesIO()
        gTTS(text=(request.args.get("text") or "Сигнал готов")[:220], lang='ru').write_to_fp(fp)
        fp.seek(0)
        return send_file(fp, mimetype="audio/mpeg")
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/tg', methods=['POST'])
def send_tg():
    global LAST_TG_API_SEND
    if not _check_admin():
        return jsonify({"ok": False, "error": "unauthorized"}), 403
    if time.time() - LAST_TG_API_SEND < 10:
        return jsonify({"ok": False, "error": "rate_limited"}), 429
    LAST_TG_API_SEND = time.time()
    return jsonify({"ok": tg_send(_esc(str((request.get_json(silent=True) or {}).get("text", ""))[:1500]))})


@app.route('/signals_all')
def signals_all():
    now_uz = datetime.now(UZ_TZ)
    valid = get_latest_assets()
    macro = get_gov_macro_filter()
    return jsonify({
        "assets": valid, "stats": get_stats(), "mode": get_mode(),
        "macro": {"dxy_price": macro["dxy_price"], "dxy_chg": macro["dxy_chg"], "dxy_dir": macro["dxy_dir"],
                  "us10y_price": macro["us10y_price"], "us10y_chg": macro["us10y_chg"], "us10y_dir": macro["us10y_dir"]},
        "notify": {"ntfy": bool(NTFY_TOPIC), "telegram": bool(TG_TOKEN), "persist": PERSIST_ON},
        "today_r": get_today_r(), "rate": get_signal_rate(),
        "data_age": int(time.time() - CACHE_DATA["timestamp"]) if CACHE_DATA["timestamp"] else None,
        "stale": (not CACHE_DATA["timestamp"]) or (time.time() - CACHE_DATA["timestamp"] > 180),
        "last_error": DATA_STATUS["last_error"] if (time.time() - CACHE_DATA["timestamp"] > 180) else "",
        "server_time": now_uz.strftime("%H:%M:%S"),
        "session": get_bank_session(now_uz, macro["desc"])
    })


# ====================================================================
#  AI SNR ANALIZ & GRAFIK API (Tez Google Gemini — 503/timeout himoyali)
# ====================================================================
GEMINI_API_KEY = (os.environ.get("GEMINI_API_KEY") or "").strip().strip('"').strip("'")
GEMINI_MODEL = (os.environ.get("GEMINI_MODEL") or "gemini-2.5-flash-lite").strip().replace("models/", "")
AI_MODEL_CACHE = {"model": "", "models": [], "ts": 0}
AI_RATE_LIMIT = {}
AI_TF_MAP = {
    "1m": ("1m", "1d", 140),
    "5m": ("5m", "5d", 140),
    "15m": ("15m", "5d", 140),
    "30m": ("30m", "5d", 140),
    "1h": ("1h", "1mo", 140),
    "4h": ("1h", "3mo", 480),
    "1d": ("1d", "1y", 200),
}


def _find_item(sym):
    sym = (sym or "GC=F").strip()
    for x in XM_ASSETS:
        if x["yf"] == sym:
            return x
    return XM_ASSETS[0]


def _agg_4h(h1_candles):
    buckets = {}
    for c in h1_candles:
        b = (int(c[0]) // 14400) * 14400
        if b not in buckets:
            buckets[b] = [b, c[1], c[2], c[3], c[4], c[5]]
        else:
            row = buckets[b]
            if c[2] > row[2]:
                row[2] = c[2]
            if c[3] < row[3]:
                row[3] = c[3]
            row[4] = c[4]
            row[5] += c[5]
    return [buckets[k] for k in sorted(buckets)]


def _normalize_candles(candles, dec):
    by_ts = {}
    for c in candles:
        t = int(c[0])
        by_ts[t] = {
            "time": t,
            "open": round(float(c[1]), dec),
            "high": round(float(c[2]), dec),
            "low": round(float(c[3]), dec),
            "close": round(float(c[4]), dec),
        }
    return [by_ts[k] for k in sorted(by_ts)]


def _load_snr_bundle(sym, tf):
    item = _find_item(sym)
    tf = (tf or "15m").strip().lower()
    if tf not in AI_TF_MAP:
        tf = "15m"
    interval, rng, keep = AI_TF_MAP[tf]
    spot_info = get_live_spot_info(item["yf"])
    spot = spot_info["price"] if spot_info else None
    spread = spot_info["spread"] if spot_info else 0.0

    raw = fetch_tf_candles(interval, rng, spot, item["yf"], keep=keep)
    candles = _agg_4h(raw)[-140:] if tf == "4h" else raw[-140:]
    if not candles:
        raise RuntimeError("Shamchalar olinmadi")

    pdh, pdl = 0.0, 0.0
    try:
        h1 = fetch_tf_candles("1h", "1mo", spot, item["yf"], keep=140)
        if len(h1) > 10:
            pdh, pdl = find_prev_day_levels(h1[:-1], h1[-1][0])
    except Exception:
        pass

    live_price = float(spot if spot else candles[-1][4])
    macro = get_gov_macro_filter()
    snr = analyze_snr(item, candles, live_price, macro=macro, tf=tf, pdh=pdh, pdl=pdl)
    return item, tf, live_price, spread, macro, snr, _normalize_candles(candles, item["dec"])


def _zrng(z):
    return f"{z['lo']}" if z["lo"] == z["hi"] else f"{z['lo']}–{z['hi']}"


def _fallback_snr_reply(item, snr, macro):
    if not snr.get("ok"):
        return snr.get("error", "Tahlil qilib bo'lmadi.")
    ns, nr = snr["near_support"], snr["near_resistance"]
    return (
        f"S/R ({snr['tf'].upper()}) — {item['xm']}\n"
        f"Holat: {snr['zone_status']}. Trend: {snr['trend']} | ADX {snr['adx']} | RSI {snr['rsi']}\n"
        f"Tayanch: {ns['label']} ({_zrng(ns)}, {ns['touches']}x) | "
        f"Qarshilik: {nr['label']} ({_zrng(nr)}, {nr['touches']}x)\n"
        f"Shartli {snr['side']}: Kirish {snr['entry']} • SL {snr['sl']} (-{snr['sl_pips']}p)\n"
        f"TP1 {snr['tp1']} (1:{snr['rr1']}) • TP2 {snr['tp2']} (1:{snr['rr2']}) • TP3 {snr['tp3']} (1:{snr['rr3']})\n"
        f"Makro: DXY {macro.get('dxy_dir', '-')} | US10Y {macro.get('us10y_dir', '-')}\n"
        f"Eslatma: bu avtomatik texnik tahlil, foyda kafolati emas."
    )


def _extract_http_err(e):
    msg = ""
    try:
        raw = e.read().decode("utf-8", errors="ignore")
        j = json.loads(raw)
        msg = (j.get("error") or {}).get("message") or ""
    except Exception:
        msg = ""
    msg = re.sub(r"\s+", " ", msg).strip()[:140]
    return f"Gemini HTTP {e.code}" + (f": {msg}" if msg else "")


def _list_gemini_models(force=False):
    now_ts = time.time()
    if not force and AI_MODEL_CACHE["models"] and now_ts - AI_MODEL_CACHE["ts"] < 21600:
        return AI_MODEL_CACHE["models"], ""
    if not GEMINI_API_KEY:
        return [], "GEMINI_API_KEY ulanmagan"
    url = "https://generativelanguage.googleapis.com/v1beta/models"
    req = urllib.request.Request(url, headers={"x-goog-api-key": GEMINI_API_KEY}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            data = json.loads(r.read().decode("utf-8"))
        bad = ("tts", "image", "imagen", "veo", "embedding", "audio", "robotics", "computer-use", "deep-research")
        names = []
        for m in data.get("models") or []:
            methods = m.get("supportedGenerationMethods") or []
            if "generateContent" not in methods:
                continue
            name = str(m.get("name") or "").replace("models/", "").strip()
            if not name or any(b in name.lower() for b in bad):
                continue
            names.append(name)
        AI_MODEL_CACHE["models"] = names
        AI_MODEL_CACHE["ts"] = now_ts
        return names, ""
    except urllib.error.HTTPError as e:
        return [], _extract_http_err(e)
    except Exception as e:
        return [], str(e)[:120]


def _try_gemini_model(model_name, prompt_text, timeout=10, use_thinking_off=True):
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"
    gen_cfg = {"temperature": 0.25, "maxOutputTokens": 700}
    if use_thinking_off and "2.5" in model_name:
        gen_cfg["thinkingConfig"] = {"thinkingBudget": 0}
    payload = {
        "contents": [{"parts": [{"text": prompt_text}]}],
        "generationConfig": gen_cfg,
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-goog-api-key": GEMINI_API_KEY},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
        cands = data.get("candidates") or []
        if not cands:
            return None, 200, "AI javob qaytarmadi"
        parts = (cands[0].get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
        if not text:
            text = "".join(p.get("text", "") for p in parts).strip()
        return (text, 200, "") if text else (None, 200, "Bo'sh javob")
    except urllib.error.HTTPError as e:
        if e.code == 400 and use_thinking_off and "thinkingConfig" in gen_cfg:
            return _try_gemini_model(model_name, prompt_text, timeout=timeout, use_thinking_off=False)
        return None, e.code, _extract_http_err(e)
    except Exception as e:
        return None, 0, str(e)[:120]


def _call_gemini(prompt_text, timeout=10):
    if not GEMINI_API_KEY:
        return None, "GEMINI_API_KEY ulanmagan (Render Environment'ga qo'shing)"

    deadline = time.time() + 20.0
    candidates = []
    for m in (
        AI_MODEL_CACHE.get("model"),
        GEMINI_MODEL,
        "gemini-2.5-flash-lite",
        "gemini-2.0-flash-lite",
        "gemini-2.0-flash",
        "gemini-flash-latest",
        "gemini-2.5-flash",
    ):
        if m and m not in candidates:
            candidates.append(m)

    last_err = ""
    need_discover = False
    for m in candidates:
        left = deadline - time.time()
        if left < 3.0:
            break
        per_req = min(timeout, max(4, int(left)))
        text, code, err = _try_gemini_model(m, prompt_text, timeout=per_req)
        if text:
            AI_MODEL_CACHE["model"] = m
            return text, ""
        last_err = err
        if code in (401, 403):
            return None, err
        if code == 404:
            if m == AI_MODEL_CACHE.get("model"):
                AI_MODEL_CACHE["model"] = ""
            need_discover = True
            continue
        if code in (0, 429, 500, 502, 503, 504):
            if m == AI_MODEL_CACHE.get("model"):
                AI_MODEL_CACHE["model"] = ""
            continue
        return None, err

    if need_discover and deadline - time.time() >= 4.0:
        avail, lerr = _list_gemini_models(force=True)
        if lerr:
            return None, lerr
        lite = [x for x in avail if "lite" in x.lower() and x not in candidates]
        flash = [x for x in avail if "flash" in x.lower() and x not in candidates and x not in lite]
        for m in (lite + flash)[:3]:
            left = deadline - time.time()
            if left < 3.0:
                break
            text, code, err = _try_gemini_model(m, prompt_text, timeout=min(timeout, max(4, int(left))))
            if text:
                AI_MODEL_CACHE["model"] = m
                return text, ""
            last_err = err
            if code in (401, 403):
                return None, err
    return None, last_err or "AI javob bermadi"


@app.route('/api/ai-models')
def api_ai_models():
    if not _check_admin():
        return jsonify({"ok": False, "error": "unauthorized"}), 403
    models, err = _list_gemini_models(force=True)
    return jsonify({
        "ok": not err,
        "key_set": bool(GEMINI_API_KEY),
        "env_model": GEMINI_MODEL,
        "active_model": AI_MODEL_CACHE.get("model") or "",
        "available": models[:25],
        "error": err,
    })


@app.route('/api/candles')
def api_candles():
    sym = request.args.get("sym", "GC=F")
    tf = request.args.get("tf", "15m")
    try:
        item, tf, live_price, spread, macro, snr, candles = _load_snr_bundle(sym, tf)
        return jsonify({
            "ok": True, "sym": item["yf"], "name": item["xm"], "tf": tf,
            "dec": item["dec"], "pip": item["pip"], "live_price": round(live_price, item["dec"]),
            "spread": spread, "candles": candles, "snr": snr, "ai_ready": bool(GEMINI_API_KEY),
        })
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:180]}), 500


@app.route('/api/ai-analiz', methods=['POST'])
def api_ai_analiz():
    if not _check_admin():
        return jsonify({"ok": False, "error": "unauthorized"}), 403
    ip = (request.headers.get("X-Forwarded-For") or request.remote_addr or "local").split(",")[0].strip()
    now_ts = time.time()
    if now_ts - AI_RATE_LIMIT.get(ip, 0) < 3.5:
        return jsonify({"ok": False, "error": "Juda tez yubordingiz, 3-4 soniya kuting."}), 429
    AI_RATE_LIMIT[ip] = now_ts

    body = request.get_json(silent=True) or {}
    query = str(body.get("query") or "Manga SNR analiz qiber.").strip()[:400]
    sym = str(body.get("sym") or "GC=F")
    tf = str(body.get("tf") or "15m")

    try:
        item, tf, live_price, spread, macro, snr, candles = _load_snr_bundle(sym, tf)
    except Exception as e:
        return jsonify({"ok": False, "error": f"Grafik ma'lumot xatosi: {str(e)[:140]}"}), 500

    active_sig = None
    for a in CACHE_DATA.get("assets") or []:
        if a.get("yf") == item["yf"] and a.get("scheme") != "pro":
            active_sig = {
                "signal": a.get("signal"), "score": a.get("score"),
                "menu_type": a.get("menu_type"), "price": a.get("price"),
                "tp1": a.get("tp1"), "tp": a.get("tp"), "sl": a.get("sl"),
                "why": a.get("why"), "ready": a.get("ready"),
            }
            break

    context = {
        "asset": item["xm"],
        "timeframe": tf,
        "live_price": round(live_price, item["dec"]),
        "spread": spread,
        "session": get_bank_session(datetime.now(UZ_TZ), macro.get("desc", "")),
        "macro": {
            "dxy_price": macro.get("dxy_price"), "dxy_dir": macro.get("dxy_dir"),
            "us10y_price": macro.get("us10y_price"), "us10y_dir": macro.get("us10y_dir"),
        },
        "snr_math": snr,
        "snayper_v8_signal": active_sig,
    }

    prompt = (
        "Sen 'Snayper V8' ilovasi ichidagi professional texnik analiz yordamchisisan.\n"
        "QAT'IY QOIDALAR:\n"
        "1) Faqat o'zbek tilida (lotin yozuvida), qisqa va aniq javob ber (5-8 qator).\n"
        "2) Narxlarni O'ZINGDAN O'YLAB TOPMA va o'zgartirma — faqat quyidagi JSON dagi aniq raqamlarni ishlat.\n"
        "3) Kirish/SL/TP larni 'shartli texnik reja' deb atab yoz, 100% foyda kafolatlama.\n"
        "4) Agar foydalanuvchi SNR analiz so'rasa: zona holati, tasdiqlangan S/R, shartli yo'nalish, Kirish, SL, TP1/TP2/TP3 va makro ta'sirini ixcham yoz.\n\n"
        f"FOYDALANUVCHI SAVOLI: {query}\n\n"
        f"BOZOR VA SNR MA'LUMOTLARI (JSON):\n{json.dumps(context, ensure_ascii=False)}"
    )

    ai_text, ai_err = _call_gemini(prompt)
    if ai_text:
        reply, ai_used = ai_text, True
    else:
        reply, ai_used = _fallback_snr_reply(item, snr, macro), False

    return jsonify({
        "ok": True,
        "ai_used": ai_used,
        "ai_note": ai_err,
        "reply": reply,
        "sym": item["yf"],
        "name": item["xm"],
        "tf": tf,
        "dec": item["dec"],
        "live_price": round(live_price, item["dec"]),
        "spread": spread,
        "snr": snr,
        "candles": candles,
    })


if __name__ == '__main__':
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
