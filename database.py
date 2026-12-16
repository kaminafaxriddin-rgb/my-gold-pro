import json
import os
import threading
from datetime import datetime

# Render bepul tarifda /tmp/ ishlatamiz
# ✅ app.py bilan moslash uchun fayl nomini birlashtiramiz
DB_FILE = "/tmp/stats.json"
ACTIVE_FILE = "/tmp/active_trade.json"
USERS_FILE = "/tmp/allowed_users.json"

# ✅ Fayl yozish/o'qishda xatolik bo'lmasligi uchun qulf (Thread Lock)
file_lock = threading.Lock()

def get_users():
    if not os.path.exists(USERS_FILE):
        return {"VIP1": "Asosiy foydalanuvchi"}
    try:
        with open(USERS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except:
        return {}

def add_user(key: str, name: str):
    users = get_users()
    users[key.strip()] = name.strip()
    with open(USERS_FILE, "w", encoding="utf-8") as f:
        json.dump(users, f, ensure_ascii=False, indent=2)

def remove_user(key: str):
    users = get_users()
    if key in users:
        del users[key]
        with open(USERS_FILE, "w", encoding="utf-8") as f:
            json.dump(users, f, ensure_ascii=False, indent=2)

def get_active_trade():
    if not os.path.exists(ACTIVE_FILE):
        return None
    try:
        with open(ACTIVE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if data.get("active") else None
    except:
        return None

def close_active_trade():
    if os.path.exists(ACTIVE_FILE):
        try:
            os.remove(ACTIVE_FILE)
        except:
            pass

def get_history():
    if not os.path.exists(DB_FILE):
        return []
    try:
        with open(DB_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except:
        return []

def get_stats():
    """Statistikani hisoblash (app.py uchun)"""
    with file_lock:
        history = get_history()
    
    n = len(history)
    wins = sum(1 for r in history if r.get("pips", 0) > 0)
    losses = sum(1 for r in history if r.get("pips", 0) < 0)
    
    return {
        "total": n,
        "wins": wins,
        "losses": losses,
        "winrate": round(wins * 100.0 / n, 1) if n else 0.0,
        "total_pips": sum(r.get("pips", 0) for r in history),
        "last": history[:5]  # Oxirgi 5 ta signal
    }

def save_signal(signal_type: str, report: str, pips: int = 0):
    """Signalni saqlash (pips bilan birga)"""
    if signal_type == "WAIT":
        return
    
    with file_lock:
        history = get_history()
        now = datetime.now().strftime("%Y-%m-%d %H:%M")
        
        # Takrorlanishni oldini olish
        if history and history[0].get("report") == report:
            return
            
        history.insert(0, {
            "time": now, 
            "type": signal_type, 
            "report": report, 
            "pips": int(pips)  # ✅ Pips qo'shildi
        })
        
        # Faqat oxirgi 50 tasini saqlaymiz
        with open(DB_FILE, "w", encoding="utf-8") as f:
            json.dump(history[:50], f, ensure_ascii=False, indent=2)
