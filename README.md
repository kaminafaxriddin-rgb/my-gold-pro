# XM Gold & BTC — Snayper V8

## GitHub'dagi fayllar tuzilmasi

    app.py              server, Telegram bot, ntfy, signal kuzatuvi
    strategy.py         signal qoidalari (asosiy sxema + PRO TREYDERLAR sxemasi)
    backtest.py         tarixiy sinov (ixtiyoriy, kompyuter/Termux'da ishga tushiriladi)
    requirements.txt    kutubxonalar
    render.yaml         Render sozlamasi (ixtiyoriy)
    README.md           shu fayl
    .gitignore
    templates/
        index.html      sayt sahifasi

## Render sozlamalari

- Build Command: `pip install -r requirements.txt`
- Start Command: `gunicorn app:app --workers 1 --threads 4 --timeout 120`
- Environment (hammasi ixtiyoriy):
  - `NTFY_TOPIC` — ntfy mavzusi. Bo'sh bo'lsa, `app.py` ichidagi `DEFAULT_NTFY_TOPIC` ishlatiladi. `off` yozsangiz ntfy o'chadi
  - `TELEGRAM_TOKEN`, `TELEGRAM_CHAT_ID` — Telegram (tokenni kodga yozmang!)
  - `STRATEGY_MODE` — `strict` (qattiq), `normal` (tavsiya), `relaxed` (yumshoq)
  - `XM_OFFSET_GOLD`, `XM_OFFSET_BTC` — XM narxiga moslash
  - `NEWS_BLOCKS` — yangilik vaqtlari (Toshkent): `2026-12-17 22:30-23:30;2026-12-18 17:30-18:30`

## MUHIM: repo yopiq (private) bo'lsin

`app.py` ichida standart ntfy mavzu nomi bor. Repo ochiq bo'lsa, uni hamma ko'radi va
signallaringizni o'qiy oladi yoki soxta xabar yubora oladi. GitHub → repo → Settings →
Danger Zone → Change visibility → Make private. Render yopiq repo'ni ham deploy qiladi.

## Tugmalar (sayt va Telegram)

- BARCHA SIGNALLAR — faol signallar va holat
- KUCHLI TREND (SUPER), BANKLAR IMPULSI, ULTRA SNAYPER — asosiy sxema turlari
- PRO TREYDERLAR — Turtle breakout (R. Dennis) + 200 kunlik MA (P.T. Jones), alohida sxema, 24 soatlik signal
- SIGNAL QACHON KELADI — har sxema uchun tayyorlik, yetishmayotgan shartlar, kerakli narx va signal chastotasi
- TOP TREYDERLAR — faqat Bitcoin uchun real Bybit ma'lumoti
- YOZMA ANALIZ, TARIX/STATISTIKA, BANK SESSIYASI

## Backtest

    python backtest.py gold 55                 # asosiy sxema
    python backtest.py gold 55 pro             # PRO TREYDERLAR sxemasi
    python backtest.py btc 55 compare          # barcha rejimlar va PRO ni solishtirish

Profit factor 1.3+ va kamida 50-100 signal bo'lsa natija ishonchliroq.

## Muhim

Bu dastur moliyaviy maslahat emas. Foyda kafolatlanmaydi. Avval demo hisobda va TARIX
bo'limidagi haqiqiy natijalar bilan sinab ko'ring.
