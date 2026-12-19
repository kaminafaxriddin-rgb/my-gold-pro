"""
strategy.py — signal qoidalari (tarmoqsiz, sof funksiyalar).
Ham app.py (jonli), ham backtest.py (tarixiy sinov) shu fayldan foydalanadi,
shuning uchun backtest natijasi jonli signal mantig'i bilan bir xil bo'ladi.
"""
import os

# Hamma chegaralar shu yerda. backtest.py ularni o'zgartirib sinab ko'ra oladi.
# Rejimlar: strict (eng qattiq), normal (tavsiya), relaxed (eng yumshoq).
# Render'da STRATEGY_MODE sozlamasi bilan tanlanadi.
COMMON = {
    "sl_atr_mult": 1.5,   # SL = ATR * shu son
    "min_rr_level": 1.4,  # TP yo'lidagi daraja bilan eng kam R:R (kam bo'lsa signal berilmaydi)
    "level_buffer_atr": 0.15,  # TP darajadan shuncha ATR oldin qo'yiladi
    "rr_super": 2.5,
    "rr_bank": 2.0,
    "rr_sniper": 2.0,
    "rr_fast": 1.5,
}
MODES = {
    "strict": {
        "ext_max_atr": 1.8,        # narx EMA20 dan necha ATR gacha uzoqlashishi mumkin
        "exhaust_max_atr": 4.5,    # oxirgi tebranishdan keyin maksimal harakat (ATR)
        "pullback_touch_atr": 0.4, # pullback: EMA20 ga yaqinlashish (ATR)
        "min_score": 7,            # 10 balldan minimal ball
        "min_rr_level": 1.5,
        "h1_need_cross": 1,        # H1 da EMA20/EMA50 kesishgan bo'lishi shart
        "h1_rsi_lo": 25, "h1_rsi_hi": 75,        # H1 RSI oralig'i (kuchli trendda RSI uzoq vaqt chetda turadi)
        "macro_gate": 2,           # makro: 2 = DXY yoki US10Y biri qarshi bo'lsa to'sadi, 1 = ikkalasi qarshi bo'lsagina, 0 = o'chiq (faqat oltin uchun)
        "need_h4": 1,
        "quiet_atr_ratio": 1.05, "normal_atr_ratio": 0.80,
    },
    "normal": {
        "ext_max_atr": 2.2, "exhaust_max_atr": 6.0, "pullback_touch_atr": 0.6, "min_score": 6,
        "h1_need_cross": 0, "h1_rsi_lo": 12, "h1_rsi_hi": 88,
        "macro_gate": 1, "need_h4": 1,      # normal: makro aralash bo'lsa (biri qarshi) to'smaydi, faqat ball kamayadi
        "quiet_atr_ratio": 0.95, "normal_atr_ratio": 0.70,
    },
    "relaxed": {
        "ext_max_atr": 3.0, "exhaust_max_atr": 8.0, "pullback_touch_atr": 0.9, "min_score": 5, "min_rr_level": 1.2,
        "h1_need_cross": 0, "h1_rsi_lo": 0, "h1_rsi_hi": 100,
        "macro_gate": 0, "need_h4": 0,
        "quiet_atr_ratio": 0.85, "normal_atr_ratio": 0.60,
    },
}
PARAMS = {}
MODE_NAME = "normal"

def mode_params(name):
    """Rejim parametrlarining ALOHIDA nusxasi (jonli PARAMS'ga tegmaydi, backtest uchun)."""
    name = (name or "normal").strip().lower()
    if name not in MODES:
        name = "normal"
    d = dict(COMMON)
    d.update(MODES[name])
    return d

def apply_mode(name):
    global MODE_NAME
    name = (name or "normal").strip().lower()
    if name not in MODES:
        name = "normal"
    PARAMS.clear()
    PARAMS.update(mode_params(name))
    MODE_NAME = name
    return name

def get_mode():
    return MODE_NAME

apply_mode(os.environ.get("STRATEGY_MODE", "normal"))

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

def find_levels(cs, k=3):
    """H1 shamlaridan tayanch (pivot low) va qarshilik (pivot high) darajalarini topadi."""
    highs, lows = [], []
    for i in range(k, len(cs) - k):
        h, l = cs[i][2], cs[i][3]
        if all(h >= cs[j][2] for j in range(i - k, i + k + 1)):
            highs.append(h)
        if all(l <= cs[j][3] for j in range(i - k, i + k + 1)):
            lows.append(l)
    return highs, lows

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

def decide_signal(item, c_m5, c_m15, c_h1, now_price, macro, now_uz, closed_mkt=False, params=None):
    """
    Barcha shamlar [ts, open, high, low, close, volume]. Har bir ro'yxatning OXIRGI shami
    hali yopilmagan (jonli) sham hisoblanadi.
    Qaytaradi: signal, menu_type, tp_pips, sl_pips, dur_mins, score10, why, ...
    """
    P = params if params is not None else PARAMS
    sym, pip, dec = item["yf"], item["pip"], item["dec"]
    min_sl = item.get("min_sl", 60)
    res = {
        "signal": "WAIT", "menu_type": "⏳ YUQORI ANIQLIK KUTILMOQDA",
        "tp_pips": int(min_sl * 2), "sl_pips": int(min_sl), "dur_mins": 60,
        "score10": 0, "pts": 0, "bias": "BUY", "why": "", "bank_active": False,
        "vol_ratio": 1.0, "atr": 0.0, "atr_ratio": 1.0, "rr": 2.0,
        "checks": [], "ready": 0, "zone": 0.0, "sup": 0.0, "res": 0.0,
        "need": "", "trigger": 0.0, "trigger_dist": 0
    }
    c_h1 = c_h1[-140:]
    if len(c_m15) < 64 or len(c_h1) < 30 or len(c_m5) < 36:
        res["why"] = "Ma'lumot yetarli emas"
        return res

    dxy = macro.get("dxy_dir", "NEUTRAL")
    us10 = macro.get("us10y_dir", "NEUTRAL")
    macro_ok = {"BUY": dxy != "UP" and us10 != "UP", "SELL": dxy != "DOWN" and us10 != "DOWN"}          # toza: hech biri qarshi emas
    macro_both_opp = {"BUY": dxy == "UP" and us10 == "UP", "SELL": dxy == "DOWN" and us10 == "DOWN"}   # ikkalasi qarshi
    macro_sup = {"BUY": dxy == "DOWN" and us10 == "DOWN", "SELL": dxy == "UP" and us10 == "UP"}
    macro_gate_on = bool(item.get("macro_gate", True)) and P["macro_gate"] >= 1   # BTC uchun makro to'smaydi
    macro_allow = macro_ok if P["macro_gate"] >= 2 else {k: not v for k, v in macro_both_opp.items()}   # True = to'smaydi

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
    h1_e20_prev = ema_val(h1_c[-43:-3], 20)
    if P["h1_need_cross"] >= 1:
        h1_buy_trend, h1_sell_trend = h1_e20 > h1_e50, h1_e20 < h1_e50
    else:
        h1_buy_trend = h1_e20 > h1_e50 or h1_e20 > h1_e20_prev
        h1_sell_trend = h1_e20 < h1_e50 or h1_e20 < h1_e20_prev
    h1_ok = {
        "BUY": h1_c[-1] > h1_e20 and h1_buy_trend and 48 < h1_rsi < P["h1_rsi_hi"],
        "SELL": h1_c[-1] < h1_e20 and h1_sell_trend and P["h1_rsi_lo"] < h1_rsi < 52,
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

    sl_atr = max(min_sl, int(P["sl_atr_mult"] * atr / pip))

    # ---------- Tayanch / qarshilik darajalari ----------
    lv_highs, lv_lows = find_levels(h1_closed[-120:])
    sup = max([x for x in lv_lows if x < now_price], default=0.0)
    resi = min([x for x in lv_highs if x > now_price], default=0.0)
    sl_dist = sl_atr * pip
    lvl_buf = P["level_buffer_atr"] * atr
    rng_hi = max(highs[-13:-1])
    rng_lo = min(lows[-13:-1])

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
        if b:
            room = (resi - now_price - lvl_buf) if resi else None
        else:
            room = (now_price - sup - lvl_buf) if sup else None
        lvl_ok = room is None or room >= P["min_rr_level"] * sl_dist
        reasons = []
        if not h1ok:
            reasons.append("H1 trend " + ("yuqoriga" if b else "pastga") + " emas")
        macro_pass = (not macro_gate_on) or macro_allow[side]
        if not macro_pass:
            reasons.append("Makro (DXY va US10Y) qarshi")
        if not ext_ok:
            reasons.append("Narx EMA20 dan juda uzoq yoki RSI haddan oshgan (kech)")
        if not exh_ok:
            reasons.append("Katta harakat allaqachon bo'lib o'tgan (kirish kech)")
        if not trigger:
            reasons.append("Pullback yoki breakout tasdig'i yo'q")
        if not m5_ok[side]:
            reasons.append("M5 tasdiq yo'q")
        if not lvl_ok:
            reasons.append("TP yo'lida yaqin daraja bor (joy yetarli emas)")
        if pts < 6:
            reasons.append("Indikatorlar kuchsiz (%d/8)" % pts)
        if not reasons and score < P["min_score"]:
            reasons.append("Ball past (%d/10)" % score)
        checks = [
            {"n": "H1 trend mos", "ok": bool(h1ok), "na": False},
            {"n": "H4 trend mos", "ok": bool(h4 or P["need_h4"] < 1), "na": False},
            {"n": ("Makro (DXY/US10Y) mos" if macro_ok[side] else "Makro aralash (biri qarshi), to'smaydi, ball -1") if (macro_pass and macro_gate_on)
                  else ("Makro (DXY/US10Y) qarshi emas" if not macro_gate_on else "Makro (DXY va US10Y) qarshi"),
             "ok": bool(macro_pass), "na": not macro_gate_on},
            {"n": "Narx joyi qulay (kech emas)", "ok": bool(ext_ok and exh_ok), "na": False},
            {"n": "Pullback yoki breakout bor", "ok": bool(trigger), "na": False},
            {"n": "M5 tasdiq bor", "ok": bool(m5_ok[side]), "na": False},
            {"n": "TP yo'lida yaqin daraja yo'q", "ok": bool(lvl_ok), "na": False},
            {"n": "Indikatorlar kuchli (%d/8)" % pts, "ok": bool(pts >= 6), "na": False},
            {"n": "Umumiy ball (%d/10)" % score, "ok": bool(score >= P["min_score"]), "na": False},
        ]
        return {"pts": pts, "score": score, "h4": h4, "h1ok": h1ok, "macro": bool(macro_pass),
                "m5": m5_ok[side], "reasons": reasons, "ok": not reasons, "checks": checks, "room": room}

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
            h4_pass = S["h4"] or P["need_h4"] < 1
            if S["ok"] and h4_pass:
                h1_dir = h1_c[-1] > h1_o[-1] if b else h1_c[-1] < h1_o[-1]
                if macro_sup[side] and vol_ratio >= 1.2 and S["pts"] >= 7:
                    chosen, cat, rr, dur = side, "💎 KUCHLI TREND SXEMASI (SUPER)", P["rr_super"], 120
                elif vol_ratio >= 1.4 and strong_h1 and h1_dir:
                    chosen, cat, rr, dur = side, "🏦 BANKLAR IMPULSI (BOSHLANG'ICH)", P["rr_bank"], 90
                else:
                    chosen, cat, rr, dur = side, "🎯 ULTRA SNAYPER", P["rr_sniper"], 90
            if chosen:
                tp_pips = int(sl_pips * rr)
                room = sides[chosen]["room"]
                if room is not None and room < tp_pips * pip:      # TP ni darajadan oldinga qisqartiramiz
                    tp_pips = int(room / pip)
                break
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
    glob = [
        {"n": "Bozor faol (ATR yetarli)", "ok": bool(vol_ok), "na": False},
        {"n": "Yangilik vaqti emas", "ok": not is_news_blocked(now_uz), "na": False},
    ]
    checks = sides[res["bias"]]["checks"] + glob
    if chosen:
        need, trig = "", 0.0
    elif res["bias"] == "BUY":
        trig = rng_hi
        need = "Narx ~%s (EMA20) ga tushib, yana yuqoriga qaytishi yoki %s dan yuqori chiqishi kerak" % (round(e20, dec), round(rng_hi, dec))
    else:
        trig = rng_lo
        need = "Narx ~%s (EMA20) ga ko'tarilib, yana pastga qaytishi yoki %s dan pastga tushishi kerak" % (round(e20, dec), round(rng_lo, dec))
    res.update({"need": need, "trigger": trig, "trigger_dist": int(abs(now_price - trig) / pip) if trig else 0})
    res.update({"vol_ratio": vol_ratio, "atr": atr, "atr_ratio": atr_ratio,
                "checks": checks, "zone": e20, "sup": sup, "res": resi,
                "ready": round(100 * sum(1 for c in checks if c["ok"]) / len(checks))})
    return res


# ====================================================================
#  PRO TREYDERLAR SXEMASI
#  Dunyoga mashhur treyderlarning ochiq, hujjatlashtirilgan qoidalari:
#   - Richard Dennis "Turtle Traders": kanal breakout (Donchian), ATR (N) bilan SL = 2N
#   - Paul Tudor Jones: 200 kunlik harakatlanuvchi o'rtacha (MA) bilan trendga rioya
#  Eslatma: bu ularning shaxsiy sirlari emas, ommaga ma'lum klassik tizim.
# ====================================================================
PRO_PARAMS = {
    "ch_entry": 20,      # kirish kanali (H1 shamlar soni)
    "ch_long": 55,       # kuchli breakout kanali
    "atr_n": 20,         # N = ATR(20) H1
    "sl_n": 2.0,         # SL = 2N (Turtle qoidasi)
    "tp_n": 4.0,         # TP = 4N (R:R 1:2)
    "ext_n": 0.6,        # breakoutdan keyin narx 0.6N dan uzoqlashgan bo'lsa, kech
    "min_vol": 0.7,      # N uzoq o'rtachaning 70% idan past bo'lsa, bozor sust
    "dur_mins": 1440,    # signal 24 soat amal qiladi
    "ma_days": 200,      # 200 kunlik MA
    "min_score": 6,
}
PRO_MENU = "🏆 PRO TREYDERLAR (TURTLE + 200 KUNLIK MA)"
PRO_MENU_STRONG = "🏆 PRO TREYDERLAR (TURTLE 55 KUCHLI + 200 KUNLIK MA)"

def decide_pro(item, c_h1, c_d1, now_price, now_uz, closed_mkt=False):
    """c_h1: soatlik, c_d1: kunlik shamlar. Har ro'yxatning oxirgi shami hali yopilmagan."""
    P = PRO_PARAMS
    pip, dec = item["pip"], item["dec"]
    min_sl = int(item.get("min_sl", 60))
    res = {
        "signal": "WAIT", "menu_type": "⏳ PRO: YUQORI ANIQLIK KUTILMOQDA",
        "tp_pips": min_sl * 4, "sl_pips": min_sl * 2, "dur_mins": P["dur_mins"],
        "score10": 0, "pts": 0, "bias": "BUY", "why": "", "bank_active": False,
        "vol_ratio": 1.0, "atr": 0.0, "atr_ratio": 1.0, "rr": 2.0,
        "checks": [], "ready": 0, "zone": 0.0, "sup": 0.0, "res": 0.0,
        "need": "", "trigger": 0.0, "trigger_dist": 0
    }
    if len(c_h1) < P["ch_long"] + 12 or len(c_d1) < 60:
        res["why"] = "Ma'lumot yetarli emas (kunlik/soatlik)"
        return res

    h1 = c_h1[:-1]
    highs = [c[2] for c in h1]
    lows = [c[3] for c in h1]
    closes = [c[4] for c in h1]
    trs = tr_list(h1)
    N = _mean(trs[-P["atr_n"]:])
    N_long = _mean(trs[-60:])
    if N <= 0:
        res["why"] = "ATR hisoblab bo'lmadi"
        return res
    vol_ok = (N >= P["min_vol"] * N_long) if N_long > 0 else True

    ch_hi, ch_lo = max(highs[-P["ch_entry"]:]), min(lows[-P["ch_entry"]:])
    lg_hi, lg_lo = max(highs[-P["ch_long"]:]), min(lows[-P["ch_long"]:])
    d1c = [c[4] for c in c_d1[:-1]]
    n_ma = min(len(d1c), P["ma_days"])
    ma = _mean(d1c[-n_ma:])
    rsi = rsi_val(closes, 14)
    news = is_news_blocked(now_uz)

    side = "BUY" if now_price > ma else "SELL"
    b = side == "BUY"
    lvl = ch_hi if b else ch_lo
    brk20 = now_price > ch_hi if b else now_price < ch_lo
    brk55 = now_price > lg_hi if b else now_price < lg_lo
    ext = ((now_price - lvl) if b else (lvl - now_price)) / N
    late = brk20 and ext > P["ext_n"]
    brk_ok = brk20 and not late
    mom = (50 < rsi < 85) if b else (15 < rsi < 50)
    score = 3 + 2 * int(brk20) + 2 * int(brk55) + int(vol_ok) + int(brk_ok) + int(mom)   # 3 = MA bilan bir tomonda

    checks = [
        {"n": "200 kunlik MA bilan bir tomonda (%s)" % side, "ok": True, "na": False},
        {"n": "20 soatlik kanal breakout (kech emas)", "ok": bool(brk_ok), "na": False},
        {"n": "Bozor faol (ATR yetarli)", "ok": bool(vol_ok), "na": False},
        {"n": "Yangilik vaqti emas", "ok": not news, "na": False},
    ]
    ready = round(100 * sum(1 for c in checks if c["ok"]) / len(checks))

    sl_pips = max(min_sl, int(P["sl_n"] * N / pip))
    tp_pips = int(P["tp_n"] * N / pip)
    trig = lvl
    if b:
        need = "Narx %s dan yuqori chiqishi kerak (20 soatlik breakout, 200 kunlik MA %s dan yuqorida)" % (round(ch_hi, dec), round(ma, dec))
    else:
        need = "Narx %s dan pastga tushishi kerak (20 soatlik breakout, 200 kunlik MA %s dan pastda)" % (round(ch_lo, dec), round(ma, dec))

    why = ""
    if closed_mkt:
        why = "Bozor yopiq"
    elif news:
        why = "Muhim yangilik vaqti: signal berilmaydi"
    elif not vol_ok:
        why = "Bozor sust (ATR past), harakat kutilmoqda"
    elif late:
        why = "Breakout allaqachon bo'lib o'tgan, kirish kech (%.1fN)" % ext
    elif not brk20:
        why = "Narx kanal chegarasiga hali yetmagan (%d pips qoldi)" % int(abs(now_price - lvl) / pip)
    elif score < P["min_score"]:
        why = "Ball past (%d/10)" % score

    signal_ok = (not why) and brk_ok and vol_ok and score >= P["min_score"]
    res.update({
        "bias": side, "score10": score, "pts": score, "checks": checks, "ready": ready,
        "zone": lvl, "sup": ch_lo, "res": ch_hi, "atr": N, "atr_ratio": (N / N_long if N_long > 0 else 1.0),
        "tp_pips": tp_pips, "sl_pips": sl_pips, "rr": round(tp_pips / max(1, sl_pips), 2),
        "need": "" if signal_ok else need, "trigger": 0.0 if signal_ok else trig,
        "trigger_dist": 0 if signal_ok else int(abs(now_price - trig) / pip), "why": why,
    })
    if signal_ok:
        res.update({"signal": side, "menu_type": PRO_MENU_STRONG if brk55 else PRO_MENU, "ready": 100})
    return res
