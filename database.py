import json
import os
from datetime import datetime

# Render bepul tarifda /tmp/ ishlatamiz
DB_FILE = "/tmp/signals_history.json"
ACTIVE_FILE = "/tmp/active_trade.json"
USERS_FILE = "/tmp/allowed_users.json"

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
        os.remove(ACTIVE_FILE)

def save_signal(signal_type: str, report: str):
    if signal_type == "WAIT":
        return
    history = get_history()
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    if history and history[0]["report"] == report:
        return
    history.insert(0, {"time": now, "type": signal_type, "report": report})
    with open(DB_FILE, "w", encoding="utf-8") as f:
        json.dump(history[:30], f, ensure_ascii=False, indent=2)

def get_history():
    if not os.path.exists(DB_FILE):
        return []
    try:
        with open(DB_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except:
        return []
