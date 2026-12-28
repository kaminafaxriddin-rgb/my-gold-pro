let currentTF = "15m";
let latestData = null;

function showToast(msg) {
  const t = document.getElementById("toast");
  t.textContent = msg;
  t.classList.add("show");
  setTimeout(() => t.classList.remove("show"), 3200);
}

function getSettings() {
  return {
    account: localStorage.getItem("xm_account") || "XM_MICRO",
    balance: parseFloat(localStorage.getItem("xm_balance") || document.getElementById("accBalance").value || 100),
    risk: parseFloat(localStorage.getItem("xm_risk") || document.getElementById("riskPct").value || 1),
    offset: parseFloat(localStorage.getItem("xm_offset") || 0),
    tgToken: localStorage.getItem("tg_token") || "",
    tgChatId: localStorage.getItem("tg_chat_id") || "",
  };
}

function loadSettingsToUI() {
  const s = getSettings();
  document.getElementById("xmAccountSelect").value = s.account;
  document.getElementById("accBalance").value = s.balance;
  document.getElementById("riskPct").value = s.risk;
  document.getElementById("priceOffset").value = s.offset;
  document.getElementById("tgToken").value = s.tgToken;
  document.getElementById("tgChatId").value = s.tgChatId;
}

function saveSettings() {
  localStorage.setItem("xm_account", document.getElementById("xmAccountSelect").value);
  localStorage.setItem("xm_balance", document.getElementById("accBalance").value);
  localStorage.setItem("xm_risk", document.getElementById("riskPct").value);
  localStorage.setItem("xm_offset", document.getElementById("priceOffset").value);
  localStorage.setItem("tg_token", document.getElementById("tgToken").value.trim());
  localStorage.setItem("tg_chat_id", document.getElementById("tgChatId").value.trim());
  showToast("Sozlamalar saqlandi!");
  refreshData();
}

function switchTab(tabName, btn) {
  document.querySelectorAll(".tab-view").forEach((el) => el.classList.remove("active"));
  document.querySelectorAll(".nav-tab").forEach((el) => el.classList.remove("active"));
  document.getElementById(`tab-${tabName}`).classList.add("active");
  if (btn) btn.classList.add("active");

  if (tabName === "charts" && latestData) {
    setTimeout(() => window.fullChart.update(latestData.chart, latestData.setup, latestData.signal), 60);
  }
  if (tabName === "dashboard" && latestData) {
    setTimeout(() => window.dashChart.resize(), 60);
  }
  if (tabName === "journal") loadJournal();
  if (tabName === "history") loadHistory();
}

function changeTF(tf, btn) {
  currentTF = tf;
  document.querySelectorAll(".tf-group .btn").forEach((b) => b.classList.remove("active"));
  document.querySelectorAll(`.tf-group .btn`).forEach((b) => {
    if (b.textContent === (tf === "15m" ? "M15" : tf.toUpperCase())) b.classList.add("active");
  });
  refreshData();
}

function badgeClass(sig) {
  if (sig === "BUY") return "up";
  if (sig === "SELL") return "down";
  return "neutral";
}

function sigColor(sig) {
  if (sig === "BUY") return "#10b981";
  if (sig === "SELL") return "#ef4444";
  return "#f5b942";
}

async function refreshData() {
  const bal = document.getElementById("accBalance").value || 100;
  const risk = document.getElementById("riskPct").value || 1;
  localStorage.setItem("xm_balance", bal);
  localStorage.setItem("xm_risk", risk);

  const s = getSettings();
  const url = `/api/gold-data?tf=${currentTF}&account=${s.account}&balance=${bal}&risk=${risk}&offset=${s.offset}`;

  try {
    const res = await fetch(url);
    const d = await res.json();
    latestData = d;
    renderDashboard(d);
  } catch (e) {
    console.error("API error:", e);
  }
}

function renderDashboard(d) {
  // Header & Session
  document.getElementById("headerAccountTag").textContent = `XM ${d.account.symbol}`;
  document.getElementById("headerSession").textContent = `${d.session.session}`;
  document.getElementById("sourceBadge").textContent = `● ${d.source}`;
  document.getElementById("timeClock").textContent = `XM: ${d.session.xm_time} | UZ: ${d.session.uz_time}`;

  // Price
  document.getElementById("spotPrice").textContent = `$${d.price.toFixed(2)}`;
  document.getElementById("bidPrice").textContent = `$${d.bid.toFixed(2)}`;
  document.getElementById("askPrice").textContent = `$${d.ask.toFixed(2)}`;
  document.getElementById("spreadVal").textContent = `$${d.spread.toFixed(2)}`;
  document.getElementById("high24").textContent = `$${d.high_24h.toFixed(2)}`;
  document.getElementById("low24").textContent = `$${d.low_24h.toFixed(2)}`;

  const chgEl = document.getElementById("priceChange");
  const sign = d.change >= 0 ? "+" : "";
  chgEl.textContent = `${sign}${d.change.toFixed(2)} (${sign}${d.change_pct.toFixed(2)}%)`;
  chgEl.className = `chg-badge ${d.change >= 0 ? "up" : "down"}`;

  // Validation Bar
  const vBar = document.getElementById("validationBar");
  vBar.textContent = d.validation.reasons.join(" | ");
  vBar.style.borderColor = d.validation.is_valid ? "#10b981" : "#1e2936";

  // Gauge
  const score = d.composite_score;
  const deg = ((score - 50) / 50) * 72;
  document.getElementById("gaugeNeedle").setAttribute("transform", `rotate(${deg}, 105, 105)`);
  document.getElementById("scoreBadge").textContent = `${score} / 100`;

  const gSig = document.getElementById("gaugeSignal");
  gSig.textContent = d.signal;
  gSig.style.color = sigColor(d.signal);

  document.getElementById("pdhMini").textContent = d.levels.pdh ? `$${d.levels.pdh}` : "--";
  document.getElementById("pdlMini").textContent = d.levels.pdl ? `$${d.levels.pdl}` : "--";

  // Charts
  window.dashChart.update(d.chart, d.setup, d.signal);
  if (document.getElementById("tab-charts").classList.contains("active")) {
    window.fullChart.update(d.chart, d.setup, d.signal);
  }
  document.getElementById("lvlPdh").textContent = d.levels.pdh ? `$${d.levels.pdh}` : "--";
  document.getElementById("lvlPdl").textContent = d.levels.pdl ? `$${d.levels.pdl}` : "--";
  document.getElementById("lvlRes").textContent = `$${d.levels.nearest_resistance} (+$${d.levels.dist_to_res})`;
  document.getElementById("lvlSup").textContent = `$${d.levels.nearest_support} (-$${d.levels.dist_to_sup})`;

  // MTF
  ["1H", "4H", "1D"].forEach((tf) => {
    const m = d.mtf[tf];
    const lbl = document.getElementById(`lbl${tf}`);
    const bar = document.getElementById(`bar${tf}`);
    lbl.textContent = m.signal;
    lbl.style.color = sigColor(m.signal);
    bar.style.width = `${m.score}%`;
    bar.style.background = sigColor(m.signal);
    document.getElementById(`pct${tf}`).textContent = `${m.score}% (RSI: ${m.rsi})`;
  });
  document.getElementById("confluenceText").textContent =
    `1H: ${d.mtf["1H"].signal} | 4H: ${d.mtf["4H"].signal} | 1D: ${d.mtf["1D"].signal}`;

  // Trade Setup
  const sBadge = document.getElementById("setupBadge");
  sBadge.textContent = d.signal;
  sBadge.className = `badge ${badgeClass(d.signal)}`;
  document.getElementById("entryVal").textContent = `$${d.setup.entry.toFixed(2)}`;
  document.getElementById("slVal").textContent = `$${d.setup.sl.toFixed(2)} ($${d.setup.sl_dist}/oz)`;
  document.getElementById("tp1Val").textContent = `$${d.setup.tp1.toFixed(2)}`;
  document.getElementById("tp2Val").textContent = `$${d.setup.tp2.toFixed(2)}`;
  document.getElementById("tp3Val").textContent = `$${d.setup.tp3.toFixed(2)}`;
  document.getElementById("paText").textContent = `${d.price_action["15m"].pattern} / ${d.price_action["1h"].pattern}`;

  // XM Risk & Lot
  const r = d.risk;
  document.getElementById("sizerSymbolTag").textContent = r.xm_symbol;
  document.getElementById("lotAccountName").textContent = r.xm_symbol;
  document.getElementById("xmRecLot").textContent = `${r.recommended_lot.toFixed(2)} lot`;
  document.getElementById("xmLotMeta").textContent = `Real Risk: $${r.actual_risk_usd} (${r.actual_risk_pct}%) | ${r.actual_oz} oz`;

  const warnBox = document.getElementById("lotWarningBox");
  if (r.lot_warning) {
    warnBox.style.display = "block";
    warnBox.textContent = r.lot_warning;
  } else {
    warnBox.style.display = "none";
  }

  document.getElementById("eqMicro").textContent = r.equivalent_lots.micro.toFixed(2);
  document.getElementById("eqMini").textContent = r.equivalent_lots.mini.toFixed(2);
  document.getElementById("eqStd").textContent = r.equivalent_lots.standard.toFixed(2);
  document.getElementById("pnl1").textContent = `+$${r.projected_pnl.tp1}`;
  document.getElementById("pnl2").textContent = `+$${r.projected_pnl.tp2}`;
  document.getElementById("pnl3").textContent = `+$${r.projected_pnl.tp3}`;

  // Indicators
  const ind = d.indicators;
  document.getElementById("rsiVal").textContent = ind.rsi;
  document.getElementById("macdVal").textContent = ind.macd;
  document.getElementById("adxVal").textContent = ind.adx;
  document.getElementById("maVal").textContent = `${ind.ma_diff_pct >= 0 ? "+" : ""}${ind.ma_diff_pct}%`;

  // News
  const nBadge = document.getElementById("newsStatusBadge");
  if (d.news.is_danger) {
    nBadge.textContent = "XAVFLI!";
    nBadge.className = "badge down";
  } else {
    nBadge.textContent = "TINCH";
    nBadge.className = "badge up";
  }

  const newsEl = document.getElementById("upcomingNewsList");
  if (!d.news.upcoming || !d.news.upcoming.length) {
    newsEl.innerHTML = `<div class="muted-sm">Yaqin kunlarda qizil USD yangilik topilmadi.</div>`;
  } else {
    newsEl.innerHTML = d.news.upcoming
      .map((n) => `<div class="news-item"><span>${n.title}</span><strong class="gold-txt">${n.time_uz}</strong></div>`)
      .join("");
  }

  // Performance
  const p = d.performance;
  document.getElementById("perfWinRate").textContent = `${p.win_rate}%`;
  document.getElementById("perfTradesCount").textContent = `${p.wins} yutuq / ${p.losses} zarar`;
  document.getElementById("perfPF").textContent = p.profit_factor;
  document.getElementById("perfAvgWin").textContent = `O'rtacha yutuq: $${p.avg_win}`;
  document.getElementById("perfSharpe").textContent = p.sharpe;
  document.getElementById("perfNetPnl").textContent = `Sof foyda: $${p.net_profit}`;
  document.getElementById("perfDD").textContent = `${p.max_drawdown}%`;

  // Backtest table
  const btBody = document.getElementById("backtestTradesBody");
  btBody.innerHTML = (p.recent_trades || [])
    .map(
      (t) => `
      <tr>
        <td>${t.time}</td>
        <td><span class="badge ${badgeClass(t.side)}">${t.side}</span></td>
        <td>$${t.entry}</td>
        <td>$${t.sl}</td>
        <td>$${t.tp}</td>
        <td><span class="badge ${t.result === "WIN" ? "up" : "down"}">${t.result}</span></td>
        <td class="${t.pnl >= 0 ? "green-txt" : "red-txt"}">${t.pnl >= 0 ? "+" : ""}$${t.pnl}</td>
      </tr>`
    )
    .join("");
}

async function sendToTelegram() {
  const s = getSettings();
  try {
    const res = await fetch("/api/send-telegram", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        token: s.tgToken,
        chat_id: s.tgChatId,
        account: s.account,
        balance: s.balance,
        risk: s.risk,
        offset: s.offset,
      }),
    });
    const data = await res.json();
    if (data.ok) showToast("Telegramga muvaffaqiyatli yuborildi!");
    else showToast("Xato: " + (data.error || "Settings da Token/Chat ID kiriting"));
  } catch (e) {
    showToast("Server bilan ulanishda xato");
  }
}

async function saveCurrentToJournal() {
  if (!latestData) return;
  const payload = {
    symbol: latestData.account.symbol,
    side: latestData.signal === "SELL" ? "SELL" : "BUY",
    lot: latestData.risk.recommended_lot,
    entry: latestData.setup.entry,
    sl: latestData.setup.sl,
    tp: latestData.setup.tp1,
    note: `Score: ${latestData.composite_score}`,
  };
  await fetch("/api/journal", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  showToast("Savdo Jurnalga qo‘shildi!");
  loadJournal();
}

async function loadJournal() {
  const res = await fetch("/api/journal");
  const data = await res.json();
  const tbody = document.getElementById("journalBody");
  tbody.innerHTML = (data.trades || [])
    .map(
      (t) => `
      <tr>
        <td>${t.time}</td>
        <td><span class="badge ${badgeClass(t.side)}">${t.side}</span></td>
        <td>${t.lot}</td>
        <td>$${t.entry}</td>
        <td>$${t.sl}</td>
        <td>$${t.tp}</td>
        <td><span class="badge ${t.status === "WIN" ? "up" : t.status === "LOSS" ? "down" : "neutral"}">${t.status}</span></td>
        <td>$${t.pnl}</td>
        <td>
          <button class="btn" onclick="markTrade('${t.id}', 'WIN')">Win</button>
          <button class="btn" onclick="markTrade('${t.id}', 'LOSS')">Loss</button>
          <button class="btn" onclick="delTrade('${t.id}')">✕</button>
        </td>
      </tr>`
    )
    .join("");
}

async function markTrade(id, status) {
  const pnl = prompt(`${status} bo'lgan foyda/zararni $ da kiriting:`, status === "WIN" ? "10" : "-10");
  if (pnl === null) return;
  await fetch(`/api/journal/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ status, pnl: parseFloat(pnl) || 0 }),
  });
  loadJournal();
}

async function delTrade(id) {
  await fetch(`/api/journal/${id}`, { method: "DELETE" });
  loadJournal();
}

async function loadHistory() {
  const res = await fetch("/api/history");
  const data = await res.json();
  const tbody = document.getElementById("historyBody");
  tbody.innerHTML = (data.signals || [])
    .map(
      (s) => `
      <tr>
        <td>${s.time}</td>
        <td><span class="badge ${badgeClass(s.signal)}">${s.signal}</span></td>
        <td>${s.score}/100</td>
        <td>$${s.price}</td>
        <td>$${s.sl}</td>
        <td>$${s.tp1}</td>
        <td>$${s.tp2}</td>
        <td>${s.adx}</td>
        <td>${s.session}</td>
      </tr>`
    )
    .join("");
}

window.addEventListener("DOMContentLoaded", () => {
  loadSettingsToUI();
  refreshData();
  setInterval(refreshData, 15000);
});
