"""
strategy.py — signal qoidalari (tarmoqsiz, sof funksiyalar).
Ham app.py (jonli), ham backtest.py (tarixiy sinov) shu fayldan foydalanadi,
shuning uchun backtest natijasi jonli signal mantig'i bilan bir xil bo'ladi.
"""
import os

# Hamma chegaralar shu yerda. backtest.py ularni o'zgartirib sinab ko'ra oladi.
PARAMS = {
    "ext_max_atr": 1.8,        # narx EMA20 dan necha ATR gacha uzoqlashishi mumkin
    "exhaust_max_atr": 4.5,    # oxirgi tebranishdan keyin kirish uchun maksimal harakat (ATR)
    "pullback_touch_atr": 0.4, # pullback: EMA20 ga necha ATR yaqinlashgan bo'lishi kerak
    "min_score": 7,            # 10 balldan minimal ball
    "sl_atr_mult": 1.5,        # SL = ATR * shu son
    "rr_super": 2.5,
    "rr_bank": 2.0,
    "rr_sniper": 2.0,
    "rr_fast": 1.5,
    "min_rr_fib": 1.5,
    "quiet_atr_ratio": 1.05,   # Tokio/Sidney paytida oltin uchun minimal ATR nisbati
    "normal_atr_ratio": 0.80,
}

# Muhim yangiliklar (Toshkent vaqti): "2026-12-17 22:30-23:30;2026-12-18 17:30-18:30"
NEWS_BLOCKS = os.environ.get("NEWS_BLOCKS", "")


def ema_val(data, p):
    k, e = 2.0 / (p + 1), data[0]
    for x in data[1:]:
        e = x * k + e * (1 - k)
    return e

def rsi_val(data, p=14):
    g, l = 0.0, 0.0
    for i in range(len(data) - p, len(data)):
        d = data[i] - data[i - 1]
        if d >= 0:
            g += d
        else:
            l -= d
    return 100.0 if l == 0 else 100.0 - (100.0 / (1.0 + (g / p) / (l / p)))

def calc_fibo_trendline(c_m5, c_m15, now_price, dec, pip_size):
    src = c_m5[-36:] if len(c_m5) >= 36 else c_m15[-24:]
    highs = [c[2] for c in src]
    lows = [c[3] for c in src]
    hi_max = max(highs)
    lo_min = min(lows)
    hi_idx = highs.index(hi_max)
    lo_idx = lows.index(lo_min)

    mid = len(src) // 2
    first_hi, second_hi = max(highs[:mid]), max(highs[mid:])
    first_lo, second_lo = min(lows[:mid]), min(lows[mid:])

    if second_hi > first_hi and second_lo > first_lo:
        trend_line = "YUQORI KANAL (UPTREND)"
    elif second_hi < first_hi and second_lo < first_lo:
        trend_line = "PASTGA KANAL (DOWNTREND)"
    else:
        trend_line = "YONALISHLI KANAL (RANGE)"

    span = max(pip_size * 20, hi_max - lo_min)
    if lo_idx < hi_idx:
        fibo_dir = "BUY"
        p618 = round(hi_max - span * 0.618, dec)
        p786 = round(hi_max - span * 0.786, dec)
        p886 = round(hi_max - span * 0.886, dec)
        tp1 = round(hi_max, dec)
        tp2 = round(hi_max + span * 0.618, dec)
        sl = round(lo_min - pip_size * 15, dec)
    else:
        fibo_dir = "SELL"
        p618 = round(lo_min + span * 0.618, dec)
        p786 = round(lo_min + span * 0.786, dec)
        p886 = round(lo_min + span * 0.886, dec)
        tp1 = round(lo_min, dec)
        tp2 = round(lo_min - span * 0.618, dec)
        sl = round(hi_max + pip_size * 15, dec)

    dist_pips = abs(now_price - p618) / pip_size
    in_zone = dist_pips <= 35
    tp1_pips = int(abs(tp1 - p618) / pip_size)
    sl_pips = int(abs(sl - p618) / pip_size)

    return {
        "dir": fibo_dir,
        "trend_line": trend_line,
        "in_zone": in_zone,
        "order1": p618,
        "order2": p786,
        "order3": p886,
        "tp1": tp1,
        "tp2": tp2,
        "sl": sl,
        "tp1_pips": tp1_pips,
        "sl_pips": sl_pips,
        "status": f"🔥 61.8% OLTIN ZONADA ({fibo_dir} LIMIT)" if in_zone else f"⏳ {fibo_dir} LIMIT KUTILMOQDA",
        # sahifa (index.html) kutadigan nomlar
        "in_golden_zone": in_zone,
        "limit_type": fibo_dir,
        "trendline": {"channel_dir": trend_line},
        "limit_entry": p618,
        "extra_limit_1": p786,
        "extra_limit_2": p886,
        "limit_tp1": tp1,
        "limit_tp2": tp2,
        "limit_sl": sl,
        "tp_pips": tp1_pips
    }


def tr_list(cs):
    out = []
    for i in range(1, len(cs)):
        h, l, pc = cs[i][2], cs[i][3], cs[i - 1][4]
        out.append(max(h - l, abs(h - pc), abs(l - pc)))
    return out

def _mean(x):
    return sum(x) / len(x) if x else 0.0

def is_news_blocked(now_uz):
    for part in NEWS_BLOCKS.split(";"):
        part = part.strip()
        if not part:
            continue
        try:
            d, rng = part.split(" ")
            a, b = rng.split("-")
            if d != now_uz.strftime("%Y-%m-%d"):
                continue
            cur = now_uz.hour * 60 + now_uz.minute
            h1, m1 = [int(x) for x in a.split(":")]
            h2, m2 = [int(x) for x in b.split(":")]
            if h1 * 60 + m1 <= cur <= h2 * 60 + m2:
                return True
        except Exception:
            continue
    return False

def market_closed_at(sym, now_uz):
    """True, agar oltin bozori yopiq bo'lsa (BTC 24/7)."""
    if sym == "BTC-USD":
        return False
    wd, hr = now_uz.weekday(), now_uz.hour + now_uz.minute / 60.0
    return (wd == 4 and hr >= 23.5) or wd in (5, 6) or (wd == 0 and hr < 3.0)

def decide_signal(item, c_m5, c_m15, c_h1, now_price, macro, now_uz, closed_mkt=False):
    """
    Barcha shamlar [ts, open, high, low, close, volume]. Har bir ro'yxatning OXIRGI shami
    hali yopilmagan (jonli) sham hisoblanadi.
    Qaytaradi: signal, menu_type, tp_pips, sl_pips, dur_mins, score10, why, ...
    """
    P = PARAMS
    sym, pip, dec = item["yf"], item["pip"], item["dec"]
    min_sl = item.get("min_sl", 60)
    res = {
        "signal": "WAIT", "menu_type": "⏳ YUQORI ANIQLIK KUTILMOQDA",
        "tp_pips": int(min_sl * 2), "sl_pips": int(min_sl), "dur_mins": 60,
        "score10": 0, "pts": 0, "bias": "BUY", "why": "", "bank_active": False,
        "vol_ratio": 1.0, "atr": 0.0, "atr_ratio": 1.0, "rr": 2.0
    }
    c_h1 = c_h1[-140:]
    if len(c_m15) < 64 or len(c_h1) < 30 or len(c_m5) < 36:
        res["why"] = "Ma'lumot yetarli emas"
        return res

    dxy = macro.get("dxy_dir", "NEUTRAL")
    us10 = macro.get("us10y_dir", "NEUTRAL")
    macro_ok = {"BUY": dxy != "UP" and us10 != "UP", "SELL": dxy != "DOWN" and us10 != "DOWN"}
    macro_sup = {"BUY": dxy == "DOWN" and us10 == "DOWN", "SELL": dxy == "UP" and us10 == "UP"}

    # ---------- H1 / H4 ----------
    h1_closed = c_h1[:-1]
    h1_c = [c[4] for c in h1_closed]
    h1_o = [c[1] for c in h1_closed]
    h1_h = [c[2] for c in h1_closed]
    h1_l = [c[3] for c in h1_closed]
    h1_v = [c[5] for c in h1_closed]
    h1_e20 = ema_val(h1_c[-40:], 20)
    h1_e50 = ema_val(h1_c[-100:], 50)
    h1_rsi = rsi_val(h1_c, 14)
    c_h4 = [c[4] for c in h1_closed[::-1][::4]][::-1]
    if len(c_h4) >= 20:
        h4_e20 = ema_val(c_h4[-20:], 20)
        h4_up, h4_dn = c_h4[-1] > h4_e20, c_h4[-1] < h4_e20
    else:
        h4_up, h4_dn = h1_c[-1] > h1_e50, h1_c[-1] < h1_e50
    h1_ok = {
        "BUY": h1_c[-1] > h1_e20 and h1_e20 > h1_e50 and 48 < h1_rsi < 75,
        "SELL": h1_c[-1] < h1_e20 and h1_e20 < h1_e50 and 25 < h1_rsi < 52,
    }
    real_vols = [v for v in h1_v[-25:] if v > 100]
    vol_ratio = (real_vols[-1] / (sum(real_vols[:-1]) / len(real_vols[:-1]))) if len(real_vols) >= 5 else 1.2
    rng_h1 = max(1e-9, h1_h[-1] - h1_l[-1])
    strong_h1 = abs(h1_c[-1] - h1_o[-1]) / rng_h1 >= 0.42

    # ---------- M15 ----------
    m15c = c_m15[:-1]
    closes = [c[4] for c in m15c]
    highs = [c[2] for c in m15c]
    lows = [c[3] for c in m15c]
    opens = [c[1] for c in m15c]
    last_c, last_o = closes[-1], opens[-1]
    e9 = ema_val(closes[-30:], 9)
    e20 = ema_val(closes[-60:], 20)
    e50 = ema_val(closes[-100:], 50)
    rsi = rsi_val(closes, 14)
    macd = ema_val(closes[-40:], 12) - ema_val(closes[-60:], 26)
    buy_pts = sum([last_c > e9, last_c > e20, last_c > e50, e9 > e20, e20 > e50, (50 < rsi < 74), macd > 0, (last_c > last_o)])
    sell_pts = sum([last_c < e9, last_c < e20, last_c < e50, e9 < e20, e20 < e50, (26 < rsi < 50), macd < 0, (last_c < last_o)])

    trs = tr_list(m15c)
    atr = _mean(trs[-14:])
    atr_long = _mean(trs[-60:])
    if atr <= 0:
        res["why"] = "ATR hisoblab bo'lmadi"
        return res
    atr_ratio = atr / atr_long if atr_long > 0 else 1.0

    # ---------- M5 tasdiq (yopilgan sham + EMA9) ----------
    m5c = c_m5[:-1]
    m5_e9 = ema_val([c[4] for c in m5c[-40:]], 9)
    m5_ok = {
        "BUY": m5c[-1][4] > m5c[-1][1] and now_price > m5_e9,
        "SELL": m5c[-1][4] < m5c[-1][1] and now_price < m5_e9,
    }

    quiet = (sym == "GC=F") and (3 <= now_uz.hour < 11)
    vol_floor = P["quiet_atr_ratio"] if quiet else P["normal_atr_ratio"]
    vol_ok = atr_ratio >= vol_floor

    try:
        fibo = calc_fibo_trendline(c_m5, c_m15, now_price, dec, pip)
    except Exception:
        fibo = None

    sl_atr = max(min_sl, int(P["sl_atr_mult"] * atr / pip))

    def side_eval(side):
        b = side == "BUY"
        pts = buy_pts if b else sell_pts
        ext_atr = (now_price - e20) / atr
        if b:
            ext_ok = ext_atr <= P["ext_max_atr"] and rsi < 70
            swing = (now_price - min(lows[-16:])) / atr
            touch = P["pullback_touch_atr"] * atr
            pullback = any(lows[i] <= e20 + touch for i in range(-8, 0)) and last_c > e9 and last_c > e20
            brk = now_price > max(highs[-13:-1])
        else:
            ext_ok = ext_atr >= -P["ext_max_atr"] and rsi > 30
            swing = (max(highs[-16:]) - now_price) / atr
            touch = P["pullback_touch_atr"] * atr
            pullback = any(highs[i] >= e20 - touch for i in range(-8, 0)) and last_c < e9 and last_c < e20
            brk = now_price < min(lows[-13:-1])
        exh_ok = swing <= P["exhaust_max_atr"]
        brk = brk and abs(ext_atr) <= 1.5 and vol_ratio >= 1.1
        trigger = pullback or brk
        h4 = h4_up if b else h4_dn
        h1ok = h1_ok[side]
        score = (round(pts / 8 * 3) + int(h4) + int(h1ok) + int(macro_ok[side]) + int(macro_sup[side])
                 + int(trigger) + int(ext_ok and exh_ok) + int(m5_ok[side]))
        reasons = []
        if not h1ok:
            reasons.append("H1 trend " + ("yuqoriga" if b else "pastga") + " emas")
        if not macro_ok[side]:
            reasons.append("Makro (DXY/US10Y) qarshi")
        if not ext_ok:
            reasons.append("Narx EMA20 dan juda uzoq yoki RSI haddan oshgan (kech)")
        if not exh_ok:
            reasons.append("Katta harakat allaqachon bo'lib o'tgan (kirish kech)")
        if not trigger:
            reasons.append("Pullback yoki breakout tasdig'i yo'q")
        if not m5_ok[side]:
            reasons.append("M5 tasdiq yo'q")
        if pts < 6:
            reasons.append("Indikatorlar kuchsiz (%d/8)" % pts)
        if not reasons and score < P["min_score"]:
            reasons.append("Ball past (%d/10)" % score)
        return {"pts": pts, "score": score, "h4": h4, "h1ok": h1ok, "macro": macro_ok[side],
                "m5": m5_ok[side], "reasons": reasons, "ok": not reasons}

    sides = {"BUY": side_eval("BUY"), "SELL": side_eval("SELL")}
    bias = max(("BUY", "SELL"), key=lambda s: (sides[s]["score"], sides[s]["pts"]))
    order = [bias, "SELL" if bias == "BUY" else "BUY"]

    chosen, cat, rr, dur, tp_pips, sl_pips = None, None, 0.0, 60, 0, sl_atr
    why = ""
    if closed_mkt:
        why = "Bozor yopiq"
    elif is_news_blocked(now_uz):
        why = "Muhim yangilik vaqti: signal berilmaydi"
    elif not vol_ok:
        why = "Bozor sust (ATR %.2fx), harakat kutilmoqda" % atr_ratio
    else:
        for side in order:
            S = sides[side]
            b = side == "BUY"
            if S["ok"] and S["h4"]:
                h1_dir = h1_c[-1] > h1_o[-1] if b else h1_c[-1] < h1_o[-1]
                if macro_sup[side] and vol_ratio >= 1.2 and S["pts"] >= 7:
                    chosen, cat, rr, dur = side, "💎 KUCHLI TREND SXEMASI (SUPER)", P["rr_super"], 120
                elif vol_ratio >= 1.4 and strong_h1 and h1_dir:
                    chosen, cat, rr, dur = side, "🏦 BANKLAR IMPULSI (BOSHLANG'ICH)", P["rr_bank"], 90
                else:
                    chosen, cat, rr, dur = side, "🎯 ULTRA SNAYPER", P["rr_sniper"], 90
            elif S["ok"] and not S["h4"] and sym == "BTC-USD":
                chosen, cat, rr, dur = side, "⚡ TEZKOR SIGNAL (H4 qarshi, qisqa)", P["rr_fast"], 45
            if chosen:
                tp_pips = int(sl_pips * rr)
                break
        if not chosen and fibo and fibo.get("in_zone"):
            side = fibo["dir"]
            S = sides[side]
            f_sl = max(fibo["sl_pips"], min_sl)
            f_tp = fibo["tp1_pips"]
            if S["h1ok"] and S["macro"] and S["m5"] and S["score"] >= 6 and f_tp / max(1, f_sl) >= P["min_rr_fib"]:
                chosen, cat, dur = side, "📐 FIBONACCI 61.8% + TRENDLINE", 90
                sl_pips, tp_pips = f_sl, f_tp
                rr = round(f_tp / f_sl, 2)
        if not chosen:
            S = sides[bias]
            if S["reasons"]:
                why = "; ".join(S["reasons"][:2])
            elif not S["h4"]:
                why = "H4 trend " + ("yuqoriga" if bias == "BUY" else "pastga") + " emas"
            else:
                why = "Aniq sharoit shakllanmagan"

    if chosen:
        res.update({"signal": chosen, "menu_type": cat, "tp_pips": int(tp_pips), "sl_pips": int(sl_pips),
                    "dur_mins": dur, "score10": sides[chosen]["score"], "pts": sides[chosen]["pts"],
                    "bias": chosen, "bank_active": ("SUPER" in cat or "BANKLAR" in cat),
                    "rr": round(tp_pips / max(1, sl_pips), 2)})
    else:
        res.update({"score10": sides[bias]["score"], "pts": sides[bias]["pts"], "bias": bias,
                    "sl_pips": int(sl_atr), "tp_pips": int(sl_atr * 2), "rr": 2.0, "why": why})
    res.update({"vol_ratio": vol_ratio, "atr": atr, "atr_ratio": atr_ratio, "fibo": fibo})
    return res
