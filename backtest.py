#!/usr/bin/env python3
"""
backtest.py — strategiyani tarixiy ma'lumotda sinash (jonli signal bilan bir xil qoidalar).

Ishlatish:
    python backtest.py gold 55
    python backtest.py btc 55
    python backtest.py gold 55 mode=strict
    python backtest.py btc 55 compare
    python backtest.py gold 55 pro
    python backtest.py gold 55 pro2y
    python backtest.py gold 55 min_score=8 ext_max_atr=1.5
"""
import sys
import json
import bisect
import re
import time
import urllib.request
from datetime import datetime, timezone, timedelta

import strategy

ASSETS = {
    "gold": {"xm": "GOLD# (XAUUSD)", "yf": "GC=F", "pip": 0.1, "dec": 2, "min_sl": 60, "spread_pips": 3, "macro_gate": True},
    "btc": {"xm": "BTCUSD# (Bitcoin)", "yf": "BTC-USD", "pip": 1.0, "dec": 1, "min_sl": 120, "spread_pips": 30, "macro_gate": False},
}
UZ = timezone(timedelta(hours=5))
FETCH_DELAY = 0.0


def fetch_candles(symbol, interval, rng):
    if FETCH_DELAY:
        time.sleep(FETCH_DELAY)
    last = None
    for host in ("query1", "query2"):
        try:
            url = f"https://{host}.finance.yahoo.com/v8/finance/chart/{symbol}?interval={interval}&range={rng}"
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=20) as r:
                raw = json.loads(r.read().decode())
            res = raw["chart"]["result"][0]
            ts, q = res["timestamp"], res["indicators"]["quote"][0]
            out = []
            for i in range(len(ts)):
                if None not in (q["open"][i], q["high"][i], q["low"][i], q["close"][i]):
                    out.append([ts[i], float(q["open"][i]), float(q["high"][i]), float(q["low"][i]),
                                float(q["close"][i]), float((q["volume"][i] or 100))])
            return out
        except Exception as e:
            last = e
    raise RuntimeError(f"Yahoo'dan olib bo'lmadi: {symbol} {interval} ({last})")


def load_data(asset_key):
    cfg = ASSETS[asset_key]
    sym = cfg["yf"]
    print("Ma'lumot yuklanmoqda...")
    return {
        "m15": fetch_candles(sym, "15m", "60d"),
        "m5": fetch_candles(sym, "5m", "60d"),
        "h1": fetch_candles(sym, "1h", "3mo"),
        "d1": fetch_candles(sym, "1d", "2y"),
        "dxy": fetch_candles("DX-Y.NYB", "15m", "60d"),
        "tnx": fetch_candles("%5ETNX", "15m", "60d"),
    }


def _dir_at(series, ts):
    tl, cl = series
    i = bisect.bisect_right(tl, ts - 900) - 1
    if i < 5 or (ts - tl[i]) > 48 * 3600:
        return "NEUTRAL"
    return "DOWN" if cl[i] < cl[i - 4] else ("UP" if cl[i] > cl[i - 4] else "NEUTRAL")


def run_backtest(cfg, data, days, scheme="main", params=None, stats=None, throttle=0.0):
    pip, spread = cfg["pip"], cfg["spread_pips"]
    m15, m5, h1 = data["m15"], data["m5"], data["h1"]
    m5_ts = [c[0] for c in m5]
    h1_ts = [c[0] for c in h1]
    d1 = data.get("d1") or []
    d1_ts = [c[0] for c in d1]
    dxy = ([c[0] for c in data["dxy"]], [c[4] for c in data["dxy"]])
    tnx = ([c[0] for c in data["tnx"]], [c[4] for c in data["tnx"]])
    cutoff = m15[-1][0] - days * 86400
    trades, next_free = [], 0

    for i in range(70, len(m15)):
        if throttle:
            time.sleep(throttle)
        T = m15[i][0]
        if T < cutoff or T < next_free:
            continue
        now_uz = datetime.fromtimestamp(T, UZ)
        if strategy.market_closed_at(cfg["yf"], now_uz):
            continue
        price = m15[i][1]
        stub = lambda ts: [ts, price, price, price, price, 0]
        c15 = m15[max(0, i - 139):i] + [stub(T)]
        j = bisect.bisect_left(m5_ts, T)
        c5 = m5[max(0, j - 139):j] + [stub(T)]
        hs = T - T % 3600
        k = bisect.bisect_left(h1_ts, hs)
        ch1 = h1[max(0, k - 139):k] + [stub(hs)]
        macro = {"dxy_dir": _dir_at(dxy, T), "us10y_dir": _dir_at(tnx, T)}

        if scheme == "pro":
            day0 = T - T % 86400
            di = bisect.bisect_left(d1_ts, day0)
            cd1 = d1[max(0, di - 299):di] + [[day0, price, price, price, price, 0]]
            res = strategy.decide_pro(cfg, ch1, cd1, price, now_uz, False)
        else:
            res = strategy.decide_signal(cfg, c5, c15, ch1, price, macro, now_uz, False, params)

        if res["signal"] not in ("BUY", "SELL"):
            if stats is not None:
                stats["steps"] = stats.get("steps", 0) + 1
                for part in (res.get("why") or "").split("; "):
                    key = re.sub(r"\s*\(.*?\)", "", part).strip()
                    if key:
                        stats.setdefault("why", {})
                        stats["why"][key] = stats["why"].get(key, 0) + 1
            continue
        if stats is not None:
            stats["steps"] = stats.get("steps", 0) + 1

        side = res["signal"]
        sgn = 1 if side == "BUY" else -1
        sl_px = price - sgn * res["sl_pips"] * pip
        tp_px = price + sgn * res["tp_pips"] * pip
        end_ts = T + res["dur_mins"] * 60
        outcome, exit_px, close_ts = None, price, end_ts
        for q in range(j, len(m5)):
            c = m5[q]
            if c[0] >= end_ts:
                break
            exit_px = c[4]
            close_ts = c[0] + 300
            hit_sl = c[3] <= sl_px if side == "BUY" else c[2] >= sl_px
            hit_tp = c[2] >= tp_px if side == "BUY" else c[3] <= tp_px
            if hit_sl:
                outcome = "SL"
                break
            if hit_tp:
                outcome = "TP"
                break
        if outcome == "TP":
            pips = res["tp_pips"]
        elif outcome == "SL":
            pips = -res["sl_pips"]
        else:
            outcome = "VAQT"
            pips = int((exit_px - price) / pip * sgn)
        pips -= spread
        trades.append({
            "ts": T, "side": side, "menu": res["menu_type"], "outcome": outcome, "pips": pips,
            "r": round(pips / max(1, res["sl_pips"]), 3),
            "hour": now_uz.hour, "score": res["score10"], "rr": res["rr"]
        })
        cd_hit, cd_exp = (7200, 3600) if scheme == "pro" else (1800, 900)
        next_free = close_ts + (cd_hit if outcome in ("TP", "SL") else cd_exp)
    return trades


def summarize_r(trades):
    n = len(trades)
    if not n:
        return {"n": 0, "winrate": None, "total_r": 0.0, "avg_r": None, "pf": None,
                "tp": 0, "sl": 0, "exp": 0, "dd_r": 0.0, "max_loss_streak": 0}
    rs = [t.get("r", 0) for t in trades]
    pos, neg = sum(x for x in rs if x > 0), -sum(x for x in rs if x < 0)
    eq, peak, dd = 0.0, 0.0, 0.0
    cur_l, max_l = 0, 0
    for x in rs:
        eq += x
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
        if x <= 0:
            cur_l += 1
            max_l = max(max_l, cur_l)
        else:
            cur_l = 0
    return {
        "n": n,
        "winrate": round(100.0 * sum(1 for x in rs if x > 0) / n, 1),
        "total_r": round(sum(rs), 2),
        "avg_r": round(sum(rs) / n, 3),
        "pf": round(pos / neg, 2) if neg > 0 else None,
        "tp": sum(1 for t in trades if t["outcome"] == "TP"),
        "sl": sum(1 for t in trades if t["outcome"] == "SL"),
        "exp": sum(1 for t in trades if t["outcome"] == "VAQT"),
        "dd_r": round(dd, 2),
        "max_loss_streak": max_l,
    }


def run_pro_h1(cfg, h1, d1, params=None, yield_every=150):
    pip = cfg["pip"]
    spread = cfg["spread_pips"] * 2
    d1_ts = [c[0] for c in d1]
    ce = int((params or {}).get("ch_entry", strategy.PRO_PARAMS["ch_entry"]))
    trades, next_free = [], 0
    for i in range(80, len(h1)):
        if yield_every and i % yield_every == 0:
            time.sleep(0.002)
        T, price = h1[i][0], h1[i][1]
        if T < next_free:
            continue
        now_uz = datetime.fromtimestamp(T, UZ)
        if strategy.market_closed_at(cfg["yf"], now_uz):
            continue
        day0 = T - T % 86400
        di = bisect.bisect_left(d1_ts, day0)
        if di < 60:
            continue
        ch1 = h1[max(0, i - 139):i] + [[T, price, price, price, price, 0]]
        cd1 = d1[max(0, di - 299):di] + [[day0, price, price, price, price, 0]]
        ch_hi = max(c[2] for c in h1[i - ce:i])
        ch_lo = min(c[3] for c in h1[i - ce:i])
        cands = []
        if h1[i][2] > ch_hi + pip:
            cands.append(("BUY", max(h1[i][1], ch_hi + pip)))
        if h1[i][3] < ch_lo - pip:
            cands.append(("SELL", min(h1[i][1], ch_lo - pip)))
        res, price = None, h1[i][1]
        for side_c, pc in cands:
            r = strategy.decide_pro(cfg, ch1, cd1, pc, now_uz, False, params)
            if r["signal"] == side_c:
                res, price = r, pc
                break
        if res is None:
            continue
        side = res["signal"]
        sgn = 1 if side == "BUY" else -1
        sl_px = price - sgn * res["sl_pips"] * pip
        tp_px = price + sgn * res["tp_pips"] * pip
        end_ts = T + res["dur_mins"] * 60
        outcome, exit_px, close_ts = None, price, end_ts
        for q in range(i, len(h1)):
            c = h1[q]
            if c[0] >= end_ts:
                break
            exit_px, close_ts = c[4], c[0] + 3600
            hit_sl = c[3] <= sl_px if side == "BUY" else c[2] >= sl_px
            hit_tp = c[2] >= tp_px if side == "BUY" else c[3] <= tp_px
            if hit_sl:
                outcome = "SL"
                break
            if hit_tp:
                outcome = "TP"
                break
        if outcome == "TP":
            pips = res["tp_pips"]
        elif outcome == "SL":
            pips = -res["sl_pips"]
        else:
            outcome = "VAQT"
            pips = int((exit_px - price) / pip * sgn)
        pips -= spread
        trades.append({
            "ts": T, "side": side, "menu": res["menu_type"], "outcome": outcome, "pips": pips,
            "r": round(pips / max(1, res["sl_pips"]), 3)
        })
        next_free = close_ts + (7200 if outcome in ("TP", "SL") else 3600)
    return trades


def validate_pro(cfg, h1, d1):
    base = run_pro_h1(cfg, h1, d1)
    n = len(base)
    s_all = summarize_r(base)
    cut = int(n * 0.6)
    s_first, s_last = summarize_r(base[:cut]), summarize_r(base[cut:])
    grid = []
    for ce in (15, 20, 30):
        for sn in (1.5, 2.0, 3.0):
            sm = summarize_r(run_pro_h1(cfg, h1, d1, {"ch_entry": ce, "sl_n": sn, "tp_n": 2 * sn}))
            grid.append({"ch": ce, "sl": sn, "n": sm["n"], "r": sm["total_r"], "pf": sm["pf"]})
    ok = sum(1 for g in grid if g["r"] > 0)
    years = round((h1[-1][0] - h1[0][0]) / 86400.0 / 365.0, 1) if h1 else 0
    if n >= 40 and (s_all["pf"] or 0) >= 1.2 and s_all["total_r"] > 0 and s_last["total_r"] > 0 and ok >= 6:
        status = "tasdiqlangan"
    elif n >= 30 and s_all["total_r"] > 0:
        status = "qisman"
    else:
        status = "tasdiqlanmadi"
    return {
        "status": status, "years": years, "all": s_all, "first": s_first, "last": s_last,
        "grid_ok": ok, "grid_total": len(grid), "grid": grid
    }


def summarize(trades, title="UMUMIY"):
    n = len(trades)
    if not n:
        return f"{title}: signal bo'lmadi"
    wins = [t["pips"] for t in trades if t["pips"] > 0]
    losses = [t["pips"] for t in trades if t["pips"] <= 0]
    gp, gl = sum(wins), -sum(losses)
    pf = (gp / gl) if gl > 0 else float("inf")
    eq, peak, mdd = 0, 0, 0
    for t in trades:
        eq += t["pips"]
        peak = max(peak, eq)
        mdd = max(mdd, peak - eq)
    return (f"{title}: {n} ta signal | yutuq {len(wins) * 100 / n:.1f}% | jami {sum(t['pips'] for t in trades):+d} pips | "
            f"o'rtacha {sum(t['pips'] for t in trades) / n:+.1f} | profit factor {pf:.2f} | max pasayish {mdd} pips | "
            f"TP {sum(1 for t in trades if t['outcome'] == 'TP')} SL {sum(1 for t in trades if t['outcome'] == 'SL')} "
            f"vaqt {sum(1 for t in trades if t['outcome'] == 'VAQT')}")


def report(trades):
    print("\n" + summarize(trades))
    for key in sorted({t["menu"] for t in trades}):
        print("  " + summarize([t for t in trades if t["menu"] == key], key))
    for s in ("BUY", "SELL"):
        print("  " + summarize([t for t in trades if t["side"] == s], s))
    print("\nSoat bo'yicha (Toshkent vaqti):")
    for h in sorted({t["hour"] for t in trades}):
        sub = [t for t in trades if t["hour"] == h]
        print(f"  {h:02d}:00  {len(sub):3d} ta  jami {sum(t['pips'] for t in sub):+6d} pips")
    print("\nTalqin: profit factor 1.3+ va kamida 50-100 ta signal bo'lsa, natija ishonchliroq.")


if __name__ == "__main__":
    asset = (sys.argv[1] if len(sys.argv) > 1 else "gold").lower()
    days = int(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2].isdigit() else 55
    args = sys.argv[2:]
    if asset not in ASSETS:
        sys.exit("gold yoki btc deb yozing")
    for arg in args:
        if arg.startswith("mode="):
            print("rejim:", strategy.apply_mode(arg.split("=", 1)[1]))
    for arg in args:
        if "=" in arg and not arg.startswith("mode="):
            k, v = arg.split("=", 1)
            if k in strategy.PARAMS:
                strategy.PARAMS[k] = float(v)
                print(f"chegara o'zgartirildi: {k} = {v}")
    data = load_data(asset) if "pro2y" not in args else None
    if "compare" in args:
        print("\nSOLISHTIRISH:")
        for mode in ("strict", "normal", "relaxed"):
            strategy.apply_mode(mode)
            print("  " + summarize(run_backtest(ASSETS[asset], data, days), mode.upper()))
        print("  " + summarize(run_backtest(ASSETS[asset], data, days, "pro"), "PRO TREYDERLAR"))
        print("\nQaysi sxemada profit factor yuqori va signal soni yetarli (50+) bo'lsa, shuni tanlang.")
    elif "pro2y" in args:
        h1y = fetch_candles(ASSETS[asset]["yf"], "1h", "2y")
        d1y = fetch_candles(ASSETS[asset]["yf"], "1d", "5y")
        v = validate_pro(ASSETS[asset], h1y, d1y)
        print(json.dumps(v, ensure_ascii=False, indent=1))
    elif "pro" in args:
        report(run_backtest(ASSETS[asset], data, days, "pro"))
    else:
        report(run_backtest(ASSETS[asset], data, days))
