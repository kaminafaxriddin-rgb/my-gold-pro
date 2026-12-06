import os
import io
from fastapi import FastAPI, HTTPException, UploadFile, File, Form
from fastapi.responses import HTMLResponse
from google import genai
from PIL import Image
import settings, strategy, database

app = FastAPI()

ai_client = genai.Client(api_key=os.environ.get("GEMINI_API_KEY"))

SNIPER_PROMPT = """
Sen XM brokerida professional snayper treyder va texnik tahlilchisan.
Yuklangan grafik skrinshotini (XAUUSD oltin, BTCUSD bitkoin yoki valyuta juftligi ekanligini rasmning yuqori chap burchagidan o'zing aniqla) chuqur tahlil qil.

QOIDALAR:
1. Faqat eng kuchli, aniq (Snayper) va yuqori ehtimolli signal (80% dan yuqori) bo'lsagina savdo ber. Agar bozor noaniq yoki xavfli bo'lsa, "SIGNAL TURI: SIGNAL YO'Q (KUTISH)" deb yoz.
2. XM brokeri spredini hisobga olib, Stop Loss (SL) ni xavfsiz joyga qo'y.
3. Javobni FAQAT oddiy yozma matn (plain text) ko'rinishida ber (hech qanday *, #, jadval yoki murakkab belgilar ishlatma).
4. Har bir pip/punkt nishonini alohida qatorda aniq narxlar bilan yoz (100 dan 500 pipgacha).
5. Grafikdagi shamchalar va vaqt shkalasiga qarab, aynan QACHON (O'zbekiston vaqti bilan soat nechilarda) va QAYSI TAYMFREYMDAGI (masalan: M15, H1) shamcha yopilganda kuchli savdo kelishini aniq yoz.

ANIQ SHABLON:
AKTIV VA TAYMFREYM: (Masalan: XAUUSD / BTCUSD - M15 grafigi)
SIGNAL TURI: (BUY yoki SELL yoki KUTISH)
ANIQLIK DARAJASI: (Masalan: 89% - ULTRA SNAYPER)
SAVDO KELISH VAQTI: (Masalan: O'zbekiston vaqti bilan 19:45 - 20:30 oralig'ida, Amerika sessiyasida)
KIRISH NUQTASI (Entry): (Aniq narx)
STOP LOSS (SL): (XM spredi hisobga olingan aniq narx)

NISHONLAR (TAKE PROFIT):
100 PIPS: (Aniq narx)
200 PIPS: (Aniq narx)
300 PIPS: (Aniq narx)
400 PIPS: (Aniq narx)
500 PIPS: (Aniq narx)

YOZMA TAHLIL VA SAVDO VAQTI:
(Qachon va qaysi daraja buzilganda savdo kelishi, bitimni taxminan necha daqiqa yoki soatda yopish kerakligi haqida aniq o'zbekcha tushuntirish).
"""

def check_access(pin: str):
    if pin.strip() == settings.ADMIN_PASSWORD:
        return "ADMIN"
    if pin.strip() in database.get_users():
        return "USER"
    raise HTTPException(status_code=401, detail="Parol noto'g'ri")

@app.get("/api/data")
def get_market_data(pin: str):
    role = check_access(pin)
    result = strategy.run_sniper_engine(1000.0)
    if result["mode"] == "NEW":
        database.save_signal(result["signal"], result["report"])
    return {"role": role, "current": result, "history": database.get_history()}

@app.post("/api/close")
def close_trade(pin: str):
    if check_access(pin) != "ADMIN":
        raise HTTPException(status_code=403)
    database.close_active_trade()
    return {"status": "closed"}

@app.post("/api/analyze-shot")
async def analyze_shot(pin: str = Form(...), file: UploadFile = File(...)):
    check_access(pin)
    try:
        contents = await file.read()
        img = Image.open(io.BytesIO(contents))
        response = ai_client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=[img, SNIPER_PROMPT]
        )
        report_text = response.text
        database.save_signal("SKRINSHOT TAHLIL", report_text)
        return {"status": "ok", "report": report_text}
    except Exception as e:
        return {"status": "error", "report": f"Tahlilda xatolik: {str(e)}"}

HTML_PAGE = r"""<!DOCTYPE html>
<html lang="uz"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>XM Gold Pro</title>
<style>
body{background:#0b0e14;color:#f0f6fc;font-family:-apple-system,sans-serif;margin:0;padding:16px}
.card{background:#161b22;border:1px solid #30363d;border-radius:12px;padding:16px;margin-bottom:14px}
.header{text-align:center;color:#ffd700;font-weight:bold;font-size:19px}
.status-wait{background:#2d2410;border-color:#d29922;color:#e3b341;text-align:center;font-weight:bold}
.status-hold{background:#0f2e1d;border-color:#2ea043;color:#3fb950;text-align:center;font-weight:bold;font-size:17px}
.status-warn10{background:#3b230a;border-color:#f0883e;color:#ffa657;text-align:center;font-weight:bold;font-size:17px}
.status-close{background:#3d1114;border-color:#f85149;color:#ff7b72;text-align:center;font-weight:bold;font-size:18px}
input[type="text"]{width:100%;box-sizing:border-box;padding:12px;border-radius:8px;border:1px solid #30363d;background:#0d1117;color:#fff;font-size:16px;margin-top:6px}
button{width:100%;padding:12px;border-radius:8px;border:none;background:#ffd700;color:#000;font-weight:bold;font-size:15px;cursor:pointer;margin-top:10px}
.btn-danger{background:#da3633;color:#fff}
.btn-green{background:linear-gradient(90deg,#0ecb81,#02b570);color:#000;font-weight:800}
.nav{display:grid;grid-template-columns:repeat(4,1fr);gap:6px;margin-bottom:14px}
.nav button{background:#21262d;color:#c9d1d9;margin-top:0;font-size:11px;padding:10px 4px}
.nav button.active{background:#ffd700;color:#000}
.report{white-space:pre-line;line-height:1.65;font-size:14px}
.hidden{display:none}
.upload-box{border:2px dashed #ffd700;border-radius:12px;padding:20px;text-align:center;cursor:pointer;display:block;background:#0d1117}
#shot-preview{max-width:100%;max-height:200px;border-radius:8px;margin-top:10px;display:none}
.shot-result{border-left:5px solid #ffd700;background:#161b22}
.shot-buy{border-left:5px solid #0ecb81;background:linear-gradient(180deg,rgba(14,203,129,0.08),#161b22)}
.shot-sell{border-left:5px solid #f6465d;background:linear-gradient(180deg,rgba(246,70,93,0.08),#161b22)}
.c-buy{color:#0ecb81;font-weight:800}
.c-sell{color:#f6465d;font-weight:800}
.c-gold{color:#ffd700;font-weight:700}
.c-tp{color:#0ecb81;font-weight:600}
.c-sl{color:#f6465d;font-weight:700}
.copy-btn{width:auto;padding:5px 10px;font-size:12px;background:#21262d;color:#fff;margin:0;float:right}
</style></head><body>

<div id="login-screen" class="card"><div class="header">XM GOLD PRO — KIRISH</div>
<input type="text" id="pin-input" placeholder="Parolni yozing">
<button id="btn-login" onclick="login()">KIRISH</button>
<p id="login-err" style="color:#f85149;text-align:center"></p></div>

<div id="app-screen" class="hidden">
<div class="card header">XM GOLD PRO (100 - 500 PIPS)</div>
<div id="status-box" class="card status-wait">YUKLANMOQDA...</div>
<button id="close-btn" class="btn-danger hidden" style="margin-bottom:14px" onclick="finishTrade()">SAVDONI YOPDIM</button>

<div class="nav">
<button id="btn-live" class="active" onclick="showTab('live')">JONLI TAHLIL</button>
<button id="btn-shot" onclick="showTab('shot')">SKRINSHOT</button>
<button id="btn-hist" onclick="showTab('hist')">TARIX</button>
<button onclick="playAlarm(880)">OVOZ</button>
</div>

<div id="tab-live" class="card report">Yuklanmoqda...</div>

<div id="tab-shot" class="hidden">
  <div class="card">
    <label class="upload-box" for="shot-input">
      <div id="shot-label" style="color:#ffd700;font-weight:bold">📸 XM Grafik skrinshotini tanlang</div>
      <img id="shot-preview" src="">
    </label>
    <input type="file" id="shot-input" accept="image/*" style="display:none" onchange="prepImage(event)">
    <button id="btn-analyze" class="btn-green" onclick="sendShot()">SNAYPER TAHLIL QILISH</button>
  </div>
  <div id="shot-card" class="card shot-result">
    <div style="margin-bottom:10px;overflow:hidden">
      <span style="color:#8b949e;font-size:12px;font-weight:bold">SKRINSHOT NATIJASI</span>
      <button class="copy-btn" id="copy-btn" onclick="copyShot()">📋 Nusxalash</button>
    </div>
    <div id="shot-output" class="report">Skrinshot yuklang va tahlil tugmasini bosing...</div>
  </div>
</div>

<div id="tab-hist" class="card hidden">Tarix bo'sh.</div>
</div>

<script>
let userPin="",userRole="",lastMode="",last5Min=0,compressedBlob=null,rawShotText="";

function playAlarm(f=880){try{const c=new(window.AudioContext||window.webkitAudioContext)(),o=c.createOscillator();o.type='triangle';o.frequency.setValueAtTime(f,c.currentTime);o.connect(c.destination);o.start();o.stop(c.currentTime+0.8)}catch(e){}}

function login(){
  userPin=document.getElementById('pin-input').value.trim();
  document.getElementById('login-err').style.color="#ffd700";
  document.getElementById('login-err').innerText="Tekshirilmoqda, kuting...";
  fetchData(true);
}

function showTab(t){
  ['live','shot','hist'].forEach(x=>{
    document.getElementById('tab-'+x).classList.toggle('hidden',x!==t);
    document.getElementById('btn-'+x).classList.toggle('active',x===t);
  });
}

async function finishTrade(){await fetch('/api/close?pin='+encodeURIComponent(userPin),{method:'POST'});lastMode="";fetchData()}

function prepImage(e){
  const f=e.target.files[0];if(!f)return;
  const r=new FileReader();
  r.onload=function(ev){
    const img=new Image();
    img.onload=function(){
      const c=document.createElement("canvas"),s=Math.min(1,1000/img.width);
      c.width=img.width*s;c.height=img.height*s;
      c.getContext("2d").drawImage(img,0,0,c.width,c.height);
      c.toBlob(b=>{compressedBlob=b},"image/jpeg",0.85);
      const p=document.getElementById("shot-preview");
      p.src=ev.target.result;p.style.display="inline-block";
      document.getElementById("shot-label").innerText="Boshqa rasm tanlash";
    };
    img.src=ev.target.result;
  };
  r.readAsDataURL(f);
}

function colorize(t){
  return t
    .replace(/(AKTIV VA TAYMFREYM:.*)/g,'<span class="c-gold">$1</span>')
    .replace(/(SIGNAL TURI:.*BUY.*)/g,'<span class="c-buy">$1</span>')
    .replace(/(SIGNAL TURI:.*SELL.*)/g,'<span class="c-sell">$1</span>')
    .replace(/(SIGNAL TURI:.*KUTISH.*)/g,'<span class="c-gold">$1</span>')
    .replace(/(ANIQLIK DARAJASI:.*)/g,'<span class="c-gold">$1</span>')
    .replace(/(SAVDO KELISH VAQTI:.*)/g,'<span class="c-gold">$1</span>')
    .replace(/(KIRISH NUQTASI.*)/g,'<span class="c-gold">$1</span>')
    .replace(/(STOP LOSS.*)/g,'<span class="c-sl">$1</span>')
    .replace(/(100 PIPS:.*|200 PIPS:.*|300 PIPS:.*|400 PIPS:.*|500 PIPS:.*)/g,'<span class="c-tp">$1</span>')
    .replace(/(NISHONLAR \(TAKE PROFIT\):|YOZMA TAHLIL VA SAVDO VAQTI:)/g,'<span class="c-gold">$1</span>');
}

async function sendShot(){
  const out=document.getElementById("shot-output"),card=document.getElementById("shot-card"),btn=document.getElementById("btn-analyze");
  if(!compressedBlob){out.innerText="Iltimos, avval skrinshot tanlang!";return;}
  const fd=new FormData();
  fd.append("pin",userPin);
  fd.append("file",compressedBlob,"chart.jpg");
  btn.disabled=true;btn.innerText="XM SNAYPER TEKSHIRMOQDA...";
  card.className="card shot-result";
  out.innerText="Shamchalar, XM spredi va savdo vaqti tahlil qilinmoqda...";
  try{
    const r=await fetch("/api/analyze-shot",{method:"POST",body:fd});
    const d=await r.json();
    rawShotText=d.report;
    out.innerHTML=colorize(rawShotText);
    if(rawShotText.includes("BUY")){card.className="card shot-buy";playAlarm(950);}
    else if(rawShotText.includes("SELL")){card.className="card shot-sell";playAlarm(950);}
    fetchData();
  }catch(e){
    out.innerText="Xatolik yuz berdi: "+e.message;
  }finally{
    btn.disabled=false;btn.innerText="SNAYPER TAHLIL QILISH";
  }
}

function copyShot(){
  const txt=rawShotText||document.getElementById("shot-output").innerText;
  navigator.clipboard.writeText(txt);
  const b=document.getElementById("copy-btn");
  b.innerText="✅ Nusxalandi";
  setTimeout(()=>{b.innerText="📋 Nusxalash"},2000);
}

async function fetchData(first=false){
  try{
    const r=await fetch('/api/data?pin='+encodeURIComponent(userPin));
    if(r.status===401){
      document.getElementById('login-err').style.color="#f85149";
      document.getElementById('login-err').innerText="Parol noto'g'ri!";
      return;
    }
    const d=await r.json();
    userRole=d.role;
    if(first){
      document.getElementById('login-screen').classList.add('hidden');
      document.getElementById('app-screen').classList.remove('hidden');
      setInterval(fetchData,15000);
    }
    const c=d.current,s=document.getElementById('status-box'),cb=document.getElementById('close-btn');
    document.getElementById('tab-live').innerText=c.report;
    const now=Date.now();
    if(c.mode==="NEW"){s.className="card status-hold";s.innerText=c.tier+" PIPSLIK "+c.signal+" SIGNALI! ("+c.accuracy+"%)";if(userRole==="ADMIN")cb.classList.remove('hidden');if(lastMode!=="NEW")playAlarm(950);last5Min=now}
    else if(c.mode==="WARN_10M"){s.className="card status-warn10";s.innerText="YOPILISHIGA 10 DAQIQA QOLDI!";if(userRole==="ADMIN")cb.classList.remove('hidden');if(lastMode!=="WARN_10M")playAlarm(780)}
    else if(c.mode==="WARN_5M"){s.className="card status-close";s.innerText="YOPILISHIGA 5 DAQIQA QOLDI!";if(userRole==="ADMIN")cb.classList.remove('hidden');if(lastMode!=="WARN_5M")playAlarm(1050)}
    else if(c.mode==="CLOSE_NOW"){s.className="card status-close";s.innerText="SAVDONI HOZIROQ YOPING!";if(userRole==="ADMIN")cb.classList.remove('hidden');if(lastMode!=="CLOSE_NOW")playAlarm(1250)}
    else if(c.mode==="HOLD"){s.className="card status-hold";s.innerText="SAVDO DAVOM ETMOQDA — ISHLANG";if(userRole==="ADMIN")cb.classList.remove('hidden');if(now-last5Min>=300000){playAlarm(700);last5Min=now}}
    else{s.className="card status-wait";s.innerText="8 QAVATLI FILTR KUZATUVDA...";cb.classList.add('hidden')}
    lastMode=c.mode;
    if(d.history.length>0)document.getElementById('tab-hist').innerHTML=d.history.map(i=>'<div style="border-bottom:1px solid #30363d;padding-bottom:10px;margin-bottom:10px"><div style="color:#8b949e;font-size:13px">'+i.time+' - '+i.type+'</div><div class="report">'+i.report+'</div></div>').join("");
  }catch(e){
    document.getElementById('login-err').style.color="#f85149";
    document.getElementById('login-err').innerText="Server xatosi: "+e.message;
  }
}
</script></body></html>"""

@app.get("/", response_class=HTMLResponse)
def main_ui():
    return HTML_PAGE
