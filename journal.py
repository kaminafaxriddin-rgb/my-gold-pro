import os
import json
import uuid
import threading
from datetime import datetime
import pytz
from config import USER_LOCAL_TZ

JOURNAL_FILE = os.path.join(os.path.dirname(__file__), "gold_journal.json")
_LOCK = threading.Lock()


def _load_db() -> dict:
    if not os.path.exists(JOURNAL_FILE):
        return {"signals": [], "trades": []}
    try:
        with open(JOURNAL_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return {
                "signals": data.get("signals", []),
                "trades": data.get("trades", []),
            }
    except Exception:
        return {"signals": [], "trades": []}


def _save_db(data: dict):
    with open(JOURNAL_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _uz_now() -> str:
    return datetime.now(pytz.timezone(USER_LOCAL_TZ)).strftime("%Y-%m-%d %H:%M")


def log_valid_signal(analysis: dict):
    """Faqat tasdiqlangan BUY/SELL signallarni History bo'limiga yozib borish (dublikatsiz)"""
    if analysis.get("signal") not in ("BUY", "SELL"):
        return

    with _LOCK:
        db = _load_db()
        signals = db["signals"]
        now_str = _uz_now()

        # Oxirgi 45 daqiqada xuddi shu yo'nalishdagi signal yozilgan bo'lsa qayta yozmaymiz
        if signals:
            last = signals[0]
            if last.get("signal") == analysis["signal"] and last.get("date_prefix") == now_str[:15]:
                return

        entry_obj = {
            "id": str(uuid.uuid4())[:8],
            "time": now_str,
            "date_prefix": now_str[:15],
            "signal": analysis["signal"],
            "score": analysis["composite_score"],
            "price": analysis["setup"]["entry"],
            "sl": analysis["setup"]["sl"],
            "tp1": analysis["setup"]["tp1"],
            "tp2": analysis["setup"]["tp2"],
            "tp3": analysis["setup"]["tp3"],
            "session": analysis["session"]["session"],
            "adx": analysis["indicators"]["adx"],
        }
        signals.insert(0, entry_obj)
        db["signals"] = signals[:60]
        _save_db(db)


def get_signal_history() -> list:
    with _LOCK:
        return _load_db()["signals"]


def get_trades() -> list:
    with _LOCK:
        return _load_db()["trades"]


def add_trade(payload: dict) -> dict:
    with _LOCK:
        db = _load_db()
        trade = {
            "id": str(uuid.uuid4())[:8],
            "time": _uz_now(),
            "symbol": payload.get("symbol", "GOLDmicro"),
            "side": payload.get("side", "BUY"),
            "lot": float(payload.get("lot", 0.10)),
            "entry": float(payload.get("entry", 0)),
            "sl": float(payload.get("sl", 0)),
            "tp": float(payload.get("tp", 0)),
            "status": "OPEN",
            "pnl": 0.0,
            "note": payload.get("note", ""),
        }
        db["trades"].insert(0, trade)
        db["trades"] = db["trades"][:100]
        _save_db(db)
        return trade


def update_trade(trade_id: str, status: str, pnl: float = 0.0):
    with _LOCK:
        db = _load_db()
        for t in db["trades"]:
            if t["id"] == trade_id:
                t["status"] = status
                t["pnl"] = round(float(pnl), 2)
                _save_db(db)
                return t
    return None


def delete_trade(trade_id: str):
    with _LOCK:
        db = _load_db()
        db["trades"] = [t for t in db["trades"] if t["id"] != trade_id]
        _save_db(db)
