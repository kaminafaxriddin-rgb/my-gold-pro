import os
import io
import urllib.request
import json
from flask import Flask, render_template, request, jsonify
from google import genai
from PIL import Image

app = Flask(__name__)

API_KEY = os.environ.get("GEMINI_API_KEY")
client = genai.Client(api_key=API_KEY) if API_KEY else None

def ask_gemini(contents):
    available = []
    try:
        for m in client.models.list():
            name = m.name.replace("models/", "")
            if "flash" in name and "tts" not in name and "image" not in name and "audio" not in name:
                available.append(name)
    except Exception:
        pass

    candidates = available + ["gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-3.0-flash", "gemini-flash-latest"]
    last_err = ""
    for m in dict.fromkeys(candidates):
        try:
            response = client.models.generate_content(model=m, contents=contents)
            return response.text, None
        except Exception as e:
            last_err = str(e)
            continue
    return None, last_err

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/market')
def market():
    # 1. XM GOLD# bilan bir xil Spot XAU/USD jonli narxini olish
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

    # 2. 15-daqiqalik shamchalarni olish va XM GOLD# Spot narxiga 1:1 moslashtirish
    host = "query1.finance." + "yahoo.com"
    url = "https://" + host + "/v8/finance/chart/GC=F?interval=15m&range=5d"
    try:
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
            if len(candles) > 50:
                candles = candles[-250:]
                if spot_price:
                    diff = candles[-1][4] - spot_price
                    for c in candles:
                        c[1] -= diff
                        c[2] -= diff
                        c[3] -= diff
                        c[4] -= diff
                return jsonify({"candles": candles})
    except Exception:
        pass
    return jsonify({"error": "XM Spot bozor ma'lumotini olishda xatolik"}), 500

@app.route('/analyze', methods=['POST'])
def analyze():
    if not client:
        return jsonify({"error": "Render Environment bo'limida GEMINI_API_KEY kiritilmagan!"}), 500
    if 'image' not in request.files:
        return jsonify({"error": "Rasm yuklanmadi"}), 400

    file = request.files['image']
    image = Image.open(io.BytesIO(file.read()))

    prompt = (
        "Sen XM brokeri va GOLD# (XAU/USD) bo'yicha professional treyding mutaxassisisan. Yuklangan grafik skrinshotini diqqat bilan tahlil qil. "
        "Hech qachon bir xil shablon javob berma, faqat rasmdagi haqiqiy shamchalar, trend va darajalarga qara. "
        "Javobni O'zbek tilida aniq formatda ber:\n\n"
        "AKTIV VA TAYMFREYM: [Rasmdan aniqlangan aktiv va vaqt]\n"
        "SIGNAL TURI: [BUY ↑ yoki SELL ↓ yoki KUTISH]\n"
        "KUTILAYOTGAN PIPS: [+150 / +250 / +500 pips]\n"
        "ANIQLIK: [Foizda va sababi]\n"
        "KIRISH (Entry): [Aniq narx]\n"
        "STOP LOSS (SL): [Aniq narx]\n"
        "TAKE PROFIT (TP): [Aniq narx]\n"
        "TEXNIK SHARH: [2-3 gapda aniq sabab]"
    )

    items = list((prompt, image))
    text, err = ask_gemini(items)
    if text:
        return jsonify({"result": text})
    return jsonify({"error": f"AI tahlil xatosi: {err}"}), 500

@app.route('/chat', methods=['POST'])
def chat():
    if not client:
        return jsonify({"reply": "Xatolik: Render Environment bo'limida GEMINI_API_KEY kiritilmagan!"}), 500

    data = request.json
    user_msg = data.get("message", "")
    market_info = data.get("market_info", "")

    prompt = (
        f"Sen XM Gold Pro ilovasining professional AI treyding yordamchisisan.\n"
        f"Ayni damdagi XM GOLD# jonli bozor holati: {market_info}\n"
        f"Foydalanuvchi savoli: {user_msg}\n\n"
        f"Yuqoridagi jonli narx va 16 ta indikator ma'lumotlariga tayangan holda foydalanuvchiga O'zbek tilida qisqa, aniq va foydali javob yoz."
    )

    text, err = ask_gemini(prompt)
    if text:
        return jsonify({"reply": text})
    return jsonify({"reply": f"AI javob berishda xatolik: {err}"}), 500

if __name__ == '__main__':
    port = int(os.environ.get("PORT", 5000))
    app.run(host='0.0.0.0', port=port)
