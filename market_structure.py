import numpy as np
import pandas as pd


def detect_candle_pattern(df: pd.DataFrame) -> dict:
    """
    Oxirgi YOPILGAN sham (iloc[-2]) asosida Price Action tasdig'ini topish.
    """
    if df is None or len(df) < 4:
        return {"pattern": "NONE", "bias": "NEUTRAL"}

    c = df.iloc[-2]   # Oxirgi yopilgan sham
    p = df.iloc[-3]   # Undan oldingi sham

    body = abs(c["Close"] - c["Open"])
    full_range = max(float(c["High"] - c["Low"]), 0.01)
    upper_wick = float(c["High"] - max(c["Open"], c["Close"]))
    lower_wick = float(min(c["Open"], c["Close"]) - c["Low"])

    is_bull = c["Close"] > c["Open"]
    is_bear = c["Close"] < c["Open"]
    prev_bull = p["Close"] > p["Open"]
    prev_bear = p["Close"] < p["Open"]

    # Bullish Engulfing
    if is_bull and prev_bear and c["Close"] >= p["Open"] and c["Open"] <= p["Close"] and body > full_range * 0.45:
        return {"pattern": "Bullish Engulfing", "bias": "BUY"}

    # Bearish Engulfing
    if is_bear and prev_bull and c["Close"] <= p["Open"] and c["Open"] >= p["Close"] and body > full_range * 0.45:
        return {"pattern": "Bearish Engulfing", "bias": "SELL"}

    # Bullish Pin-bar (pastdan kuchli rad etish / liquidity sweep)
    if lower_wick >= full_range * 0.55 and upper_wick <= full_range * 0.20:
        return {"pattern": "Bullish Pin-Bar", "bias": "BUY"}

    # Bearish Pin-bar (tepadan kuchli rad etish)
    if upper_wick >= full_range * 0.55 and lower_wick <= full_range * 0.20:
        return {"pattern": "Bearish Pin-Bar", "bias": "SELL"}

    return {"pattern": "Normal", "bias": "NEUTRAL"}


def get_key_levels(df_1d: pd.DataFrame, df_1h: pd.DataFrame, spot: float) -> dict:
    """
    Kechagi High/Low (PDH/PDL), 48 soatlik Swing High/Low va psixologik $50/$25 darajalar.
    """
    pdh, pdl = None, None
    if df_1d is not None and len(df_1d) >= 2:
        prev_day = df_1d.iloc[-2]
        pdh = round(float(prev_day["High"]), 2)
        pdl = round(float(prev_day["Low"]), 2)

    swing_high, swing_low = None, None
    if df_1h is not None and len(df_1h) >= 24:
        recent = df_1h.iloc[-49:-1] if len(df_1h) > 49 else df_1h.iloc[:-1]
        swing_high = round(float(recent["High"].max()), 2)
        swing_low = round(float(recent["Low"].min()), 2)

    # Psixologik $25 lik va $50 lik oltin darajalari
    step = 25.0
    lower_round = round(np.floor(spot / step) * step, 2)
    upper_round = round(np.ceil(spot / step) * step, 2)
    if upper_round == spot:
        upper_round += step
    if lower_round == spot:
        lower_round -= step

    resistances = sorted(set([x for x in [pdh, swing_high, upper_round] if x is not None and x > spot + 1.0]))
    supports = sorted(set([x for x in [pdl, swing_low, lower_round] if x is not None and x < spot - 1.0]), reverse=True)

    nearest_res = resistances[0] if resistances else round(spot + 50.0, 2)
    nearest_sup = supports[0] if supports else round(spot - 50.0, 2)

    return {
        "pdh": pdh,
        "pdl": pdl,
        "swing_high": swing_high,
        "swing_low": swing_low,
        "nearest_resistance": nearest_res,
        "nearest_support": nearest_sup,
        "dist_to_res": round(nearest_res - spot, 2),
        "dist_to_sup": round(spot - nearest_sup, 2),
    }
