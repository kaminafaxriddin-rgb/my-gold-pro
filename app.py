from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
import settings, strategy, database

app = FastAPI()

def check_access(pin: str):
    if pin.strip() == settings.ADMIN_PASSWORD:
        return "ADMIN"
    if pin.strip() in database.get_users():
        return "USER"
    raise HTTPException(status_code=401, detail="Parol noto'g'ri")

@app.get("/api/data")
def get_market_data(pin: str, balance: float = 1000.0):
    role = check_access(pin)
    result = strategy.run_sniper_engine(balance)
    if result["mode"] == "NEW":
        database.save_signal(result["signal"], result["report"])
    return {"role": role, "current": result, "history": database.get_history(), "users": database.get_users() if role == "ADMIN" else {}}

@app.post("/api/close")
def close_trade(pin: str):
    if check_access(pin) != "ADMIN": raise HTTPException(status_code=403)
    database.close_active_trade()
    return {"status": "closed"}

@app.post("/api/users/add")
def api_add_user(pin: str, new_key: str, name: str):
    if check_access(pin) != "ADMIN": raise HTTPException(status_code=403)
    database.add_user(new_key, name)
    return {"status": "added"}

@app.post("/api/users/del")
def api_del_user(pin: str, target_key: str):
    if check_access(pin) != "ADMIN": raise HTTPException(status_code=403)
    database.remove_user(target_key)
    return {"status": "deleted"}

HTML_PAGE = r"""<!DOCTYPE html>
<html lang="uz"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>XM Gold Pro</title>
<style>
body{background:#0b0e14;color:#f0f6fc;font-family:sans-serif;margin:0;padding:16px}
.card{background:#161b22;border:1px solid #30363d;border-radius:10px;padding:16px;margin-bottom:14px}
.header{text-align:center;color:#ffd700;font-weight:bold;font-size:19px}
.status-wait{background:#2d2410;border-color:#d29922;color:#e3b341;text-align:center;font-weight:bold}
.status-hold{background:#0f2e1d;border-color:#2ea043;color:#3fb950;text-align:center;font-weight:bold;font-size:17px}
.status-warn10{background:#3b230a;border-color:#f0883e;color:#ffa657;text-align:center;font-weight:bold;font-size:17px}
.status-close{background:#3d1114;border-color:#f85149;color:#ff7b72;text-align:center;font-weight:bold;font-size:18px}
input{width:100%;box-sizing:border-box;padding:12px;border-radius:8px;border:1px solid #30363d;background:#0d1117;color:#fff;font-size:16px;margin-top:6px}
button{width:100%;padding:12px;border-radius:8px;border:none;background:#ffd700;color:#000;font-weight:bold;font-size:15px;cursor:pointer;margin-top:10px}
.btn-danger{background:#da3633;color:#fff}
.nav{display:flex;gap:6px;margin-bottom:14px}
.nav button{background:#21262d;color:#c9d1d9;margin-top:0;font-size:12px;padding:10px 6px}
.nav button.active{background:#ffd700;color:#000}
.report{white-space:pre-line;line-height:1.65;font-size:15px}
.hidden{display:none}
.user-row{display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid #30363d;padding:8px 0}
</style></head><body>
<div id="login-screen" class="card"><div class="header">XM GOLD PRO — KIRISH</div>
<input type="text" id="pin-input" placeholder="Parolni yozing (ADMIN2026)">
<button id="btn-login" onclick="login()">KIRISH</button>
<p id="login-err" style="color:#f85149;text-align:center"></p></div>
<div id="app-screen" class="hidden"><div class="card header">XM GOLD PRO (100 - 500 PIPS)</div>
<div id="status-box" class="card status-wait">YUKLANMOQDA...</div>
<div class="card"><label style="color:#8b949e;font-size:14px">XM Balansingiz ($):</label>
<input type="number" id="balance" value="1000" onchange="fetchData()">
<button id="close-btn" class="btn-danger hidden" onclick="finishTrade()">SAVDONI YOPDIM</button></div>
<div class="nav"><button id="btn-live" class="active" onclick="showTab('live')">JONLI TAHLIL</button>
<button id="btn-hist" onclick="showTab('hist')">TARIX</button>
<button id="btn-admin" class="hidden" onclick="showTab('admin')">ODAMLAR</button>
<button onclick="playAlarm(880)">OVOZ</button></div>
<div id="tab-live" class="card report">Yuklanmoqda...</div>
<div id="tab-hist" class="card hidden">Tarix bo'sh.</div>
<div id="tab-admin" class="card hidden"><div class="header" style="font-size:16px">ODAMLAR</div>
<input type="text" id="new-user-name" placeholder="Ismi"><input type="text" id="new-user-key" placeholder="Paroli">
<button onclick="addUser()">QO'SHISH</button><div id="users-list" style="margin-top:16px"></div></div></div>
<script>
let userPin="",userRole="",lastMode="",last5Min=0;
function playAlarm(f=880){try{const c=new(window.AudioContext||window.webkitAudioContext)(),o=c.createOscillator();o.type='triangle';o.frequency.setValueAtTime(f,c.currentTime);o.connect(c.destination);o.start();o.stop(c.currentTime+0.8)}catch(e){}}
function login(){
  userPin=document.getElementById('pin-input').value.trim();
  document.getElementById('login-err').style.color="#ffd700";
  document.getElementById('login-err').innerText="Tekshirilmoqda, kuting...";
  fetchData(true);
}
function showTab(t){['live','hist','admin'].forEach(x=>{document.getElementById('tab-'+x).classList.toggle('hidden',x!==t);document.getElementById('btn-'+x).classList.toggle('active',x===t)})}
async function finishTrade(){await fetch('/api/close?pin='+encodeURIComponent(userPin),{method:'POST'});lastMode="";fetchData()}
async function addUser(){const n=document.getElementById('new-user-name').value,k=document.getElementById('new-user-key').value;if(!n||!k)return;await fetch('/api/users/add?pin='+encodeURIComponent(userPin)+'&new_key='+encodeURIComponent(k)+'&name='+encodeURIComponent(n),{method:'POST'});document.getElementById('new-user-name').value="";document.getElementById('new-user-key').value="";fetchData()}
async function delUser(k){await fetch('/api/users/del?pin='+encodeURIComponent(userPin)+'&target_key='+encodeURIComponent(k),{method:'POST'});fetchData()}
async function fetchData(first=false){
  const b=document.getElementById('balance').value||1000;
  try{
    const r=await fetch('/api/data?pin='+encodeURIComponent(userPin)+'&balance='+b);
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
      if(userRole==="ADMIN")document.getElementById('btn-admin').classList.remove('hidden');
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
    if(userRole==="ADMIN")document.getElementById('users-list').innerHTML=Object.entries(d.users).map(([k,v])=>'<div class="user-row"><span><b>'+v+'</b> ('+k+')</span><button class="btn-danger" style="width:auto;padding:6px 12px;margin:0" onclick="delUser(\''+k+'\')">O\'chirish</button></div>').join("");
  }catch(e){
    document.getElementById('login-err').style.color="#f85149";
    document.getElementById('login-err').innerText="Server xatosi: "+e.message;
  }
}
</script></body></html>"""

@app.get("/", response_class=HTMLResponse)
def main_ui():
    return HTML_PAGE
