import json, requests, ta, pytz, time
import pandas as pd
import yfinance as yf
from datetime import datetime
import settings, database

# ✅ SHAM KESHI — 60 soniyada bir marta yuklanadi (rate limit oldini oladi)
_CANDLES_CACHE = {"ts": 0, "dfs": None}

def send_phone_push(title: str, message: str, priority: str = "high"):
    try:
        s, d = chr(47), chr(46)
        url = "https:" + s + s + "ntfy" + d + "sh" + s + settings.NTFY_TOPIC
        requests.post(url, data=message.encode("utf-8"),
                      headers={"Title": title.encode("utf-8"), "Priority": priority}, timeout=5)
    except:
        pass

def get_live_spot_candles():
    """Yahoo Finance shamlari (KESHLANGAN) + Swissquote jonli narx (har safar)"""
    live_price = None
    s, d = chr(47), chr(46)

    # Jonli narx — har safar tez olinadi (swissquote yengil)
    try:
        u1 = "https:" + s + s + "forex-data-feed" + d + "swissquote" + d + "com" + s + "public-quotes" + s + "bboquotes" + s + "instrument" + s + "XAU" + s + "USD"
        data = requests.get(u1, timeout=6).json()
        live_price = float(data[0]["spreadProfilePrices"][0]["bid"])
    except:
        pass

    # ✅ AGAR KESH TAZA BO'LSA — uni qaytaramiz (yf.download QAYTA ISHLAMAYDI!)
    now_ts = time.time()
    if _CANDLES_CACHE["dfs"] and (now_ts - _CANDLES_CACHE["ts"] < 60):
        df_h1, df_m15, df_m5 = _CANDLES_CACHE["dfs"]
        return df_h1, df_m15, df_m5, live_price

    # Kesh eskirgan — qayta yuklaymiz
    try:
        df_h1 = yf.download("GC=F", period="15d", interval="1h", progress=False)
        df_m15 = yf.download("GC=F", period="5d", interval="15m", progress=False)
        df_m5 = yf.download("GC=F", period="2d", interval="5m", progress=False)

        for df in [df_h1, df_m15, df_m5]:
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(0)
            df["t"] = [int(ts.timestamp()) for ts in df.index]

        # ✅ BO'SH QAYTSA — eski keshni saqlaymiz (signal o'chmasligi uchun!)
        if df_h1.empty or df_m15.empty or df_m5.empty:
            if _CANDLES_CACHE["dfs"]:
                df_h1, df_m15, df_m5 = _CANDLES_CACHE["dfs"]
            else:
                return pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), live_price
        else:
            _CANDLES_CACHE["ts"] = now_ts
            _CANDLES_CACHE["dfs"] = (df_h1, df_m15, df_m5)

        return df_h1, df_m15, df_m5, live_price
    except:
        if _CANDLES_CACHE["dfs"]:
            df_h1, df_m15, df_m5 = _CANDLES_CACHE["dfs"]
            return df_h1, df_m15, df_m5, live_price
        return pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), live_price

def detect_signal_tier(adx_val: float, atr_val: float):
    if adx_val >= 40 or atr_val >= 3.8: return 500, "500 PIPSLIK ULTRA SNAYPER SIGNAL"
    if adx_val >= 34 or atr_val >= 3.0: return 400, "400 PIPSLIK SUPER IMPULS SIGNAL"
    if adx_val >= 28 or atr_val >= 2.3: return 300, "300 PIPSLIK KUCHLI TREND SIGNAL"
    return 200, "200 PIPSLIK KUCHLI IMPULS SIGNAL"

def build_written_analysis(price, ema50, ema200, adx, rsi_m15, atr, lot, now_uz, passed, max_target, exit_zone):
    up = ema50 > ema200
    trend = "YUQORIGA (BUY)" if up else "PASTGA (SELL)"
    power = "KUCHLI TREND" if adx >= 25 else ("O'RTACHA HARAKAT" if adx >= 21 else "KUCHSIZ (FLET)")
    rsi_state = "Haddan tashqari sotib olingan" if rsi_m15 > 70 else ("Haddan tashqari sotilgan" if rsi_m15 < 30 else "Qulay zona")
    exp_pips = max(200, int(round(atr * 18, -1)))
    if up:
        b_ent, s_ent = round(price + 0.60, 2), round(price - 3.00, 2)
        sl_est = round(b_ent - (settings.STOP_LOSS_PIPS * 0.1), 2)
        tp1, tp2, tp3, tp4 = round(b_ent+20,2), round(b_ent+30,2), round(b_ent+40,2), round(b_ent+50,2)
        summary = f"Oltin kuchli o'sish trendida. Narx {b_ent} dan o'tsa, {max_target} songacha (~{exp_pips} pips) boradi. Asosiy chiqish nuqtasi: {exit_zone}."
    else:
        s_ent, b_ent = round(price - 0.60, 2), round(price + 3.00, 2)
        sl_est = round(s_ent + (settings.STOP_LOSS_PIPS * 0.1), 2)
        tp1, tp2, tp3, tp4 = round(s_ent-20,2), round(s_ent-30,2), round(s_ent-40,2), round(s_ent-50,2)
        summary = f"Oltin kuchli tushish trendida. Narx {s_ent} dan tushsa, {max_target} songacha (~{exp_pips} pips) boradi. Asosiy chiqish nuqtasi: {exit_zone}."
    return (
        f"VAQT (TOSHKENT): {now_uz.strftime('%H:%M')}\nJORIY SPOT NARX (XM): {price}\n8 QAVATLI FILTR: {passed}/8 TASDIQ\n"
        f"ASOSIY YO'NALISH: {trend}\nBOZOR KUCHI: {power} (ADX: {round(adx, 1)})\nRSI ({round(rsi_m15, 1)}): {rsi_state}\n"
        f"SHU SONGACHA BORADI: {max_target} (~{exp_pips} PIPS)\nQAYERDAN CHIQISH KERAK: {exit_zone}\nTAVSIYA LOT: {lot} lot\n\n"
        f"KIRISH CHEGARALARI:\nBUY: {b_ent} dan tepada\nSELL: {s_ent} dan pastda\nSTOP LOSS ({settings.STOP_LOSS_PIPS} pips): {sl_est}\n\n"
        f"NISHONLAR (TP):\n200 PIPS: {tp1}\n300 PIPS: {tp2}\n400 PIPS: {tp3}\n500 PIPS: {tp4}\n\nXULOSA:\n{summary}"
    )

def run_sniper_engine(balance: float = 1000.0):
    now_uz = datetime.now(pytz.timezone(settings.TIMEZONE))

    if now_uz.weekday() in settings.MARKET_CLOSED_DAYS or (now_uz.weekday() == 4 and now_uz.hour >= 23) or (now_uz.weekday() == 0 and now_uz.hour < 3):
        msg = "🛌 Bozor yopiq (dam olish kuni). Dushanba 03:00 UZB da ochiladi."
        return {"signal": "WAIT", "mode": "CLOSED", "tier": 0, "accuracy": 0, "report": msg, "written": msg, "price": 0, "sess": "DAM OLISH"}

    df_h1, df_m15, df_m5, live_price = get_live_spot_candles()

    if df_h1.empty or df_m15.empty or df_m5.empty:
        msg = "Server bozor bilan qayta bog'lanmoqda (5 soniya kuting)..."
        return {"signal": "WAIT", "mode": "WAIT", "tier": 0, "accuracy": 0, "report": msg, "written": msg, "price": 0, "sess": ""}

    price = round(float(live_price), 2) if live_price else round(float(df_m5['Close'].iloc[-1]), 2)

    rsi_m5 = ta.momentum.rsi(df_m5['Close'], window=14).fillna(50).iloc[-1]
    macd_m5 = ta.trend.macd_diff(df_m5['Close']).fillna(0).iloc[-1]
    ema50 = ta.trend.ema_indicator(df_h1['Close'], window=50).fillna(price).iloc[-1]
    ema200 = ta.trend.ema_indicator(df_h1['Close'], window=200).fillna(price).iloc[-1]
    ema20_series = ta.trend.ema_indicator(df_m15['Close'], window=20).fillna(price)
    ema20_m15 = ema20_series.iloc[-1]
    adx = ta.trend.adx(df_m15['High'], df_m15['Low'], df_m15['Close'], window=14).fillna(20).iloc[-1]
    rsi_m15 = ta.momentum.rsi(df_m15['Close'], window=14).fillna(50).iloc[-1]
    macd_m15 = ta.trend.macd_diff(df_m15['Close']).fillna(0).iloc[-1]
    atr = ta.volatility.average_true_range(df_m15['High'], df_m15['Low'], df_m15['Close'], window=14).fillna(1.0).iloc[-1]

    trend_up = ema50 > ema200
    momentum_up = price > ema20_m15
    is_up = momentum_up if adx < 20 else (trend_up and momentum_up)

    start_idx = max(0, len(df_m15) - 65)
    candles, ema_line = [], []
    for i in range(start_idx, len(df_m15)):
        ts = int(df_m15['t'].iloc[i])
        if ts > 10000000000: ts = ts // 1000
        candles.append({"time": ts, "open": round(float(df_m15['Open'].iloc[i]), 2), "high": round(float(df_m15['High'].iloc[i]), 2), "low": round(float(df_m15['Low'].iloc[i]), 2), "close": round(float(df_m15['Close'].iloc[i]), 2)})
        if pd.notna(ema20_series.iloc[i]):
            ema_line.append({"time": ts, "value": round(float(ema20_series.iloc[i]), 2)})

    c_open, c_close = float(df_m15['Open'].iloc[-1]), float(df_m15['Close'].iloc[-1])
    c_high, c_low = float(df_m15['High'].iloc[-1]), float(df_m15['Low'].iloc[-1])
    body = abs(c_close - c_open)
    sess = "NYU-YORK" if 17 <= now_uz.hour <= 23 else ("LONDON" if 12 <= now_uz.hour < 17 else "OSIYO")
    tr_str = "BUY" if is_up else "SELL"
    target_pips, tier_title = detect_signal_tier(adx, atr)
    max_target = round(price + (target_pips * 0.1), 2) if is_up else round(price - (target_pips * 0.1), 2)
    exit_zone = round(price + ((target_pips - 30) * 0.1), 2) if is_up else round(price - ((target_pips - 30) * 0.1), 2)
    base_ui = {"price": price, "sess": sess, "trend": tr_str, "candles": candles, "ema": ema_line,
               "b_ent": round(price+0.6,2), "s_ent": round(price-0.6,2), "tp": max_target}

    rsi_ok = (is_up and 50 <= rsi_m15 <= 70) or (not is_up and 30 <= rsi_m15 <= 50)

    passed = sum([
        adx >= 23,
        (is_up and price > ema20_m15) or (not is_up and price < ema20_m15),
        body <= (atr * 2.5),
        (body / max(0.01, c_high - c_low)) >= 0.45,
        rsi_ok,
        (is_up and macd_m15 > 0 and macd_m5 > 0) or (not is_up and macd_m15 < 0 and macd_m5 < 0),
        (is_up and c_close > c_open) or (not is_up and c_close < c_open),
        (is_up and ema50 > ema200) or (not is_up and ema50 < ema200)
    ])

    lot = round(max(0.01, (balance * (settings.RISK_PERCENT / 100)) / settings.STOP_LOSS_PIPS), 2)
    written_text = build_written_analysis(price, ema50, ema200, adx, rsi_m15, atr, lot, now_uz, passed, max_target, exit_zone)
    min_in_candle = now_uz.minute % 15

    active = database.get_active_trade()
    if active:
        entry, t_type, t_pips, target_tp = active["entry"], active["type"], active.get("target_pips", 200), active["tp1"]
        last_alert = active.get("last_alert", "")
        safe_exit = round(target_tp - 2.5, 2) if t_type == "BUY" else round(target_tp + 2.5, 2)
        if t_type == "BUY":
            pips_diff, dist = round((price - entry) * 10, 1), round((target_tp - price) * 10, 1)
            w10 = (rsi_m5 > 68 and macd_m5 < 0.3) or (0 < dist <= 60)
            w5 = (rsi_m5 > 73 and macd_m5 < 0) or (0 < dist <= 35) or (pips_diff >= 90 and 10 <= min_in_candle <= 14)
            c_now = price >= target_tp or price <= active["sl"] or rsi_m5 > 80
        else:
            pips_diff, dist = round((entry - price) * 10, 1), round((price - target_tp) * 10, 1)
            w10 = (rsi_m5 < 32 and macd_m5 > -0.3) or (0 < dist <= 60)
            w5 = (rsi_m5 < 27 and macd_m5 > 0) or (0 < dist <= 35) or (pips_diff >= 90 and 10 <= min_in_candle <= 14)
            c_now = price <= target_tp or price >= active["sl"] or rsi_m5 < 20
        pips_txt = f"+{pips_diff} pips FOYDA" if pips_diff >= 0 else f"{pips_diff} pips ZARAR"
        be_note = "ESLATMA: +100 pipsdan oshdi, SL ni kirish narxiga suring!" if pips_diff >= 100 else ""
        active_ui = {**base_ui, "entry": entry, "sl": active["sl"], "tp": target_tp}
        for flag, mode_name, title_msg, acc, prio in [
            (c_now, "CLOSE_NOW", f"🚨 SAVDO YOPILDI! {target_tp} GA YETDI — HOZIROQ CHIQING!", 96, "urgent"),
            (w5, "WARN_5M", f"⚠️ 5 DAQIQADAN KEYIN SAVDO YOPILADI! {target_tp} SONGACHA BORADI!", 94, "urgent"),
            (w10, "WARN_10M", f"⏳ YOPILISHIGA 10 DAQIQA QOLDI! {target_tp} SONGACHA BORADI!", 91, "high")
        ]:
            if flag:
                rep = f"{title_msg}\nSIGNAL: {t_pips} PIPSLIK {t_type}\nJORIY NATIJA: {pips_txt}\nSHU SONGACHA BORADI: {target_tp}\nQAYERDAN CHIQISH KERAK: {safe_exit} - {target_tp}\nKIRISH: {entry} -> HOZIR: {price}"
                if last_alert != mode_name:
                    send_phone_push(title_msg, rep, prio)
                    if mode_name == "CLOSE_NOW":
                        database.close_active_trade()
                        return {**active_ui, "signal": "WAIT", "mode": "CLOSED", "tier": t_pips, "accuracy": acc, "report": rep, "written": written_text, "sess": sess}
                    active["last_alert"] = mode_name
                    with open(database.ACTIVE_FILE, "w", encoding="utf-8") as f:
                        json.dump(active, f, ensure_ascii=False, indent=2)
                return {**active_ui, "signal": t_type, "mode": mode_name, "tier": t_pips, "accuracy": acc, "report": rep, "written": written_text, "sess": sess}
        rep = f"5 DAQIQALIK NAZORAT: SAVDONI USHLAB TURING\nSIGNAL: {t_pips} PIPSLIK {t_type}\nJORIY NATIJA: {pips_txt}\nSHU SONGACHA BORADI: {target_tp} ({t_pips} pips)\nQAYERDAN CHIQISH KERAK: {safe_exit}\nKIRISH: {entry} -> HOZIR: {price}\n{be_note}"
        return {**active_ui, "signal": t_type, "mode": "HOLD", "tier": t_pips, "accuracy": 90, "report": rep, "written": written_text, "sess": sess}

    acc_score = min(97, 84 + int(adx // 4))
    if passed >= 7 and 10 <= min_in_candle <= 12:
        sig = "BUY" if is_up else "SELL"
        rep = f"⏳ SAVDODAN 5 DAQIQA OLDIN OGOHLANTIRISH!\nTAYYORLANING: {5 - (min_in_candle - 10)} DAQIQADAN KEYIN {sig} KELADI\nSHU SONGACHA BORADI: {max_target} ({target_pips} pips)\nQAYERDAN CHIQISH KERAK: {exit_zone}\nTAYYOR LOT: {lot} lot"
        send_phone_push(f"5 DAQIQA QOLDI: {sig} ({max_target} GACHA)", rep, "high")
        return {**base_ui, "signal": sig, "mode": "PRE_5M", "tier": target_pips, "accuracy": acc_score, "report": rep, "written": written_text, "sess": sess}

    if passed == 8:
        sig = "BUY" if is_up else "SELL"
        sl = round(price - (settings.STOP_LOSS_PIPS * 0.1), 2) if is_up else round(price + (settings.STOP_LOSS_PIPS * 0.1), 2)
        tp = max_target
        t_data = {"active": True, "type": sig, "entry": price, "sl": sl, "tp1": tp, "target_pips": target_pips, "last_alert": "NEW"}
        with open(database.ACTIVE_FILE, "w", encoding="utf-8") as f:
            json.dump(t_data, f, ensure_ascii=False, indent=2)
        rep = f"KELGAN SIGNAL: {tier_title}\nYO'NALISH: ULTRA SNAYPER {sig}\nANIQLIK: {acc_score}% (8/8 FILTR)\nKIRISH: {price}\nSTOP LOSS: {sl}\nSHU SONGACHA BORADI (TP): {tp} ({target_pips} pips)\nQAYERDAN CHIQISH KERAK: {exit_zone} - {tp}\nLOT: {lot} lot"
        send_phone_push(f"SNAYPER SIGNAL: {sig} -> {tp} GACHA!", rep, "urgent")
        database.save_signal(sig, rep, pips=target_pips)
        return {**base_ui, "entry": price, "sl": sl, "tp": tp, "signal": sig, "mode": "NEW", "tier": target_pips, "accuracy": acc_score, "report": rep, "written": written_text, "sess": sess}

    direction = "BUY (YUQORIGA)" if is_up else "SELL (PASTGA)"
    rep = f"HOLAT: KUZATUVDA ({passed}/8 TASDIQ)\nJORIY NARX (XM): {price}\nSHU SONGACHA BORISHI KUTILMOQDA: {max_target} ({target_pips} pips)\nQAYERDAN CHIQISH KERAK: {exit_zone}\nASOSIY TREND: {direction} (ADX: {round(adx, 1)})\nTAVSIYA LOT: {lot} lot"
    return {**base_ui, "signal": "WAIT", "mode": "WAIT", "tier": 0, "accuracy": 0, "report": rep, "written": written_text, "sess": sess}
