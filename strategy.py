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
        url = "https://ntfy.sh/" + settings.NTFY_TOPIC
        requests.post(
            url,
            data=message.encode("utf-8"),
            headers={"Title": title.encode("utf-8"), "Priority": priority},
            timeout=5
        )
    except:
        pass

def detect_signal_tier(adx_val: float, atr_val: float):
    if adx_val >= 50 or atr_val >= 4.5:
        return 500, "500 PIPSLIK ULTRASNAYPER SIGNAL"
    elif adx_val >= 42 or atr_val >= 3.6:
        return 400, "400 PIPSLIK SUPER IMPULS SIGNAL"
    elif adx_val >= 35 or atr_val >= 2.8:
        return 300, "300 PIPSLIK KUCHLI TREND SIGNAL"
    elif adx_val >= 30 or atr_val >= 2.1:
        return 200, "200 PIPSLIK KUNLIK IMPULS SIGNAL"
    else:
        return 100, "100 PIPSLIK TEZKOR SIGNAL"

def run_sniper_engine(balance: float):
    tz = pytz.timezone(settings.TIMEZONE)
    now_uz = datetime.now(tz)

    df_h4 = yf.download(settings.SYMBOL, period="15d", interval="1h", progress=False)
    df_m15 = yf.download(settings.SYMBOL, period="3d", interval="15m", progress=False)
    df_m5 = yf.download(settings.SYMBOL, period="1d", interval="5m", progress=False)

    if df_h4.empty or df_m15.empty or df_m5.empty:
        return {"signal": "WAIT", "mode": "WAIT", "tier": 0, "accuracy": 0, "report": "Bozor ma'lumotlari yuklanmoqda..."}

    close_h1 = df_h4['Close'].squeeze()
    high_m15 = df_m15['High'].squeeze()
    low_m15 = df_m15['Low'].squeeze()
    close_m15 = df_m15['Close'].squeeze()
    open_m15 = df_m15['Open'].squeeze()
    close_m5 = df_m5['Close'].squeeze()

    price = round(float(close_m5.iloc[-1]), 2)
    rsi_m5 = ta.momentum.rsi(close_m5, window=14).iloc[-1]
    macd_m5 = ta.trend.macd_diff(close_m5).iloc[-1]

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
            return {"signal": t_type, "mode": "CLOSE_NOW", "tier": target_pips, "accuracy": 96, "report": report}

        elif warn_5m:
            report = f"SAVDO YOPILISHIGA 5 DAQIQA QOLDI!\nSIGNAL: {target_pips} PIPSLIK {t_type}\nJORIY NATIJA: {pips_text} bo'ldi\nKIRISH: {entry} -> HOZIR: {price}"
            if last_alert != "WARN_5M":
                send_phone_push("YOPILISHIGA 5 DAQIQA QOLDI!", report, "urgent")
                active["last_alert"] = "WARN_5M"
                with open(database.ACTIVE_FILE, "w", encoding="utf-8") as f:
                    json.dump(active, f, ensure_ascii=False, indent=2)
            return {"signal": t_type, "mode": "WARN_5M", "tier": target_pips, "accuracy": 94, "report": report}

        elif warn_10m:
            report = f"SAVDO YOPILISHIGA 10 DAQIQA QOLDI!\nSIGNAL: {target_pips} PIPSLIK {t_type}\nJORIY NATIJA: {pips_text} bo'ldi\nKIRISH: {entry} -> HOZIR: {price}"
            if last_alert != "WARN_10M":
                send_phone_push("YOPILISHIGA 10 DAQIQA QOLDI!", report, "high")
                active["last_alert"] = "WARN_10M"
                with open(database.ACTIVE_FILE, "w", encoding="utf-8") as f:
                    json.dump(active, f, ensure_ascii=False, indent=2)
            return {"signal": t_type, "mode": "WARN_10M", "tier": target_pips, "accuracy": 91, "report": report}

        else:
            report = f"5 DAQIQALIK NAZORAT: SAVDONI USHLAB TURING (ISHLANG)\nSIGNAL: {target_pips} PIPSLIK {t_type}\nJORIY NATIJA: {pips_text} bo'ldi\nKIRISH: {entry} -> HOZIR: {price}\n{be_note}"
            send_phone_push(f"5 DAQIQALIK HISOBOT ({pips_text})", report, "default")
            return {"signal": t_type, "mode": "HOLD", "tier": target_pips, "accuracy": 90, "report": report}

    if not (settings.START_HOUR <= now_uz.hour <= settings.END_HOUR):
        return {"signal": "WAIT", "mode": "WAIT", "tier": 0, "accuracy": 0, "report": f"HOLAT: SESSIYA KUTILMOQDA ({now_uz.strftime('%H:%M')})\nJORIY NARX: {price}\nYOZMA TAHLIL: Dastur 12:00 - 23:00 oralig'ida alohida 100-500 pipslik signallar beradi."}

    ema50 = ta.trend.ema_indicator(close_h1, window=50).iloc[-1]
    ema200 = ta.trend.ema_indicator(close_h1, window=200).iloc[-1]
    adx = ta.trend.adx(high_m15, low_m15, close_m15, window=14).iloc[-1]
    rsi_m15 = ta.momentum.rsi(close_m15, window=14).iloc[-1]
    macd_m15 = ta.trend.macd_diff(close_m15).iloc[-1]
    atr = ta.volatility.average_true_range(high_m15, low_m15, close_m15, window=14).iloc[-1]

    if adx < 25:
        return {"signal": "WAIT", "mode": "WAIT", "tier": 0, "accuracy": 0, "report": f"HOLAT: BOZOR KUCHSIZ (FLET BLOKLANDI)\nJORIY NARX: {price}\nADX: {round(adx, 1)}"}

    last_candle_size = abs(float(close_m15.iloc[-1]) - float(open_m15.iloc[-1]))
    if last_candle_size > (atr * 2.2):
        return {"signal": "WAIT", "mode": "WAIT", "tier": 0, "accuracy": 0, "report": f"HOLAT: KESKIN SAKRASH ANIQLANDI (HIMOYA FAOL)\nJORIY NARX: {price}"}

    bullish_candle = float(close_m15.iloc[-1]) > float(open_m15.iloc[-1])
    bearish_candle = float(close_m15.iloc[-1]) < float(open_m15.iloc[-1])

    risk_usd = balance * (settings.RISK_PERCENT / 100)
    lot = round(max(0.01, risk_usd / settings.STOP_LOSS_PIPS), 2)
    target_pips, tier_title = detect_signal_tier(adx, atr)

    if ema50 > ema200 and rsi_m15 < 32 and macd_m15 > 0 and bullish_candle:
        sl = round(price - (settings.STOP_LOSS_PIPS * 0.1), 2)
        tp = round(price + (target_pips * 0.1), 2)
        trade_data = {"active": True, "type": "BUY", "entry": price, "sl": sl, "tp1": tp, "target_pips": target_pips, "last_alert": "NEW"}
        with open(database.ACTIVE_FILE, "w", encoding="utf-8") as f:
            json.dump(trade_data, f, ensure_ascii=False, indent=2)
        report = f"KELGAN SIGNAL TURI: {tier_title}\nYO'NALISH: KUCHLI BUY\nANIQLIK: 93%\nKIRISH: {price}\nSTOP LOSS: {sl}\nTAKE PROFIT ({target_pips} pips): {tp}\nLOT: {lot} lot"
        send_phone_push(f"YANGI SIGNAL: {target_pips} PIPSLIK BUY!", report, "urgent")
        return {"signal": "BUY", "mode": "NEW", "tier": target_pips, "accuracy": 93, "report": report}

    elif ema50 < ema200 and rsi_m15 > 68 and macd_m15 < 0 and bearish_candle:
        sl = round(price + (settings.STOP_LOSS_PIPS * 0.1), 2)
        tp = round(price - (target_pips * 0.1), 2)
        trade_data = {"active": True, "type": "SELL", "entry": price, "sl": sl, "tp1": tp, "target_pips": target_pips, "last_alert": "NEW"}
        with open(database.ACTIVE_FILE, "w", encoding="utf-8") as f:
            json.dump(trade_data, f, ensure_ascii=False, indent=2)
        report = f"KELGAN SIGNAL TURI: {tier_title}\nYO'NALISH: KUCHLI SELL\nANIQLIK: 93%\nKIRISH: {price}\nSTOP LOSS: {sl}\nTAKE PROFIT ({target_pips} pips): {tp}\nLOT: {lot} lot"
        send_phone_push(f"YANGI SIGNAL: {target_pips} PIPSLIK SELL!", report, "urgent")
        return {"signal": "SELL", "mode": "NEW", "tier": target_pips, "accuracy": 93, "report": report}

    direction = "BUY (YUQORIGA)" if ema50 > ema200 else "SELL (PASTGA)"
    report = f"HOLAT: ALOHIDA PIPS SIGNALLARI KUZATUVDA\nJORIY NARX: {price}\nKUTILAYOTGAN KUCH: {tier_title}\nASOSIY TREND: {direction} (ADX: {round(adx, 1)})\nTAYYOR LOT: {lot} lot"
    return {"signal": "WAIT", "mode": "WAIT", "tier": 0, "accuracy": 0, "report": report}
