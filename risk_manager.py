import math
from config import XM_ACCOUNTS, DEFAULT_ACCOUNT_TYPE, SIGNAL_CONFIG


def calculate_xm_position(
    balance: float,
    risk_pct: float,
    sl_dist: float,
    account_type: str = DEFAULT_ACCOUNT_TYPE,
) -> dict:
    """
    XM Micro (1 lot = 1 oz, min 0.10 lot) va XM Standard (1 lot = 100 oz, min 0.01 lot)
    uchun aniq lot va foyda/zarar hisob-kitobi.
    """
    acc = XM_ACCOUNTS.get(account_type, XM_ACCOUNTS[DEFAULT_ACCOUNT_TYPE])
    contract_oz = acc["contract_size_oz"]
    min_lot = acc["min_lot"]
    step = acc["lot_step"]

    balance = max(1.0, float(balance))
    risk_pct = max(0.1, min(20.0, float(risk_pct)))
    sl_dist = max(1.0, float(sl_dist))

    target_risk_usd = balance * (risk_pct / 100.0)
    ideal_oz = target_risk_usd / sl_dist
    ideal_lot = ideal_oz / contract_oz

    # Step bo'yicha pastga yaxlitlash (masalan 0.01 qadam)
    floored_lot = math.floor(ideal_lot / step) * step
    lot_warning = None

    if floored_lot < min_lot:
        recommended_lot = min_lot
        actual_oz = recommended_lot * contract_oz
        actual_risk_usd = actual_oz * sl_dist
        actual_risk_pct = (actual_risk_usd / balance) * 100.0
        lot_warning = (
            f"Diqqat: Balans/Risk uchun ideal lot {ideal_lot:.2f}, lekin {acc['symbol']} da "
            f"minimal hajm {min_lot:.2f} lot. Real risk: ${actual_risk_usd:.2f} ({actual_risk_pct:.1f}%)."
        )
    else:
        recommended_lot = round(floored_lot, 2)
        actual_oz = recommended_lot * contract_oz
        actual_risk_usd = actual_oz * sl_dist
        actual_risk_pct = (actual_risk_usd / balance) * 100.0

    # Taqqoslash uchun Standard / Mini / Micro ekvivalentlari
    std_lot = round(ideal_oz / 100.0, 2)
    mini_lot = round(ideal_oz / 10.0, 2)
    micro_lot = round(ideal_oz / 1.0, 2)

    r1, r2, r3 = SIGNAL_CONFIG["tp_ratios"]
    tp1_usd = round(actual_risk_usd * r1, 2)
    tp2_usd = round(actual_risk_usd * r2, 2)
    tp3_usd = round(actual_risk_usd * r3, 2)

    return {
        "account_name": acc["name"],
        "xm_symbol": acc["symbol"],
        "contract_oz": contract_oz,
        "min_lot": min_lot,
        "recommended_lot": recommended_lot,
        "actual_oz": round(actual_oz, 2),
        "target_risk_usd": round(target_risk_usd, 2),
        "actual_risk_usd": round(actual_risk_usd, 2),
        "actual_risk_pct": round(actual_risk_pct, 2),
        "lot_warning": lot_warning,
        "equivalent_lots": {
            "standard": std_lot,
            "mini": mini_lot,
            "micro": micro_lot,
        },
        "projected_pnl": {
            "tp1": tp1_usd,
            "tp2": tp2_usd,
            "tp3": tp3_usd,
        },
    }
