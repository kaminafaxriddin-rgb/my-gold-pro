import os
from flask import Flask, render_template, request, jsonify
from google import genai
from PIL import Image
import io

app = Flask(__name__)

API_KEY = os.environ.get("GEMINI_API_KEY")
client = genai.Client(api_key=API_KEY) if API_KEY else None

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/analyze', methods=['POST'])
def analyze():
    if not client:
        return jsonify({"error": "Render Environment bo'limida GEMINI_API_KEY (AIzaSy...) kiritilmagan!"}), 500
    
    if 'image' not in request.files:
        return jsonify({"error": "Rasm yuklanmadi"}), 400

    file = request.files['image']
    image = Image.open(io.BytesIO(file.read()))

    prompt = """
    Sen professional treyding mutaxassisisan. Yuklangan grafik skrinshotini diqqat bilan tahlil qil.
    Hech qachon bir xil shablon javob berma, faqat rasmdagi haqiqiy shamchalar, trend va darajalarga qara.
    Javobni O'zbek tilida aniq formatda ber:

    AKTIV VA TAYMFREYM: [Rasmdan aniqlangan aktiv va vaqt]
    SIGNAL TURI: [BUY ↑ yoki SELL ↓ yoki KUTISH]
    KUTILAYOTGAN PIPS: [+150 / +250 / +500 pips]
    ANIQLIK: [Foizda va sababi]
    KIRISH (Entry): [Aniq narx]
    STOP LOSS (SL): [Aniq narx]
    TAKE PROFIT (TP): [Aniq narx]
    TEXNIK SHARH: [2-3 gapda aniq sabab]
    """

    try:
        response = client.models.generate_content(
            model='gemini-2.5-flash',
            contents=
        )
        return jsonify({"result": response.text})
    except Exception as e:
        return jsonify({"error": f"Xatolik: {str(e)}"}), 500

@app.route('/chat', methods=['POST'])
def chat():
    if not client:
        return jsonify({"reply": "Xatolik: Render Environment bo'limida GEMINI_API_KEY (AIzaSy...) kiritilmagan!"}), 500

    data = request.json
    user_msg = data.get("message", "")
    market_info = data.get("market_info", "")

    prompt = f"""
    Sen XM Gold Pro ilovasining professional AI treyding yordamchisisan.
    Ayni damdagi jonli bozor holati: {market_info}
    Foydalanuvchi savoli: "{user_msg}"
    
    Yuqoridagi jonli narx va 16 ta indikator ma'lumotlariga tayangan holda foydalanuvchiga O'zbek tilida qisqa, aniq va foydali javob yoz.
    """

    try:
        response = client.models.generate_content(
            model='gemini-2.5-flash',
            contents=prompt
        )
        return jsonify({"reply": response.text})
    except Exception as e:
        return jsonify({"reply": f"AI javob berishda xatolik: {str(e)}"}), 500

if __name__ == '__main__':
    port = int(os.environ.get("PORT", 5000))
    app.run(host='0.0.0.0', port=port)
