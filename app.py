import os
import io
import urllib.request
import json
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
        "gemini-2.0-flash-lite",
        "gemini-1.5-flash",
        "gemini-1.5-pro"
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

def fetch_tf_candles(interval, rng, spot_price):
    host = "query1.finance." + "yahoo.com"
    url = f"https://{host}/v8/finance/chart/GC=F?interval={interval}&range={rng}"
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
        if spot_price and len(candles) > 0:
            diff = candles[-1][4] - spot_price
            for c in candles:
                c[1] -= diff
                c[2] -= diff
                c[3] -= diff
                c[4] -= diff
        return candles

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/speak')
def speak():
    text = request.args.get("text", "Signal tayyor")
    try:
        tts = gTTS(text=text, lang='tr')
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

@app.route('/chat', methods=['POST'])
def chat():
    if not client:
        return jsonify({"reply": "Xatolik: Render Environment bo'limida GEMINI_API_KEY kiritilmagan!"}), 500

    data = request.get_json(silent=True) or {}
    user_msg = data.get("message", "")
    market_info = data.get("market_info", "")

    prompt = (
        f"Sen XM Gold Pro ilovasining professional moliya va treyding bo'yicha AI maslahatchisisan.\n"
        f"Ilovadagi joriy XM GOLD# jonli bozor holati (agar foydalanuvchi oltin haqida so'rasa foydalan):\n{market_info}\n\n"
        f"Foydalanuvchi savoli: {user_msg}\n\n"
        f"Qoida: Agar foydalanuvchi Oltin (XM GOLD#) haqida so'rasa, yuqoridagi jonli ma'lumotlarga tayanib javob ber. "
        f"Agar Bitcoin (BTC), kriptovalyuta, boshqa valyutalar yoki umumiy mavzuda savol bersa, erkin va professional tarzda O'zbek tilida aniq javob ber."
    )

    text, err = ask_gemini(prompt)
    if text:
        return jsonify({"reply": text})
    return jsonify({"reply": f"AI javob berishda xatolik: {err}"}), 500

if __name__ == '__main__':
    port = int(os.environ.get("PORT", 5000))
    app.run(host='0.0.0.0', port=port)
