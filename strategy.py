from datetime import datetime
import pytz
from config import SIGNAL_CONFIG, XM_ACCOUNTS, DEFAULT_ACCOUNT_TYPE, USER_LOCAL_TZ
from data_feed import get_all_timeframes
from indicators import enrich_dataframe
from market_structure import detect_candle_pattern, get_key_levels
from news_filter import check_usd_news_guard
from signal_validator import validate_gold_signal


def _score_single_tf(df) -> dict:
    """
    Faqat oxirgi YOPILGAN sham (iloc[-2]) bo'yicha 0-100 ball chiqarish (Anti-Repaint).
    """
    if df is None or len(df) < 10:
        return {
            "signal": "HOLD", "score": 50, "rsi": 50.0,
            "macd": 0.0, "macd_hist": 0.0, "ma_diff_pct": 0.0,
            "adx": 20.0, "atr": 10.0, "golden_cross": True
        }

    row = df.iloc[-2] if len(df) >= 3 else df.iloc[-1]
    prev = df.iloc[-3] if len(df) >= 4 else row

    rsi = float(row["RSI"])
    macd = float(row["MACD"])
    macd_sig = float(row["MACD_SIG"])
    hist = float(row["MACD_HIST"])
    prev_hist = float(prev["MACD_HIST"])

    ema14 = float(row["EMA14"])
    ema50 = float(row["EMA50"])
    sma50 = float(row["SMA50"])
    sma200 = float(row["SMA200"])
    adx = float(row["ADX"])
    pdi = float(row["PLUS_DI"])
    mdi = float(row["MINUS_DI"])
    atr = float(row["ATR"])
    close = float(row["Close"])

    score = 50

    # 1. Trend Tuzilishi (EMA14 vs EMA50 va narx joylashuvi) — max ±18
    if ema14 > ema50 and close > ema14:
        score += 18
    elif ema14 > ema50:
        score += 10
    elif ema14 < ema50 and close < ema14:
        score -= 18
    elif ema14 < ema50:
        score -= 10

    # 2. Golden / Death Cross (SMA50 vs SMA200) — max ±8
    ma_diff_pct = ((sma50 - sma200) / sma200) * 100 if sma200 else 0.0
    if sma50 > sma200:
        score += 8
    else:
        score -= 8

    # 3. Momentum: MACD va Histogram yo'nalishi — max ±12
    if macd > macd_sig and hist > 0:
        score += 12 if hist >= prev_hist else 7
    elif macd < macd_sig and hist < 0:
        score -= 12 if hist <= prev_hist else 7

    # 4. RSI (Haddan tashqari sotib olingan/sotilgan va momentum) — max ±10
    if rsi <= 30:
        score += 10
    elif 48 <= rsi <= 65 and ema14 > ema50:
        score += 6
    elif rsi >= 70:
        score -= 10
    elif 35 <= rsi <= 52 and ema14 < ema50:
        score -= 6

    # 5. ADX Yo'nalish kuchi (+DI vs -DI) — max ±7
    if adx >= 20:
        if pdi > mdi:
            score += 7
        else:
            score -= 7

    score = max(5, min(95, int(round(score))))
    if score >= SIGNAL_CONFIG["buy_threshold"]:
        sig = "BUY"
    elif score <= SIGNAL_CONFIG["sell_threshold"]:
        sig = "SELL"
    else:
        sig = "HOLD"

    return {
        "signal": sig,
        "score": score,
        "rsi": round(rsi, 1),
        "macd": round(macd, 2),
        "macd_hist": round(hist, 2),
        "ma_diff_pct": round(ma_diff_pct, 2),
        "adx": round(adx, 1),
        "atr": round(atr, 2),
        "golden_cross": bool(sma50 >= sma200),
    }


def analyze_xm_gold(chart_tf: str = "15m", account_type: str = DEFAULT_ACCOUNT_TYPE, price_offset: float = 0.0) -> dict:
    market = get_all_timeframes(price_offset=price_offset, account_type=account_type)
    spot = market["spot"]
    bid = market["bid"]
    ask = market["ask"]
    spread = market["spread"]
    session_info = market["session"]

    df_15m = enrich_dataframe(market["tf"]["15m"])
    df_1h = enrich_dataframe(market["tf"]["1h"])
    df_4h = enrich_dataframe(market["tf"]["4h"])
    df_1d = enrich_dataframe(market["tf"]["1d"])

    # Har bir taymfreymni alohida baholash
    mtf_15m = _score_single_tf(df_15m)
    mtf_1h = _score_single_tf(df_1h)
    mtf_4h = _score_single_tf(df_4h)
    mtf_1d = _score_single_tf(df_1d)

    # Price Action tasdig'i (M15 va 1H)
    pa_15m = detect_candle_pattern(df_15m)
    pa_1h = detect_candle_pattern(df_1h)

    # Kompozit ball: 15M (15%), 1H (30%), 4H (30%), 1D (25%)
    composite = (
        mtf_15m["score"] * 0.15
        + mtf_1h["score"] * 0.30
        + mtf_4h["score"] * 0.30
        + mtf_1d["score"] * 0.25
    )

    # Price Action bonusi (±5 ball)
    if pa_15m["bias"] == "BUY" or pa_1h["bias"] == "BUY":
        composite += 5
    elif pa_15m["bias"] == "SELL" or pa_1h["bias"] == "SELL":
        composite -= 5

    composite = max(5, min(95, int(round(composite))))

    if composite >= SIGNAL_CONFIG["buy_threshold"]:
        raw_signal = "BUY"
    elif composite <= SIGNAL_CONFIG["sell_threshold"]:
        raw_signal = "SELL"
    else:
        raw_signal = "HOLD"

    # Muhim darajalar va Yangiliklar filtri
    levels = get_key_levels(df_1d, df_1h, spot)
    news_info = check_usd_news_guard(window_minutes=30)

    # 1H ATR asosida SL masofasini hisoblash
    raw_atr = mtf_1h["atr"] if mtf_1h["atr"] > 0 else 10.0
    sl_dist = round(
        max(
            SIGNAL_CONFIG["min_sl_dollars"],
            min(SIGNAL_CONFIG["max_sl_dollars"], raw_atr * SIGNAL_CONFIG["sl_atr_multiplier"])
        ),
        2
    )

    mtf_summary = {"1H": mtf_1h, "4H": mtf_4h, "1D": mtf_1d}
    validation = validate_gold_signal(
        raw_signal=raw_signal,
        composite_score=composite,
        mtf=mtf_summary,
        adx_1h=mtf_1h["adx"],
        session_info=session_info,
        news_info=news_info,
        levels=levels,
        sl_dist=sl_dist,
        spread=spread,
    )

    final_signal = validation["final_signal"]

    # XM Bid/Ask bo'yicha aniq Entry, SL va TP1-TP3
    if final_signal == "SELL":
        entry_price = bid
        sl_price = round(entry_price + sl_dist, 2)
        tp1 = round(entry_price - sl_dist * SIGNAL_CONFIG["tp_ratios"][0], 2)
        tp2 = round(entry_price - sl_dist * SIGNAL_CONFIG["tp_ratios"][1], 2)
        tp3 = round(entry_price - sl_dist * SIGNAL_CONFIG["tp_ratios"][2], 2)
    else:
        # BUY yoki HOLD holatida ko'rsatkich sifatida Ask dan hisoblanadi
        entry_price = ask if final_signal == "BUY" else spot
        sl_price = round(entry_price - sl_dist, 2)
        tp1 = round(entry_price + sl_dist * SIGNAL_CONFIG["tp_ratios"][0], 2)
        tp2 = round(entry_price + sl_dist * SIGNAL_CONFIG["tp_ratios"][1], 2)
        tp3 = round(entry_price + sl_dist * SIGNAL_CONFIG["tp_ratios"][2], 2)

    # 24 soatlik High / Low va o'zgarish
    if df_1h is not None and len(df_1h) >= 24:
        last_24 = df_1h.tail(24)
        high_24 = round(max(float(last_24["High"].max()), spot), 2)
        low_24 = round(min(float(last_24["Low"].min()), spot), 2)
        prev_close = float(df_1h["Close"].iloc[-25]) if len(df_1h) >= 25 else float(last_24["Open"].iloc[0])
    else:
        high_24, low_24, prev_close = round(spot + 15.0, 2), round(spot - 15.0, 2), spot

    chg = round(spot - prev_close, 2)
    chg_pct = round((chg / prev_close) * 100, 2) if prev_close else 0.0

    # Grafik uchun shamlar
    tf_map = {"15m": df_15m, "1h": df_1h, "4h": df_4h, "1d": df_1d}
    c_df = tf_map.get(chart_tf)
    if c_df is None or c_df.empty:
        c_df = df_1h

    candles, ema14_line, sma50_line = [], [], []
    if c_df is not None and not c_df.empty:
        tail_df = c_df.tail(150)
        for idx, r in tail_df.iterrows():
            ts = int(idx.timestamp())
            candles.append({
                "time": ts,
                "open": round(float(r["Open"]), 2),
                "high": round(float(r["High"]), 2),
                "low": round(float(r["Low"]), 2),
                "close": round(float(r["Close"]), 2),
            })
            ema14_line.append({"time": ts, "value": round(float(r["EMA14"]), 2)})
            sma50_line.append({"time": ts, "value": round(float(r["SMA50"]), 2)})

    acc_info = XM_ACCOUNTS.get(account_type, XM_ACCOUNTS[DEFAULT_ACCOUNT_TYPE])
    uz_now = datetime.now(pytz.timezone(USER_LOCAL_TZ)).strftime("%H:%M:%S")

    return {
        "symbol": "XAU/USD",
        "account": acc_info,
        "source": market["source"],
        "price": spot,
        "bid": bid,
        "ask": ask,
        "spread": spread,
        "change": chg,
        "change_pct": chg_pct,
        "high_24h": high_24,
        "low_24h": low_24,
        "updated_at": uz_now,
        "session": session_info,
        "composite_score": composite,
        "signal": final_signal,
        "validation": validation,
        "mtf": mtf_summary,
        "mtf_15m": mtf_15m,
        "price_action": {"15m": pa_15m, "1h": pa_1h},
        "levels": levels,
        "news": news_info,
        "setup": {
            "entry": round(entry_price, 2),
            "sl": sl_price,
            "sl_dist": sl_dist,
            "tp1": tp1,
            "tp2": tp2,
            "tp3": tp3,
        },
        "indicators": mtf_1h,
        "chart": {
            "candles": candles,
            "ema14": ema14_line,
            "sma50": sma50_line,
        },
    }
