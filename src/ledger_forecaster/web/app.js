const SVG_NS = "http://www.w3.org/2000/svg";

const dom = {
  editor: document.getElementById("ledger-editor"),
  lineGutter: document.getElementById("line-gutter"),
  editorHighlights: document.getElementById("editor-highlights"),
  syncStatus: document.getElementById("sync-status"),
  editorErrorSummary: document.getElementById("editor-error-summary"),
  issuesBox: document.getElementById("issues-box"),

  currencySelect: document.getElementById("currency-select"),
  analyzeBtn: document.getElementById("analyze-btn"),
  badge: document.getElementById("validation-badge"),
  kpiCards: document.getElementById("kpi-cards"),

  horizonSlider: document.getElementById("horizon-slider"),
  horizonValue: document.getElementById("horizon-value"),
  inflationSlider: document.getElementById("inflation-slider"),
  inflationValue: document.getElementById("inflation-value"),
  valueModeToggle: document.getElementById("value-mode-toggle"),
  forecastSubtitle: document.getElementById("forecast-subtitle"),
  scenarioStrip: document.getElementById("scenario-strip"),
  scenarioChartWrap: document.getElementById("scenario-chart-wrap"),
  scenarioChart: document.getElementById("scenario-chart"),
  scenarioTooltip: document.getElementById("scenario-tooltip"),
  toggleForecastTable: document.getElementById("toggle-forecast-table"),
  forecastTableWrap: document.getElementById("forecast-table-wrap"),
  projectionBody: document.querySelector("#projection-table tbody"),

  pnlPeriodSummary: document.getElementById("pnl-period-summary"),
  pnlTotals: document.getElementById("pnl-totals"),
  pnlChartWrap: document.getElementById("pnl-chart-wrap"),
  pnlChart: document.getElementById("pnl-chart"),
  pnlTooltip: document.getElementById("pnl-tooltip"),
  pnlBody: document.querySelector("#pnl-table tbody"),

  accountTree: document.getElementById("account-tree"),
  expandTreeBtn: document.getElementById("expand-tree-btn"),
  collapseTreeBtn: document.getElementById("collapse-tree-btn"),
  treeFilterClear: document.getElementById("tree-filter-clear"),

  txnCount: document.getElementById("txn-count"),
  txnFilter: document.getElementById("txn-filter"),
  txnBody: document.querySelector("#txn-table tbody"),

  rulesCount: document.getElementById("rules-count"),
  ruleForm: document.getElementById("rule-form"),
  ruleAccount: document.getElementById("rule-account"),
  accountSuggestions: document.getElementById("account-suggestions"),
  ruleKind: document.getElementById("rule-kind"),
  ruleAmount: document.getElementById("rule-amount"),
  ruleFrequency: document.getElementById("rule-frequency"),
  ruleStart: document.getElementById("rule-start"),
  ruleEnd: document.getElementById("rule-end"),
  ruleInflation: document.getElementById("rule-inflation"),
  rulesBody: document.querySelector("#rules-table tbody"),

  budgetSubtitle: document.getElementById("budget-subtitle"),
  budgetMonthSelect: document.getElementById("budget-month-select"),
  resetBudgetsBtn: document.getElementById("reset-budgets-btn"),
  budgetSummary: document.getElementById("budget-summary"),
  budgetTableHead: document.getElementById("budget-table-head"),
  budgetBody: document.querySelector("#budget-table tbody"),
};

const state = {
  data: null,
  years: 5,
  inflationPct: 2.5,
  valueMode: "nominal", // "nominal" | "real"
  selectedAccountFilter: "",
  collapsedAccounts: new Set(["Equity"]),
  analyzeTimer: null,
  forecastTimer: null,
  requestSeq: 0,
  forecastSeq: 0,
  budgetSeq: 0,
  recurringRules: [],
  nextRuleId: 1,
  budgetMonth: "__all__",
  budgetOverrides: {},
};

function fmtMoney(val, digits = 2) {
  const num = Number(val);
  if (Number.isNaN(num)) return String(val);
  return num.toLocaleString("en-US", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

function fmtSignedMoney(val, ccy = "") {
  const num = Number(val);
  if (Number.isNaN(num)) return String(val);
  const sign = num > 0 ? "+" : num < 0 ? "-" : "";
  const formatted = fmtMoney(Math.abs(num));
  return ccy ? `${sign}${formatted} ${ccy}` : `${sign}${formatted}`;
}

function fmtCompact(val) {
  const num = Number(val);
  if (Number.isNaN(num)) return String(val);
  const abs = Math.abs(num);
  const sign = num < 0 ? "-" : "";
  if (abs >= 1_000_000) return `${sign}${(abs / 1_000_000).toFixed(2)}M`;
  if (abs >= 1_000) return `${sign}${(abs / 1_000).toFixed(1)}k`;
  return `${sign}${abs.toFixed(0)}`;
}

function fmtPct(val, digits = 1) {
  const num = Number(val);
  if (Number.isNaN(num)) return "0.0%";
  return `${num.toFixed(digits)}%`;
}

function createEl(tag, className, text) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text !== undefined) el.textContent = text;
  return el;
}

function svgEl(tag, attrs = {}) {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    el.setAttribute(k, String(v));
  }
  return el;
}

function getInflationDecimal() {
  return (state.inflationPct / 100).toFixed(4);
}

/* ---------- 1. Top KPI Cards & Validation Status ---------- */

function renderValidationHeader(validation) {
  const issues = validation.issues || [];
  const balFailed = issues.filter((i) => i.code === "BALANCE_ASSERTION_FAILED").length;
  const errCount = issues.filter((i) => i.severity === "error").length;
  const warnCount = issues.filter((i) => i.severity === "warning").length;

  if (validation.is_valid) {
    dom.badge.className = "status-pill ok";
    dom.badge.textContent = `Valid · ${validation.checked_transactions} txns · ${validation.checked_assertions} assertions`;
  } else {
    dom.badge.className = "status-pill err";
    dom.badge.textContent = `${errCount} error${errCount === 1 ? "" : "s"}${warnCount ? ` · ${warnCount} warn` : ""}`;
  }

  dom.editorErrorSummary.innerHTML = "";
  if (balFailed > 0) {
    dom.editorErrorSummary.appendChild(
      createEl("span", "badge-chip err", `${balFailed} Balance Error${balFailed === 1 ? "" : "s"}`)
    );
  }
  const otherErrs = errCount - balFailed;
  if (otherErrs > 0) {
    dom.editorErrorSummary.appendChild(
      createEl("span", "badge-chip err", `${otherErrs} Ledger Error${otherErrs === 1 ? "" : "s"}`)
    );
  }
  if (warnCount > 0) {
    dom.editorErrorSummary.appendChild(
      createEl("span", "badge-chip warn", `${warnCount} Warning${warnCount === 1 ? "" : "s"}`)
    );
  }
  if (errCount === 0 && warnCount === 0) {
    dom.editorErrorSummary.appendChild(createEl("span", "badge-chip ok", "All Checks Passed"));
  }
}

function renderKpiCards(data) {
  dom.kpiCards.innerHTML = "";
  const ccy = data.projection_currency || "USD";
  const fxNw = data.fx_net_worth || {};
  const pnl = data.monthly_pnl || {};
  const val = data.validation || { issues: [], checked_assertions: 0, checked_transactions: 0 };

  // Card 1: FX-Converted Net Worth
  const nwVal = Number(fxNw.net_worth ?? 0);
  const assetsVal = Number(fxNw.total_assets ?? 0);
  const liabVal = Number(fxNw.total_liabilities ?? 0);
  const fxPairs = Object.entries(fxNw.fx_rates || {})
    .filter(([k]) => k !== ccy)
    .map(([k, rate]) => `${k}→${ccy} ${Number(rate).toFixed(4)}`);
  const missingFx = fxNw.missing_fx_currencies || [];

  const card1 = createEl("article", "kpi-card tone-accent");
  const c1Top = createEl("div", "kpi-top");
  c1Top.append(
    createEl("span", "kpi-label", "FX Net Worth"),
    createEl("span", missingFx.length ? "kpi-tag warn" : "kpi-tag", missingFx.length ? `Missing FX: ${missingFx.join(", ")}` : ccy)
  );
  const c1Val = createEl("div", `kpi-value ${nwVal >= 0 ? "" : "neg"}`, `${fmtMoney(nwVal)} ${ccy}`);
  const c1Sub = createEl("div", "kpi-sub");
  c1Sub.append(
    createEl("span", "", `Assets ${fmtMoney(assetsVal)}`),
    createEl("span", "", "·"),
    createEl("span", "", `Liab ${fmtMoney(liabVal)}`)
  );
  if (fxPairs.length > 0) {
    c1Sub.append(createEl("span", "", `· ${fxPairs.slice(0, 2).join(", ")}`));
  }
  card1.append(c1Top, c1Val, c1Sub);

  // Card 2: Monthly Surplus
  const months = pnl.months || [];
  const monthCount = months.length;
  const avgInc = monthCount ? Number(pnl.total_income || 0) / monthCount : 0;
  const avgExp = monthCount ? Number(pnl.total_expenses || 0) / monthCount : 0;
  const avgSurplus = monthCount ? Number(pnl.total_net_savings || 0) / monthCount : 0;
  const latestMonth = monthCount ? months[monthCount - 1] : null;

  const card2 = createEl("article", `kpi-card ${avgSurplus >= 0 ? "tone-ok" : "tone-err"}`);
  const c2Top = createEl("div", "kpi-top");
  c2Top.append(
    createEl("span", "kpi-label", "Monthly Surplus"),
    createEl("span", "kpi-tag", monthCount ? `${monthCount} mo avg` : "No P&L")
  );
  const c2Val = createEl(
    "div",
    `kpi-value ${avgSurplus >= 0 ? "pos" : "neg"}`,
    `${fmtSignedMoney(avgSurplus, ccy)}`
  );
  const c2Sub = createEl("div", "kpi-sub");
  c2Sub.textContent = latestMonth
    ? `In ${fmtMoney(avgInc)} · Out ${fmtMoney(avgExp)} · ${latestMonth.month}: ${fmtSignedMoney(latestMonth.net_savings)}`
    : "Add Income & Expenses postings";
  card2.append(c2Top, c2Val, c2Sub);

  // Card 3: Savings Rate %
  const avgRate = Number(pnl.average_savings_rate_pct || 0);
  const clampedRate = Math.max(0, Math.min(100, avgRate));
  const card3Tone = avgRate >= 20 ? "tone-ok" : avgRate >= 0 ? "tone-warn" : "tone-err";
  const card3 = createEl("article", `kpi-card ${card3Tone}`);
  const c3Top = createEl("div", "kpi-top");
  c3Top.append(
    createEl("span", "kpi-label", "Savings Rate"),
    createEl("span", "kpi-tag", latestMonth ? `${latestMonth.month}: ${fmtPct(latestMonth.savings_rate_pct)}` : "Avg")
  );
  const c3Val = createEl("div", `kpi-value ${avgRate >= 0 ? "" : "neg"}`, fmtPct(avgRate, 1));
  const barTrack = createEl("div", "progress-track");
  const barFill = createEl("div", "progress-fill");
  barFill.style.width = `${clampedRate}%`;
  barTrack.appendChild(barFill);
  const c3Sub = createEl("div", "kpi-sub", `Net savings ${fmtSignedMoney(pnl.total_net_savings || 0, ccy)} over ${monthCount} mo`);
  card3.append(c3Top, c3Val, barTrack, c3Sub);

  // Card 4: Balance Assertions Passed/Failed
  const issues = val.issues || [];
  const totalAssertions = Number(val.checked_assertions || 0);
  const failedAssertions = issues.filter((i) => i.code === "BALANCE_ASSERTION_FAILED").length;
  const passedAssertions = Math.max(0, totalAssertions - failedAssertions);
  const otherErrors = issues.filter((i) => i.severity === "error" && i.code !== "BALANCE_ASSERTION_FAILED").length;

  let assertTone = "tone-accent";
  let assertTagClass = "kpi-tag";
  let assertTagText = "None";
  let assertValueText = "0 Checked";

  if (totalAssertions > 0 && failedAssertions === 0) {
    assertTone = "tone-ok";
    assertTagClass = "kpi-tag ok";
    assertTagText = "100% Passed";
    assertValueText = `${passedAssertions} / ${totalAssertions} Passed`;
  } else if (failedAssertions > 0) {
    assertTone = "tone-err";
    assertTagClass = "kpi-tag err";
    assertTagText = `${failedAssertions} Failed`;
    assertValueText = `${passedAssertions} Passed · ${failedAssertions} Failed`;
  }

  const card4 = createEl("article", `kpi-card ${assertTone}`);
  const c4Top = createEl("div", "kpi-top");
  c4Top.append(
    createEl("span", "kpi-label", "Balance Assertions"),
    createEl("span", assertTagClass, assertTagText)
  );
  const c4Val = createEl(
    "div",
    `kpi-value ${failedAssertions > 0 ? "neg" : totalAssertions > 0 ? "pos" : ""}`,
    assertValueText
  );
  const c4Sub = createEl(
    "div",
    "kpi-sub",
    `${val.checked_transactions || 0} txns verified · ${otherErrors} other error${otherErrors === 1 ? "" : "s"}`
  );
  card4.append(c4Top, c4Val, c4Sub);

  dom.kpiCards.append(card1, card2, card3, card4);
}

/* ---------- 2. Interactive 3-Scenario Net Worth & Cash-Flow Chart ---------- */

function renderScenarioForecast(forecast) {
  if (!forecast || !forecast.scenarios) {
    dom.scenarioStrip.innerHTML = "";
    dom.scenarioChart.innerHTML = '<div class="empty-state">No forecast data available.</div>';
    dom.projectionBody.innerHTML = "";
    return;
  }

  const ccy = forecast.base_currency || "USD";
  const years = forecast.years || state.years;
  const inflPct = (Number(forecast.annual_inflation_rate || 0) * 100).toFixed(1);
  const isReal = state.valueMode === "real";

  dom.forecastSubtitle.textContent = `${years}-year (${forecast.total_months} mo) compounding · ${inflPct}% inflation · ${isReal ? "Inflation-adjusted (Real)" : "Nominal"} ${ccy}`;

  const order = [
    { key: "Conservative", cls: "tone-cons", color: "#f59e0b" },
    { key: "Base", cls: "tone-base", color: "#38bdf8" },
    { key: "Growth", cls: "tone-grow", color: "#10b981" },
  ];

  // Summary strip
  dom.scenarioStrip.innerHTML = "";
  for (const item of order) {
    const sc = forecast.scenarios[item.key];
    if (!sc) continue;
    const endVal = isReal ? sc.ending_real_net_worth : sc.ending_net_worth;
    const altVal = isReal ? sc.ending_net_worth : sc.ending_real_net_worth;
    const pill = createEl("div", "scenario-pill");
    const head = createEl("div", "scenario-pill-head");
    head.append(
      createEl("span", item.cls, sc.name),
      createEl("span", "", `${(Number(sc.annual_return_rate) * 100).toFixed(0)}% ret · ${(Number(sc.annual_income_growth_rate) * 100).toFixed(1)}% inc`)
    );
    const val = createEl("div", `scenario-pill-val ${item.cls}`, `${fmtMoney(endVal)} ${ccy}`);
    const sub = createEl(
      "div",
      "scenario-pill-sub",
      `${isReal ? "Nominal" : "Real"}: ${fmtMoney(altVal)} · Returns: ${fmtSignedMoney(sc.total_investment_returns)}`
    );
    pill.append(head, val, sub);
    dom.scenarioStrip.appendChild(pill);
  }

  // Yearly summary table
  dom.projectionBody.innerHTML = "";
  for (const row of forecast.yearly_summary || []) {
    const tr = document.createElement("tr");
    const tdYr = createEl("td", "", `Year ${row.year}`);
    const tdMo = createEl("td", "", row.month_label);
    tr.append(tdYr, tdMo);
    for (const item of order) {
      const vals = row.scenarios && row.scenarios[item.key];
      const cellVal = vals ? (isReal ? vals.real_net_worth : vals.projected_net_worth) : 0;
      tr.appendChild(createEl("td", "num", `${fmtMoney(cellVal)} ${ccy}`));
    }
    dom.projectionBody.appendChild(tr);
  }

  // Interactive SVG Chart
  drawScenarioSvg(forecast, ccy, isReal);
}

function drawScenarioSvg(forecast, ccy, isReal) {
  dom.scenarioChart.innerHTML = "";
  dom.scenarioTooltip.classList.add("hidden");

  const consSc = forecast.scenarios.Conservative;
  const baseSc = forecast.scenarios.Base;
  const growSc = forecast.scenarios.Growth;
  if (!consSc || !baseSc || !growSc || baseSc.months.length === 0) {
    dom.scenarioChart.innerHTML = '<div class="empty-state">Add transactions to generate a forecast curve.</div>';
    return;
  }

  const startNw = Number(forecast.starting_net_worth || 0);
  const valKey = isReal ? "real_net_worth" : "projected_net_worth";

  const points = [
    {
      idx: 0,
      label: "Start",
      yearTag: "Now",
      cons: startNw,
      base: startNw,
      grow: startNw,
      baseIncome: Number(forecast.baseline_monthly_income || 0),
      baseExpenses: Number(forecast.baseline_monthly_expenses || 0),
      baseNetCf: Number(forecast.baseline_monthly_income || 0) - Number(forecast.baseline_monthly_expenses || 0),
      baseReturn: 0,
      consReal: startNw,
      baseReal: startNw,
      growReal: startNw,
    },
  ];

  for (let i = 0; i < baseSc.months.length; i += 1) {
    const cm = consSc.months[i];
    const bm = baseSc.months[i];
    const gm = growSc.months[i];
    points.push({
      idx: i + 1,
      label: bm.month_label,
      yearTag: `Yr ${bm.year_index + 1} · Mo ${bm.month_index}`,
      cons: Number(cm[valKey]),
      base: Number(bm[valKey]),
      grow: Number(gm[valKey]),
      baseIncome: Number(bm.projected_income),
      baseExpenses: Number(bm.projected_expenses),
      baseNetCf: Number(bm.net_cash_flow),
      baseReturn: Number(bm.investment_return),
      consReal: Number(cm.real_net_worth),
      baseReal: Number(bm.real_net_worth),
      growReal: Number(gm.real_net_worth),
    });
  }

  const width = 760;
  const height = 285;
  const padL = 66;
  const padR = 20;
  const padT = 18;
  const padB = 34;
  const plotW = width - padL - padR;
  const plotH = height - padT - padB;

  const allVals = points.flatMap((p) => [p.cons, p.base, p.grow]);
  const rawMin = Math.min(...allVals);
  const rawMax = Math.max(...allVals);
  const rawSpan = rawMax - rawMin || Math.max(1000, Math.abs(rawMax) * 0.2 || 1000);
  const minVal = rawMin - rawSpan * 0.06;
  const maxVal = rawMax + rawSpan * 0.08;
  const span = maxVal - minVal || 1;

  const xFor = (i) => padL + (i * plotW) / Math.max(1, points.length - 1);
  const yFor = (v) => padT + (1 - (v - minVal) / span) * plotH;

  const svg = svgEl("svg", { viewBox: `0 0 ${width} ${height}`, role: "img", "aria-label": "3-Scenario Net Worth Projection" });

  // Gradient for Conservative-to-Growth fan band
  const defs = svgEl("defs");
  const fanGrad = svgEl("linearGradient", { id: "fanGrad", x1: "0", y1: "0", x2: "0", y2: "1" });
  fanGrad.appendChild(svgEl("stop", { offset: "0%", "stop-color": "#10b981", "stop-opacity": "0.24" }));
  fanGrad.appendChild(svgEl("stop", { offset: "55%", "stop-color": "#38bdf8", "stop-opacity": "0.14" }));
  fanGrad.appendChild(svgEl("stop", { offset: "100%", "stop-color": "#f59e0b", "stop-opacity": "0.08" }));
  defs.appendChild(fanGrad);
  svg.appendChild(defs);

  // Horizontal gridlines (5 ticks)
  const ticks = 4;
  for (let t = 0; t <= ticks; t += 1) {
    const val = minVal + (span * t) / ticks;
    const y = yFor(val);
    svg.appendChild(
      svgEl("line", {
        x1: padL,
        y1: y.toFixed(1),
        x2: width - padR,
        y2: y.toFixed(1),
        stroke: "#1e293b",
        "stroke-dasharray": t === 0 ? "none" : "3 4",
        "stroke-width": "1",
      })
    );
    const lbl = svgEl("text", {
      x: padL - 8,
      y: (y + 3.5).toFixed(1),
      "text-anchor": "end",
      "font-size": "10.5",
      fill: "#7c8ea8",
    });
    lbl.textContent = fmtCompact(val);
    svg.appendChild(lbl);
  }

  // Zero reference line if range crosses zero
  if (minVal < 0 && maxVal > 0) {
    const zy = yFor(0);
    svg.appendChild(
      svgEl("line", {
        x1: padL,
        y1: zy.toFixed(1),
        x2: width - padR,
        y2: zy.toFixed(1),
        stroke: "#475569",
        "stroke-dasharray": "4 3",
        "stroke-width": "1",
      })
    );
  }

  // X-axis year ticks
  const stepTick = Math.max(12, Math.floor((points.length - 1) / 5 / 12) * 12 || 12);
  for (let i = 0; i < points.length; i += 1) {
    const isEnd = i === points.length - 1;
    if (i === 0 || i % stepTick === 0 || isEnd) {
      if (!isEnd && points.length - 1 - i < 6) continue;
      const x = xFor(i);
      const tickLbl = svgEl("text", {
        x: x.toFixed(1),
        y: height - 10,
        "text-anchor": i === 0 ? "start" : isEnd ? "end" : "middle",
        "font-size": "10.5",
        fill: "#7c8ea8",
      });
      tickLbl.textContent = points[i].label;
      svg.appendChild(tickLbl);
    }
  }

  // Fan area polygon (Growth forward, Conservative backward)
  const growUpper = points.map((p, i) => `${xFor(i).toFixed(1)},${yFor(p.grow).toFixed(1)}`);
  const consLower = [...points].reverse().map((p, revIdx) => {
    const i = points.length - 1 - revIdx;
    return `${xFor(i).toFixed(1)},${yFor(p.cons).toFixed(1)}`;
  });
  svg.appendChild(
    svgEl("path", {
      d: `M ${growUpper.join(" L ")} L ${consLower.join(" L ")} Z`,
      fill: "url(#fanGrad)",
    })
  );

  // Scenario paths
  const makePathD = (key) =>
    "M " + points.map((p, i) => `${xFor(i).toFixed(1)},${yFor(p[key]).toFixed(1)}`).join(" L ");

  svg.appendChild(
    svgEl("path", {
      d: makePathD("cons"),
      fill: "none",
      stroke: "#f59e0b",
      "stroke-width": "2",
      "stroke-dasharray": "5 3",
    })
  );
  svg.appendChild(
    svgEl("path", {
      d: makePathD("grow"),
      fill: "none",
      stroke: "#10b981",
      "stroke-width": "2",
    })
  );
  svg.appendChild(
    svgEl("path", {
      d: makePathD("base"),
      fill: "none",
      stroke: "#38bdf8",
      "stroke-width": "2.6",
    })
  );

  // End dots
  const lastIdx = points.length - 1;
  const lastX = xFor(lastIdx);
  for (const [key, color] of [
    ["cons", "#f59e0b"],
    ["base", "#38bdf8"],
    ["grow", "#10b981"],
  ]) {
    svg.appendChild(
      svgEl("circle", {
        cx: lastX.toFixed(1),
        cy: yFor(points[lastIdx][key]).toFixed(1),
        r: "3.8",
        fill: color,
        stroke: "#0b101b",
        "stroke-width": "1.5",
      })
    );
  }

  // Hover elements
  const guideLine = svgEl("line", {
    x1: padL,
    y1: padT,
    x2: padL,
    y2: height - padB,
    stroke: "#94a3b8",
    "stroke-width": "1",
    "stroke-dasharray": "3 3",
    visibility: "hidden",
  });
  const dotGrow = svgEl("circle", { r: "4.5", fill: "#10b981", stroke: "#0b101b", "stroke-width": "1.5", visibility: "hidden" });
  const dotBase = svgEl("circle", { r: "5", fill: "#38bdf8", stroke: "#0b101b", "stroke-width": "1.5", visibility: "hidden" });
  const dotCons = svgEl("circle", { r: "4.5", fill: "#f59e0b", stroke: "#0b101b", "stroke-width": "1.5", visibility: "hidden" });

  const hitRect = svgEl("rect", {
    x: padL,
    y: padT,
    width: plotW,
    height: plotH,
    fill: "transparent",
    style: "cursor: crosshair;",
  });

  function showAtClientX(clientX) {
    const rect = svg.getBoundingClientRect();
    const wrapRect = dom.scenarioChartWrap.getBoundingClientRect();
    if (!rect.width) return;
    const svgX = ((clientX - rect.left) / rect.width) * width;
    const clampedX = Math.max(padL, Math.min(width - padR, svgX));
    const ratio = (clampedX - padL) / Math.max(1, plotW);
    const idx = Math.round(ratio * (points.length - 1));
    const pt = points[idx];
    const px = xFor(idx);

    guideLine.setAttribute("x1", px.toFixed(1));
    guideLine.setAttribute("x2", px.toFixed(1));
    guideLine.setAttribute("visibility", "visible");

    dotGrow.setAttribute("cx", px.toFixed(1));
    dotGrow.setAttribute("cy", yFor(pt.grow).toFixed(1));
    dotGrow.setAttribute("visibility", "visible");

    dotBase.setAttribute("cx", px.toFixed(1));
    dotBase.setAttribute("cy", yFor(pt.base).toFixed(1));
    dotBase.setAttribute("visibility", "visible");

    dotCons.setAttribute("cx", px.toFixed(1));
    dotCons.setAttribute("cy", yFor(pt.cons).toFixed(1));
    dotCons.setAttribute("visibility", "visible");

    dom.scenarioTooltip.innerHTML = "";
    dom.scenarioTooltip.appendChild(createEl("div", "tt-title", `${pt.label} · ${pt.yearTag}`));

    const addRow = (label, val, color) => {
      const row = createEl("div", "tt-row");
      const key = createEl("span", "tt-key");
      if (color) {
        const dot = createEl("i", "tt-dot");
        dot.style.background = color;
        key.appendChild(dot);
      }
      key.appendChild(document.createTextNode(label));
      row.append(key, createEl("strong", "", val));
      dom.scenarioTooltip.appendChild(row);
    };

    addRow("Growth", `${fmtMoney(pt.grow)} ${ccy}`, "#10b981");
    addRow("Base", `${fmtMoney(pt.base)} ${ccy}`, "#38bdf8");
    addRow("Conservative", `${fmtMoney(pt.cons)} ${ccy}`, "#f59e0b");
    dom.scenarioTooltip.appendChild(createEl("div", "tt-divider"));
    addRow("Base Income", `${fmtMoney(pt.baseIncome)} ${ccy}`);
    addRow("Base Expenses", `${fmtMoney(pt.baseExpenses)} ${ccy}`);
    addRow("Net Cash Flow", fmtSignedMoney(pt.baseNetCf, ccy));
    if (idx > 0) {
      addRow("Base Return", fmtSignedMoney(pt.baseReturn, ccy));
    }

    dom.scenarioTooltip.classList.remove("hidden");
    const relX = (px / width) * rect.width + (rect.left - wrapRect.left);
    const ttW = dom.scenarioTooltip.offsetWidth || 210;
    const placeLeft = relX + 16 + ttW > wrapRect.width - 8;
    dom.scenarioTooltip.style.left = `${Math.max(8, placeLeft ? relX - ttW - 14 : relX + 14)}px`;
    dom.scenarioTooltip.style.top = "14px";
  }

  function hideTooltip() {
    guideLine.setAttribute("visibility", "hidden");
    dotGrow.setAttribute("visibility", "hidden");
    dotBase.setAttribute("visibility", "hidden");
    dotCons.setAttribute("visibility", "hidden");
    dom.scenarioTooltip.classList.add("hidden");
  }

  hitRect.addEventListener("mousemove", (e) => showAtClientX(e.clientX));
  hitRect.addEventListener("touchmove", (e) => {
    if (e.touches[0]) showAtClientX(e.touches[0].clientX);
  }, { passive: true });
  hitRect.addEventListener("mouseleave", hideTooltip);

  svg.append(guideLine, dotGrow, dotBase, dotCons, hitRect);
  dom.scenarioChart.appendChild(svg);
}

/* ---------- 3. Monthly P&L Bar Visualization ---------- */

function renderMonthlyPnl(pnl) {
  dom.pnlTotals.innerHTML = "";
  dom.pnlBody.innerHTML = "";
  dom.pnlChart.innerHTML = "";
  dom.pnlTooltip.classList.add("hidden");

  if (!pnl) return;
  const ccy = pnl.base_currency || "USD";
  const months = pnl.months || [];
  dom.pnlPeriodSummary.textContent = months.length
    ? `${months[0].month} – ${months[months.length - 1].month} (${ccy})`
    : `No monthly data (${ccy})`;

  const totalsData = [
    { label: "Total Income", value: `${fmtMoney(pnl.total_income || 0)} ${ccy}`, cls: "tone-grow" },
    { label: "Total Expenses", value: `${fmtMoney(pnl.total_expenses || 0)} ${ccy}`, cls: "neg" },
    { label: "Net Savings", value: fmtSignedMoney(pnl.total_net_savings || 0, ccy), cls: Number(pnl.total_net_savings || 0) >= 0 ? "tone-base" : "neg" },
  ];
  for (const item of totalsData) {
    const box = createEl("div", "pnl-total-box");
    const lbl = createEl("span", "", item.label);
    const val = createEl("strong", item.cls === "neg" ? "" : item.cls, item.value);
    if (item.cls === "neg") val.style.color = "var(--err)";
    box.append(lbl, val);
    dom.pnlTotals.appendChild(box);
  }

  for (const m of months) {
    const tr = document.createElement("tr");
    tr.append(
      createEl("td", "", m.month),
      createEl("td", "num", fmtMoney(m.income)),
      createEl("td", "num", fmtMoney(m.expenses)),
      createEl("td", "num", fmtSignedMoney(m.net_savings)),
      createEl("td", "num", fmtPct(m.savings_rate_pct, 1))
    );
    dom.pnlBody.appendChild(tr);
  }

  if (months.length === 0) {
    dom.pnlChart.innerHTML = '<div class="empty-state">No Income or Expenses postings recorded yet.</div>';
    return;
  }

  const width = 520;
  const height = 210;
  const padL = 50;
  const padR = 14;
  const padT = 16;
  const padB = 30;
  const plotW = width - padL - padR;
  const plotH = height - padT - padB;

  const maxVal = Math.max(
    100,
    ...months.map((m) => Math.max(Number(m.income), Number(m.expenses), Math.abs(Number(m.net_savings))))
  ) * 1.1;

  const yFor = (v) => padT + (1 - Math.max(0, v) / maxVal) * plotH;
  const svg = svgEl("svg", { viewBox: `0 0 ${width} ${height}`, role: "img", "aria-label": "Monthly Income vs Expenses Bar Chart" });

  // Gridlines
  for (let t = 0; t <= 3; t += 1) {
    const val = (maxVal * t) / 3;
    const y = yFor(val);
    svg.appendChild(
      svgEl("line", {
        x1: padL,
        y1: y.toFixed(1),
        x2: width - padR,
        y2: y.toFixed(1),
        stroke: "#1e293b",
        "stroke-dasharray": t === 0 ? "none" : "3 4",
      })
    );
    const lbl = svgEl("text", {
      x: padL - 6,
      y: (y + 3.5).toFixed(1),
      "text-anchor": "end",
      "font-size": "10",
      fill: "#7c8ea8",
    });
    lbl.textContent = fmtCompact(val);
    svg.appendChild(lbl);
  }

  const slotW = plotW / months.length;
  const groupW = Math.min(44, slotW * 0.72);
  const barW = Math.max(5, (groupW - 4) / 2);
  const baseY = yFor(0);

  months.forEach((m, i) => {
    const cx = padL + slotW * (i + 0.5);
    const inc = Number(m.income);
    const exp = Number(m.expenses);
    const net = Number(m.net_savings);

    const incH = Math.max(1, baseY - yFor(inc));
    const expH = Math.max(1, baseY - yFor(exp));

    const hoverBg = svgEl("rect", {
      x: (padL + slotW * i).toFixed(1),
      y: padT,
      width: slotW.toFixed(1),
      height: plotH,
      rx: "4",
      fill: "transparent",
    });

    const incBar = svgEl("rect", {
      x: (cx - barW - 1.5).toFixed(1),
      y: yFor(inc).toFixed(1),
      width: barW.toFixed(1),
      height: incH.toFixed(1),
      rx: "2.5",
      fill: "#10b981",
      opacity: "0.9",
    });

    const expBar = svgEl("rect", {
      x: (cx + 1.5).toFixed(1),
      y: yFor(exp).toFixed(1),
      width: barW.toFixed(1),
      height: expH.toFixed(1),
      rx: "2.5",
      fill: "#f43f5e",
      opacity: "0.9",
    });

    const netY = yFor(Math.max(0, net));
    const netDot = svgEl("circle", {
      cx: cx.toFixed(1),
      cy: netY.toFixed(1),
      r: "3.5",
      fill: net >= 0 ? "#38bdf8" : "#fb7185",
      stroke: "#0b101b",
      "stroke-width": "1.3",
    });

    const showLabel = months.length <= 8 || i % Math.ceil(months.length / 8) === 0 || i === months.length - 1;
    if (showLabel) {
      const mLbl = svgEl("text", {
        x: cx.toFixed(1),
        y: height - 9,
        "text-anchor": "middle",
        "font-size": "10",
        fill: "#7c8ea8",
      });
      mLbl.textContent = months.length > 7 ? m.month.slice(2) : m.month;
      svg.appendChild(mLbl);
    }

    const hitSlot = svgEl("rect", {
      x: (padL + slotW * i).toFixed(1),
      y: padT,
      width: slotW.toFixed(1),
      height: plotH,
      fill: "transparent",
      style: "cursor: pointer;",
    });

    hitSlot.addEventListener("mouseenter", () => {
      hoverBg.setAttribute("fill", "rgba(56, 189, 248, 0.08)");
      dom.pnlTooltip.innerHTML = "";
      dom.pnlTooltip.appendChild(createEl("div", "tt-title", m.month));

      const addRow = (label, val, color) => {
        const row = createEl("div", "tt-row");
        const key = createEl("span", "tt-key");
        if (color) {
          const dot = createEl("i", "tt-dot");
          dot.style.background = color;
          key.appendChild(dot);
        }
        key.appendChild(document.createTextNode(label));
        row.append(key, createEl("strong", "", val));
        dom.pnlTooltip.appendChild(row);
      };

      addRow("Income", `${fmtMoney(inc)} ${ccy}`, "#10b981");
      addRow("Expenses", `${fmtMoney(exp)} ${ccy}`, "#f43f5e");
      addRow("Surplus", fmtSignedMoney(net, ccy), "#38bdf8");
      addRow("Savings Rate", fmtPct(m.savings_rate_pct, 1));
      if (m.unconverted_currencies && m.unconverted_currencies.length > 0) {
        addRow("Missing FX", m.unconverted_currencies.join(", "), "#f59e0b");
      }

      dom.pnlTooltip.classList.remove("hidden");
      const svgRect = svg.getBoundingClientRect();
      const wrapRect = dom.pnlChartWrap.getBoundingClientRect();
      const relX = (cx / width) * svgRect.width + (svgRect.left - wrapRect.left);
      const ttW = dom.pnlTooltip.offsetWidth || 195;
      const placeLeft = relX + ttW / 2 > wrapRect.width - 8;
      dom.pnlTooltip.style.left = `${Math.max(8, placeLeft ? relX - ttW - 10 : Math.min(wrapRect.width - ttW - 8, relX - ttW / 2))}px`;
      dom.pnlTooltip.style.top = "10px";
    });

    hitSlot.addEventListener("mouseleave", () => {
      hoverBg.setAttribute("fill", "transparent");
      dom.pnlTooltip.classList.add("hidden");
    });

    svg.append(hoverBg, incBar, expBar, netDot, hitSlot);
  });

  dom.pnlChart.appendChild(svg);
}

/* ---------- 4. Collapsible Hierarchical Account Tree ---------- */

function buildAccountTreeData(trialBalance, fxNetWorth) {
  const rootsOrder = ["Assets", "Liabilities", "Income", "Expenses", "Equity"];
  const fxRates = (fxNetWorth && fxNetWorth.fx_rates) || {};
  const baseCcy = (fxNetWorth && fxNetWorth.base_currency) || "USD";
  const accountBalances = (trialBalance && trialBalance.account_balances) || {};

  const makeNode = (name, fullPath, rootName) => ({
    name,
    fullPath,
    rootName,
    ownBalances: {},
    totalBalances: {},
    totalBase: 0,
    hasConvertible: false,
    children: new Map(),
  });

  const rootMap = new Map();
  for (const r of rootsOrder) {
    rootMap.set(r, makeNode(r, r, r));
  }

  for (const [acct, ccyMap] of Object.entries(accountBalances)) {
    const parts = acct.split(":");
    const rootName = parts[0];
    if (!rootMap.has(rootName)) {
      rootMap.set(rootName, makeNode(rootName, rootName, rootName));
    }
    let cursor = rootMap.get(rootName);
    let prefix = rootName;
    for (let i = 1; i < parts.length; i += 1) {
      prefix = `${prefix}:${parts[i]}`;
      if (!cursor.children.has(parts[i])) {
        cursor.children.set(parts[i], makeNode(parts[i], prefix, rootName));
      }
      cursor = cursor.children.get(parts[i]);
    }
    for (const [ccy, amtStr] of Object.entries(ccyMap)) {
      cursor.ownBalances[ccy] = (cursor.ownBalances[ccy] || 0) + Number(amtStr);
    }
  }

  function rollup(node) {
    const totals = { ...node.ownBalances };
    for (const child of node.children.values()) {
      rollup(child);
      for (const [ccy, amt] of Object.entries(child.totalBalances)) {
        totals[ccy] = (totals[ccy] || 0) + amt;
      }
    }
    node.totalBalances = totals;
    let baseSum = 0;
    let convertible = false;
    for (const [ccy, amt] of Object.entries(totals)) {
      if (ccy === baseCcy) {
        baseSum += amt;
        convertible = true;
      } else if (fxRates[ccy] !== undefined) {
        baseSum += amt * Number(fxRates[ccy]);
        convertible = true;
      }
    }
    node.totalBase = baseSum;
    node.hasConvertible = convertible;
  }

  for (const rootNode of rootMap.values()) {
    rollup(rootNode);
  }

  return { rootMap, rootsOrder, baseCcy };
}

function renderAccountTree(data) {
  dom.accountTree.innerHTML = "";
  const { rootMap, rootsOrder, baseCcy } = buildAccountTreeData(data.trial_balance, data.fx_net_worth);

  const visibleRoots = rootsOrder
    .map((name) => rootMap.get(name))
    .filter((node) => node && (node.name !== "Equity" || node.children.size > 0 || Object.keys(node.totalBalances).length > 0));

  const hasAnyAccount = visibleRoots.some((r) => r.children.size > 0 || Object.keys(r.totalBalances).length > 0);
  if (!hasAnyAccount) {
    dom.accountTree.innerHTML = '<div class="empty-state">No account activity in trial balance yet.</div>';
    return;
  }

  function renderNode(node, depth) {
    const wrap = document.createElement("div");
    const isParent = node.children.size > 0;
    const isCollapsed = state.collapsedAccounts.has(node.fullPath);

    const row = createEl("div", `tree-node-row${depth === 0 ? " is-root" : ""}${state.selectedAccountFilter === node.fullPath ? " active-filter" : ""}`);
    row.style.paddingLeft = `${8 + depth * 18}px`;

    const left = createEl("div", "tree-node-left");
    if (isParent) {
      const chev = createEl("button", "tree-chevron", isCollapsed ? "▸" : "▾");
      chev.type = "button";
      chev.setAttribute("aria-label", `${isCollapsed ? "Expand" : "Collapse"} ${node.fullPath}`);
      chev.addEventListener("click", (e) => {
        e.stopPropagation();
        if (state.collapsedAccounts.has(node.fullPath)) {
          state.collapsedAccounts.delete(node.fullPath);
        } else {
          state.collapsedAccounts.add(node.fullPath);
        }
        renderAccountTree(state.data);
      });
      left.appendChild(chev);
    } else {
      left.appendChild(createEl("span", "tree-chevron-spacer"));
    }

    if (depth === 0) {
      left.appendChild(createEl("span", `tree-dot root-${node.rootName}`));
    }
    left.appendChild(createEl("span", "tree-name", node.name));

    const balances = createEl("div", "tree-balances");
    const nativeEntries = Object.entries(node.totalBalances).filter(([, amt]) => Math.abs(amt) > 0.0001);
    for (const [ccy, amt] of nativeEntries) {
      if (ccy !== baseCcy || nativeEntries.length > 1) {
        balances.appendChild(createEl("span", "tree-native-badge", `${fmtMoney(amt)} ${ccy}`));
      }
    }

    const baseText = node.hasConvertible
      ? `${fmtMoney(node.totalBase)} ${baseCcy}`
      : nativeEntries.length === 0
        ? `0.00 ${baseCcy}`
        : "—";
    balances.appendChild(createEl("span", "tree-base-amt", baseText));

    row.append(left, balances);
    row.addEventListener("click", () => {
      state.selectedAccountFilter = state.selectedAccountFilter === node.fullPath ? "" : node.fullPath;
      dom.treeFilterClear.classList.toggle("hidden", !state.selectedAccountFilter);
      renderAccountTree(state.data);
      renderTransactions(state.data.transactions || []);
    });

    wrap.appendChild(row);

    if (isParent && !isCollapsed) {
      const childList = createEl("div", "tree-children");
      const sortedChildren = [...node.children.values()].sort((a, b) => a.name.localeCompare(b.name));
      for (const child of sortedChildren) {
        childList.appendChild(renderNode(child, depth + 1));
      }
      wrap.appendChild(childList);
    }

    return wrap;
  }

  for (const rootNode of visibleRoots) {
    dom.accountTree.appendChild(renderNode(rootNode, 0));
  }
}

function setAllTreeCollapsed(collapse) {
  state.collapsedAccounts.clear();
  if (collapse && state.data) {
    const { rootMap } = buildAccountTreeData(state.data.trial_balance, state.data.fx_net_worth);
    const collect = (node) => {
      if (node.children.size > 0) {
        state.collapsedAccounts.add(node.fullPath);
        for (const child of node.children.values()) collect(child);
      }
    };
    for (const r of rootMap.values()) collect(r);
  }
  if (state.data) renderAccountTree(state.data);
}

/* ---------- 5. Transactions Table ---------- */

function renderTransactions(txns) {
  const query = dom.txnFilter.value.trim().toLowerCase();
  const acctFilter = state.selectedAccountFilter;
  dom.txnBody.innerHTML = "";

  let matched = 0;
  for (const txn of txns) {
    const title = [txn.payee, txn.narration].filter(Boolean).join(" — ") || "(no narration)";
    const postingText = txn.postings.map((p) => `${p.account} ${p.amount || ""} ${p.currency || ""}`).join(" ");

    if (acctFilter) {
      const hasAcct = txn.postings.some(
        (p) => p.account === acctFilter || p.account.startsWith(`${acctFilter}:`)
      );
      if (!hasAcct) continue;
    }

    if (query && !title.toLowerCase().includes(query) && !postingText.toLowerCase().includes(query) && !txn.date.includes(query)) {
      continue;
    }

    matched += 1;
    const tr = document.createElement("tr");
    const tdDate = createEl("td", "", txn.date);
    const tdDesc = createEl("td", "", title);
    const tdPost = document.createElement("td");
    for (const p of txn.postings) {
      tdPost.appendChild(
        createEl(
          "div",
          "posting-line",
          `${p.account}: ${p.amount !== null ? fmtMoney(p.amount) : "?"} ${p.currency || ""}`
        )
      );
    }
    tr.append(tdDate, tdDesc, tdPost);
    dom.txnBody.appendChild(tr);
  }

  dom.txnCount.textContent = acctFilter ? `${matched} (${acctFilter})` : `${matched}`;
  if (matched === 0) {
    const tr = document.createElement("tr");
    const td = createEl("td", "empty-state", "No matching transactions.");
    td.colSpan = 3;
    tr.appendChild(td);
    dom.txnBody.appendChild(tr);
  }
}

/* ---------- 6. Live Beancount Editor with Inline Balance-Error Badges ---------- */

function jumpToEditorLine(lineNumber) {
  const lines = dom.editor.value.split("\n");
  const clamped = Math.max(1, Math.min(lines.length, lineNumber));
  let pos = 0;
  for (let i = 0; i < clamped - 1; i += 1) {
    pos += lines[i].length + 1;
  }
  dom.editor.focus();
  dom.editor.setSelectionRange(pos, pos + lines[clamped - 1].length);
  const targetTop = Math.max(0, (clamped - 4) * 20);
  dom.editor.scrollTop = targetTop;
  syncEditorScroll();
}

function syncEditorScroll() {
  dom.lineGutter.scrollTop = dom.editor.scrollTop;
  dom.editorHighlights.scrollTop = dom.editor.scrollTop;
  dom.editorHighlights.scrollLeft = dom.editor.scrollLeft;
}

function renderEditorDiagnostics(validation) {
  const lines = dom.editor.value.split("\n");
  const issues = (validation && validation.issues) || [];
  const lineIssues = new Map();

  for (const issue of issues) {
    const ln = Math.max(1, Math.min(lines.length, Number(issue.line_number) || 1));
    if (!lineIssues.has(ln)) lineIssues.set(ln, []);
    lineIssues.get(ln).push(issue);
  }

  dom.lineGutter.innerHTML = "";
  dom.editorHighlights.innerHTML = "";
  const gutterFrag = document.createDocumentFragment();
  const hlFrag = document.createDocumentFragment();

  for (let i = 0; i < lines.length; i += 1) {
    const ln = i + 1;
    const list = lineIssues.get(ln);

    let sevKind = "";
    let badgeCode = "";
    let badgeText = "";
    let titleMsg = "";

    if (list && list.length > 0) {
      const balIssue = list.find((it) => it.code === "BALANCE_ASSERTION_FAILED");
      const errIssue = list.find((it) => it.severity === "error");
      const primary = balIssue || errIssue || list[0];

      if (balIssue) {
        sevKind = "bal";
        badgeCode = "BAL";
        badgeText = balIssue.message.replace(/^Balance assertion failed for\s+/i, "Balance error: ");
      } else if (errIssue) {
        sevKind = "err";
        badgeCode = "ERR";
        badgeText = primary.message;
      } else {
        sevKind = "warn";
        badgeCode = "WARN";
        badgeText = primary.message;
      }
      titleMsg = list.map((it) => `[${it.code}] ${it.message}`).join("\n");
    }

    const gRow = createEl("div", `gutter-row${sevKind ? ` has-issue sev-${sevKind}` : ""}`);
    gRow.appendChild(createEl("span", "", String(ln)));
    if (sevKind) {
      gRow.title = titleMsg;
      gRow.appendChild(createEl("span", `gutter-badge ${sevKind}`, badgeCode));
      gRow.addEventListener("click", () => jumpToEditorLine(ln));
    }
    gutterFrag.appendChild(gRow);

    const hlRow = createEl("div", `hl-line${sevKind ? ` sev-${sevKind}` : ""}`);
    if (sevKind) {
      hlRow.appendChild(createEl("span", "hl-ghost-text", lines[i] || " "));
      const inlineBadge = createEl("span", `inline-badge ${sevKind}`, badgeText);
      hlRow.appendChild(inlineBadge);
    }
    hlFrag.appendChild(hlRow);
  }

  dom.lineGutter.appendChild(gutterFrag);
  dom.editorHighlights.appendChild(hlFrag);
  syncEditorScroll();

  // Issues list below editor
  dom.issuesBox.innerHTML = "";
  for (const issue of issues) {
    const row = createEl("div", `issue ${issue.severity}`);
    const msg = createEl("span", "", `Line ${issue.line_number}: ${issue.message}`);
    const code = createEl("span", "issue-code", issue.code);
    row.append(msg, code);
    row.addEventListener("click", () => jumpToEditorLine(issue.line_number));
    dom.issuesBox.appendChild(row);
  }
}

/* ---------- 7. Recurring Rules, Budget vs. Actual & Exports ---------- */

function serializeRulesForApi() {
  return state.recurringRules.map((r) => ({
    name: r.name,
    account: r.account,
    kind: r.kind,
    amount: r.amount,
    frequency: r.frequency,
    start_month: r.start_month,
    end_month: r.end_month,
    inflation_adjusted: r.inflation_adjusted,
  }));
}

function updateAccountSuggestions(trialBalance) {
  if (!dom.accountSuggestions || !trialBalance) return;
  const accounts = Object.keys(trialBalance.account_balances || {}).sort();
  dom.accountSuggestions.innerHTML = "";
  for (const acct of accounts) {
    const opt = document.createElement("option");
    opt.value = acct;
    dom.accountSuggestions.appendChild(opt);
  }
}

function renderRecurringRules() {
  const count = state.recurringRules.length;
  dom.rulesCount.textContent = `${count} active`;
  dom.rulesBody.innerHTML = "";
  if (count === 0) {
    const tr = document.createElement("tr");
    const td = createEl(
      "td",
      "empty-state",
      "No recurring rules added. Add a rule above to adjust the forecast."
    );
    td.colSpan = 5;
    tr.appendChild(td);
    dom.rulesBody.appendChild(tr);
    return;
  }

  const ccy = (state.data && state.data.projection_currency) || dom.currencySelect.value || "USD";
  for (const rule of state.recurringRules) {
    const tr = document.createElement("tr");

    const tdAcct = document.createElement("td");
    tdAcct.append(
      createEl("span", `rule-kind-tag ${rule.kind}`, rule.kind === "income" ? "INC" : "EXP"),
      document.createTextNode(rule.account || rule.name)
    );

    const tdFreq = createEl("td", "", rule.frequency);
    const tdAmt = createEl("td", "num", `${fmtMoney(rule.amount)} ${ccy}`);
    const winText = rule.end_month ? `M${rule.start_month}–M${rule.end_month}` : `M${rule.start_month}+`;
    const tdWin = createEl("td", "", winText);

    const tdAct = createEl("td", "num");
    const rmBtn = createEl("button", "btn ghost sm", "Remove");
    rmBtn.type = "button";
    rmBtn.addEventListener("click", () => {
      state.recurringRules = state.recurringRules.filter((r) => r.id !== rule.id);
      renderRecurringRules();
      scheduleForecastRefresh();
    });
    tdAct.appendChild(rmBtn);

    tr.append(tdAcct, tdFreq, tdAmt, tdWin, tdAct);
    dom.rulesBody.appendChild(tr);
  }
}

function populateBudgetMonthSelect(budgetReport) {
  const months = (budgetReport && budgetReport.months) || [];
  const validKeys = new Set(["__all__", ...months.map((m) => m.month)]);
  if (!validKeys.has(state.budgetMonth)) {
    state.budgetMonth = "__all__";
  }

  dom.budgetMonthSelect.innerHTML = "";
  const allOpt = document.createElement("option");
  allOpt.value = "__all__";
  allOpt.textContent = `All Months (${months.length})`;
  if (state.budgetMonth === "__all__") allOpt.selected = true;
  dom.budgetMonthSelect.appendChild(allOpt);

  for (const row of [...months].reverse()) {
    const opt = document.createElement("option");
    opt.value = row.month;
    opt.textContent = row.month;
    if (state.budgetMonth === row.month) opt.selected = true;
    dom.budgetMonthSelect.appendChild(opt);
  }
}

function statusBadge(status) {
  const label = status === "over" ? "Over" : status === "under" ? "Under" : "On Track";
  return createEl("span", `budget-status ${status}`, label);
}

function renderBudgetVsActual(budgetReport) {
  dom.budgetSummary.innerHTML = "";
  dom.budgetBody.innerHTML = "";

  if (!budgetReport || !budgetReport.months || budgetReport.months.length === 0) {
    dom.budgetSubtitle.textContent = "No expense postings to compare against budgets";
    const tr = document.createElement("tr");
    const td = createEl("td", "empty-state", "No monthly expense records found.");
    td.colSpan = 5;
    tr.appendChild(td);
    dom.budgetBody.appendChild(tr);
    return;
  }

  const ccy = budgetReport.base_currency || "USD";
  populateBudgetMonthSelect(budgetReport);

  const totalVar = Number(budgetReport.total_variance || 0);
  const summaryBoxes = [
    {
      label: "Over-Budget Months",
      value: `${budgetReport.over_budget_months} / ${budgetReport.months.length}`,
      cls: budgetReport.over_budget_months > 0 ? "neg" : "tone-grow",
    },
    {
      label: "Under-Budget Months",
      value: `${budgetReport.under_budget_months} / ${budgetReport.months.length}`,
      cls: "tone-grow",
    },
    {
      label: "Cumulative Variance",
      value: fmtSignedMoney(totalVar, ccy),
      cls: totalVar > 0 ? "neg" : "tone-grow",
    },
  ];
  for (const item of summaryBoxes) {
    const box = createEl("div", "pnl-total-box");
    const lbl = createEl("span", "", item.label);
    const val = createEl("strong", item.cls === "neg" ? "" : item.cls, item.value);
    if (item.cls === "neg") val.style.color = "var(--err)";
    box.append(lbl, val);
    dom.budgetSummary.appendChild(box);
  }

  if (state.budgetMonth === "__all__") {
    dom.budgetSubtitle.textContent = `Monthly totals (${ccy}) · click any month to edit category budgets`;
    dom.budgetTableHead.innerHTML = `
      <th>Month</th>
      <th class="num">Budget</th>
      <th class="num">Actual</th>
      <th class="num">Variance</th>
      <th class="num">Status</th>
    `;

    for (const row of budgetReport.months) {
      const tr = createEl("tr", `budget-row-${row.status} budget-row-clickable`);
      tr.title = `Inspect ${row.month} category breakdown`;
      const varCls = row.status === "over" ? "num var-over" : row.status === "under" ? "num var-under" : "num";
      const tdStatus = createEl("td", "num");
      tdStatus.appendChild(statusBadge(row.status));

      tr.append(
        createEl("td", "", row.month),
        createEl("td", "num", fmtMoney(row.total_budget)),
        createEl("td", "num", fmtMoney(row.total_actual)),
        createEl("td", varCls, `${fmtSignedMoney(row.total_variance)} (${fmtPct(row.variance_pct, 1)})`),
        tdStatus
      );
      tr.addEventListener("click", () => {
        state.budgetMonth = row.month;
        renderBudgetVsActual(budgetReport);
      });
      dom.budgetBody.appendChild(tr);
    }
    return;
  }

  const selectedRow = budgetReport.months.find((m) => m.month === state.budgetMonth);
  if (!selectedRow) return;

  dom.budgetSubtitle.textContent = `${selectedRow.month} category breakdown (${ccy}) · edit monthly targets inline`;
  dom.budgetTableHead.innerHTML = `
    <th>Expense Account</th>
    <th class="num">Budget</th>
    <th class="num">Actual</th>
    <th class="num">Variance</th>
    <th class="num">Status</th>
  `;

  for (const cat of selectedRow.categories || []) {
    const tr = createEl("tr", `budget-row-${cat.status}`);
    const tdAcct = createEl("td", "", cat.account.replace(/^Expenses:/, ""));
    tdAcct.title = cat.account;

    const tdBudget = createEl("td", "num");
    const inp = createEl("input", "budget-input");
    inp.type = "number";
    inp.min = "0";
    inp.step = "5";
    inp.value = Number(cat.budget).toFixed(2);
    inp.setAttribute("aria-label", `Monthly budget for ${cat.account}`);
    inp.addEventListener("change", () => {
      const parsed = Number(inp.value);
      if (Number.isNaN(parsed) || parsed < 0) return;
      state.budgetOverrides[cat.account] = parsed.toFixed(2);
      refreshBudgetReport();
    });
    tdBudget.appendChild(inp);

    const varCls = cat.status === "over" ? "num var-over" : cat.status === "under" ? "num var-under" : "num";
    const tdStatus = createEl("td", "num");
    tdStatus.appendChild(statusBadge(cat.status));

    tr.append(
      tdAcct,
      tdBudget,
      createEl("td", "num", fmtMoney(cat.actual)),
      createEl("td", varCls, fmtSignedMoney(cat.variance)),
      tdStatus
    );
    dom.budgetBody.appendChild(tr);
  }
}

async function refreshBudgetReport() {
  const seq = ++state.budgetSeq;
  const res = await fetch("/api/budget", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      source: dom.editor.value,
      currency: dom.currencySelect.value || "USD",
      budgets: Object.keys(state.budgetOverrides).length ? state.budgetOverrides : null,
    }),
  });
  if (!res.ok) return;
  const budgetReport = await res.json();
  if (seq !== state.budgetSeq) return;
  if (state.data) {
    state.data.budget_vs_actual = budgetReport;
  }
  renderBudgetVsActual(budgetReport);
}

async function downloadExport(report, format) {
  const res = await fetch("/api/export", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      report,
      format,
      source: dom.editor.value,
      currency: dom.currencySelect.value || "USD",
      years: state.years,
      inflation: getInflationDecimal(),
      recurring_rules: serializeRulesForApi(),
    }),
  });
  if (!res.ok) return;
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `ledger-${report}.${format}`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

/* ---------- 8. Data Loading & Orchestration ---------- */

function updateCurrencySelector(currencies, active) {
  const list = currencies && currencies.length > 0 ? currencies : [active || "USD"];
  const prev = active || dom.currencySelect.value || "USD";
  dom.currencySelect.innerHTML = "";
  for (const ccy of list) {
    const opt = document.createElement("option");
    opt.value = ccy;
    opt.textContent = ccy;
    if (ccy === prev) opt.selected = true;
    dom.currencySelect.appendChild(opt);
  }
}

function renderAll(data) {
  state.data = data;
  updateCurrencySelector(data.trial_balance.currencies, data.projection_currency);
  updateAccountSuggestions(data.trial_balance);
  renderValidationHeader(data.validation);
  renderKpiCards(data);
  renderScenarioForecast(data.scenario_forecast);
  renderMonthlyPnl(data.monthly_pnl);
  renderRecurringRules();
  renderBudgetVsActual(data.budget_vs_actual);
  renderAccountTree(data);
  renderTransactions(data.transactions || []);
  renderEditorDiagnostics(data.validation);
}

async function loadInitial() {
  dom.syncStatus.textContent = "Loading...";
  const res = await fetch(
    `/api/ledger?currency=USD&months=12&years=${state.years}&inflation=${getInflationDecimal()}`
  );
  const data = await res.json();
  dom.editor.value = data.source || "";
  renderAll(data);
  dom.syncStatus.textContent = "Synced";
}

async function runAnalyze({ save = false } = {}) {
  const seq = ++state.requestSeq;
  dom.syncStatus.textContent = save ? "Saving..." : "Analyzing...";
  const res = await fetch("/api/analyze", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      source: dom.editor.value,
      currency: dom.currencySelect.value || "USD",
      months: 12,
      years: state.years,
      inflation: getInflationDecimal(),
      recurring_rules: serializeRulesForApi(),
      budgets: Object.keys(state.budgetOverrides).length ? state.budgetOverrides : null,
      save,
    }),
  });
  if (!res.ok) {
    dom.syncStatus.textContent = "Error";
    return;
  }
  const data = await res.json();
  if (seq !== state.requestSeq) return;
  renderAll(data);
  dom.syncStatus.textContent = save ? "Saved" : "Live preview";
}

async function refreshScenarioForecast() {
  const seq = ++state.forecastSeq;
  const res = await fetch("/api/forecast", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      source: dom.editor.value,
      currency: dom.currencySelect.value || "USD",
      years: state.years,
      inflation: getInflationDecimal(),
      recurring_rules: serializeRulesForApi(),
    }),
  });
  if (!res.ok) return;
  const forecast = await res.json();
  if (seq !== state.forecastSeq) return;
  if (state.data) {
    state.data.scenario_forecast = forecast;
  }
  renderScenarioForecast(forecast);
}

function scheduleLiveAnalyze() {
  dom.syncStatus.textContent = "Editing...";
  clearTimeout(state.analyzeTimer);
  state.analyzeTimer = setTimeout(() => {
    runAnalyze({ save: false });
  }, 300);
}

function scheduleForecastRefresh() {
  clearTimeout(state.forecastTimer);
  state.forecastTimer = setTimeout(() => {
    refreshScenarioForecast();
  }, 60);
}

/* ---------- Event Listeners ---------- */

dom.analyzeBtn.addEventListener("click", () => runAnalyze({ save: true }));
dom.currencySelect.addEventListener("change", () => runAnalyze({ save: false }));

dom.editor.addEventListener("scroll", syncEditorScroll);
dom.editor.addEventListener("input", () => {
  renderEditorDiagnostics(state.data ? state.data.validation : null);
  scheduleLiveAnalyze();
});
dom.editor.addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
    e.preventDefault();
    runAnalyze({ save: true });
  }
});

dom.horizonSlider.addEventListener("input", () => {
  state.years = Number(dom.horizonSlider.value);
  dom.horizonValue.textContent = `${state.years} yr${state.years === 1 ? "" : "s"}`;
  scheduleForecastRefresh();
});

dom.inflationSlider.addEventListener("input", () => {
  state.inflationPct = Number(dom.inflationSlider.value);
  dom.inflationValue.textContent = `${state.inflationPct.toFixed(1)}%`;
  scheduleForecastRefresh();
});

dom.valueModeToggle.addEventListener("click", (e) => {
  const btn = e.target.closest(".seg-btn");
  if (!btn) return;
  const mode = btn.dataset.mode;
  if (!mode || mode === state.valueMode) return;
  state.valueMode = mode;
  for (const b of dom.valueModeToggle.querySelectorAll(".seg-btn")) {
    b.classList.toggle("active", b.dataset.mode === mode);
  }
  if (state.data && state.data.scenario_forecast) {
    renderScenarioForecast(state.data.scenario_forecast);
  }
});

dom.toggleForecastTable.addEventListener("click", () => {
  const collapsed = dom.forecastTableWrap.classList.toggle("collapsed");
  dom.toggleForecastTable.textContent = collapsed ? "Show Yearly Breakdown" : "Hide Yearly Breakdown";
});

dom.ruleAccount.addEventListener("input", () => {
  const val = dom.ruleAccount.value.trim();
  if (val.startsWith("Income:")) {
    dom.ruleKind.value = "income";
  } else if (val.startsWith("Expenses:")) {
    dom.ruleKind.value = "expense";
  }
});

dom.ruleForm.addEventListener("submit", (e) => {
  e.preventDefault();
  const account = dom.ruleAccount.value.trim();
  const amount = Number(dom.ruleAmount.value);
  const startMonth = Math.max(1, parseInt(dom.ruleStart.value || "1", 10));
  const endRaw = dom.ruleEnd.value.trim();
  const endMonth = endRaw ? Math.max(startMonth, parseInt(endRaw, 10)) : null;

  if (!account || Number.isNaN(amount) || amount < 0) return;

  state.recurringRules.push({
    id: state.nextRuleId++,
    name: account,
    account,
    kind: dom.ruleKind.value,
    amount: amount.toFixed(2),
    frequency: dom.ruleFrequency.value,
    start_month: startMonth,
    end_month: endMonth,
    inflation_adjusted: dom.ruleInflation.checked,
  });

  dom.ruleAccount.value = "";
  dom.ruleAmount.value = "";
  dom.ruleEnd.value = "";
  renderRecurringRules();
  refreshScenarioForecast();
});

dom.budgetMonthSelect.addEventListener("change", () => {
  state.budgetMonth = dom.budgetMonthSelect.value;
  if (state.data && state.data.budget_vs_actual) {
    renderBudgetVsActual(state.data.budget_vs_actual);
  }
});

dom.resetBudgetsBtn.addEventListener("click", () => {
  state.budgetOverrides = {};
  refreshBudgetReport();
});

document.addEventListener("click", (e) => {
  const btn = e.target.closest(".export-btn");
  if (!btn) return;
  const report = btn.dataset.exportReport;
  const format = btn.dataset.exportFormat;
  if (report && format) {
    downloadExport(report, format);
  }
});

dom.expandTreeBtn.addEventListener("click", () => setAllTreeCollapsed(false));
dom.collapseTreeBtn.addEventListener("click", () => setAllTreeCollapsed(true));
dom.treeFilterClear.addEventListener("click", () => {
  state.selectedAccountFilter = "";
  dom.treeFilterClear.classList.add("hidden");
  if (state.data) {
    renderAccountTree(state.data);
    renderTransactions(state.data.transactions || []);
  }
});

dom.txnFilter.addEventListener("input", () => {
  if (state.data) renderTransactions(state.data.transactions || []);
});

loadInitial();
