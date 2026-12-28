import time
import requests
import pandas as pd
import yfinance as yf
import pytz
from datetime import datetime
from config import XM_SERVER_TZ, USER_LOCAL_TZ, XM_ACCOUNTS, DEFAULT_ACCOUNT_TYPE

_OHLC_CACHE = {}


def get_xm_session_info():
    """XM server vaqti va hozirgi savdo sessiyasini aniqlash"""
    xm_tz = pytz.timezone(XM_SERVER_TZ)
    uz_tz = pytz.timezone(USER_LOCAL_TZ)

    now_xm = datetime.now(xm_tz)
    now_uz = datetime.now(uz_tz)

    weekday = now_xm.weekday()  # 0=Mon .. 5=Sat, 6=Sun
    hour = now_xm.hour
    minute = now_xm.minute
    xm_minutes = hour * 60 + minute

    # Dam olish kunlari (Juma 23:55 dan Dushanba 01:00 gacha XM vaqti)
    if weekday == 5 or (weekday == 6 and hour < 23) or (weekday == 4 and xm_minutes >= 23 * 60 + 55):
        return {
            "session": "Bozor Yopiq (Dam olish)",
            "quality": "CLOSED",
            "is_tradable": False,
            "is_rollover": False,
            "xm_time": now_xm.strftime("%H:%M"),
            "uz_time": now_uz.strftime("%H:%M"),
        }

    # XM Rollover (spred keskin kengayadigan soat: 23:50 - 01:05 XM vaqti)
    if xm_minutes >= 23 * 60 + 50 or xm_minutes <= 65:
        return {
            "session": "XM Rollover (Katta spred)",
            "quality": "ROLLOVER",
            "is_tradable": False,
            "is_rollover": True,
            "xm_time": now_xm.strftime("%H:%M"),
            "uz_time": now_uz.strftime("%H:%M"),
        }

    # Toshkent vaqti bilan sessiyalar
    uz_h = now_uz.hour + now_uz.minute / 60.0
    if 17.0 <= uz_h < 22.0:
        session, quality = "London + NY Overlap (Eng kuchli)", "PRIME"
    elif 12.0 <= uz_h < 17.0:
        session, quality = "London Sessiyasi", "GOOD"
    elif 22.0 <= uz_h <= 23.9:
        session, quality = "Nyu-York Sessiyasi", "NORMAL"
    else:
        session, quality = "Osiyo Sessiyasi (Past harakat)", "LOW"

    return {
        "session": session,
        "quality": quality,
        "is_tradable": True,
        "is_rollover": False,
        "xm_time": now_xm.strftime("%H:%M"),
        "uz_time": now_uz.strftime("%H:%M"),
    }


def get_spot_price(price_offset=0.0):
    """Faqat Spot XAU/USD narxini olish (XM Spot CFD bilan mos)"""
    # 1. Asosiy tezkor Spot API
    try:
        resp = requests.get("https://api.gold-api.com/price/XAU", timeout=4)
        if resp.status_code == 200:
            data = resp.json()
            if "price" in data and float(data["price"]) > 100:
                return round(float(data["price"]) + price_offset, 2), "SPOT LIVE"
    except Exception:
        pass

    # 2. Zaxira: Yahoo Spot XAUUSD=X
    try:
        hist = yf.Ticker("XAUUSD=X").history(period="2d", interval="1m")
        if hist is not None and not hist.empty:
            val = float(hist["Close"].iloc[-1])
            if val > 100:
                return round(val + price_offset, 2), "YAHOO SPOT"
    except Exception:
        pass

    # 3. Oxirgi zaxira: GC=F
    try:
        hist = yf.Ticker("GC=F").history(period="2d", interval="1m")
        if hist is not None and not hist.empty:
            val = float(hist["Close"].iloc[-1])
            return round(val + price_offset, 2), "YAHOO GC=F"
    except Exception:
        pass

    return None, "OFFLINE"


def _download_yf(symbol, interval, period):
    df = yf.Ticker(symbol).history(period=period, interval=interval)
    if df is None or df.empty:
        return None
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df = df[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Open", "High", "Low", "Close"])
    if df.index.tz is None:
        df.index = df.index.tz_localize("UTC")
    df.index = df.index.tz_convert(XM_SERVER_TZ)
    return df


def fetch_xm_candles(interval="1h", period="60d", live_spot=None, price_offset=0.0):
    """
    XM server vaqti (Europe/Nicosia) bo'yicha shamlar.
    GC=F shamlari live spot narxiga (basis) moslashtiriladi,
    shunda hajm (Volume) ham saqlanadi, narx ham XM Spot bilan bir xil chiqadi.
    """
    cache_key = f"{interval}_{period}"
    now = time.time()
    cached = _OHLC_CACHE.get(cache_key)
    if cached and (now - cached["ts"] < 25):
        df = cached["df"].copy()
    else:
        df = None
        for sym in ["GC=F", "XAUUSD=X"]:
            try:
                tmp = _download_yf(sym, interval, period)
                if tmp is not None and len(tmp) >= 40:
                    df = tmp
                    break
            except Exception:
                continue
        if df is None:
            return None
        _OHLC_CACHE[cache_key] = {"ts": now, "df": df.copy()}

    # Spot narxiga tekislash (Fyuchers va Spot orasidagi farqni olib tashlash)
    if live_spot is not None and len(df) > 0:
        last_close = float(df["Close"].iloc[-1])
        basis = (live_spot - last_close) + price_offset
        if abs(basis) < 120:  # Xavfsizlik chegarasi
            for col in ["Open", "High", "Low", "Close"]:
                df[col] = df[col] + basis

    return df


def get_all_timeframes(price_offset=0.0, account_type=DEFAULT_ACCOUNT_TYPE):
    """XM Micro/Standard uchun barcha taymfreymlar va joriy kotirovkani yig'ish"""
    spot, source = get_spot_price(price_offset=price_offset)
    acc = XM_ACCOUNTS.get(account_type, XM_ACCOUNTS[DEFAULT_ACCOUNT_TYPE])
    spread = acc["default_spread"]

    df_15m = fetch_xm_candles("15m", "14d", live_spot=spot, price_offset=0.0)
    df_1h = fetch_xm_candles("1h", "60d", live_spot=spot, price_offset=0.0)

    if spot is None and df_1h is not None:
        spot = round(float(df_1h["Close"].iloc[-1]), 2)
        source = "CANDLE FALLBACK"
    elif spot is None:
        spot = 0.0

    df_4h = None
    df_1d = None
    if df_1h is not None and not df_1h.empty:
        # XM server vaqtida 4H va 1D shamlarni aniq yopish
        df_4h = df_1h.resample("4h", origin="start_day").agg({
            "Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"
        }).dropna()

        df_1d = df_1h.resample("1D", origin="start_day").agg({
            "Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"
        }).dropna()

    # Agar 1D juda kam bo'lsa (SMA200 uchun), 1y kunlik ma'lumot olamiz
    df_1d_long = fetch_xm_candles("1d", "1y", live_spot=spot, price_offset=0.0)
    if df_1d_long is not None and len(df_1d_long) > (len(df_1d) if df_1d is not None else 0):
        df_1d = df_1d_long

    session_info = get_xm_session_info()

    return {
        "spot": round(spot, 2),
        "bid": round(spot - spread / 2, 2),
        "ask": round(spot + spread / 2, 2),
        "spread": spread,
        "source": source,
        "session": session_info,
        "tf": {
            "15m": df_15m,
            "1h": df_1h,
            "4h": df_4h,
            "1d": df_1d,
        }
    }
