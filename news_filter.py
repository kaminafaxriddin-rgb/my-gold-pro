import time
import requests
import pytz
from datetime import datetime, timezone
from config import USER_LOCAL_TZ

_NEWS_CACHE = {"ts": 0.0, "events": []}
FF_CALENDAR_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"


def _fetch_weekly_news():
    """ForexFactory haftalik kalendarini soatiga ko'pi bilan 1 marta yuklash (rate-limit himoyasi)"""
    now = time.time()
    if _NEWS_CACHE["events"] and (now - _NEWS_CACHE["ts"] < 3600):
        return _NEWS_CACHE["events"]

    # Agar avval muvaffaqiyatsiz bo'lsa ham 10 daqiqa qayta urinib spam qilmaymiz
    if (now - _NEWS_CACHE["ts"]) < 600 and _NEWS_CACHE["ts"] > 0:
        return _NEWS_CACHE["events"]

    try:
        resp = requests.get(
            FF_CALENDAR_URL,
            headers={"User-Agent": "GoldSignalPro/1.0"},
            timeout=5
        )
        if resp.status_code == 200 and resp.headers.get("Content-Type", "").startswith("application/json"):
            raw = resp.json()
            usd_high = [
                e for e in raw
                if e.get("country") == "USD" and e.get("impact") == "High" and e.get("date")
            ]
            _NEWS_CACHE["events"] = usd_high
            _NEWS_CACHE["ts"] = now
        else:
            _NEWS_CACHE["ts"] = now
    except Exception:
        _NEWS_CACHE["ts"] = now

    return _NEWS_CACHE["events"]


def check_usd_news_guard(window_minutes: int = 30) -> dict:
    """
    Hozirgi vaqtdan ±30 daqiqa ichida kuchli (Red Folder) USD yangiligi bor-yo'qligini tekshirish.
    """
    events = _fetch_weekly_news()
    now_utc = datetime.now(timezone.utc)
    uz_tz = pytz.timezone(USER_LOCAL_TZ)

    active_danger = None
    upcoming = []

    for ev in events:
        try:
            date_str = ev["date"].replace("Z", "+00:00")
            ev_dt = datetime.fromisoformat(date_str).astimezone(timezone.utc)
        except Exception:
            continue

        diff_min = (ev_dt - now_utc).total_seconds() / 60.0
        ev_uz_time = ev_dt.astimezone(uz_tz).strftime("%d-%b %H:%M")

        if -window_minutes <= diff_min <= window_minutes:
            active_danger = {
                "title": ev.get("title", "USD High Impact News"),
                "minutes_left": int(round(diff_min)),
                "time_uz": ev_uz_time,
            }

        if diff_min >= -15:
            upcoming.append({
                "title": ev.get("title", "USD News"),
                "time_uz": ev_uz_time,
                "forecast": ev.get("forecast", ""),
                "previous": ev.get("previous", ""),
                "in_minutes": int(round(diff_min)),
            })

    upcoming.sort(key=lambda x: x["in_minutes"])

    if active_danger:
        mins = active_danger["minutes_left"]
        if mins >= 0:
            msg = f"XAVFLI YANGILIK: {active_danger['title']} ({mins} daqiqa qoldi)"
        else:
            msg = f"YANGILIK TA'SIRI: {active_danger['title']} ({abs(mins)} daq oldin chiqdi)"
        return {
            "is_danger": True,
            "reason": msg,
            "active_event": active_danger,
            "upcoming": upcoming[:3],
        }

    return {
        "is_danger": False,
        "reason": "Kuchli USD yangiligi yo'q",
        "active_event": None,
        "upcoming": upcoming[:3],
    }
