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
  - `UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN` — saqlanadigan TARIX (pastdagi yo'riqnomaga qarang)
  - `DAILY_LOSS_R` — kunlik zarar chegarasi, R birligida (standart 3)
  - `NEAR_ALERTS` — "signal yaqin" ntfy xabari (1 yoqiq, 0 o'chiq)
  - `AUTO_BACKTEST` — 0 (standart): sinov faqat saytdagi tugma bilan; 1: har 12 soatda avtomatik (Yahoo'ni bosadi, tavsiya etilmaydi)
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

## TARIX o'chib ketmasligi uchun (Upstash, bepul)

Render bepul rejasida server qayta ishga tushganda TARIX va ochiq signallar o'chadi. Buni oldini olish:
1. upstash.com da bepul hisob oching → Create Database → Redis → region tanlang
2. Database sahifasida "REST API" bo'limidagi `UPSTASH_REDIS_REST_URL` va `UPSTASH_REDIS_REST_TOKEN` ni nusxalang
3. Render → Environment'ga shu ikkita nom bilan qo'shing. Sahifa tepasida "💾 Saqlash: ✅" chiqadi

## 🧪 REAL SINOV tugmasi (backtest)

Saytdagi "REAL SINOV" tugmasi bilan ishga tushiriladi (3-10 daqiqa). Oxirgi ~40 kunlik REAL narx ma'lumotida
barcha rejimlar (qattiq/normal/yumshoq) va PRO sxemani sinaydi. Sahifadagi tugmada ko'rasiz:
signal soni, yutuq foizi, jami R, profit factor, maksimal pasayish va signalni eng ko'p
to'sgan filtrlar. Fonda sekin ishlaydi, jonli signallarga ta'sir qilmaydi. Natija o'tmish ko'rsatkichi.

## Maʼlumot uzilishidan himoya

- Maʼlumot 3 daqiqadan eski bo'lsa, sahifa tepasida qizil ogohlantirish chiqadi
- 10 daqiqadan oshsa, ntfy/Telegram'ga "MA'LUMOT YANGILANMAYAPTI" xabari keladi, tiklansa "TIKLANDI"
- Bitcoin uchun Yahoo ishlamasa Coinbase zaxira manba (oltin faqat Yahoo'ga bog'liq)
- Xato bo'lsa so'rovlar sekinlashadi (manbani bosmaslik uchun). Sabab /health da ko'rinadi

## Qo'shimcha imkoniyatlar

- Natija R birligida (foyda/SL masofasi): jami R, o'rtacha R, profit factor; aktiv, sxema va ball bo'yicha
- Ochiq bitim uchun ntfy: +1R foyda, TP ga 80% yaqin, SL ga 80% yaqin
- Kunlik himoya: kunlik natija -3R ga yetsa, yangi signal to'xtaydi
- Kunlik hisobot (23:50 da) va "signal yaqin" xabari (tayyorlik 90%+)

## Backtest

    python backtest.py gold 55                 # asosiy sxema
    python backtest.py gold 55 pro             # PRO TREYDERLAR sxemasi
    python backtest.py btc 55 compare          # barcha rejimlar va PRO ni solishtirish

Profit factor 1.3+ va kamida 50-100 signal bo'lsa natija ishonchliroq.

## Muhim

Bu dastur moliyaviy maslahat emas. Foyda kafolatlanmaydi. Avval demo hisobda va TARIX
bo'limidagi haqiqiy natijalar bilan sinab ko'ring.
