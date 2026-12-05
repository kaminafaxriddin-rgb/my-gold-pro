from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
import settings
import strategy
import database

app = FastAPI()

def check_access(pin: str):
    if pin == settings.ADMIN_PASSWORD:
        return "ADMIN"
    if pin in database.get_users():
        return "USER"
    raise HTTPException(status_code=401, detail="Ruxsat yo'q")

@app.get("/api/data")
def get_market_data(pin: str, balance: float = 1000.0):
    role = check_access(pin)
    result = strategy.run_sniper_engine(balance)
    if result["mode"] == "NEW":
        database.save_signal(result["signal"], result["report"])
    return {
        "role": role,
        "current": result,
        "history": database.get_history(),
        "users": database.get_users() if role == "ADMIN" else {}
    }

@app.post("/api/close")
def close_trade(pin: str):
    if check_access(pin) != "ADMIN":
        raise HTTPException(status_code=403)
    database.close_active_trade()
    return {"status": "closed"}

@app.post("/api/users/add")
def api_add_user(pin: str, new_key: str, name: str):
    if check_access(pin) != "ADMIN":
        raise HTTPException(status_code=403)
    database.add_user(new_key, name)
    return {"status": "added"}

@app.post("/api/users/del")
def api_del_user(pin: str, target_key: str):
    if check_access(pin) != "ADMIN":
        raise HTTPException(status_code=403)
    database.remove_user(target_key)
    return {"status": "deleted"}

@app.get("/", response_class=HTMLResponse)
def main_ui():
    return """
    <!DOCTYPE html>
    <html lang="uz">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <title>XM Gold Pro</title>
        <style>
            body { background: #0b0e14; color: #f0f6fc; font-family: sans-serif; margin: 0; padding: 16px; }
            .card { background: #161b22; border: 1px solid #30363d; border-radius: 10px; padding: 16px; margin-bottom: 14px; }
            .header { text-align: center; color: #ffd700; font-weight: bold; font-size: 19px; }
            .status-wait { background: #2d2410; border-color: #d29922; color: #e3b341; text-align: center; font-weight: bold; }
            .status-hold { background: #0f2e1d; border-color: #2ea043; color: #3fb950; text-align: center; font-weight: bold; font-size: 17px; }
            .status-warn10 { background: #3b230a; border-color: #f0883e; color: #ffa657; text-align: center; font-weight: bold; font-size: 17px; }
            .status-close { background: #3d1114; border-color: #f85149; color: #ff7b72; text-align: center; font-weight: bold; font-size: 18px; }
            input { width: 100%; box-sizing: border-box; padding: 12px; border-radius: 8px; border: 1px solid #30363d; background: #0d1117; color: #fff; font-size: 16px; margin-top: 6px; }
            button { width: 100%; padding: 12px; border-radius: 8px; border: none; background: #ffd700; color: #000; font-weight: bold; font-size: 15px; cursor: pointer; margin-top: 10px; }
            .btn-danger { background: #da3633; color: #fff; }
            .nav { display: flex; gap: 6px; margin-bottom: 14px; }
            .nav button { background: #21262d; color: #c9d1d9; margin-top: 0; font-size: 12px; padding: 10px 6px; }
            .nav button.active { background: #ffd700; color: #000; }
            .report { white-space: pre-line; line-height: 1.65; font-size: 15px; }
            .hidden { display: none; }
            .user-row { display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid #30363d; padding: 8px 0; }
        </style>
    </head>
    <body>
        <div id="login-screen" class="card">
            <div class="header">XM GOLD PRO — MAXFIY KIRISH</div>
            <p style="text-align:center; color:#8b949e;">Faqat ruxsat berilgan shaxsiy kalitni kiriting</p>
            <input type="password" id="pin-input" placeholder="Shaxsiy parol">
            <button onclick="login()">KIRISH</button>
            <p id="login-err" style="color:#f85149; text-align:center;"></p>
        </div>

        <div id="app-screen" class="hidden">
            <div class="card header">XM GOLD PRO (100 – 500 PIPS)</div>
            <div id="status-box" class="card status-wait">YUKLANMOQDA...</div>

            <div class="card">
                <label style="color:#8b949e; font-size:14px;">XM Balansingiz ($):</label>
                <input type="number" id="balance" value="1000" onchange="fetchData()">
                <button id="close-btn" class="btn-danger hidden" onclick="finishTrade()">SAVDONI YOPDIM (YANGI SIGNAL KUTISH)</button>
            </div>

            <div class="nav">
                <button id="btn-live" class="active" onclick="showTab('live')">JONLI TAHLIL</button>
                <button id="btn-hist" onclick="showTab('hist')">TARIX</button>
                <button id="btn-admin" class="hidden" onclick="showTab('admin')">ODAMLAR (ADMIN)</button>
                <button onclick="playAlarm(880)">OVOZ</button>
            </div>

            <div id="tab-live" class="card report">Ma'lumotlar yuklanmoqda...</div>
            <div id="tab-hist" class="card hidden">Saqlangan signallar yo'q.</div>
            
            <div id="tab-admin" class="card hidden">
                <div class="header" style="font-size:16px; margin-bottom:10px;">RUXSAT BERILGAN ODAMLAR</div>
                <input type="text" id="new-user-name" placeholder="Odamning ismi (masalan: Ali)">
                <input type="text" id="new-user-key" placeholder="Unga beriladigan parol (masalan: ALI77)">
                <button onclick="addUser()">RUXSAT BERISH (QO'SHISH)</button>
                <div id="users-list" style="margin-top:16px;"></div>
            </div>
        </div>

        <script>
            let userPin = "";
            let userRole = "";
            let lastMode = "";
            let last5Min = 0;

            function playAlarm(freq = 880) {
                const ctx = new (window.AudioContext || window.webkitAudioContext)();
                const osc = ctx.createOscillator();
                osc.type = 'triangle';
                osc.frequency.setValueAtTime(freq, ctx.currentTime);
                osc.connect(ctx.destination);
                osc.start();
                osc.stop(ctx.currentTime + 0.8);
            }

            function login() {
                userPin = document.getElementById('pin-input').value;
                fetchData(true);
            }

            function showTab(tab) {
                document.getElementById('tab-live').classList.toggle('hidden', tab !== 'live');
                document.getElementById('tab-hist').classList.toggle('hidden', tab !== 'hist');
                document.getElementById('tab-admin').classList.toggle('hidden', tab !== 'admin');
                document.getElementById('btn-live').classList.toggle('active', tab === 'live');
                document.getElementById('btn-hist').classList.toggle('active', tab === 'hist');
                document.getElementById('btn-admin').classList.toggle('active', tab === 'admin');
            }

            async function finishTrade() {
                await fetch(`/api/close?pin=${userPin}`, { method: 'POST' });
                lastMode = "";
                fetchData();
            }

            async function addUser() {
                const name = document.getElementById('new-user-name').value;
                const key = document.getElementById('new-user-key').value;
                if (!name || !key) return;
                await fetch(`/api/users/add?pin=${userPin}&new_key=${key}&name=${name}`, { method: 'POST' });
                document.getElementById('new-user-name').value = "";
                document.getElementById('new-user-key').value = "";
                fetchData();
            }

            async function delUser(key) {
                await fetch(`/api/users/del?pin=${userPin}&target_key=${key}`, { method: 'POST' });
                fetchData();
            }

            async function fetchData(isFirst = false) {
                const bal = document.getElementById('balance').value || 1000;
                try {
                    const res = await fetch(`/api/data?pin=${userPin}&balance=${bal}`);
                    if (res.status === 401) {
                        document.getElementById('login-err').innerText = "Parol noto'g'ri yoki ruxsatingiz o'chirilgan!";
                        return;
                    }
                    const data = await res.json();
                    userRole = data.role;

                    if (isFirst) {
                        document.getElementById('login-screen').classList.add('hidden');
                        document.getElementById('app-screen').classList.remove('hidden');
                        if (userRole === "ADMIN") {
                            document.getElementById('btn-admin').classList.remove('hidden');
                        }
                        setInterval(fetchData, 15000);
                    }

                    const cur = data.current;
                    const statusEl = document.getElementById('status-box');
                    const closeBtn = document.getElementById('close-btn');
                    document.getElementById('tab-live').innerText = cur.report;

                    const now = Date.now();
                    if (cur.mode === "NEW") {
                        statusEl.className = "card status-hold";
                        statusEl.innerText = `${cur.tier} PIPSLIK ${cur.signal} SIGNALI KELDI! (${cur.accuracy}%)`;
                        if (userRole === "ADMIN") closeBtn.classList.remove('hidden');
                        if (lastMode !== "NEW") playAlarm(950);
                        last5Min = now;
                    } else if (cur.mode === "WARN_10M") {
                        statusEl.className = "card status-warn10";
