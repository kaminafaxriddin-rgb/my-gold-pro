import numpy as np
from config import XM_ACCOUNTS, DEFAULT_ACCOUNT_TYPE, SIGNAL_CONFIG
from data_feed import fetch_xm_candles, get_spot_price
from indicators import enrich_dataframe


def run_xm_gold_backtest(account_type: str = DEFAULT_ACCOUNT_TYPE) -> dict:
    """
    Oxirgi 60 kunlik XAU/USD (1H) tarixida XM spredini ayirib tashlagan holda
    realistik backtest o'tkazish.
    """
    spot, _ = get_spot_price()
    df = fetch_xm_candles(interval="1h", period="60d", live_spot=spot)
    if df is None or len(df) < 120:
        return {
            "total_trades": 0, "wins": 0, "losses": 0,
            "win_rate": 0.0, "profit_factor": 0.0, "sharpe": 0.0,
            "max_drawdown": 0.0, "net_profit": 0.0,
            "avg_win": 0.0, "avg_loss": 0.0, "recent_trades": []
        }

    df = enrich_dataframe(df)
    acc = XM_ACCOUNTS.get(account_type, XM_ACCOUNTS[DEFAULT_ACCOUNT_TYPE])
    spread = acc["default_spread"]

    balance = 1000.0
    equity_curve = [balance]
    profits = []
    losses = []
    recent_trades = []

    min_adx = SIGNAL_CONFIG["min_adx_trend"]
    sl_mult = SIGNAL_CONFIG["sl_atr_multiplier"]
    rr_target = 2.0  # O'rtacha TP1-TP2 oralig'i

    i = 60
    while i < len(df) - 12:
        row = df.iloc[i]
        prev = df.iloc[i - 1]

        adx = float(row["ADX"])
        atr = float(row["ATR"])
        rsi = float(row["RSI"])

        if adx < min_adx or np.isnan(atr) or atr <= 0:
            i += 1
            continue

        sl_dist = max(SIGNAL_CONFIG["min_sl_dollars"], min(SIGNAL_CONFIG["max_sl_dollars"], atr * sl_mult))
        tp_dist = sl_dist * rr_target

        signal = None
        # Trend + Momentum + RSI uyg'unligi
        if (
            row["EMA14"] > row["EMA50"]
            and row["MACD"] > row["MACD_SIG"]
            and 42 <= rsi <= 66
            and (prev["EMA14"] <= prev["EMA50"] or prev["MACD"] <= prev["MACD_SIG"])
        ):
            signal = "BUY"
        elif (
            row["EMA14"] < row["EMA50"]
            and row["MACD"] < row["MACD_SIG"]
            and 34 <= rsi <= 58
            and (prev["EMA14"] >= prev["EMA50"] or prev["MACD"] >= prev["MACD_SIG"])
        ):
            signal = "SELL"

        if signal:
            entry = float(row["Close"])
            risk_usd = balance * 0.01  # 1% risk
            # XM spredini hisobga olish (R nisbatida spred xarajatini ayirish)
            spread_cost_r = spread / sl_dist
            outcome_r = None

            for j in range(i + 1, min(i + 30, len(df))):
                bar = df.iloc[j]
                if signal == "BUY":
                    if bar["Low"] <= (entry - sl_dist):
                        outcome_r = -1.0 - spread_cost_r
                        break
                    if bar["High"] >= (entry + tp_dist):
                        outcome_r = rr_target - spread_cost_r
                        break
                else:
                    if bar["High"] >= (entry + sl_dist):
                        outcome_r = -1.0 - spread_cost_r
                        break
                    if bar["Low"] <= (entry - tp_dist):
                        outcome_r = rr_target - spread_cost_r
                        break

            if outcome_r is not None:
                pnl = risk_usd * outcome_r
                balance += pnl
                equity_curve.append(balance)
                if pnl > 0:
                    profits.append(pnl)
                else:
                    losses.append(abs(pnl))

                recent_trades.append({
                    "time": row.name.strftime("%m-%d %H:%M"),
                    "side": signal,
                    "entry": round(entry, 2),
                    "sl": round(entry - sl_dist if signal == "BUY" else entry + sl_dist, 2),
                    "tp": round(entry + tp_dist if signal == "BUY" else entry - tp_dist, 2),
                    "result": "WIN" if pnl > 0 else "LOSS",
                    "pnl": round(pnl, 2),
                })
                i += 6
                continue
        i += 1

    total = len(profits) + len(losses)
    if total == 0:
        return {
            "total_trades": 0, "wins": 0, "losses": 0,
            "win_rate": 0.0, "profit_factor": 0.0, "sharpe": 0.0,
            "max_drawdown": 0.0, "net_profit": 0.0,
            "avg_win": 0.0, "avg_loss": 0.0, "recent_trades": []
        }

    wins = len(profits)
    loss_cnt = len(losses)
    win_rate = round((wins / total) * 100, 1)
    sum_p = sum(profits)
    sum_l = sum(losses) if losses else 0.01
    pf = round(sum_p / sum_l, 2)

    returns = np.diff(equity_curve) / np.array(equity_curve[:-1])
    sharpe = round((np.mean(returns) / np.std(returns)) * np.sqrt(len(returns)), 2) if len(returns) > 1 and np.std(returns) > 0 else 1.0

    peak = equity_curve[0]
    max_dd = 0.0
    for eq in equity_curve:
        peak = max(peak, eq)
        dd = ((peak - eq) / peak) * 100
        max_dd = max(max_dd, dd)

    return {
        "total_trades": total,
        "wins": wins,
        "losses": loss_cnt,
        "win_rate": win_rate,
        "profit_factor": pf,
        "sharpe": sharpe,
        "max_drawdown": round(max_dd, 1),
        "net_profit": round(balance - 1000.0, 2),
        "avg_win": round(float(np.mean(profits)), 2) if profits else 0.0,
        "avg_loss": round(float(np.mean(losses)), 2) if losses else 0.0,
        "recent_trades": recent_trades[-15:][::-1],
    }
