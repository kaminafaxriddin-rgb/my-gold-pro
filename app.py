import os
import time
from flask import Flask, render_template, jsonify, request
from config import (
    CACHE_TTL_SECONDS,
    BACKTEST_TTL_SECONDS,
    DEFAULT_ACCOUNT_TYPE,
    SIGNAL_CONFIG,
    XM_ACCOUNTS,
)
from strategy import analyze_xm_gold
from risk_manager import calculate_xm_position
from backtest import run_xm_gold_backtest
from journal import log_valid_signal, get_signal_history, get_trades, add_trade, update_trade, delete_trade
from telegram_bot import format_gold_telegram_message, send_telegram_message, maybe_send_auto_alert

app = Flask(__name__)

_DATA_CACHE = {}
_BT_CACHE = {"ts": 0.0, "account": None, "data": None}


@app.route("/")
def index():
    return render_template("index.html", xm_accounts=XM_ACCOUNTS)


@app.route("/api/health")
def health():
    return jsonify({"status": "ok", "asset": "XAU/USD", "broker": "XM"})


@app.route("/api/gold-data")
def api_gold_data():
    tf = request.args.get("tf", "15m")
    account = request.args.get("account", DEFAULT_ACCOUNT_TYPE)
    if account not in XM_ACCOUNTS:
        account = DEFAULT_ACCOUNT_TYPE

    try:
        balance = float(request.args.get("balance", SIGNAL_CONFIG["default_balance"]))
    except ValueError:
        balance = SIGNAL_CONFIG["default_balance"]

    try:
        risk_pct = float(request.args.get("risk", SIGNAL_CONFIG["default_risk_pct"]))
    except ValueError:
        risk_pct = SIGNAL_CONFIG["default_risk_pct"]

    try:
        offset = float(request.args.get("offset", 0.0))
    except ValueError:
        offset = 0.0

    now = time.time()
    cache_key = f"{tf}_{account}_{offset}"
    cached = _DATA_CACHE.get(cache_key)

    if cached and (now - cached["ts"] < CACHE_TTL_SECONDS):
        analysis = cached["data"]
    else:
        analysis = analyze_xm_gold(chart_tf=tf, account_type=account, price_offset=offset)
        _DATA_CACHE[cache_key] = {"ts": now, "data": analysis}
        log_valid_signal(analysis)

    risk_info = calculate_xm_position(
        balance=balance,
        risk_pct=risk_pct,
        sl_dist=analysis["setup"]["sl_dist"],
        account_type=account,
    )

    # Agar Render env da Telegram sozlangan bo'lsa, kuchli signalni avto-yuborish
    maybe_send_auto_alert(analysis, risk_info)

    # Backtest ni 1 soatda 1 marta yangilash
    if (
        _BT_CACHE["data"] is None
        or _BT_CACHE["account"] != account
        or (now - _BT_CACHE["ts"] > BACKTEST_TTL_SECONDS)
    ):
        _BT_CACHE["data"] = run_xm_gold_backtest(account_type=account)
        _BT_CACHE["account"] = account
        _BT_CACHE["ts"] = now

    return jsonify({
        **analysis,
        "risk": risk_info,
        "performance": _BT_CACHE["data"],
    })


@app.route("/api/history")
def api_history():
    return jsonify({"signals": get_signal_history()})


@app.route("/api/journal", methods=["GET", "POST"])
def api_journal():
    if request.method == "GET":
        return jsonify({"trades": get_trades()})
    payload = request.get_json(silent=True) or {}
    trade = add_trade(payload)
    return jsonify({"ok": True, "trade": trade})


@app.route("/api/journal/<trade_id>", methods=["PATCH", "DELETE"])
def api_journal_item(trade_id):
    if request.method == "DELETE":
        delete_trade(trade_id)
        return jsonify({"ok": True})
    payload = request.get_json(silent=True) or {}
    updated = update_trade(trade_id, payload.get("status", "WIN"), payload.get("pnl", 0.0))
    if not updated:
        return jsonify({"ok": False, "error": "Topilmadi"}), 404
    return jsonify({"ok": True, "trade": updated})


@app.route("/api/send-telegram", methods=["POST"])
def api_send_telegram():
    body = request.get_json(silent=True) or {}
    token = body.get("token", "")
    chat_id = body.get("chat_id", "")
    account = body.get("account", DEFAULT_ACCOUNT_TYPE)
    balance = float(body.get("balance", SIGNAL_CONFIG["default_balance"]))
    risk_pct = float(body.get("risk", SIGNAL_CONFIG["default_risk_pct"]))
    offset = float(body.get("offset", 0.0))

    analysis = analyze_xm_gold(chart_tf="15m", account_type=account, price_offset=offset)
    risk_info = calculate_xm_position(balance, risk_pct, analysis["setup"]["sl_dist"], account)
    msg = format_gold_telegram_message(analysis, risk_info)

    ok, info = send_telegram_message(msg, token=token, chat_id=chat_id)
    if ok:
        return jsonify({"ok": True, "message": info})
    return jsonify({"ok": False, "error": info}), 400


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
