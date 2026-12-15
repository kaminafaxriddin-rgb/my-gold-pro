import os
import time
import threading
from datetime import datetime, timedelta
from flask import Flask
import telebot
from telebot import types

# ==========================================
# SOZLAMALAR (Token joylashtirilgan)
# ==========================================
BOT_TOKEN = os.environ.get("BOT_TOKEN", "9287941774:AAHY54Kpekk3oa6EDCq8Jor-14AAIQHTx_c")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")

bot = telebot.TeleBot(BOT_TOKEN)
app = Flask(__name__)

# ==========================================
# ASOSIY MENYU TUGMALARI
# ==========================================
def main_menu():
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True, row_width=2)
    btn1 = types.KeyboardButton("📊 BARCHA SIGNALLAR")
    btn2 = types.KeyboardButton("📐 FIBONACCI 61.8% (LIMIT)")
    btn3 = types.KeyboardButton("💎 300+ PIPS SXEMA")
    btn4 = types.KeyboardButton("🏦 BANKLAR IMPULSI")
    btn5 = types.KeyboardButton("🎯 ULTRA SNAYPER")
    btn6 = types.KeyboardButton("⚡ TEZKOR (100-200)")
    btn7 = types.KeyboardButton("🐋 TOP TREYDERLAR")
    btn8 = types.KeyboardButton("📝 YOZMA ANALIZ")
    btn9 = types.KeyboardButton("🏛 BANK SESSIYASI")
    markup.add(btn1, btn2, btn3, btn4, btn5, btn6, btn7, btn8)
    markup.add(btn9)
    return markup

# ==========================================
# /START VA BUYRUQLAR
# ==========================================
@bot.message_handler(commands=['start', 'help'])
def send_welcome(message):
    text = (
        "Assalomu alaykum! **TREDING SIGNAL** tizimi ishga tushdi.\n\n"
        "Kerakli bo'limni pastdagi menyudan tanlang:"
    )
    bot.send_message(message.chat.id, text, reply_markup=main_menu(), parse_mode="Markdown")

# ==========================================
# TUGMALAR UCHUN JAVOBLAR (YOZMA ANALIZ)
# ==========================================
@bot.message_handler(func=lambda message: True)
def handle_buttons(message):
    text = message.text
    now = datetime.now() + timedelta(hours=5) # O'zbekiston vaqti
    exit_time = (now + timedelta(hours=1)).strftime("%H:%M")
    start_watch = now.strftime("%H:%M")

    if text == "📊 BARCHA SIGNALLAR":
        reply = (
            f"🏁 Chiqish vaqti: {exit_time}\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"🥇 GOLD# (XAUUSD)\n"
            f"Holat: ⏳ KUZATUV (BUY 74%)\n"
            f"📊 BUY: 74% | SELL: 26%\n"
            f"🎯 Maqsad (TP): 250 - 500 pips\n"
            f"⏰ Kuzatuv: {start_watch} -> {exit_time}\n\n"
            f"Izoh: Bozor asosiy qo'llab-quvvatlash zonasidan yuqoriga impuls bermoqda."
        )
    elif text == "📐 FIBONACCI 61.8% (LIMIT)":
        reply = (
            f"📐 FIBONACCI 61.8% ZONASI\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"Aktiv: XAUUSD (Oltin)\n"
            f"Holat: Limit order zonasi kutilmoqda\n"
            f"Ehtimollik: 78% tiklanish\n"
            f"Vaqt oralig'i: {start_watch} -> {exit_time}"
        )
    elif text == "💎 300+ PIPS SXEMA":
        reply = (
            f"💎 300+ PIPS KATTA HARAKAT\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"Aktiv: XAUUSD\n"
            f"Yo'nalish: Asosiy trend bo'yicha\n"
            f"Kutilayotgan masofa: 300 - 500 pips\n"
            f"Eslatma: Yopilishiga 5-10 daqiqa qolganda nazorat qiling."
        )
    elif text == "🎯 ULTRA SNAYPER":
        reply = (
            f"🎯 ULTRA SNAYPER NUQTA\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"Aktiv: XAUUSD / BTCUSD\n"
            f"Holat: Aniqlik darajasi yuqori zona\n"
            f"Stop Loss: Qisqa (maksimal 50 pips)\n"
            f"Take Profit: 200 - 500 pips"
        )
    elif text == "⚡ TEZKOR (100-200)":
        reply = (
            f"⚡ TEZKOR SKALPING SIGNAL\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"Aktiv: XAUUSD\n"
            f"Maqsad: 100 - 200 pips\n"
            f"Kuzatuv vaqti: {start_watch} -> {exit_time}"
        )
    elif text == "📝 YOZMA ANALIZ":
        reply = (
            f"📝 OLTIN (XAUUSD) YOZMA ANALIZI\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"1. Kirish vaqti: {start_watch} dan keyin impuls tasdiqlanganda.\n"
            f"2. Signal turi: Trend davom etishi (150-500 pips).\n"
            f"3. Tavsiya: Narx muhim qarshilik chizig'idan o'tsa, BUY pozitsiyasi ustunlik qiladi. "
            f"Bitim yopilishiga 5-10 daqiqa qolganda foydani himoyalang."
        )
    elif text in ["🏦 BANKLAR IMPULSI", "🐋 TOP TREYDERLAR", "🏛 BANK SESSIYASI"]:
        reply = (
            f"{text}\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"Yirik ishtirokchilar ulushi: BUY 68% | SELL 32%\n"
            f"Faol sessiya kuzatuvi: {start_watch} -> {exit_time}\n"
            f"Tavsiya: Yirik hajmli shamlar (impuls) shakllanishini kuting."
        )
    else:
        reply = "Iltimos, pastdagi menyu tugmalaridan birini tanlang."

    bot.send_message(message.chat.id, reply)

# ==========================================
# GUNICORN VA RENDER UCHUN VEB-SERVER
# ==========================================
@app.route('/')
def home():
    return "TREDING SIGNAL boti 24/7 faol ishlamoqda!", 200

def run_bot():
    while True:
        try:
            bot.remove_webhook()
            time.sleep(1)
            bot.infinity_polling(timeout=60, long_polling_timeout=60)
        except Exception as e:
            print(f"Xatolik yuz berdi: {e}")
            time.sleep(5)

# Botni alohida oqimda ishga tushirish (Gunicorn bloklamasligi uchun)
threading.Thread(target=run_bot, daemon=True).start()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
