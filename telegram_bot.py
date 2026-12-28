import time
import requests
from config import TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, AUTO_ALERT_COOLDOWN_MIN

_LAST_AUTO_ALERT = {"ts": 0.0, "signal": None}


def format_gold_telegram_message(analysis: dict, risk_info: dict) -> str:
    sig = analysis["signal"]
    icon = "🟢" if sig == "BUY" else ("🔴" if sig == "SELL" else "🟡")
    setup = analysis["setup"]
    mtf = analysis["mtf"]
    ind = analysis["indicators"]
    reasons = "\n".join([f"• {r}" for r in analysis["validation"]["reasons"]])

    msg = (
        f"{icon} <b>GOLDSIGNAL PRO — XAU/USD ({risk_info['xm_symbol']})</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"📌 Signal: <b>{sig}</b> (Ball: <b>{analysis['composite_score']}/100</b>)\n"
        f"💰 Spot: <b>${analysis['price']}</b> (Bid: ${analysis['bid']} / Ask: ${analysis['ask']})\n"
        f"🕒 Sessiya: {analysis['session']['session']}\n\n"
        f"🎯 <b>Savdo Rejasi (XM {risk_info['xm_symbol']}):</b>\n"
        f"• Entry: <b>${setup['entry']}</b>\n"
        f"• Stop Loss: <b>${setup['sl']}</b> (-${setup['sl_dist']}/oz)\n"
        f"• TP 1 (1.5R): <b>${setup['tp1']}</b> (+${risk_info['projected_pnl']['tp1']})\n"
        f"• TP 2 (2.5R): <b>${setup['tp2']}</b> (+${risk_info['projected_pnl']['tp2']})\n"
        f"• TP 3 (4.0R): <b>${setup['tp3']}</b> (+${risk_info['projected_pnl']['tp3']})\n\n"
        f"⚖️ <b>Tavsiya Lot:</b> <code>{risk_info['recommended_lot']} lot</code> "
        f"(Risk: ${risk_info['actual_risk_usd']} / {risk_info['actual_risk_pct']}%)\n\n"
        f"📊 <b>MTF & Indikatorlar:</b>\n"
        f"• 1H: {mtf['1H']['signal']} | 4H: {mtf['4H']['signal']} | 1D: {mtf['1D']['signal']}\n"
        f"• RSI(14): {ind['rsi']} | ADX(14): {ind['adx']} | MACD: {ind['macd']}\n\n"
        f"🛡️ <b>Tekshiruv:</b>\n{reasons}"
    )
    return msg


def send_telegram_message(text: str, token: str = "", chat_id: str = "") -> tuple:
    bot_token = (token or TELEGRAM_BOT_TOKEN).strip()
    target_chat = (chat_id or TELEGRAM_CHAT_ID).strip()

    if not bot_token or not target_chat:
        return False, "Telegram Bot Token yoki Chat ID kiritilmagan!"

    try:
        url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
        resp = requests.post(
            url,
            json={"chat_id": target_chat, "text": text, "parse_mode": "HTML"},
            timeout=6,
        )
        data = resp.json()
        if resp.status_code == 200 and data.get("ok"):
            return True, "Telegramga yuborildi"
        return False, data.get("description", "Telegram xatosi")
    except Exception as e:
        return False, str(e)


def maybe_send_auto_alert(analysis: dict, risk_info: dict):
    """
    Agar Render Environment Variables da TELEGRAM_BOT_TOKEN va TELEGRAM_CHAT_ID berilgan bo'lsa,
    tasdiqlangan kuchli BUY/SELL signalni avtomatik yuboradi (anti-spam bilan).
    """
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return
    if not analysis["validation"]["is_valid"]:
        return

    sig = analysis["signal"]
    now = time.time()
    elapsed_min = (now - _LAST_AUTO_ALERT["ts"]) / 60.0

    if _LAST_AUTO_ALERT["signal"] == sig and elapsed_min < AUTO_ALERT_COOLDOWN_MIN:
        return

    msg = format_gold_telegram_message(analysis, risk_info)
    ok, _ = send_telegram_message(msg)
    if ok:
        _LAST_AUTO_ALERT["ts"] = now
        _LAST_AUTO_ALERT["signal"] = sig
