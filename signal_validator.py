from config import SIGNAL_CONFIG


def validate_gold_signal(
    raw_signal: str,
    composite_score: int,
    mtf: dict,
    adx_1h: float,
    session_info: dict,
    news_info: dict,
    levels: dict,
    sl_dist: float,
    spread: float,
) -> dict:
    """
    Yolg'on signallarni to'sib qoluvchi 6 bosqichli sifat nazorati.
    """
    reasons = []
    passed = True
    final_signal = raw_signal

    # 1. Bozor yopiq yoki XM Rollover tekshiruvi
    if not session_info.get("is_tradable", True):
        passed = False
        reasons.append(f"Savdo bloklangan: {session_info.get('session')}")

    # 2. Kuchli USD yangiligi tekshiruvi
    if news_info.get("is_danger", False):
        passed = False
        reasons.append(news_info.get("reason", "USD yangiligi yaqin"))

    # 3. ADX (Flet / yonlama bozor) filtri
    min_adx = SIGNAL_CONFIG["min_adx_trend"]
    if adx_1h < min_adx:
        passed = False
        reasons.append(f"Bozor fletda (1H ADX = {adx_1h:.1f} < {min_adx})")

    # 4. Katta taymfreymlar bilan qarama-qarshi kelmaslik (1D va 4H)
    sig_4h = mtf["4H"]["signal"]
    sig_1d = mtf["1D"]["signal"]
    if raw_signal == "BUY" and (sig_4h == "SELL" and sig_1d == "SELL"):
        passed = False
        reasons.append("4H va 1D trendi pasayishda (SELL) — qarshi BUY berilmaydi")
    elif raw_signal == "SELL" and (sig_4h == "BUY" and sig_1d == "BUY"):
        passed = False
        reasons.append("4H va 1D trendi o'sishda (BUY) — qarshi SELL berilmaydi")

    # 5. Qarshilik/Qo'llab-quvvatlashga taqalib qolmaslik (Minimal R:R yo'li)
    min_obstacle_dist = sl_dist * SIGNAL_CONFIG["min_rr_to_obstacle"]
    if raw_signal == "BUY" and levels["dist_to_res"] < min_obstacle_dist:
        passed = False
        reasons.append(
            f"Yuqorida yaqin qarshilik bor (${levels['nearest_resistance']} — atigi ${levels['dist_to_res']} masofa)"
        )
    elif raw_signal == "SELL" and levels["dist_to_sup"] < min_obstacle_dist:
        passed = False
        reasons.append(
            f"Pastda yaqin tayanch bor (${levels['nearest_support']} — atigi ${levels['dist_to_sup']} masofa)"
        )

    # 6. XM Spred xavfsizligi (TP1 spreddan kamida 6 barobar katta bo'lishi shart)
    tp1_dist = sl_dist * SIGNAL_CONFIG["tp_ratios"][0]
    if tp1_dist < spread * 6:
        passed = False
        reasons.append("Spredga nisbatan harakat kichik")

    if raw_signal == "HOLD":
        if not reasons:
            reasons.append(f"Signal kuchi yetarli emas (Ball: {composite_score}/100)")
        final_signal = "HOLD"
    elif not passed:
        final_signal = "HOLD"
    else:
        reasons.append(f"Barcha filtrlar tasdiqlandi (ADX: {adx_1h:.1f}, {session_info.get('session')})")

    return {
        "final_signal": final_signal,
        "raw_signal": raw_signal,
        "is_valid": passed and final_signal in ("BUY", "SELL"),
        "reasons": reasons,
    }
