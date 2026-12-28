import numpy as np
import pandas as pd


def calc_rsi(series: pd.Series, period: int = 14) -> pd.Series:
    delta = series.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    return (100 - (100 / (1 + rs))).fillna(50.0)


def calc_macd(series: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9):
    ema_fast = series.ewm(span=fast, adjust=False).mean()
    ema_slow = series.ewm(span=slow, adjust=False).mean()
    macd = ema_fast - ema_slow
    sig = macd.ewm(span=signal, adjust=False).mean()
    hist = macd - sig
    return macd, sig, hist


def calc_atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    high_low = df["High"] - df["Low"]
    high_close = (df["High"] - df["Close"].shift(1)).abs()
    low_close = (df["Low"] - df["Close"].shift(1)).abs()
    tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()


def calc_adx(df: pd.DataFrame, period: int = 14):
    """Trend kuchini (ADX) va yo'nalishini (+DI, -DI) hisoblash"""
    up_move = df["High"].diff()
    down_move = -df["Low"].diff()

    plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
    minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)

    atr = calc_atr(df, period).replace(0, np.nan)
    plus_di = 100 * pd.Series(plus_dm, index=df.index).ewm(alpha=1 / period, adjust=False).mean() / atr
    minus_di = 100 * pd.Series(minus_dm, index=df.index).ewm(alpha=1 / period, adjust=False).mean() / atr

    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    adx = dx.ewm(alpha=1 / period, adjust=False).mean()
    return adx.fillna(20.0), plus_di.fillna(20.0), minus_di.fillna(20.0)


def enrich_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    """Barcha indikatorlarni bitta DataFrame ga qo'shish"""
    if df is None or df.empty:
        return df

    out = df.copy()
    close = out["Close"]

    out["EMA14"] = close.ewm(span=14, adjust=False).mean()
    out["EMA50"] = close.ewm(span=50, adjust=False).mean()
    out["SMA50"] = close.rolling(50, min_periods=1).mean()
    out["SMA200"] = close.rolling(min(200, len(out)), min_periods=1).mean()

    out["RSI"] = calc_rsi(close, 14)
    macd, macd_sig, macd_hist = calc_macd(close)
    out["MACD"] = macd
    out["MACD_SIG"] = macd_sig
    out["MACD_HIST"] = macd_hist

    out["ATR"] = calc_atr(out, 14)
    adx, pdi, mdi = calc_adx(out, 14)
    out["ADX"] = adx
    out["PLUS_DI"] = pdi
    out["MINUS_DI"] = mdi

    # Bollinger Bands (volatillik siqilishini aniqlash uchun)
    sma20 = close.rolling(20, min_periods=1).mean()
    std20 = close.rolling(20, min_periods=1).std().fillna(0.0)
    out["BB_UPPER"] = sma20 + 2.0 * std20
    out["BB_LOWER"] = sma20 - 2.0 * std20

    return out
