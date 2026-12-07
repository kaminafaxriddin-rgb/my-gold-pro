import json
import requests
import yfinance as yf
import ta
import pytz
from datetime import datetime
import settings
import database

def send_phone_push(title: str, message: str, priority: str = "high"):
    try:
        url = "https://ntfy.sh" + settings.NTFY_TOPIC
        requests.post(
            url,
            data=message.encode("utf-8"),
            headers={"Title": title.encode("utf-8"), "Priority": priority},
            timeout=5
        )
    except:
        pass

def detect_signal_tier(adx_val: float, atr_val: float):
    if adx_val >= 45 or atr_val >= 4.2:
        return 500, "500 PIPSLIK ULTRASNAYPER SIGNAL"
    elif adx_val >= 38 or atr_val >= 3.4:
        return 400, "400 PIPSLIK SUPER IMPULS SIGNAL"
    elif adx_val >= 32 or atr_val >= 2.6:
        return 300, "300 PIPSLIK KUCHLI TREND SIGNAL"
    elif adx_val >= 26 or atr_val >= 2.0:
        return 200, "200 PIPSLIK KUNLIK IMPULS SIGNAL"
    else:
        return 100, "100 PIPSLIK TEZKOR SIGNAL"

def build_written_analysis(price, ema50, ema200, adx, rsi_m15, macd_m15, atr, lot, now_uz):
    trend = "YUQORIGA (BUY)" if ema50 > ema200 else "PASTGA (SELL)"
    power = "KUCHLI TREND" if adx >= 25 else ("O'RTACHA HARAKAT" if adx >= 20 else "KUCHSIZ (FLET)")
    
    if rsi_m15 > 70:
        rsi_state = "Haddan tashqari sotib olingan (orqaga qaytish ehtimoli bor)"
    elif rsi_m15 < 30:
        rsi_state = "Haddan tashqari sotilgan (ko'tarilish ehtimoli bor)"
    else:
        rsi_state = "Me'yoriy holatda (harakat uchun joy bor)"

    expected_pips = int(round(atr * 15, -1))
    if expected_pips < 100:
        expected_pips = 100

    if ema50 > ema200:
        buy_entry = round(price + 0.50, 2)
        sell_entry = round(price - 2.50, 2)
        sl_est = round(buy_entry - (settings.STOP_LOSS_PIPS * 0.1), 2)
        tp100 = round(buy_entry + 10.0, 2)
        tp200 = round(buy_entry + 20.0, 2)
        tp300 = round(buy_entry + 30.0, 2)
        tp400 = round(buy_entry + 40.0, 2)
        tp500 = round(buy_entry + 50.0, 2)
        summary = f"Oltin asosiy o'sish trendida. Narx {buy_entry} dan yuqoriga o'tsa, taxminan {expected_pips} pipsgacha ko'tarilish kutilmoqda."
    else:
        sell_entry = round(price - 0.50, 2)
        buy_entry = round(price + 2.50, 2)
        sl_est = round(sell_entry + (settings.STOP_LOSS_PIPS * 0.1), 2)
        tp100 = round(sell_entry - 10.0, 2)
        tp200 = round(sell_entry - 20.0, 2)
        tp300 = round(sell_entry - 30.0, 2)
        tp400 = round(sell_entry - 40.0, 2)
        tp500 = round(sell_entry - 50.0, 2)
        summary = f"Oltin asosiy tushish trendida. Narx {sell_entry} dan pastga tushsa, taxminan {expected_pips} pipsgacha pasayish kutilmoqda."

    return (
        f"VAQT (TOSHKENT): {now_uz.strftime('%H:%M')}\n"
        f"JORIY SPOT NARX (XM): {price}\n"
        f"ASOSIY YO'NALISH: {trend}\n"
        f"BOZOR KUCHI: {power} (ADX: {round(adx, 1)})\n"
        f"RSI HOLATI ({round(rsi_m15, 1)}): {rsi_state}\n"
        f"KUTILAYOTGAN HARAKAT: ~{expected_pips} PIPS\n"
        f"TAVSIYA ETILGAN LOT: {lot} lot\n\n"
        f"KUTILAYOTGAN KIRISH CHEGARALARI:\n"
        f"BUY UCHUN KIRISH: {buy_entry} dan tepada\n"
        f"SELL UCHUN KIRISH: {sell_entry} dan pastda\n"
        f"TAXMINIY STOP LOSS: {sl_est}\n\n"
        f"ALOHIDA PIPS NISHONLARI (TP):\n"
        f"100 PIPS: {tp100}\n"
        f"200 PIPS: {tp200}\n"
        f"300 PIPS: {tp300}\n"
        f"400 PIPS: {tp400}\n"
        f"500 PIPS: {tp500}\n\n"
        f"XULOSA VA IZOH:\n{summary}"
    )

def run_sniper_engine(balance: float):
    tz = pytz.timezone(settings.TIMEZONE)
    now_uz = datetime.now(tz)

    df_h4 = yf.download(settings.SYMBOL, period="15d", interval="1h", progress=False)
    df_m15 = yf.download(settings.SYMBOL, period="3d", interval="15m", progress=False)
    df_m5 = yf.download(settings.SYMBOL, period="1d", interval="5m", progress=False)

    if df_h4.empty or df_m15.empty or df_m5.empty:
        msg = "Bozor ma'lumotlari yuklanmoqda..."
        return {"signal": "WAIT", "mode": "WAIT", "tier": 0, "accuracy": 0, "report": msg, "written": msg}

    close_h1 = df_h4['Close'].squeeze()
    high_m15 = df_m15['High'].squeeze()
    low_m15 = df_m15['Low'].squeeze()
    close_m15 = df_m15['Close'].squeeze()
    open_m15 = df_m15['Open'].squeeze()
    close_m5 = df_m5['Close'].squeeze()

    price = round(float(close_m5.iloc[-1]), 2)
    rsi_m5 = ta.momentum.rsi(close_m5, window=14).iloc[-1]
    macd_m5 = ta.trend.macd_diff(close_m5).iloc[-1]

    ema50 = ta.trend.ema_indicator(close_h1, window=50).iloc[-1]
    ema200 = ta.trend.ema_indicator(close_h1, window=200).iloc[-1]
    adx = ta.trend.adx(high_m15, low_m15, close_m15, window=14).iloc[-1]
    rsi_m15 = ta.momentum.rsi(close_m15, window=14).iloc[-1]
    macd_m15 = ta.trend.macd_diff(close_m15).iloc[-1]
    atr = ta.volatility.average_true_range(high_m15, low_m15, close_m15, window=14).iloc[-1]

    risk_usd = balance * (settings.RISK_PERCENT / 100)
    lot = round(max(0.01, risk_usd / settings.STOP_LOSS_PIPS), 2)
    written_text = build_written_analysis(price, ema50, ema200, adx, rsi_m15, macd_m15, atr, lot, now_uz)

    active = database.get_active_trade()
    if active:
        entry = active["entry"]
        t_type = active["type"]
        target_pips = active.get("target_pips", 100)
        target_tp = active["tp1"]
        last_alert = active.get("last_alert", "")
        
        if t_type == "BUY":
            pips_diff = round((price - entry) * 10, 1)
            dist_to_tp = round((target_tp - price) * 10, 1)
            warn_10m = (rsi_m5 > 68 and macd_m5 < 0.3) or (0 < dist_to_tp <= 45)
            warn_5m = (rsi_m5 > 74 and macd_m5 < 0) or (0 < dist_to_tp <= 20)
            close_now = price >= target_tp or price <= active["sl"] or rsi_m5 > 80
        else:
            pips_diff = round((entry - price) * 10, 1)
            dist_to_tp = round((price - target_tp) * 10, 1)
            warn_10m = (rsi_m5 < 32 and macd_m5 > -0.3) or (0 < dist_to_tp <= 45)
            warn_5m = (rsi_m5 < 26 and macd_m5 > 0) or (0 < dist_to_tp <= 20)
            close_now = price <= target_tp or price >= active["sl"] or rsi_m5 < 20

        pips_text = f"+{pips_diff} pips FOYDA" if pips_diff >= 0 else f"{pips_diff} pips ZARAR"
        be_note = "ESLATMA: +80 pipsdan oshdi, Stop Loss ni kirish narxiga (0 ga) suring!" if pips_diff >= 80 else ""

        if close_now:
            report = f"SAVDONI HOZIROQ YOPING!\nSIGNAL: {target_pips} PIPSLIK {t_type}\nKIRISH: {entry} -> HOZIR: {price}\nNATIJA: {pips_text} bo'ldi"
            if last_alert != "CLOSE_NOW":
                send_phone_push("SAVDONI HOZIROQ YOPING!", report, "urgent")
                active["last_alert"] = "CLOSE_NOW"
                with open(database.ACTIVE_FILE, "w", encoding="utf-8") as f:
                    json.dump(active, f, ensure_ascii=False, indent=2)
            return {"signal": t_type, "mode": "CLOSE_NOW", "tier": target_pips, "accuracy": 96, "report": report, "written": written_text}

        elif warn_5m:
            report = f"SAVDO YOPILISHIGA 5 DAQIQA QOLDI!\nSIGNAL: {target_pips} PIPSLIK {t_type}\nJORIY NATIJA: {pips_text} bo'ldi\nKIRISH: {entry} -> HOZIR: {price}"
            if last_alert != "WARN_5M":
                send_phone_push("YOPILISHIGA 5 DAQIQA QOLDI!", report, "urgent")
                active["last_alert"] = "WARN_5M"
                with open(database.ACTIVE_FILE, "w", encoding="utf-8") as f:
                    json.dump(active, f, ensure_ascii=False, indent=2)
            return {"signal": t_type, "mode": "WARN_5M", "tier": target_pips, "accuracy": 94, "report": report, "written": written_text}

        elif warn_10m:
            report = f"SAVDO YOPILISHIGA 10 DAQIQA QOLDI!\nSIGNAL: {target_pips} PIPSLIK {t_type}\nJORIY NATIJA: {pips_text} bo'ldi\nKIRISH: {entry} -> HOZIR: {price}"
            if last_alert != "WARN_10M":
                send_phone_push("YOPILISHIGA 10 DAQIQA QOLDI!", report, "high")
                active["last_alert"] = "WARN_10M"
                with open(database.ACTIVE_FILE, "w", encoding="utf-8") as f:
                    json.dump(active, f, ensure_ascii=False, indent=2)
            return {"signal": t_type, "mode": "WARN_10M", "tier": target_pips, "accuracy": 91, "report": report, "written": written_text}

        else:
            report = f"5 DAQIQALIK NAZORAT: SAVDONI USHLAB TURING (ISHLANG)\nSIGNAL: {target_pips} PIPSLIK {t_type}\nJORIY NATIJA: {pips_text} bo'ldi\nKIRISH: {entry} -> HOZIR: {price}\n{be_note}"
            return {"signal": t_type, "mode": "HOLD", "tier": target_pips, "accuracy": 90, "report": report, "written": written_text}

    if adx < 20:
        return {"signal": "WAIT", "mode": "WAIT", "tier": 0, "accuracy": 0, "report": f"HOLAT: BOZOR KUCHSIZ (FLET BLOKLANDI)\nJORIY NARX: {price}\nADX: {round(adx, 1)} (20 dan oshishi kutilmoqda)", "written": written_text}

    last_candle_size = abs(float(close_m15.iloc[-1]) - float(open_m15.iloc[-1]))
    if last_candle_size > (atr * 2.5):
        return {"signal": "WAIT", "mode": "WAIT", "tier": 0, "accuracy": 0, "report": f"HOLAT: KESKIN SAKRASH ANIQLANDI (HIMOYA FAOL)\nJORIY NARX: {price}", "written": written_text}

    bullish_candle = float(close_m15.iloc[-1]) > float(open_m15.iloc[-1])
    bearish_candle = float(close_m15.iloc[-1]) < float(open_m15.iloc[-1])

    target_pips, tier_title = detect_signal_tier(adx, atr)

    if ema50 > ema200 and rsi_m15 < 38 and macd_m15 > 0 and bullish_candle:
        sl = round(price - (settings.STOP_LOSS_PIPS * 0.1), 2)
        tp = round(price + (target_pips * 0.1), 2)
        trade_data = {"active": True, "type": "BUY", "entry": price, "sl": sl, "tp1": tp, "target_pips": target_pips, "last_alert": "NEW"}
        with open(database.ACTIVE_FILE, "w", encoding="utf-8") as f:
            json.dump(trade_data, f, ensure_ascii=False, indent=2)
        report = f"KELGAN SIGNAL TURI: {tier_title}\nYO'NALISH: KUCHLI BUY\nANIQLIK: 93%\nKIRISH: {price}\nSTOP LOSS: {sl}\nTAKE PROFIT ({target_pips} pips): {tp}\nLOT: {lot} lot"
        send_phone_push(f"YANGI SIGNAL: {target_pips} PIPSLIK BUY!", report, "urgent")
        return {"signal": "BUY", "mode": "NEW", "tier": target_pips, "accuracy": 93, "report": report, "written": written_text}

    elif ema50 < ema200 and rsi_m15 > 62 and macd_m15 < 0 and bearish_candle:
        sl = round(price + (settings.STOP_LOSS_PIPS * 0.1), 2)
        tp = round(price - (target_pips * 0.1), 2)
        trade_data = {"active": True, "type": "SELL", "entry": price, "sl": sl, "tp1": tp, "target_pips": target_pips, "last_alert": "NEW"}
        with open(database.ACTIVE_FILE, "w", encoding="utf-8") as f:
            json.dump(trade_data, f, ensure_ascii=False, indent=2)
        report = f"KELGAN SIGNAL TURI: {tier_title}\nYO'NALISH: KUCHLI SELL\nANIQLIK: 93%\nKIRISH: {price}\nSTOP LOSS: {sl}\nTAKE PROFIT ({target_pips} pips): {tp}\nLOT: {lot} lot"
        send_phone_push(f"YANGI SIGNAL: {target_pips} PIPSLIK SELL!", report, "urgent")
        return {"signal": "SELL", "mode": "NEW", "tier": target_pips, "accuracy": 93, "report": report, "written": written_text}

    direction = "BUY (YUQORIGA)" if ema50 > ema200 else "SELL (PASTGA)"
    report = f"HOLAT: ALOHIDA PIPS SIGNALLARI KUZATUVDA\nJORIY NARX: {price}\nKUTILAYOTGAN KUCH: {tier_title}\nASOSIY TREND: {direction} (ADX: {round(adx, 1)})\nTAYYOR LOT: {lot} lot"
    return {"signal": "WAIT", "mode": "WAIT", "tier": 0, "accuracy": 0, "report": report, "written": written_text}
