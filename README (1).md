# XM Gold & BTC — Snayper V8

## Fayllar tuzilmasi (GitHub'da shunday bo'lsin)

    app.py              server, Telegram bot, signal kuzatuvi
    strategy.py         signal qoidalari (app.py va backtest.py ishlatadi)
    backtest.py         tarixiy sinov (ixtiyoriy, kompyuterda ishga tushiriladi)
    requirements.txt    kutubxonalar
    render.yaml         Render sozlamasi (ixtiyoriy)
    templates/
        index.html      sayt sahifasi

## Render sozlamalari

- Build Command: `pip install -r requirements.txt`
- Start Command: `gunicorn app:app --workers 1 --threads 4 --timeout 120`
- Environment (ixtiyoriy):
  - `TELEGRAM_TOKEN` — BotFather bergan token. Kodga yozmang!
  - `TELEGRAM_CHAT_ID` — sizning chat ID
  - `NTFY_TOPIC` — ntfy ilovasidagi mavzu nomi (telefonga push-bildirishnoma). Uzun va tasodifiy bo'lsin!
  - `STRATEGY_MODE` — `strict` (qattiq), `normal` (tavsiya), `relaxed` (yumshoq)
  - `XM_OFFSET_GOLD`, `XM_OFFSET_BTC` — XM narxiga moslash
  - `NEWS_BLOCKS` — yangilik vaqtlari

Sahifadagi **🧭 RADAR** bo'limi signal uchun qaysi shartlar bajarilganini va nima yetishmayotganini ko'rsatadi.

Token bo'lmasa ham sayt ishlaydi, faqat Telegram xabarlari bo'lmaydi.

## Backtest

    python backtest.py gold 55
    python backtest.py btc 55
    python backtest.py btc 55 compare        # uchala rejimni solishtirish
    python backtest.py gold 55 mode=strict
    python backtest.py gold 55 min_score=8 ext_max_atr=1.5

Profit factor 1.3+ va kamida 50-100 signal bo'lsa natija ishonchliroq.

## Muhim

Bu dastur moliyaviy maslahat emas. Foyda kafolatlanmaydi. Avval demo hisobda
va TARIX bo'limidagi haqiqiy natijalar bilan sinab ko'ring.
