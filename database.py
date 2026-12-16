import json, os, threading
from datetime import datetime

DB_FILE = "/tmp/stats.json"
ACTIVE_FILE = "/tmp/active_trades.json"
USERS_FILE = "/tmp/allowed_users.json"
file_lock = threading.Lock()

def get_active_trades():
    if not os.path.exists(ACTIVE_FILE):
        return {}
    try:
        with open(ACTIVE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except:
        return {}

def save_active_trade(asset, trade):
    with file_lock:
        trades = get_active_trades()
        trades[asset] = trade
        with open(ACTIVE_FILE, "w", encoding="utf-8") as f:
            json.dump(trades, f, ensure_ascii=False, indent=2)

def close_active_trade(asset):
    with file_lock:
        trades = get_active_trades()
        if asset in trades:
            del trades[asset]
            with open(ACTIVE_FILE, "w", encoding="utf-8") as f:
                json.dump(trades, f, ensure_ascii=False, indent=2)

def get_history():
    if not os.path.exists(DB_FILE):
        return []
    try:
        with open(DB_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except:
        return []

def get_stats():
    with file_lock:
        history = get_history()
    n = len(history)
    wins = sum(1 for r in history if r.get("pips", 0) > 0)
    losses = sum(1 for r in history if r.get("pips", 0) < 0)
    return {
        "total": n, "wins": wins, "losses": losses,
        "winrate": round(wins * 100.0 / n, 1) if n else 0.0,
        "total_pips": sum(r.get("pips", 0) for r in history),
        "last": history[:10]
    }

def save_signal(asset, signal_type, report, pips=0):
    if signal_type == "WAIT":
        return
    with file_lock:
        history = get_history()
        now = datetime.now().strftime("%Y-%m-%d %H:%M")
        if history and history[0].get("report") == report:
            return
        history.insert(0, {"time": now, "asset": asset, "type": signal_type, "report": report, "pips": int(pips)})
        with open(DB_FILE, "w", encoding="utf-8") as f:
            json.dump(history[:100], f, ensure_ascii=False, indent=2)
