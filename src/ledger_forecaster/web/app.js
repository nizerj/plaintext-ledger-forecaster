const editor = document.getElementById("ledger-editor");
const currencySelect = document.getElementById("currency-select");
const analyzeBtn = document.getElementById("analyze-btn");
const badge = document.getElementById("validation-badge");
const issuesBox = document.getElementById("issues-box");
const kpiCards = document.getElementById("kpi-cards");
const trialBody = document.querySelector("#trial-balance-table tbody");
const txnBody = document.querySelector("#txn-table tbody");
const projBody = document.querySelector("#projection-table tbody");
const chartEl = document.getElementById("projection-chart");
const txnFilter = document.getElementById("txn-filter");

let lastData = null;

function fmtNum(val) {
  const num = Number(val);
  if (Number.isNaN(num)) return String(val);
  return num.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function renderValidation(validation) {
  if (validation.is_valid) {
    badge.className = "status-pill ok";
    badge.textContent = `Valid (${validation.checked_transactions} txns, ${validation.checked_assertions} assertions)`;
  } else {
    badge.className = "status-pill err";
    badge.textContent = `Invalid (${validation.issues.length} issue${validation.issues.length === 1 ? "" : "s"})`;
  }

  issuesBox.innerHTML = "";
  for (const issue of validation.issues) {
    const div = document.createElement("div");
    div.className = `issue ${issue.severity}`;
    div.textContent = `Line ${issue.line_number} [${issue.code}]: ${issue.message}`;
    issuesBox.appendChild(div);
  }
}

function renderKpis(tb, projCurrency) {
  kpiCards.innerHTML = "";
  const cards = [];
  for (const ccy of tb.currencies) {
    cards.push({ label: `Net Worth (${ccy})`, value: `${fmtNum(tb.net_worth[ccy] || 0)} ${ccy}` });
    cards.push({ label: `Net Income (${ccy})`, value: `${fmtNum(tb.net_income[ccy] || 0)} ${ccy}` });
  }
  const assets = (tb.root_totals.Assets && tb.root_totals.Assets[projCurrency]) || "0";
  const liabilities = (tb.root_totals.Liabilities && tb.root_totals.Liabilities[projCurrency]) || "0";
  cards.push({ label: `Assets (${projCurrency})`, value: `${fmtNum(assets)} ${projCurrency}` });
  cards.push({ label: `Liabilities (${projCurrency})`, value: `${fmtNum(liabilities)} ${projCurrency}` });

  for (const item of cards) {
    const card = document.createElement("div");
    card.className = "card";
    const lbl = document.createElement("div");
    lbl.className = "card-label";
    lbl.textContent = item.label;
    const val = document.createElement("div");
    val.className = "card-value";
    val.textContent = item.value;
    card.append(lbl, val);
    kpiCards.appendChild(card);
  }
}

function renderTrialBalance(tb) {
  trialBody.innerHTML = "";
  for (const [acct, ccyMap] of Object.entries(tb.account_balances)) {
    for (const [ccy, amt] of Object.entries(ccyMap)) {
      const tr = document.createElement("tr");
      const tdAcct = document.createElement("td");
      tdAcct.textContent = acct;
      const tdCcy = document.createElement("td");
      tdCcy.textContent = ccy;
      const tdAmt = document.createElement("td");
      tdAmt.className = "num";
      tdAmt.textContent = fmtNum(amt);
      tr.append(tdAcct, tdCcy, tdAmt);
      trialBody.appendChild(tr);
    }
  }
}

function renderTransactions(txns) {
  const query = txnFilter.value.trim().toLowerCase();
  txnBody.innerHTML = "";
  for (const txn of txns) {
    const title = [txn.payee, txn.narration].filter(Boolean).join(" — ") || "(no narration)";
    const postingText = txn.postings.map((p) => `${p.account} ${p.amount || ""} ${p.currency || ""}`).join(" ");
    if (query && !title.toLowerCase().includes(query) && !postingText.toLowerCase().includes(query)) {
      continue;
    }

    const tr = document.createElement("tr");
    const tdDate = document.createElement("td");
    tdDate.textContent = txn.date;
    const tdDesc = document.createElement("td");
    tdDesc.textContent = title;
    const tdPost = document.createElement("td");
    for (const p of txn.postings) {
      const line = document.createElement("div");
      line.className = "posting-line";
      line.textContent = `${p.account}: ${p.amount !== null ? fmtNum(p.amount) : "?"} ${p.currency || ""}`;
      tdPost.appendChild(line);
    }
    tr.append(tdDate, tdDesc, tdPost);
    txnBody.appendChild(tr);
  }
}

function renderProjection(projection, ccy) {
  projBody.innerHTML = "";
  for (const row of projection) {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td>${row.month_label}</td>
      <td class="num">${fmtNum(row.projected_income)} ${ccy}</td>
      <td class="num">${fmtNum(row.projected_expenses)} ${ccy}</td>
      <td class="num">${fmtNum(row.net_cash_flow)} ${ccy}</td>
      <td class="num">${fmtNum(row.projected_net_worth)} ${ccy}</td>
    `;
    projBody.appendChild(tr);
  }

  chartEl.innerHTML = "";
  if (projection.length === 0) return;

  const width = 680;
  const height = 180;
  const padL = 62;
  const padR = 16;
  const padT = 16;
  const padB = 28;
  const values = projection.map((r) => Number(r.projected_net_worth));
  const minVal = Math.min(...values);
  const maxVal = Math.max(...values);
  const span = maxVal - minVal || 1;

  const pts = values.map((v, i) => {
    const x = padL + (i * (width - padL - padR)) / Math.max(1, values.length - 1);
    const y = padT + (1 - (v - minVal) / span) * (height - padT - padB);
    return { x, y, label: projection[i].month_label };
  });

  const polyline = pts.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
  const svgNS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(svgNS, "svg");
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);

  const gridTop = document.createElementNS(svgNS, "text");
  gridTop.setAttribute("x", "4");
  gridTop.setAttribute("y", String(padT + 8));
  gridTop.setAttribute("font-size", "10");
  gridTop.setAttribute("fill", "#5c6878");
  gridTop.textContent = fmtNum(maxVal);

  const gridBot = document.createElementNS(svgNS, "text");
  gridBot.setAttribute("x", "4");
  gridBot.setAttribute("y", String(height - padB));
  gridBot.setAttribute("font-size", "10");
  gridBot.setAttribute("fill", "#5c6878");
  gridBot.textContent = fmtNum(minVal);

  const path = document.createElementNS(svgNS, "polyline");
  path.setAttribute("fill", "none");
  path.setAttribute("stroke", "#1d4ed8");
  path.setAttribute("stroke-width", "2.5");
  path.setAttribute("points", polyline);

  svg.append(gridTop, gridBot, path);

  for (const pt of pts) {
    const circle = document.createElementNS(svgNS, "circle");
    circle.setAttribute("cx", pt.x.toFixed(1));
    circle.setAttribute("cy", pt.y.toFixed(1));
    circle.setAttribute("r", "3.5");
    circle.setAttribute("fill", "#1d4ed8");
    svg.appendChild(circle);
  }

  const firstLbl = document.createElementNS(svgNS, "text");
  firstLbl.setAttribute("x", String(padL));
  firstLbl.setAttribute("y", String(height - 6));
  firstLbl.setAttribute("font-size", "10");
  firstLbl.setAttribute("fill", "#5c6878");
  firstLbl.textContent = pts[0].label;

  const lastLbl = document.createElementNS(svgNS, "text");
  lastLbl.setAttribute("x", String(width - padR - 45));
  lastLbl.setAttribute("y", String(height - 6));
  lastLbl.setAttribute("font-size", "10");
  lastLbl.setAttribute("fill", "#5c6878");
  lastLbl.textContent = pts[pts.length - 1].label;

  svg.append(firstLbl, lastLbl);
  chartEl.appendChild(svg);
}

function updateCurrencySelector(currencies, active) {
  const prev = active || currencySelect.value;
  currencySelect.innerHTML = "";
  for (const ccy of currencies) {
    const opt = document.createElement("option");
    opt.value = ccy;
    opt.textContent = ccy;
    if (ccy === prev) opt.selected = true;
    currencySelect.appendChild(opt);
  }
}

function renderAll(data) {
  lastData = data;
  updateCurrencySelector(data.trial_balance.currencies, data.projection_currency);
  renderValidation(data.validation);
  renderKpis(data.trial_balance, data.projection_currency);
  renderTrialBalance(data.trial_balance);
  renderTransactions(data.transactions);
  renderProjection(data.projection, data.projection_currency);
}

async function loadInitial() {
  const res = await fetch("/api/ledger");
  const data = await res.json();
  editor.value = data.source || "";
  renderAll(data);
}

async function runAnalyze() {
  const res = await fetch("/api/analyze", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      source: editor.value,
      currency: currencySelect.value || "USD",
      months: 12,
      save: true,
    }),
  });
  const data = await res.json();
  renderAll(data);
}

analyzeBtn.addEventListener("click", runAnalyze);
currencySelect.addEventListener("change", runAnalyze);
txnFilter.addEventListener("input", () => {
  if (lastData) renderTransactions(lastData.transactions);
});

loadInitial();
