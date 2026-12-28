import os

# XM Hisob turlari bo'yicha aniq kontrakt spetsifikatsiyalari (Faqat XAU/USD)
XM_ACCOUNTS = {
    "XM_MICRO": {
        "name": "XM Micro (GOLDmicro)",
        "symbol": "GOLDmicro",
        "contract_size_oz": 1.0,     # 1.00 lot = 1 oz
        "min_lot": 0.10,             # Minimal 0.10 lot = 0.1 oz
        "lot_step": 0.01,
        "default_spread": 0.50,      # ~$0.50/oz o'rtacha spred
    },
    "XM_ULTRA_LOW_MICRO": {
        "name": "XM Ultra Low Micro (GOLDm#)",
        "symbol": "GOLDm#",
        "contract_size_oz": 1.0,     # 1.00 lot = 1 oz
        "min_lot": 0.10,
        "lot_step": 0.01,
        "default_spread": 0.25,      # ~$0.25/oz tor spred
    },
    "XM_STANDARD": {
        "name": "XM Standard (GOLD)",
        "symbol": "GOLD",
        "contract_size_oz": 100.0,   # 1.00 lot = 100 oz
        "min_lot": 0.01,             # Minimal 0.01 lot = 1 oz
        "lot_step": 0.01,
        "default_spread": 0.50,
    },
    "XM_ULTRA_LOW_STANDARD": {
        "name": "XM Ultra Low Standard (GOLD#)",
        "symbol": "GOLD#",
        "contract_size_oz": 100.0,
        "min_lot": 0.01,
        "lot_step": 0.01,
        "default_spread": 0.25,
    },
}

DEFAULT_ACCOUNT_TYPE = "XM_MICRO"

# Vaqt zonalari (XM MT4/MT5 server vaqti = Kipr GMT+2/GMT+3)
XM_SERVER_TZ = "Europe/Nicosia"
USER_LOCAL_TZ = "Asia/Tashkent"

# Signal aniqligi va Risk parametrlari
SIGNAL_CONFIG = {
    "min_adx_trend": 18.0,          # ADX < 18 bo'lsa flet -> HOLD
    "strong_adx": 25.0,
    "sl_atr_multiplier": 1.8,       # SL = 1.8 * ATR(1H)
    "min_sl_dollars": 6.0,          # Minimal SL masofasi ($/oz)
    "max_sl_dollars": 35.0,         # Juda keng SL bo'lmasligi uchun chegara
    "tp_ratios": [1.5, 2.5, 4.0],   # TP1, TP2, TP3 (R:R)
    "min_rr_to_obstacle": 1.4,      # Eng yaqin darajagacha minimal yo'l
    "buy_threshold": 65,            # Composite Score >= 65 -> BUY
    "sell_threshold": 35,           # Composite Score <= 35 -> SELL
    "default_risk_pct": 1.0,
    "default_balance": 100.0,       # Mikro hisob uchun odatiy balans
}

# Kesh va Telegram
CACHE_TTL_SECONDS = 15
BACKTEST_TTL_SECONDS = 3600
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
AUTO_ALERT_COOLDOWN_MIN = 60
