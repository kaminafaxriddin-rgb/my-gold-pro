import os
import io
import urllib.request
import json
from concurrent.futures import ThreadPoolExecutor
from flask import Flask, render_template, request, jsonify, send_file
from google import genai
from PIL import Image
from gtts import gTTS

app = Flask(__name__)

API_KEY = os.environ.get("GEMINI_API_KEY")
client = genai.Client(api_key=API_KEY) if API_KEY else None

def ask_gemini(contents):
    if not client:
        return None, "GEMINI_API_KEY kiritilmagan!"

    models_to_try = []
    try:
        for m in client.models.list():
            name = m.name.replace("models/", "")
            methods = getattr(m, "supported_actions", None) or getattr(m, "supported_generation_methods", None) or []
            if not methods or "generateContent" in methods:
                if "gemini" in name and not any(x in name for x in ["embedding", "tts", "audio", "imagen", "veo", "aqa"]):
                    models_to_try.append(name)
    except Exception:
        pass

    fallback = [
        "gemini-2.5-flash",
        "gemini-2.5-pro",
        "gemini-2.0-flash",
        "gemini-2.0-flash-lite"
    ]
    all_candidates = list(dict.fromkeys(models_to_try + fallback))

    last_err = "Ishlaydigan model topilmadi"
    for m in all_candidates:
        try:
            response = client.models.generate_content(model=m, contents=contents)
            if response and response.text:
                return response.text, None
        except Exception as e:
            last_err = f"[{m}]: {str(e)}"
            continue
    return None, last_err

def fetch_tf_candles(interval, rng, spot_price, symbol="GC=F"):
    host = "query1.finance." + "yahoo.com"
    url = f"https://{host}/v8/finance/chart/{symbol}?interval={interval}&range={rng}"
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req, timeout=8) as resp:
        raw = json.loads(resp.read().decode())
        res = raw["chart"]["result"][0]
        ts = res["timestamp"]
        quote = res["indicators"]["quote"][0]
        candles = []
        for i in range(len(ts)):
            if quote["close"][i] is not None:
                candles.append([
                    ts[i],
                    float(quote["open"][i]),
                    float(quote["high"][i]),
                    float(quote["low"][i]),
                    float(quote["close"][i]),
                    float(quote["volume"][i] or 100)
                ])
        candles = candles[-220:]
        if spot_price and len(candles) > 0 and candles[-1][4] > 0:
            ratio = spot_price / candles[-1][4]
            for c in candles:
                c[1] *= ratio
                c[2] *= ratio
                c[3] *= ratio
                c[4] *= ratio
        return candles

def ema_val(data, p):
    k = 2.0 / (p + 1)
    e = data[0]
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

XM_ASSETS = [
    {"xm": "GOLD# (XAUUSD)", "yf": "GC=F", "pip": 0.1, "dec": 2, "pip_usd": 1.0, "tp_pips": 250},
    {"xm": "SILVER# (XAGUSD)", "yf": "SI=F", "pip": 0.01, "dec": 3, "pip_usd": 5.0, "tp_pips": 80},
    {"xm": "OIL# (USOIL)", "yf": "CL=F", "pip": 0.01, "dec": 2, "pip_usd": 1.0, "tp_pips": 120},
    {"xm": "EURUSD#", "yf": "EURUSD=X", "pip": 0.0001, "dec": 5, "pip_usd": 10.0, "tp_pips": 45},
    {"xm": "GBPUSD#", "yf": "GBPUSD=X", "pip": 0.0001, "dec": 5, "pip_usd": 10.0, "tp_pips": 55},
    {"xm": "USDJPY#", "yf": "JPY=X", "pip": 0.01, "dec": 3, "pip_usd": 6.8, "tp_pips": 50},
    {"xm": "GBPJPY#", "yf": "GBPJPY=X", "pip": 0.01, "dec": 3, "pip_usd": 6.8, "tp_pips": 70},
    {"xm": "US30# (Dow)", "yf": "YM=F", "pip": 1.0, "dec": 1, "pip_usd": 1.0, "tp_pips": 200},
    {"xm": "US100# (Nasdaq)", "yf": "NQ=F", "pip": 1.0, "dec": 1, "pip_usd": 1.0, "tp_pips": 150},
    {"xm": "BTCUSD# (Bitcoin)", "yf": "BTC-USD", "pip": 1.0, "dec": 1, "pip_usd": 1.0, "tp_pips": 800}
]

def scan_single_asset(item):
    try:
        c_m15 = fetch_tf_candles("15m", "5d", None, item["yf"])
        c_h1 = fetch_tf_candles("1h", "1mo", None, item["yf"])
        if len(c_m15) < 70 or len(c_h1) < 60:
            return None

        h1_closes = [c[4] for c in c_h1[:-1]]
        h1_e20 = ema_val(h1_closes[-40:], 20)
        h1_e50 = ema_val(h1_closes[-60:], 50)
        h1_rsi = rsi_val(h1_closes, 14)
        h1_buy = (h1_closes[-1] > h1_e20 > h1_e50) and (50 < h1_rsi < 72)
        h1_sell = (h1_closes[-1] < h1_e20 < h1_e50) and (28 < h1_rsi < 50)

        closed = c_m15[:-1]
        closes = [c[4] for c in closed]
        highs = [c[2] for c in closed]
        lows = [c[3] for c in closed]
        opens = [c[1] for c in closed]
        vols = [c[5] for c in closed]

        last_c, last_o = closes[-1], opens[-1]
        prev_c, prev_o = closes[-2], opens[-2]

        e9 = ema_val(closes[-30:], 9)
        e20 = ema_val(closes[-60:], 20)
        e50 = ema_val(closes[-120:], 50)
        sma20 = sum(closes[-20:]) / 20.0
        rsi = rsi_val(closes, 14)
        macd = ema_val(closes[-40:], 12) - ema_val(closes[-60:], 26)
        h14 = max(highs[-14:])
        l14 = min(lows[-14:])
        stoch = ((last_c - l14) / (h14 - l14) * 100) if h14 != l14 else 50
        avg_v = sum(vols[-21:-1]) / 20.0
        vol_ok = vols[-1] >= avg_v * 0.9

        checks = [
            (last_c > e9, last_c < e9),
            (last_c > e20, last_c < e20),
            (last_c > e50, last_c < e50),
            (last_c > sma20, last_c < sma20),
            (e9 > e20, e9 < e20),
            (e20 > e50, e20 < e50),
            (53 < rsi < 66, 34 < rsi < 47),
            (macd > 0, macd < 0),
            (52 < stoch < 76, 24 < stoch < 48),
            (vol_ok and last_c > last_o and prev_c > prev_o, vol_ok and last_c < last_o and prev_c < prev_o)
        ]
        buy_score = sum(1 for b, _ in checks if b)
        sell_score = sum(1 for _, s in checks if s)

        atr_vals = [highs[i] - lows[i] for i in range(-14, 0)]
        atr = sum(atr_vals) / len(atr_vals)
        dyn_pips = max(int(item["tp_pips"] * 0.7), min(int(item["tp_pips"] * 1.5), int((atr * 2.6) / item["pip"])))
        sl_pips = max(14, int(dyn_pips * 0.5))

        signal = "WAIT"
        acc = max(buy_score, sell_score) * 10
        if buy_score >= 8 and h1_buy and (53 < rsi < 66):
            signal = "BUY"
            acc = min(98, buy_score * 10 + 5)
            tp = last_c + dyn_pips * item["pip"]
            sl = last_c - sl_pips * item["pip"]
        elif sell_score >= 8 and h1_sell and (34 < rsi < 47):
            signal = "SELL"
            acc = min(98, sell_score * 10 + 5)
            tp = last_c - dyn_pips * item["pip"]
            sl = last_c + sl_pips * item["pip"]
        else:
            tp = last_c
            sl = last_c

        dec = item["dec"]
        return {
            "name": f"{item['xm']} (H1+M15)" if signal != "WAIT" else item["xm"],
            "signal": signal,
            "accuracy": acc,
            "price": round(last_c, dec),
            "tp": round(tp, dec),
            "sl": round(sl, dec),
            "tp_pips": dyn_pips,
            "sl_pips": sl_pips,
            "pip_usd": item["pip_usd"]
        }
    except Exception:
        return None
def analyze_smart_money(item):
    try:
        c_h1 = fetch_tf_candles("1h", "1mo", None, item["yf"])
        if len(c_h1) < 80:
            return None
        closed = c_h1[:-1]
        closes = [c[4] for c in closed]
        opens = [c[1] for c in closed]
        highs = [c[2] for c in closed]
        lows = [c[3] for c in closed]
        vols = [c[5] for c in closed]

        c_h4 = []
        for i in range(0, len(closed) - 3, 4):
            grp = closed[i:i+4]
            c_h4.append(grp[-1][4])
        h4_e20 = ema_val(c_h4[-20:], 20) if len(c_h4) >= 20 else closes[-1]
        h4_up = c_h4[-1] > h4_e20

        last_c, last_o, last_h, last_l = closes[-1], opens[-1], highs[-1], lows[-1]
        prev_c = closes[-2]
        e20 = ema_val(closes[-40:], 20)
        e50 = ema_val(closes[-60:], 50)
        e200 = ema_val(closes[-150:], 200) if len(closes) >= 150 else e50

        avg_vol = sum(vols[-21:-1]) / 20.0
        vol_ratio = (vols[-1] / avg_vol) if avg_vol > 0 else 1.0
        prev_vol_ratio = (vols[-2] / avg_vol) if avg_vol > 0 else 1.0

        body = abs(last_c - last_o)
        upper_wick = last_h - max(last_c, last_o)
        lower_wick = min(last_c, last_o) - last_l
        atr = sum(highs[i] - lows[i] for i in range(-14, 0)) / 14.0

        buy_pts = 50
        buy_pts += 10 if last_c > e20 else -10
        buy_pts += 10 if e20 > e50 else -10
        buy_pts += 8 if last_c > e200 else -8
        buy_pts += 8 if h4_up else -8
        buy_pts += 6 if last_c > last_o else -6
        if lower_wick > body * 1.5 and vol_ratio >= 1.2:
            buy_pts += 10
        if upper_wick > body * 1.5 and vol_ratio >= 1.2:
            buy_pts -= 10

        buy_pct = max(5, min(95, buy_pts))
        sell_pct = 100 - buy_pct
        dec = item["dec"]

        tp_dist = round(atr * 2.2, dec)
        sl_dist = round(atr * 1.1, dec)

        if buy_pct >= 76 and vol_ratio >= 1.25 and h4_up:
            status = "ENTER_BUY"
            title = "🟢 BANKLAR KIRDI (KUCHLI BUY)"
            tp = round(last_c + tp_dist, dec)
            sl = round(last_c - sl_dist, dec)
            detail = (
                f"H1+H4 tasdiqlangan! Yirik kapital {round(last_c, dec)} da BUY ochdi (Hajm: {round(vol_ratio, 1)}x) | "
                f"TP: {tp} | SL: {sl}"
            )
        elif sell_pct >= 76 and vol_ratio >= 1.25 and not h4_up:
            status = "ENTER_SELL"
            title = "🔴 BANKLAR KIRDI (KUCHLI SELL)"
            tp = round(last_c - tp_dist, dec)
            sl = round(last_c + sl_dist, dec)
            detail = (
                f"H1+H4 tasdiqlangan! Yirik kapital {round(last_c, dec)} da SELL ochdi (Hajm: {round(vol_ratio, 1)}x) | "
                f"TP: {tp} | SL: {sl}"
            )
        elif (prev_vol_ratio >= 1.35 and vol_ratio < 0.8) or (44 <= buy_pct <= 56):
            status = "EXITED"
            title = "⚪ POZITSIYADAN CHIQDI (FOYDA OLINDI)"
            detail = f"Yirik o'yinchilar {round(prev_c, dec)} atrofida bitimlarni yopdi. Hozir bozor dam olmoqda, kirmang."
        else:
            status = "HOLDING"
            side = "BUY" if buy_pct > 55 else "SELL"
            h4_txt = "H4: BUY" if h4_up else "H4: SELL"
            title = f"🟡 KUZATUVDA ({side} | {h4_txt})"
            detail = f"Hajm kutilmoqda ({round(vol_ratio, 1)}x / min 1.3x kerak) | Narx: {round(last_c, dec)}"

        return {
            "name": item["xm"],
            "status": status,
            "title": title,
            "detail": detail,
            "buy_pct": buy_pct,
            "sell_pct": sell_pct,
            "price": round(last_c, dec)
        }
    except Exception:
        return None

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/speak')
def speak():
    text = request.args.get("text", "Signal tayyor")
    try:
        tts = gTTS(text=text, lang='ru')
        fp = io.BytesIO()
        tts.write_to_fp(fp)
        fp.seek(0)
        return send_file(fp, mimetype="audio/mpeg")
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/market')
def market():
    spot_price = None
    try:
        sq_host = "forex-data-feed." + "swissquote.com"
        sq_url = "https://" + sq_host + "/public-quotes/bboquotes/instrument/XAU/USD"
        req_sq = urllib.request.Request(sq_url, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req_sq, timeout=5) as r_sq:
            sq_data = json.loads(r_sq.read().decode())
            spot_price = float(sq_data[0]["spreadProfilePrices"][0]["bid"])
    except Exception:
        pass

    try:
        c_m5 = fetch_tf_candles("5m", "2d", spot_price)
        c_m15 = fetch_tf_candles("15m", "5d", spot_price)
        c_h1 = fetch_tf_candles("1h", "3mo", spot_price)
        c_h4 = []
        for i in range(0, len(c_h1) - 3, 4):
            grp = c_h1[i:i+4]
            c_h4.append([
                grp[0][0],
                grp[0][1],
                max(x[2] for x in grp),
                min(x[3] for x in grp),
                grp[-1][4],
                sum(x[5] for x in grp)
            ])
        return jsonify({
            "price": spot_price or c_m5[-1][4],
            "m5": c_m5,
            "m15": c_m15,
            "h1": c_h1,
            "h4": c_h4
        })
    except Exception as e:
        return jsonify({"error": f"Bozor ma'lumotida xato: {str(e)}"}), 500

@app.route('/scan')
def scan_markets():
    with ThreadPoolExecutor(max_workers=10) as ex:
        results = list(ex.map(scan_single_asset, XM_ASSETS))
    valid = [r for r in results if r is not None]
    valid.sort(key=lambda x: (0 if x["signal"] != "WAIT" else 1, -x["accuracy"]))
    return jsonify({"markets": valid})

@app.route('/smart')
def smart_money_route():
    with ThreadPoolExecutor(max_workers=10) as ex:
        results = list(ex.map(analyze_smart_money, XM_ASSETS))
    valid = [r for r in results if r is not None]
    order = {"ENTER_BUY": 0, "ENTER_SELL": 0, "EXITED": 1, "HOLDING": 2}
    valid.sort(key=lambda x: (order.get(x["status"], 3), -max(x["buy_pct"], x["sell_pct"])))
    return jsonify({"traders": valid})

@app.route('/analyze', methods=['POST'])
def analyze():
    if not client:
        return jsonify({"error": "Render Environment bo'limida GEMINI_API_KEY kiritilmagan!"}), 500
    if 'image' not in request.files:
        return jsonify({"error": "Rasm yuklanmadi"}), 400

    try:
        file = request.files['image']
        image = Image.open(io.BytesIO(file.read())).convert("RGB")
        image.thumbnail((800, 800))
    except Exception as e:
        return jsonify({"error": f"Rasm xatosi: {str(e)}"}), 400

    prompt = (
        "Sen Forex, Oltin (XAU/USD), Bitcoin (BTC) va barcha moliya bozorlari bo'yicha professional snayper treyderisan. "
        "Yuklangan grafik skrinshotini chuqur tahlil qil (shamchalar strukturasi, trend chiziqlari, support/resistance darajalari va likvidlik). "
        "Javobni O'zbek tilida aniq va qisqa formatda ber:\n\n"
        "AKTIV VA TAYMFREYM: [Rasmdan aniqlangan aktiv va vaqt]\n"
        "SIGNAL TURI: [BUY ↑ yoki SELL ↓ yoki KUTISH]\n"
        "KUTILAYOTGAN HARAKAT: [Pips yoki punktda]\n"
        "ANIQLIK: [Foizda va asosiy texnik sabab]\n"
        "KIRISH (Entry): [Aniq narx]\n"
        "STOP LOSS (SL): [Aniq narx]\n"
        "TAKE PROFIT (TP): [Aniq narx]\n"
        "TEXNIK SHARH: [2-3 gapda kuchli tahlil]"
    )

    payload = list((prompt, image))
    text, err = ask_gemini(payload)
    if text:
        return jsonify({"result": text})
    return jsonify({"error": f"AI tahlil xatosi: {err}"}), 500

@app.route('/tg', methods=['POST'])
def send_telegram():
    token = os.environ.get("TG_TOKEN")
    chat_id = os.environ.get("TG_CHAT_ID")
    if not token or not chat_id:
        return jsonify({"ok": False})
    data = request.get_json(silent=True) or {}
    msg = data.get("text", "")
    if not msg:
        return jsonify({"ok": False})
    try:
        tg_host = "api.telegram." + "org"
        url = f"https://{tg_host}/bot{token}/sendMessage"
        payload = json.dumps({"chat_id": chat_id, "text": msg}).encode("utf-8")
        req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=5)
        return jsonify({"ok": True})
    except Exception:
        return jsonify({"ok": False})

if __name__ == '__main__':
    port = int(os.environ.get("PORT", 5000))
    app.run(host='0.0.0.0', port=port)
