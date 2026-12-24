"""
strategy.py — signal qoidalari (tarmoqsiz, sof funksiyalar).
Ham app.py (jonli), ham backtest.py (tarixiy sinov) shu fayldan foydalanadi,
shuning uchun backtest natijasi jonli signal mantig'i bilan bir xil bo'ladi.
"""
import os
from datetime import datetime, timezone, timedelta

try:
    from zoneinfo import ZoneInfo
    NY_TZ = ZoneInfo("America/New_York")
except Exception:
    NY_TZ = None

# Hamma chegaralar shu yerda. backtest.py ularni o'zgartirib sinab ko'ra oladi.
# Rejimlar: strict (eng qattiq), normal (tavsiya - kuchaytirilgan), relaxed (eng yumshoq).
COMMON = {
    "sl_atr_mult": 1.8,        # SL = ATR * shu son (shovqindan himoya uchun 1.5 -> 1.8)
    "min_rr_level": 1.4,       # TP yo'lidagi daraja bilan eng kam R:R
    "level_buffer_atr": 0.2,   # TP darajadan shuncha ATR oldin qo'yiladi
    "rr_super": 2.5,
    "rr_bank": 2.0,
    "rr_sniper": 2.0,
    "rr_fast": 1.5,
}
MODES = {
    "strict": {
        "ext_max_atr": 1.5,
        "exhaust_max_atr": 3.8,
        "pullback_touch_atr": 0.35,
        "min_score": 7,
        "min_rr_level": 1.5,
        "h1_need_cross": 1,
        "h1_rsi_lo": 38,
        "h1_rsi_hi": 62,
        "macro_gate": 2,
        "need_h4": 1,
        "min_adx": 22,
        "quiet_atr_ratio": 1.05,
        "normal_atr_ratio": 0.85,
    },
    "normal": {
        "ext_max_atr": 1.6,
        "exhaust_max_atr": 4.0,
        "pullback_touch_atr": 0.4,
        "min_score": 7,
        "h1_need_cross": 1,
        "h1_rsi_lo": 35,
        "h1_rsi_hi": 65,
        "macro_gate": 1,
        "need_h4": 1,
        "min_adx": 20,
        "quiet_atr_ratio": 1.00,
        "normal_atr_ratio": 0.80,
    },
    "relaxed": {
        "ext_max_atr": 2.4,
        "exhaust_max_atr": 6.0,
        "pullback_touch_atr": 0.7,
        "min_score": 6,
        "min_rr_level": 1.2,
        "h1_need_cross": 0,
        "h1_rsi_lo": 25,
        "h1_rsi_hi": 75,
        "macro_gate": 0,
        "need_h4": 0,
        "min_adx": 14,
        "quiet_atr_ratio": 0.85,
        "normal_atr_ratio": 0.65,
    },
}
PARAMS = {}
MODE_NAME = "normal"


def mode_params(name):
    """Rejim parametrlarining alohida nusxasi (backtest uchun)."""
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

# Muhim yangiliklar (Toshkent vaqti): "2026-12-22 18:30-19:30;2026-12-23 22:00-23:00"
NEWS_BLOCKS = os.environ.get("NEWS_BLOCKS", "")


def _mean(x):
    return sum(x) / len(x) if x else 0.0


def ema_val(data, p):
    if not data:
        return 0.0
    p = max(1, int(p))
    k = 2.0 / (p + 1)
    e = float(data[0])
    for x in data[1:]:
        e = float(x) * k + e * (1.0 - k)
    return e


def tr_list(cs):
    out = []
    for i in range(1, len(cs)):
        h, l, pc = cs[i][2], cs[i][3], cs[i - 1][4]
        out.append(max(h - l, abs(h - pc), abs(l - pc)))
    return out


def rsi_val(data, p=14):
    """Wilder (RMA) RSI — TradingView va MT5/XM bilan mos."""
    n = len(data)
    if n <= p:
        return 50.0
    gains, losses = [], []
    for i in range(1, n):
        d = data[i] - data[i - 1]
        gains.append(d if d > 0 else 0.0)
        losses.append(-d if d < 0 else 0.0)
    avg_g = sum(gains[:p]) / p
    avg_l = sum(losses[:p]) / p
    for i in range(p, len(gains)):
        avg_g = (avg_g * (p - 1) + gains[i]) / p
        avg_l = (avg_l * (p - 1) + losses[i]) / p
    if avg_l == 0:
        return 100.0 if avg_g > 0 else 50.0
    rs = avg_g / avg_l
    return 100.0 - (100.0 / (1.0 + rs))


def atr_val(cs, p=14):
    """Wilder (RMA) ATR — TradingView va MT5/XM bilan mos."""
    trs = tr_list(cs)
    if not trs:
        return 0.0
    if len(trs) < p:
        return _mean(trs)
    atr = _mean(trs[:p])
    for t in trs[p:]:
        atr = (atr * (p - 1) + t) / p
    return atr


def adx_val(cs, p=14):
    """Wilder ADX(14) — trend kuchini o'lchaydi (25+ kuchli trend, 20- flet)."""
    if len(cs) < p * 2 + 2:
        return 20.0
    trs, pdms, mdms = [], [], []
    for i in range(1, len(cs)):
        h, l = cs[i][2], cs[i][3]
        ph, pl, pc = cs[i - 1][2], cs[i - 1][3], cs[i - 1][4]
        up_move = h - ph
        dn_move = pl - l
        pdm = up_move if (up_move > dn_move and up_move > 0) else 0.0
        mdm = dn_move if (dn_move > up_move and dn_move > 0) else 0.0
        tr = max(h - l, abs(h - pc), abs(l - pc))
        trs.append(tr)
        pdms.append(pdm)
        mdms.append(mdm)
    tr_s = sum(trs[:p])
    pdm_s = sum(pdms[:p])
    mdm_s = sum(mdms[:p])
    dx_list = []
    for i in range(p, len(trs)):
        tr_s = tr_s - (tr_s / p) + trs[i]
        pdm_s = pdm_s - (pdm_s / p) + pdms[i]
        mdm_s = mdm_s - (mdm_s / p) + mdms[i]
        if tr_s <= 1e-12:
            dx_list.append(0.0)
            continue
        pdi = 100.0 * (pdm_s / tr_s)
        mdi = 100.0 * (mdm_s / tr_s)
        denom = pdi + mdi
        dx_list.append(100.0 * abs(pdi - mdi) / denom if denom > 1e-12 else 0.0)
    if len(dx_list) < p:
        return _mean(dx_list) if dx_list else 20.0
    adx = _mean(dx_list[:p])
    for dx in dx_list[p:]:
        adx = (adx * (p - 1) + dx) / p
    return round(adx, 1)


def find_levels(cs, k=3):
    """Shamlardan tayanch (pivot low) va qarshilik (pivot high) darajalarini topadi."""
    highs, lows = [], []
    if len(cs) < 2 * k + 1:
        return highs, lows
    for i in range(k, len(cs) - k):
        h, l = cs[i][2], cs[i][3]
        if all(h >= cs[j][2] for j in range(i - k, i + k + 1)):
            highs.append(h)
        if all(l <= cs[j][3] for j in range(i - k, i + k + 1)):
            lows.append(l)
    return highs, lows


def find_prev_day_levels(h1_closed, now_utc_ts):
    """Oldingi UTC kunning High va Low (PDH / PDL) darajalari."""
    if not h1_closed:
        return 0.0, 0.0
    today_start = int(now_utc_ts) - (int(now_utc_ts) % 86400)
    prev_start = today_start - 86400
    prev_bars = [c for c in h1_closed if prev_start <= c[0] < today_start]
    if len(prev_bars) < 4:
        older = [c for c in h1_closed if c[0] < today_start]
        prev_bars = older[-24:]
    if not prev_bars:
        return 0.0, 0.0
    return max(c[2] for c in prev_bars), min(c[3] for c in prev_bars)


def build_h4_closes(h1_closed):
    """H1 shamlarini haqiqiy UTC 4 soatlik chegaralar (00/04/08/12/16/20) bo'yicha yig'adi."""
    if not h1_closed:
        return []
    buckets = {}
    order = []
    for c in h1_closed:
        b = int(c[0]) // 14400
        if b not in buckets:
            order.append(b)
        buckets[b] = c[4]
    return [buckets[b] for b in order]


def _to_ny(dt):
    """Timezone-aware datetime'ni DST'ga mos America/New_York vaqtiga aylantiradi."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    if NY_TZ is not None:
        return dt.astimezone(NY_TZ)
    utc = dt.astimezone(timezone.utc)
    y = utc.year
    mar1_wd = datetime(y, 3, 1, tzinfo=timezone.utc).weekday()
    second_sun_mar = 1 + ((6 - mar1_wd) % 7) + 7
    dst_start = datetime(y, 3, second_sun_mar, 7, 0, tzinfo=timezone.utc)
    nov1_wd = datetime(y, 11, 1, tzinfo=timezone.utc).weekday()
    first_sun_nov = 1 + ((6 - nov1_wd) % 7)
    dst_end = datetime(y, 11, first_sun_nov, 6, 0, tzinfo=timezone.utc)
    offset_h = -4 if (dst_start <= utc < dst_end) else -5
    return utc + timedelta(hours=offset_h)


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


def is_gold_rollover(now_uz):
    """Gold (XAUUSD) kunlik tanaffus/rollover vaqti: 16:55–18:05 ET (spred keskin kengayadi)."""
    ny = _to_ny(now_uz)
    if ny.weekday() in (5, 6):
        return False
    mins = ny.hour * 60 + ny.minute
    return (16 * 60 + 55) <= mins <= (18 * 60 + 5)


def market_closed_at(sym, now_uz):
    """True, agar oltin bozori yopiq bo'lsa (BTC 24/7). AQSH DST'ga mos."""
    if sym == "BTC-USD":
        return False
    ny = _to_ny(now_uz)
    wd = ny.weekday()
    hr = ny.hour + ny.minute / 60.0
    if wd == 4 and hr >= 17.0:
        return True
    if wd == 5:
        return True
    if wd == 6 and hr < 18.0:
        return True
    return False


def decide_signal(item, c_m5, c_m15, c_h1, now_price, macro, now_uz, closed_mkt=False, params=None):
    """
    Barcha shamlar [ts, open, high, low, close, volume]. Har bir ro'yxatning OXIRGI shami
    hali yopilmagan (jonli) sham hisoblanadi.
    Qaytaradi: signal, menu_type, tp_pips, tp1_pips, sl_pips, dur_mins, score10, why, ...
    """
    P = params if params is not None else PARAMS
    sym, pip, dec = item["yf"], item["pip"], item["dec"]
    min_sl = item.get("min_sl", 60)
    res = {
        "signal": "WAIT", "menu_type": "⏳ YUQORI ANIQLIK KUTILMOQDA",
        "tp_pips": int(min_sl * 2), "tp1_pips": int(min_sl), "sl_pips": int(min_sl), "dur_mins": 60,
        "score10": 0, "pts": 0, "bias": "BUY", "why": "", "bank_active": False,
        "vol_ratio": 1.0, "atr": 0.0, "atr_ratio": 1.0, "adx": 20.0, "rr": 2.0,
        "checks": [], "ready": 0, "zone": 0.0, "sup": 0.0, "res": 0.0,
        "pdh": 0.0, "pdl": 0.0, "rollover": False,
        "need": "", "trigger": 0.0, "trigger_dist": 0
    }
    c_h1 = c_h1[-140:]
    if len(c_m15) < 64 or len(c_h1) < 55 or len(c_m5) < 36:
        res["why"] = "Ma'lumot yetarli emas"
        return res

    dxy = macro.get("dxy_dir", "NEUTRAL")
    us10 = macro.get("us10y_dir", "NEUTRAL")
    macro_ok = {"BUY": dxy != "UP" and us10 != "UP", "SELL": dxy != "DOWN" and us10 != "DOWN"}
    macro_both_opp = {"BUY": dxy == "UP" and us10 == "UP", "SELL": dxy == "DOWN" and us10 == "DOWN"}
    macro_sup = {"BUY": dxy == "DOWN" and us10 == "DOWN", "SELL": dxy == "UP" and us10 == "UP"}
    macro_gate_on = bool(item.get("macro_gate", True)) and P["macro_gate"] >= 1
    macro_allow = macro_ok if P["macro_gate"] >= 2 else {k: not v for k, v in macro_both_opp.items()}

    # ---------- H1 / H4 ----------
    h1_closed = c_h1[:-1]
    h1_c = [c[4] for c in h1_closed]
    h1_o = [c[1] for c in h1_closed]
    h1_h = [c[2] for c in h1_closed]
    h1_l = [c[3] for c in h1_closed]
    h1_v = [c[5] for c in h1_closed]
    h1_e20 = ema_val(h1_c[-60:], 20)
    h1_e50 = ema_val(h1_c[-120:], 50)
    h1_rsi = rsi_val(h1_c, 14)
    h1_atr = atr_val(h1_closed, 14)

    c_h4 = build_h4_closes(h1_closed)
    if len(c_h4) >= 22:
        h4_e20 = ema_val(c_h4[-40:], 20)
        h4_e20_prev = ema_val(c_h4[-42:-2], 20)
        h4_up = now_price > h4_e20 and h4_e20 >= h4_e20_prev
        h4_dn = now_price < h4_e20 and h4_e20 <= h4_e20_prev
    elif len(c_h4) >= 20:
        h4_e20 = ema_val(c_h4[-40:], 20)
        h4_up, h4_dn = now_price > h4_e20, now_price < h4_e20
    else:
        h4_up, h4_dn = h1_c[-1] > h1_e50, h1_c[-1] < h1_e50

    h1_e20_prev = ema_val(h1_c[-63:-3], 20) if len(h1_c) >= 25 else h1_e20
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
    vol_ratio = (real_vols[-1] / _mean(real_vols[:-1])) if len(real_vols) >= 5 else 1.1
    rng_h1 = max(1e-9, h1_h[-1] - h1_l[-1])
    strong_h1 = abs(h1_c[-1] - h1_o[-1]) / rng_h1 >= 0.42

    # ---------- M15 ----------
    m15c = c_m15[:-1]
    closes = [c[4] for c in m15c]
    highs = [c[2] for c in m15c]
    lows = [c[3] for c in m15c]
    opens = [c[1] for c in m15c]
    last_c, last_o = closes[-1], opens[-1]
    e9 = ema_val(closes[-40:], 9)
    e20 = ema_val(closes[-60:], 20)
    e50 = ema_val(closes[-120:], 50)
    rsi = rsi_val(closes, 14)
    macd = ema_val(closes[-50:], 12) - ema_val(closes[-80:], 26)
    buy_pts = sum([last_c > e9, last_c > e20, last_c > e50, e9 > e20, e20 > e50, (50 < rsi < 74), macd > 0, (last_c > last_o)])
    sell_pts = sum([last_c < e9, last_c < e20, last_c < e50, e9 < e20, e20 < e50, (26 < rsi < 50), macd < 0, (last_c < last_o)])

    atr = atr_val(m15c, 14)
    trs = tr_list(m15c)
    atr_long = _mean(trs[-60:])
    if atr <= 0:
        res["why"] = "ATR hisoblab bo'lmadi"
        return res
    atr_ratio = atr / atr_long if atr_long > 0 else 1.0
    adx = adx_val(m15c, 14)
    min_adx = P.get("min_adx", 0)
    adx_ok = (min_adx <= 0) or (adx >= min_adx)

    # ---------- M5 tasdiq (yopilgan sham tanasi >= 30% + EMA9) ----------
    m5c = c_m5[:-1]
    m5_e9 = ema_val([c[4] for c in m5c[-40:]], 9)
    m5_last = m5c[-1]
    m5_rng = max(1e-9, m5_last[2] - m5_last[3])
    m5_body = abs(m5_last[4] - m5_last[1]) / m5_rng
    m5_ok = {
        "BUY": m5_last[4] > m5_last[1] and m5_body >= 0.30 and now_price > m5_e9,
        "SELL": m5_last[4] < m5_last[1] and m5_body >= 0.30 and now_price < m5_e9,
    }

    rollover = (sym == "GC=F") and is_gold_rollover(now_uz)
    quiet = ((sym == "GC=F") and (3 <= now_uz.hour < 11)) or ((sym == "BTC-USD") and (now_uz.weekday() in (5, 6)))
    vol_floor = P["quiet_atr_ratio"] if quiet else P["normal_atr_ratio"]
    vol_ok = atr_ratio >= vol_floor
    news_blk = is_news_blocked(now_uz)

    sl_atr = max(min_sl, int(P["sl_atr_mult"] * atr / pip))

    # ---------- Tayanch / qarshilik (H1 + M15 + PDH/PDL) ----------
    lv_hi_h1, lv_lo_h1 = find_levels(h1_closed[-120:], k=3)
    lv_hi_m15, lv_lo_m15 = find_levels(m15c[-96:], k=3)
    lv_highs = lv_hi_h1 + lv_hi_m15
    lv_lows = lv_lo_h1 + lv_lo_m15
    pdh, pdl = find_prev_day_levels(h1_closed, c_h1[-1][0])
    if pdh:
        lv_highs.append(pdh)
    if pdl:
        lv_lows.append(pdl)
    sup = max([x for x in lv_lows if x < now_price], default=0.0)
    resi = min([x for x in lv_highs if x > now_price], default=0.0)
    sl_dist = sl_atr * pip
    lvl_buf = P["level_buffer_atr"] * max(atr, h1_atr * 0.5)
    # 20 ta M15 sham (5 soatlik struktura)
    rng_hi = max(highs[-20:])
    rng_lo = min(lows[-20:])

    def side_eval(side):
        b = side == "BUY"
        pts = buy_pts if b else sell_pts
        ext_atr = (now_price - e20) / atr
        touch = P["pullback_touch_atr"] * atr
        if b:
            ext_ok = ext_atr <= P["ext_max_atr"] and rsi < 68
            swing = (now_price - min(lows[-16:])) / atr
            # Oxirgi 3 ta yopilgan shamda (45 daq) EMA20 ga qaytish va hozir ham EMA9/20 ustida
            pullback = (
                any(lows[i] <= e20 + touch for i in range(-3, 0))
                and last_c > e9 and last_c > e20 and now_price > e9 and ext_atr <= 1.4
            )
            # Breakout: yopilgan sham + jonli narx 5 soatlik High ustida
            brk = last_c > rng_hi and now_price > rng_hi
        else:
            ext_ok = ext_atr >= -P["ext_max_atr"] and rsi > 32
            swing = (max(highs[-16:]) - now_price) / atr
            pullback = (
                any(highs[i] >= e20 - touch for i in range(-3, 0))
                and last_c < e9 and last_c < e20 and now_price < e9 and ext_atr >= -1.4
            )
            brk = last_c < rng_lo and now_price < rng_lo

        exh_ok = swing <= P["exhaust_max_atr"]
        brk = brk and abs(ext_atr) <= 1.5 and vol_ratio >= 1.25
        trigger = pullback or brk
        h4 = h4_up if b else h4_dn
        h1ok = h1_ok[side]
        if macro_gate_on:
            macro_bonus = int(macro_ok[side]) + int(macro_sup[side])
        else:
            macro_bonus = 1 + int(adx >= 22)
        score = min(10, round(pts / 8 * 3) + int(h4) + int(h1ok) + macro_bonus + int(trigger) + int(ext_ok and exh_ok) + int(m5_ok[side]))

        if b:
            room = (resi - now_price - lvl_buf) if resi else None
            lvl_ok = (room >= P["min_rr_level"] * sl_dist) if room is not None else (h1_rsi < 60)
        else:
            room = (now_price - sup - lvl_buf) if sup else None
            lvl_ok = (room >= P["min_rr_level"] * sl_dist) if room is not None else (h1_rsi > 40)

        reasons = []
        if not h1ok:
            reasons.append("H1 trend " + ("yuqoriga" if b else "pastga") + " emas yoki RSI chegarada")
        macro_pass = (not macro_gate_on) or macro_allow[side]
        if not macro_pass:
            reasons.append("Makro (DXY va US10Y) qarshi")
        if not ext_ok:
            reasons.append("Narx EMA20 dan juda uzoq yoki RSI haddan oshgan (kech)")
        if not exh_ok:
            reasons.append("Katta harakat allaqachon bo'lib o'tgan (kirish kech)")
        if not trigger:
            reasons.append("Pullback yoki yopilgan breakout tasdig'i yo'q")
        if not m5_ok[side]:
            reasons.append("M5 tasdiq yo'q")
        if not lvl_ok:
            reasons.append("TP yo'lida yaqin daraja (S/R yoki PDH/PDL) bor")
        if not adx_ok:
            reasons.append("Trend kuchsiz (ADX %.1f < %d)" % (adx, min_adx))
        if pts < 6:
            reasons.append("Indikatorlar kuchsiz (%d/8)" % pts)
        if not reasons and score < P["min_score"]:
            reasons.append("Ball past (%d/10)" % score)

        checks = [
            {"n": "H1 trend mos", "ok": bool(h1ok), "na": False},
            {"n": "H4 trend mos", "ok": bool(h4 or P["need_h4"] < 1), "na": False},
            {"n": ("Makro (DXY/US10Y) mos" if macro_ok[side] else "Makro aralash (biri qarshi), ball -1") if (macro_pass and macro_gate_on)
                  else ("Makro (BTC uchun hisoblanmaydi)" if not macro_gate_on else "Makro (DXY va US10Y) qarshi"),
             "ok": bool(macro_pass), "na": not macro_gate_on},
            {"n": "ADX trend kuchi (%.1f)" % adx, "ok": bool(adx_ok), "na": min_adx <= 0},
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
    elif rollover:
        why = "Oltin rollover vaqti (spred kengayadi): signal to'xtatildi"
    elif news_blk:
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
                if ((macro_sup[side] if macro_gate_on else (adx >= 25)) and vol_ratio >= 1.25 and S["pts"] >= 7):
                    chosen, cat, rr, dur = side, "💎 KUCHLI TREND SXEMASI (SUPER)", P["rr_super"], 120
                elif vol_ratio >= 1.4 and strong_h1 and h1_dir:
                    chosen, cat, rr, dur = side, "🏦 BANKLAR IMPULSI (BOSHLANG'ICH)", P["rr_bank"], 90
                else:
                    chosen, cat, rr, dur = side, "🎯 ULTRA SNAYPER", P["rr_sniper"], 90
            if chosen:
                tp_pips = int(sl_pips * rr)
                room = sides[chosen]["room"]
                if room is not None and room < tp_pips * pip:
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
        tp1_pips = max(1, min(int(sl_pips), int(tp_pips * 0.6)))
        res.update({
            "signal": chosen, "menu_type": cat,
            "tp_pips": int(tp_pips), "tp1_pips": int(tp1_pips), "sl_pips": int(sl_pips),
            "dur_mins": dur, "score10": sides[chosen]["score"], "pts": sides[chosen]["pts"],
            "bias": chosen, "bank_active": ("SUPER" in cat or "BANKLAR" in cat),
            "rr": round(tp_pips / max(1, sl_pips), 2)
        })
    else:
        res.update({
            "score10": sides[bias]["score"], "pts": sides[bias]["pts"], "bias": bias,
            "sl_pips": int(sl_atr), "tp1_pips": int(sl_atr), "tp_pips": int(sl_atr * 2),
            "rr": 2.0, "why": why
        })

    glob = [
        {"n": "Bozor faol (ATR yetarli)", "ok": bool(vol_ok), "na": False},
        {"n": "Rollover vaqti emas", "ok": not rollover, "na": sym != "GC=F"},
        {"n": "Yangilik vaqti emas", "ok": not news_blk, "na": False},
    ]
    checks = sides[res["bias"]]["checks"] + glob
    active_checks = [c for c in checks if not c.get("na")]
    ready = round(100 * sum(1 for c in active_checks if c["ok"]) / max(1, len(active_checks)))

    if chosen:
        need, trig = "", 0.0
    elif res["bias"] == "BUY":
        trig = rng_hi
        need = "Narx ~%s (EMA20) ga tushib qaytishi yoki %s dan yuqori yopilishi kerak" % (round(e20, dec), round(rng_hi, dec))
    else:
        trig = rng_lo
        need = "Narx ~%s (EMA20) ga ko'tarilib qaytishi yoki %s dan pastga yopilishi kerak" % (round(e20, dec), round(rng_lo, dec))

    res.update({
        "need": need, "trigger": trig, "trigger_dist": int(abs(now_price - trig) / pip) if trig else 0,
        "vol_ratio": vol_ratio, "atr": atr, "atr_ratio": atr_ratio, "adx": adx,
        "checks": checks, "zone": e20, "sup": sup, "res": resi,
        "pdh": round(pdh, dec) if pdh else 0.0, "pdl": round(pdl, dec) if pdl else 0.0,
        "rollover": rollover, "ready": ready
    })
    return res


# ====================================================================
#  PRO TREYDERLAR SXEMASI (Turtle Breakout + 200 kunlik MA)
# ====================================================================
PRO_PARAMS = {
    "ch_entry": 20,      # kirish kanali (H1 shamlar soni)
    "ch_long": 55,       # kuchli breakout kanali
    "atr_n": 20,         # N = ATR(20) H1
    "sl_n": 2.0,         # SL = 2N
    "tp_n": 4.0,         # TP = 4N (R:R 1:2)
    "ext_n": 0.6,        # breakoutdan keyin 0.6N dan oshsa, kech
    "min_vol": 0.7,      # N uzoq o'rtachaning 70% idan past bo'lsa sust
    "dur_mins": 1440,    # signal 24 soat amal qiladi
    "ma_days": 200,      # 200 kunlik MA
    "min_score": 6,
}
PRO_MENU = "🏆 PRO TREYDERLAR (TURTLE + 200 KUNLIK MA)"
PRO_MENU_STRONG = "🏆 PRO TREYDERLAR (TURTLE 55 KUCHLI + 200 KUNLIK MA)"


def decide_pro(item, c_h1, c_d1, now_price, now_uz, closed_mkt=False, params=None):
    """c_h1: soatlik, c_d1: kunlik shamlar. Har ro'yxatning oxirgi shami hali yopilmagan."""
    P = dict(PRO_PARAMS)
    if params:
        P.update(params)
    pip, dec = item["pip"], item["dec"]
    min_sl = int(item.get("min_sl", 60))
    res = {
        "signal": "WAIT", "menu_type": "⏳ PRO: YUQORI ANIQLIK KUTILMOQDA",
        "tp_pips": min_sl * 4, "tp1_pips": min_sl * 2, "sl_pips": min_sl * 2, "dur_mins": P["dur_mins"],
        "score10": 0, "pts": 0, "bias": "BUY", "why": "", "bank_active": False,
        "vol_ratio": 1.0, "atr": 0.0, "atr_ratio": 1.0, "adx": 20.0, "rr": 2.0,
        "checks": [], "ready": 0, "zone": 0.0, "sup": 0.0, "res": 0.0,
        "pdh": 0.0, "pdl": 0.0, "rollover": False,
        "need": "", "trigger": 0.0, "trigger_dist": 0
    }
    if len(c_h1) < P["ch_long"] + 12 or len(c_d1) < 60:
        res["why"] = "Ma'lumot yetarli emas (kunlik/soatlik)"
        return res

    h1 = c_h1[:-1]
    highs = [c[2] for c in h1]
    lows = [c[3] for c in h1]
    closes = [c[4] for c in h1]
    N = atr_val(h1, P["atr_n"])
    trs = tr_list(h1)
    N_long = _mean(trs[-60:])
    if N <= 0:
        res["why"] = "ATR hisoblab bo'lmadi"
        return res
    vol_ok = (N >= P["min_vol"] * N_long) if N_long > 0 else True
    adx = adx_val(h1, 14)

    ch_hi, ch_lo = max(highs[-P["ch_entry"]:]), min(lows[-P["ch_entry"]:])
    lg_hi, lg_lo = max(highs[-P["ch_long"]:]), min(lows[-P["ch_long"]:])
    d1c = [c[4] for c in c_d1[:-1]]
    n_ma = min(len(d1c), P["ma_days"])
    ma = _mean(d1c[-n_ma:])
    rsi = rsi_val(closes, 14)
    news = is_news_blocked(now_uz)
    rollover = (item["yf"] == "GC=F") and is_gold_rollover(now_uz)

    side = "BUY" if now_price > ma else "SELL"
    b = side == "BUY"
    lvl = ch_hi if b else ch_lo
    brk20 = now_price > ch_hi if b else now_price < ch_lo
    brk55 = now_price > lg_hi if b else now_price < lg_lo
    ext = ((now_price - lvl) if b else (lvl - now_price)) / N
    late = brk20 and ext > P["ext_n"]
    brk_ok = brk20 and not late
    mom = (50 < rsi < 85) if b else (15 < rsi < 50)
    score = 3 + 2 * int(brk20) + 2 * int(brk55) + int(vol_ok) + int(brk_ok) + int(mom)

    checks = [
        {"n": "200 kunlik MA bilan bir tomonda (%s)" % side, "ok": True, "na": False},
        {"n": "20 soatlik kanal breakout (kech emas)", "ok": bool(brk_ok), "na": False},
        {"n": "Bozor faol (ATR yetarli)", "ok": bool(vol_ok), "na": False},
        {"n": "Rollover vaqti emas", "ok": not rollover, "na": item["yf"] != "GC=F"},
        {"n": "Yangilik vaqti emas", "ok": not news, "na": False},
    ]
    active_checks = [c for c in checks if not c.get("na")]
    ready = round(100 * sum(1 for c in active_checks if c["ok"]) / max(1, len(active_checks)))

    sl_pips = max(min_sl, int(P["sl_n"] * N / pip))
    tp_pips = int(P["tp_n"] * N / pip)
    tp1_pips = sl_pips
    pdh, pdl = find_prev_day_levels(h1, c_h1[-1][0])
    trig = lvl
    if b:
        need = "Narx %s dan yuqori chiqishi kerak (20 soatlik breakout, %d kunlik MA %s dan yuqorida)" % (round(ch_hi, dec), n_ma, round(ma, dec))
    else:
        need = "Narx %s dan pastga tushishi kerak (20 soatlik breakout, %d kunlik MA %s dan pastda)" % (round(ch_lo, dec), n_ma, round(ma, dec))

    why = ""
    if closed_mkt:
        why = "Bozor yopiq"
    elif rollover:
        why = "Oltin rollover vaqti (spred kengayadi)"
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
        "zone": lvl, "sup": ch_lo, "res": ch_hi, "atr": N, "adx": adx,
        "atr_ratio": (N / N_long if N_long > 0 else 1.0),
        "pdh": round(pdh, dec) if pdh else 0.0, "pdl": round(pdl, dec) if pdl else 0.0,
        "rollover": rollover,
        "tp_pips": tp_pips, "tp1_pips": tp1_pips, "sl_pips": sl_pips,
        "rr": round(tp_pips / max(1, sl_pips), 2),
        "need": "" if signal_ok else need, "trigger": 0.0 if signal_ok else trig,
        "trigger_dist": 0 if signal_ok else int(abs(now_price - trig) / pip), "why": why,
    })
    if signal_ok:
        res.update({"signal": side, "menu_type": PRO_MENU_STRONG if brk55 else PRO_MENU, "ready": 100})
    return res


# ====================================================================
#  AI UCHUN ANIQ SNR ANALIZ (Zonalar, Retest, Entry / SL / TP1-TP3)
# ====================================================================
def _cluster_zones(prices, tol, candles_scan, kind):
    """Yaqin pivot narxlarni bitta SNR zonaga birlashtiradi va urinishlar sonini sanaydi."""
    if not prices:
        return []
    vals = sorted(float(x) for x in prices if x and x > 0)
    if not vals:
        return []
    groups = [[vals[0]]]
    for v in vals[1:]:
        if v - groups[-1][-1] <= tol:
            groups[-1].append(v)
        else:
            groups.append([v])
    zones = []
    scan = candles_scan[-100:]
    for g in groups:
        lo, hi = min(g), max(g)
        mid = sum(g) / len(g)
        pad = tol * 0.25
        touches = len(g)
        wick_hits = 0
        for c in scan:
            if kind == "R" and c[2] >= lo - pad and c[3] <= hi + pad:
                wick_hits += 1
            elif kind == "S" and c[3] <= hi + pad and c[2] >= lo - pad:
                wick_hits += 1
        zones.append({
            "lo": lo,
            "hi": hi,
            "mid": mid,
            "pivots": touches,
            "touches": max(touches, min(12, wick_hits)),
        })
    return zones


def analyze_snr(item, candles, now_price, macro=None, tf="15m", pdh=0.0, pdl=0.0):
    """
    candles: [[ts, o, h, l, c, v], ...] (oxirgi sham jonli).
    Qaytaradi: aniq SNR zonalar, retest holati, shartli Entry / SL / TP1 / TP2 / TP3.
    """
    dec = item["dec"]
    pip = item["pip"]
    min_sl_pips = int(item.get("min_sl", 60))
    macro = macro or {}

    if not candles or len(candles) < 30:
        return {"ok": False, "error": "SNR tahlil uchun shamchalar yetarli emas"}

    closed = candles[:-1] if len(candles) > 30 else candles[:]
    closes = [c[4] for c in closed]
    highs = [c[2] for c in closed]
    lows = [c[3] for c in closed]
    now_price = float(now_price or candles[-1][4])

    atr = atr_val(closed, 14)
    if atr <= 0:
        atr = max(pip * 10, (max(highs[-20:]) - min(lows[-20:])) / 10.0)
    adx = adx_val(closed, 14)
    rsi = rsi_val(closes, 14)
    e20 = ema_val(closes[-60:], 20)
    e50 = ema_val(closes[-120:], 50)

    k = 2 if len(closed) < 60 else 3
    lv_hi, lv_lo = find_levels(closed[-140:], k=k)
    if not pdh and not pdl and tf in ("5m", "15m", "30m", "1h"):
        pdh, pdl = find_prev_day_levels(closed, candles[-1][0])
    if pdh:
        lv_hi.append(float(pdh))
    if pdl:
        lv_lo.append(float(pdl))

    tol = max(atr * 0.45, pip * 6)
    res_zones = _cluster_zones(lv_hi, tol, closed, "R")
    sup_zones = _cluster_zones(lv_lo, tol, closed, "S")

    supports = [z for z in sup_zones if z["mid"] < now_price]
    resistances = [z for z in res_zones if z["mid"] > now_price]

    if not supports:
        lo_fb = min(lows[-30:])
        supports = [{"lo": lo_fb, "hi": lo_fb + tol * 0.25, "mid": lo_fb, "pivots": 1, "touches": 1}]
    if not resistances:
        hi_fb = max(highs[-30:])
        resistances = [{"lo": hi_fb - tol * 0.25, "hi": hi_fb, "mid": hi_fb, "pivots": 1, "touches": 1}]

    supports.sort(key=lambda z: now_price - z["mid"])
    resistances.sort(key=lambda z: z["mid"] - now_price)

    def _fmt_zone(z, idx, prefix):
        return {
            "label": f"{prefix}{idx}",
            "lo": round(z["lo"], dec),
            "hi": round(z["hi"], dec),
            "mid": round(z["mid"], dec),
            "touches": z["touches"],
        }

    top_sup = [_fmt_zone(z, i + 1, "S") for i, z in enumerate(supports[:3])]
    top_res = [_fmt_zone(z, i + 1, "R") for i, z in enumerate(resistances[:3])]
    near_s = top_sup[0]
    near_r = top_res[0]

    dxy = macro.get("dxy_dir", "NEUTRAL")
    us10 = macro.get("us10y_dir", "NEUTRAL")
    buy_bias_pts = int(now_price > e20) + int(e20 > e50) + int(rsi > 50)
    sell_bias_pts = int(now_price < e20) + int(e20 < e50) + int(rsi < 50)
    if item.get("macro_gate", True):
        if dxy == "DOWN":
            buy_bias_pts += 1
        elif dxy == "UP":
            sell_bias_pts += 1
        if us10 == "DOWN":
            buy_bias_pts += 1
        elif us10 == "UP":
            sell_bias_pts += 1

    dist_s = abs(now_price - near_s["mid"])
    dist_r = abs(near_r["mid"] - now_price)
    in_sup = (near_s["lo"] - tol * 0.4) <= now_price <= (near_s["hi"] + tol * 0.4)
    in_res = (near_r["lo"] - tol * 0.4) <= now_price <= (near_r["hi"] + tol * 0.4)

    if in_res and not in_sup:
        zone_status = f"Qarshilik zonasi ({near_r['label']}: {near_r['lo']}-{near_r['hi']}) qayta sinovida"
        side = "SELL"
    elif in_sup and not in_res:
        zone_status = f"Tayanch zonasi ({near_s['label']}: {near_s['lo']}-{near_s['hi']}) qayta sinovida"
        side = "BUY"
    else:
        side = "BUY" if buy_bias_pts >= sell_bias_pts else "SELL"
        if dist_r < dist_s:
            zone_status = f"Qarshilikka ({near_r['label']}: {near_r['mid']}) yaqinroq"
        else:
            zone_status = f"Tayanchga ({near_s['label']}: {near_s['mid']}) yaqinroq"

    min_sl_dist = min_sl_pips * pip if tf in ("1m", "5m", "15m") else atr * 1.2
    entry = round(now_price, dec)

    if side == "BUY":
        sl_raw = min(now_price - atr * 1.4, near_s["lo"] - atr * 0.25)
        sl_dist = max(min_sl_dist, now_price - sl_raw)
        if sl_dist > atr * 3.2:
            sl_dist = max(min_sl_dist, atr * 1.8)
        sl = round(now_price - sl_dist, dec)
        tp1_cand = near_r["lo"] - atr * 0.1 if near_r["lo"] > now_price + sl_dist * 0.6 else now_price + sl_dist * 1.0
        tp1 = round(max(now_price + sl_dist * 0.8, min(tp1_cand, now_price + sl_dist * 1.5)), dec)
        tp2 = round(now_price + max(sl_dist * 1.8, atr * 2.4), dec)
        tp3 = round(now_price + max(sl_dist * 2.6, atr * 3.6), dec)
    else:
        sl_raw = max(now_price + atr * 1.4, near_r["hi"] + atr * 0.25)
        sl_dist = max(min_sl_dist, sl_raw - now_price)
        if sl_dist > atr * 3.2:
            sl_dist = max(min_sl_dist, atr * 1.8)
        sl = round(now_price + sl_dist, dec)
        tp1_cand = near_s["hi"] + atr * 0.1 if near_s["hi"] < now_price - sl_dist * 0.6 else now_price - sl_dist * 1.0
        tp1 = round(min(now_price - sl_dist * 0.8, max(tp1_cand, now_price - sl_dist * 1.5)), dec)
        tp2 = round(now_price - max(sl_dist * 1.8, atr * 2.4), dec)
        tp3 = round(now_price - max(sl_dist * 2.6, atr * 3.6), dec)

    def _rr(tp_price):
        return round(abs(tp_price - entry) / max(1e-9, abs(entry - sl)), 2)

    trend_txt = "Ko'tarilish (Bullish)" if (now_price > e20 > e50) else (
        "Pasayish (Bearish)" if (now_price < e20 < e50) else "Aralash / Flet"
    )
    return {
        "ok": True,
        "tf": tf,
        "price": round(now_price, dec),
        "side": side,
        "trend": trend_txt,
        "zone_status": zone_status,
        "in_zone": bool(in_sup or in_res),
        "entry": entry,
        "sl": sl,
        "tp1": tp1,
        "tp2": tp2,
        "tp3": tp3,
        "sl_pips": int(round(abs(entry - sl) / pip)),
        "tp1_pips": int(round(abs(tp1 - entry) / pip)),
        "tp2_pips": int(round(abs(tp2 - entry) / pip)),
        "tp3_pips": int(round(abs(tp3 - entry) / pip)),
        "rr1": _rr(tp1),
        "rr2": _rr(tp2),
        "rr3": _rr(tp3),
        "atr": round(atr, dec),
        "adx": round(adx, 1),
        "rsi": round(rsi, 1),
        "ema20": round(e20, dec),
        "ema50": round(e50, dec),
        "pdh": round(pdh, dec) if pdh else 0.0,
        "pdl": round(pdl, dec) if pdl else 0.0,
        "supports": top_sup,
        "resistances": top_res,
        "near_support": near_s,
        "near_resistance": near_r,
    }
