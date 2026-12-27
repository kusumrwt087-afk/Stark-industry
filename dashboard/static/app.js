(() => {
  "use strict";

  const VIEW_META = {
    overview: {
      title: "Command Center",
      sub: "Autonomous multi-agent telemetry & live paper trading",
    },
    terminal: {
      title: "Live Trading Terminal",
      sub: "Live candles, market indicators, execution history & signal feed",
    },
    chat: {
      title: "Stark AI Console",
      sub: "Natural-language Auto-Router connected to Coder, Publisher, Trader & Diagnostics",
    },
    keys: {
      title: "Keys Health & Diagnostics",
      sub: "Masked API key health probes, fallback chains & runtime security",
    },
    settings: {
      title: "Settings & Risk Controls",
      sub: "Persistent strategy parameters and daily safety limits",
    },
  };

  const state = {
    view: "overview",
    status: null,
    trades: [],
    sortKey: "timestamp",
    sortDir: "desc",
    eventFilter: "ALL",
    selectedCoin: "BTCUSDT",
    lastChartPoints: [],
    chartHoverIdx: -1,
    evtSource: null,
    pollTimer: null,
    chatLoaded: false,
    keysLoaded: false,
    indicatorsLoaded: false,
    scannerLoaded: false,
    settingsLoaded: false,
    candleInterval: "1m",
    candles: null,
    candleHoverIdx: -1,
    performanceLoaded: false,
  };

  const $ = (id) => document.getElementById(id);

  function escHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function fmtPrice(v) {
    const n = Number(v);
    if (!Number.isFinite(n) || n === 0) return "$0.00";
    if (n >= 100) return "$" + n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    if (n >= 1) return "$" + n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 4 });
    return "$" + n.toFixed(6);
  }

  function fmtUsd(v, signed = false) {
    const n = Number(v) || 0;
    const abs = Math.abs(n).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    if (signed) return (n >= 0 ? "+$" : "-$") + abs;
    return (n < 0 ? "-$" : "$") + abs;
  }

  function fmtPct(v) {
    const n = Number(v) || 0;
    return (n >= 0 ? "+" : "") + n.toFixed(2) + "%";
  }

  function toast(msg, type = "info") {
    const stack = $("toastStack");
    if (!stack) return;
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = msg;
    stack.appendChild(el);
    setTimeout(() => {
      el.style.opacity = "0";
      el.style.transform = "translateY(8px)";
      el.style.transition = "all 0.2s ease";
      setTimeout(() => el.remove(), 220);
    }, 3400);
  }

  async function apiJson(url, opts = {}) {
    const res = await fetch(url, {
      headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
      ...opts,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok && data.ok === undefined) {
      throw new Error(data.error || data.message || `HTTP ${res.status}`);
    }
    return { ok: res.ok, status: res.status, data };
  }

  /* ================= Navigation ================= */
  function switchView(view) {
    if (!VIEW_META[view]) return;
    state.view = view;
    document.querySelectorAll(".view").forEach((el) => {
      el.classList.toggle("active", el.id === `view-${view}`);
    });
    document.querySelectorAll(".nav-item, .bottom-nav-item").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.view === view);
    });
    $("viewHeading").textContent = VIEW_META[view].title;
    $("viewSubtitle").textContent = VIEW_META[view].sub;

    if (view === "overview") {
      requestAnimationFrame(() => drawEquityChart());
      if (!state.scannerLoaded) loadScanner();
      if (!state.performanceLoaded) loadPerformanceAnalytics();
    } else if (view === "terminal") {
      loadTrades();
      if (!state.indicatorsLoaded) loadIndicators(false);
      loadCandles();
    } else if (view === "chat") {
      if (!state.chatLoaded) loadChatHistory();
      setTimeout(() => $("chatInput")?.focus(), 80);
    } else if (view === "keys") {
      loadKeysStatus();
    } else if (view === "settings") {
      loadSettings();
    }
  }

  /* ================= Connection / Real-Time ================= */
  function setConnState(mode) {
    const dot = $("connDot");
    const label = $("connLabel");
    const mDot = $("mobileConnDot");
    const mPill = $("mobileConnPill");
    const map = {
      live: { cls: "status-dot dot-live", text: "LIVE SSE" },
      poll: { cls: "status-dot dot-poll", text: "POLLING" },
      off: { cls: "status-dot dot-off", text: "OFFLINE" },
    };
    const cfg = map[mode] || map.off;
    dot.className = cfg.cls;
    label.textContent = cfg.text;
    mDot.className = cfg.cls;
    mPill.lastChild.textContent = mode === "live" ? "LIVE" : mode === "poll" ? "SYNC" : "OFF";
  }

  function startRealtime() {
    fetchStatus();
    if (window.EventSource) {
      try {
        const es = new EventSource("/api/stream");
        state.evtSource = es;
        es.onopen = () => {
          setConnState("live");
          if (state.pollTimer) {
            clearInterval(state.pollTimer);
            state.pollTimer = null;
          }
        };
        es.onmessage = (evt) => {
          try {
            const payload = JSON.parse(evt.data);
            applyStatus(payload);
          } catch (_) { /* ignore malformed frame */ }
        };
        es.onerror = () => {
          setConnState("poll");
          es.close();
          state.evtSource = null;
          startPollingFallback();
        };
        return;
      } catch (_) {
        // Fallback below
      }
    }
    startPollingFallback();
  }

  function startPollingFallback() {
    if (state.pollTimer) return;
    setConnState("poll");
    state.pollTimer = setInterval(fetchStatus, 3000);
  }

  async function fetchStatus() {
    try {
      const { data } = await apiJson("/api/status");
      applyStatus(data);
    } catch (_) {
      setConnState("off");
    }
  }

  /* ================= Status Rendering ================= */
  function applyStatus(data) {
    if (!data || !data.trader) return;
    state.status = data;
    const t = data.trader;
    const ai = data.ai || {};
    const stats = data.stats || {};

    $("serverClock").textContent = data.server_time || "--:--:--";
    $("bannerKeys").textContent = `G: ${ai.gemini_ready ?? 0}/${ai.gemini_keys ?? 0} • OR: ${ai.openrouter_ready ?? 0}/${ai.openrouter_keys ?? 0}`;
    $("bannerSymbol").textContent = t.symbol;
    $("bannerPrice").textContent = fmtPrice(t.last_price);

    const running = !!t.running;
    const modeText = running ? "RUNNING" : "PAUSED";
    const chipCls = running ? "state-chip chip-running" : "state-chip chip-paused";
    ["bannerTraderMode", "sidebarTraderState", "mobileTraderState"].forEach((id) => {
      const el = $(id);
      if (el) {
        el.textContent = modeText;
        el.className = chipCls;
      }
    });
    $("bannerToggleTraderText").textContent = running ? "Pause Trader" : "Start Trader";
    $("bannerToggleTraderBtn").className = running ? "btn btn-secondary" : "btn btn-primary";

    const previousSymbol = state.selectedCoin;
    state.selectedCoin = t.symbol;
    if (previousSymbol !== t.symbol && state.view === "terminal") {
      loadCandles();
      loadIndicators(false);
    }
    document.querySelectorAll(".coin-pill").forEach((pill) => {
      pill.classList.toggle("active", pill.dataset.coin === t.symbol);
    });

    // Chat nav badge
    const cCount = Number(data.chat_count || 0);
    const navBadge = $("navChatCount");
    if (cCount > 0) {
      navBadge.hidden = false;
      navBadge.textContent = String(Math.ceil(cCount / 2));
    } else {
      navBadge.hidden = true;
    }

    // KPIs
    $("kpiBalance").textContent = fmtUsd(t.balance);
    $("kpiBalanceSub").textContent = `Initial: ${fmtUsd(t.initial_balance)}`;

    const pnlUsdEl = $("kpiPnlUsd");
    pnlUsdEl.textContent = fmtUsd(t.total_pnl_usd, true);
    pnlUsdEl.className = `kpi-value mono ${t.total_pnl_usd > 0 ? "text-emerald" : t.total_pnl_usd < 0 ? "text-rose" : ""}`;

    const pnlBadge = $("kpiPnlPctBadge");
    pnlBadge.textContent = fmtPct(t.total_pnl_pct);
    pnlBadge.style.color = t.total_pnl_pct > 0 ? "var(--emerald)" : t.total_pnl_pct < 0 ? "var(--rose)" : "var(--text-dim)";
    pnlBadge.style.background = t.total_pnl_pct > 0 ? "var(--emerald-soft)" : t.total_pnl_pct < 0 ? "var(--rose-soft)" : "rgba(148,163,184,0.1)";

    $("kpiPnlSub").textContent = `Strategy: ${t.strategy_mode || "IDLE"}${t.last_check_time ? " • " + t.last_check_time : ""}`;
    $("kpiWinRate").textContent = `${(stats.win_rate || 0).toFixed(1)}%`;
    $("kpiWinLoss").textContent = `${stats.wins || 0}W / ${stats.losses || 0}L`;
    $("kpiWinBar").style.width = `${Math.max(0, Math.min(100, stats.win_rate || 0))}%`;
    $("kpiTotalTrades").textContent = String(stats.total_trades || 0);
    $("kpiBestWorst").textContent = stats.total_trades
      ? `Best: ${fmtPct(stats.best_trade_pct)} • Worst: ${fmtPct(stats.worst_trade_pct)}`
      : "Best: -- • Worst: --";

    // Chart
    const curve = data.equity_curve || [];
    state.lastChartPoints = curve;
    const latestBal = curve.length ? curve[curve.length - 1].balance : t.balance;
    $("chartSummary").textContent = `Current ${fmtUsd(latestBal)}`;
    $("chartEmpty").hidden = curve.length > 1;
    if (state.view === "overview") drawEquityChart();

    // Live system pulse and paper-account guardrails
    renderSystemPulse(data);
    renderRiskMonitor(t);

    // Open Position
    renderOpenPosition(t);

    // Events Feed
    renderEvents(data.events || []);

    // System metadata (Keys tab)
    if (data.system) {
      $("sysPython").textContent = data.system.python;
      $("sysPlatform").textContent = data.system.platform;
      $("sysDb").textContent = `${data.system.db_name} (${data.system.db_exists ? "READY" : "NEW"})`;
      $("sysPort").textContent = String(data.system.port);
    }

    // Refresh trades table automatically if trade count changed while viewing terminal
    if (state.view === "terminal" && state.trades.length !== (stats.total_trades || 0)) {
      loadTrades();
    }
  }


  function renderSystemPulse(data) {
    const trader = data.trader || {};
    const ai = data.ai || {};
    const ready = Number(ai.gemini_ready || 0) + Number(ai.openrouter_ready || 0);
    const total = Number(ai.gemini_keys || 0) + Number(ai.openrouter_keys || 0);
    const paused = !!trader.entries_paused;
    const decision = String(trader.last_decision || "WAITING FOR TELEMETRY");
    $("pulseDecision").textContent = decision.slice(0, 88);
    $("pulseDecisionDetail").textContent = paused
      ? "Daily-loss guard is active. New paper entries are paused while open positions continue to be managed."
      : trader.last_decision
        ? "Latest update from the strategy loop. Signal confidence is a score, not a probability."
        : "No completed strategy decision has been reported yet.";
    $("pulseAiState").textContent = ready ? `${ready} / ${total} READY` : total ? "NO READY KEYS" : "NOT CONFIGURED";
    $("pulseAiState").className = ready ? "text-emerald" : "text-amber";
    $("pulseStrategy").textContent = trader.strategy_mode || "IDLE";
    $("pulseLastCheck").textContent = trader.last_check_time || "—";
  }

  function renderRiskMonitor(trader) {
    const positions = trader.active_positions || (trader.open_position ? [trader.open_position] : []);
    const maxPositions = Math.max(1, Number(trader.max_open_positions) || 4);
    const pausedForGuard = !!trader.entries_paused, running = !!trader.running;
    const chip = $("riskGateChip");
    chip.textContent = pausedForGuard ? "ENTRY HOLD" : running ? "ACTIVE" : "PAUSED";
    chip.className = pausedForGuard || !running ? "state-chip chip-paused" : "state-chip chip-running";
    $("riskGateText").textContent = pausedForGuard
      ? "Daily loss guard is holding new entries. Existing paper positions continue to be managed."
      : running ? "Paper engine is active. New entries remain subject to configured strategy and risk checks."
      : "Paper engine is paused. No new entries will be opened.";
    $("riskPositionCount").textContent = `${positions.length} / ${maxPositions}`;
    $("riskPositionFill").style.width = `${Math.min(100, positions.length / maxPositions * 100)}%`;
    $("riskPositionMeta").textContent = positions.length ? "Paper position slots currently occupied" : "No paper positions open";
    const unrealized = positions.reduce((sum,p) => sum + (Number.isFinite(Number(p.unrealized_pnl_usd)) ? Number(p.unrealized_pnl_usd) : 0), 0);
    const pnl = $("riskUnrealizedPnl"); pnl.textContent = fmtUsd(unrealized, true);
    pnl.className = `v mono ${unrealized > 0 ? "text-emerald" : unrealized < 0 ? "text-rose" : ""}`;
    $("riskConfig").textContent = `TP ${fmtPct(trader.take_profit_pct)} · SL ${fmtPct(trader.stop_loss_pct)} · Trail ${fmtPct(trader.trailing_activate_pct)}`;
  }

  async function loadPerformanceAnalytics(showToast = false) {
    const button = $("btnRefreshPerformance");
    if (button) { button.disabled = true; button.textContent = "Loading…"; }
    try {
      const { data } = await apiJson("/api/trades?limit=200");
      const trades = Array.isArray(data.trades) ? data.trades : [];
      const values = trades.map(t => Number(t.pnl_usd)).filter(Number.isFinite);
      const wins = values.filter(v => v > 0), losses = values.filter(v => v < 0);
      const grossProfit = wins.reduce((a,v) => a+v,0), grossLoss = Math.abs(losses.reduce((a,v) => a+v,0));
      const expectancy = values.length ? values.reduce((a,v) => a+v,0)/values.length : null;
      $("perfProfitFactor").textContent = grossLoss ? (grossProfit/grossLoss).toFixed(2) : grossProfit ? "∞" : "—";
      $("perfExpectancy").textContent = expectancy === null ? "—" : fmtUsd(expectancy,true);
      $("perfAvgWin").textContent = wins.length ? fmtUsd(grossProfit/wins.length) : "—";
      $("perfAvgLoss").textContent = losses.length ? fmtUsd(grossLoss/losses.length) : "—";
      let streak = "—";
      if (trades.length) {
        const first = Number(trades[0].pnl_usd);
        if (Number.isFinite(first) && first !== 0) {
          const positive = first > 0; let count = 0;
          for (const trade of trades) { const value=Number(trade.pnl_usd); if(!Number.isFinite(value)||value===0||(value>0)!==positive) break; count++; }
          streak = `${count} ${positive ? "win" : "loss"}${count===1?"":"s"}`;
        } else streak = "No streak";
      }
      $("perfStreak").textContent = streak;
      $("perfMeta").textContent = trades.length ? `Latest ${trades.length} of ${data.total ?? trades.length} closed paper trades · realized P&L only` : "No closed paper trades yet. Metrics will populate from recorded results.";
      state.performanceLoaded = true;
      if (showToast) toast("Performance analytics refreshed.","ok");
    } catch(err) {
      $("perfMeta").textContent = `Analytics unavailable: ${err.message}`;
      if (showToast) toast("Performance analytics could not be refreshed.","err");
    } finally { if(button){button.disabled=false;button.textContent="Refresh";} }
  }

  function renderOpenPosition(trader) {
    const positions = trader.active_positions || (trader.open_position ? [trader.open_position] : []);
    const emptyEl = $("posEmptyState");
    const activeEl = $("openPositionsContainer");
    const badge = $("posSideBadge");

    if (!positions.length) {
      emptyEl.hidden = false;
      activeEl.hidden = true;
      badge.textContent = "FLAT";
      badge.className = "state-chip chip-idle";
      $("posLastDecision").textContent = `Last check: ${trader.last_decision || "None yet"}`;
      return;
    }

    emptyEl.hidden = true;
    activeEl.hidden = false;
    badge.textContent = `${positions.length}/${trader.max_open_positions || 4}`;
    badge.className = "state-chip chip-long";
    activeEl.innerHTML = positions.map((pos) => {
      const posColor = pos.unrealized_pnl_usd > 0 ? "text-emerald" : pos.unrealized_pnl_usd < 0 ? "text-rose" : "";
      return `<article class="open-position-card">
        <div class="pos-hero">
          <div>
            <span class="pos-sym mono">${escHtml(pos.symbol)}</span>
            <span class="state-chip ${pos.side === "LONG" ? "chip-long" : "chip-short"}">${escHtml(pos.side)}</span>
            <span class="pos-strat mono">${escHtml(pos.strategy || "AI")}</span>
          </div>
          <div class="pos-upnl-wrap">
            <span class="pos-upnl mono ${posColor}">${fmtUsd(pos.unrealized_pnl_usd, true)}</span>
            <span class="pos-upnl-pct mono ${posColor}">${fmtPct(pos.return_on_margin_pct)} ROI</span>
          </div>
        </div>
        <div class="pos-stats">
          <div class="pos-kv"><span class="k">Entry / Current</span><span class="v mono">${fmtPrice(pos.entry_price)} / ${fmtPrice(pos.current_price)}</span></div>
          <div class="pos-kv"><span class="k">Margin / Notional</span><span class="v mono">${fmtUsd(pos.margin)} / ${fmtUsd(pos.notional)}</span></div>
          <div class="pos-kv"><span class="k">Leverage</span><span class="v mono">${pos.leverage}x</span></div>
          <div class="pos-kv"><span class="k">Market P&amp;L / Peak</span><span class="v mono">${fmtPct(pos.unrealized_pnl_pct)} / ${fmtPct(pos.peak_pnl_pct)}</span></div>
        </div>
        <div class="pos-reason"><span class="k">Entry Reason</span><p>${escHtml(pos.entry_reason || "—")}</p></div>
        <button class="btn btn-danger pos-force-close" type="button" data-force-close-symbol="${escHtml(pos.symbol)}">Force Close ${escHtml(pos.symbol)}</button>
      </article>`;
    }).join("");
  }

  /* ================= Equity Curve Canvas Chart ================= */
  function drawEquityChart() {
    const canvas = $("equityCanvas");
    const wrap = $("equityChartWrap");
    if (!canvas || !wrap) return;
    const rect = wrap.getBoundingClientRect();
    if (rect.width < 40 || rect.height < 40) return;

    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(rect.width * dpr);
    canvas.height = Math.round(rect.height * dpr);
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    const w = rect.width;
    const h = rect.height;
    ctx.clearRect(0, 0, w, h);

    const pts = state.lastChartPoints.length
      ? state.lastChartPoints
      : [{ trade_num: 0, balance: 1000, pnl_pct: 0, timestamp: "Start", symbol: "-" }];

    const pad = { top: 22, right: 20, bottom: 28, left: 64 };
    const cw = Math.max(10, w - pad.left - pad.right);
    const ch = Math.max(10, h - pad.top - pad.bottom);

    const vals = pts.map((p) => Number(p.balance) || 0);
    const base = vals[0];
    let minV = Math.min(...vals, base);
    let maxV = Math.max(...vals, base);
    const spread = maxV - minV;
    if (spread < 1) {
      minV -= 10;
      maxV += 10;
    } else {
      minV -= spread * 0.16;
      maxV += spread * 0.16;
    }

    const xOf = (i) => (pts.length <= 1 ? pad.left + cw / 2 : pad.left + (i / (pts.length - 1)) * cw);
    const yOf = (v) => pad.top + ((maxV - v) / (maxV - minV)) * ch;

    // Horizontal grid & Y labels
    ctx.font = '500 10.5px "JetBrains Mono", monospace';
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    const ticks = 4;
    for (let i = 0; i <= ticks; i++) {
      const val = minV + ((maxV - minV) * (ticks - i)) / ticks;
      const y = pad.top + (ch * i) / ticks;
      ctx.strokeStyle = "rgba(148, 163, 184, 0.09)";
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(pad.left, y);
      ctx.lineTo(w - pad.right, y);
      ctx.stroke();
      ctx.fillStyle = "#64748b";
      ctx.fillText("$" + val.toFixed(0), pad.left - 8, y);
    }

    // Baseline dashed line
    const baseY = yOf(base);
    ctx.save();
    ctx.setLineDash([5, 5]);
    ctx.strokeStyle = "rgba(148, 163, 184, 0.35)";
    ctx.beginPath();
    ctx.moveTo(pad.left, baseY);
    ctx.lineTo(w - pad.right, baseY);
    ctx.stroke();
    ctx.restore();

    const lastVal = vals[vals.length - 1];
    const isUp = lastVal >= base;
    const strokeCol = isUp ? "#22d3ee" : "#f43f5e";
    const gradTop = isUp ? "rgba(34, 211, 238, 0.28)" : "rgba(244, 63, 94, 0.25)";

    // Single baseline point case
    if (pts.length === 1) {
      ctx.strokeStyle = "rgba(34, 211, 238, 0.5)";
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(pad.left, baseY);
      ctx.lineTo(w - pad.right, baseY);
      ctx.stroke();
      ctx.fillStyle = "#22d3ee";
      ctx.beginPath();
      ctx.arc(xOf(0), baseY, 4.5, 0, Math.PI * 2);
      ctx.fill();
      return;
    }

    // Area fill
    const grad = ctx.createLinearGradient(0, pad.top, 0, h - pad.bottom);
    grad.addColorStop(0, gradTop);
    grad.addColorStop(1, "rgba(6, 10, 18, 0)");
    ctx.beginPath();
    pts.forEach((p, i) => {
      const x = xOf(i);
      const y = yOf(p.balance);
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.lineTo(xOf(pts.length - 1), h - pad.bottom);
    ctx.lineTo(xOf(0), h - pad.bottom);
    ctx.closePath();
    ctx.fillStyle = grad;
    ctx.fill();

    // Line stroke
    ctx.beginPath();
    pts.forEach((p, i) => {
      const x = xOf(i);
      const y = yOf(p.balance);
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.strokeStyle = strokeCol;
    ctx.lineWidth = 2.2;
    ctx.lineJoin = "round";
    ctx.lineCap = "round";
    ctx.stroke();

    // Points (if manageable count)
    if (pts.length <= 45) {
      pts.forEach((p, i) => {
        const x = xOf(i);
        const y = yOf(p.balance);
        ctx.fillStyle = i === state.chartHoverIdx ? "#ffffff" : strokeCol;
        ctx.beginPath();
        ctx.arc(x, y, i === state.chartHoverIdx ? 5 : 2.8, 0, Math.PI * 2);
        ctx.fill();
      });
    }

    // X-axis labels
    ctx.fillStyle = "#64748b";
    ctx.textAlign = "left";
    ctx.textBaseline = "top";
    ctx.fillText("Start", pad.left, h - pad.bottom + 8);
    ctx.textAlign = "right";
    ctx.fillText(`Trade #${pts[pts.length - 1].trade_num}`, w - pad.right, h - pad.bottom + 8);

    // Hover crosshair
    if (state.chartHoverIdx >= 0 && state.chartHoverIdx < pts.length) {
      const hx = xOf(state.chartHoverIdx);
      const hy = yOf(pts[state.chartHoverIdx].balance);
      ctx.save();
      ctx.strokeStyle = "rgba(56, 189, 248, 0.35)";
      ctx.setLineDash([3, 3]);
      ctx.beginPath();
      ctx.moveTo(hx, pad.top);
      ctx.lineTo(hx, h - pad.bottom);
      ctx.stroke();
      ctx.restore();
      ctx.fillStyle = "#ffffff";
      ctx.beginPath();
      ctx.arc(hx, hy, 5, 0, Math.PI * 2);
      ctx.fill();
      ctx.strokeStyle = strokeCol;
      ctx.lineWidth = 2;
      ctx.stroke();
    }
  }

  function setupChartHover() {
    const canvas = $("equityCanvas");
    const tooltip = $("chartTooltip");
    if (!canvas || !tooltip) return;

    canvas.addEventListener("mousemove", (e) => {
      const pts = state.lastChartPoints;
      if (!pts.length) return;
      const rect = canvas.getBoundingClientRect();
      const padLeft = 64;
      const padRight = 20;
      const relX = e.clientX - rect.left - padLeft;
      const cw = Math.max(10, rect.width - padLeft - padRight);
      const ratio = Math.max(0, Math.min(1, relX / cw));
      const idx = pts.length <= 1 ? 0 : Math.round(ratio * (pts.length - 1));
      state.chartHoverIdx = idx;
      drawEquityChart();

      const p = pts[idx];
      tooltip.hidden = false;
      const pnlLine = p.trade_num === 0
        ? "Initial Balance"
        : `${escHtml(p.symbol)} • ${fmtPct(p.pnl_pct)} (${fmtUsd(p.pnl_usd, true)})`;
      tooltip.innerHTML = `<strong>${p.trade_num === 0 ? "Start" : `Trade #${p.trade_num}`}</strong><br>${fmtUsd(p.balance)}<br><span style="color:${p.pnl_pct > 0 ? "#10b981" : p.pnl_pct < 0 ? "#f43f5e" : "#94a3b8"}">${pnlLine}</span>`;

      const tx = Math.min(rect.width - 170, Math.max(10, e.clientX - rect.left + 12));
      const ty = Math.max(10, e.clientY - rect.top - 58);
      tooltip.style.left = tx + "px";
      tooltip.style.top = ty + "px";
    });

    canvas.addEventListener("mouseleave", () => {
      state.chartHoverIdx = -1;
      tooltip.hidden = true;
      drawEquityChart();
    });

    if (window.ResizeObserver) {
      new ResizeObserver(() => {
        if (state.view === "overview") drawEquityChart();
      }).observe($("equityChartWrap"));
    }
  }

  /* ================= Events Feed ================= */
  function renderEvents(events) {
    const feed = $("eventFeed");
    if (!feed) return;
    const filter = state.eventFilter;
    const list = events.filter((ev) => {
      if (filter === "ALL") return true;
      if (filter === "EXIT") return ["TP", "SL", "TRAIL"].includes(ev.tag);
      return ev.tag === filter;
    });

    if (!list.length) {
      feed.innerHTML = '<div class="empty-feed">No matching events yet.</div>';
      return;
    }

    feed.innerHTML = list
      .map(
        (ev) => `
      <div class="event-item ev-${escHtml(ev.level)}">
        <div class="event-meta">
          <span class="event-ts">${escHtml(ev.time || "--:--:--")}</span>
          <span class="ev-badge b-${escHtml(ev.tag)}">${escHtml(ev.tag)}</span>
        </div>
        <div class="event-text">${escHtml(ev.text)}</div>
      </div>`
      )
      .join("");
  }

  /* ================= Trader Actions ================= */
  async function startTrader(symbol) {
    const sym = (symbol || state.selectedCoin || "BTCUSDT").trim().toUpperCase();
    try {
      const { ok, data } = await apiJson("/api/trader/start", {
        method: "POST",
        body: JSON.stringify({ symbol: sym }),
      });
      if (!ok && data.message && data.message.startsWith("Cannot switch")) {
        toast(data.message, "err");
        return;
      }
      toast(data.message || (ok ? `Started on ${sym}` : "Unable to start trader"), ok ? "ok" : "err");
      await fetchStatus();
    } catch (err) {
      toast(`Start failed: ${err.message}`, "err");
    }
  }

  async function stopTrader() {
    try {
      const { data } = await apiJson("/api/trader/stop", { method: "POST" });
      toast(data.message || "Trader paused.", "info");
      await fetchStatus();
    } catch (err) {
      toast(`Pause failed: ${err.message}`, "err");
    }
  }

  async function forceClosePosition(symbol, button) {
    const position = state.status?.trader?.active_positions?.find((item) => item.symbol === symbol);
    if (!position) return;
    const confirmed = window.confirm(
      `Force close the ${position.side} ${position.symbol} paper position at the current market price?`
    );
    if (!confirmed) return;

    button.disabled = true;
    try {
      const { ok, data } = await apiJson("/api/trader/force-close", {
        method: "POST",
        body: JSON.stringify({ symbol }),
      });
      toast(data.message || "Unable to force-close position.", ok ? "ok" : "err");
      if (ok) {
        await fetchStatus();
        await loadTrades();
      }
    } catch (err) {
      toast(`Force close failed: ${err.message}`, "err");
    } finally {
      button.disabled = false;
    }
  }

  async function resetTraderMemory() {
    try {
      const { data } = await apiJson("/api/trader/reset", { method: "POST" });
      toast(data.message || "Trader memory reset.", "ok");
      $("resetModal").hidden = true;
      await fetchStatus();
      await loadTrades();
    } catch (err) {
      toast(`Reset failed: ${err.message}`, "err");
    }
  }

  /* ================= Multi-Coin Scanner ================= */
  async function loadScanner() {
    const grid = $("scannerGrid");
    if (!grid) return;
    grid.innerHTML = '<div class="empty-feed">Scanning market opportunities…</div>';
    try {
      const { data } = await apiJson("/api/scanner");
      state.scannerLoaded = true;
      $("scannerMeta").textContent = `Opportunity radar · Updated ${data.updated_at || "—"}`;
      const coins = data.coins || [];
      if (!coins.length) {
        grid.innerHTML = '<div class="empty-feed">Scanner data is temporarily unavailable.</div>';
        return;
      }
      grid.innerHTML = coins.map((coin) => {
        if (!coin.ok) {
          return `<article class="scanner-card scanner-error"><div class="scanner-card-head"><strong>${escHtml(coin.symbol)}</strong><span class="signal-chip signal-hold">OFFLINE</span></div><p>${escHtml(coin.error || "Market data unavailable.")}</p></article>`;
        }
        const sigClass = coin.signal === "BUY" ? "signal-buy" : coin.signal === "SELL" ? "signal-sell" : "signal-hold";
        const trendClass = coin.trend === "BULLISH" ? "text-emerald" : coin.trend === "BEARISH" ? "text-rose" : "text-muted";
        return `<article class="scanner-card${coin.best_setup ? " scanner-best" : ""}">
          <div class="scanner-card-head"><strong class="mono">${escHtml(coin.symbol)}</strong>
            ${coin.best_setup ? '<span class="best-setup-badge">BEST SETUP</span>' : ""}
            <span class="signal-chip ${sigClass}">${escHtml(coin.signal)}</span></div>
          <div class="scanner-price mono">${fmtPrice(coin.price)}</div>
          <div class="scanner-stats mono">
            <span>15m <b class="${trendClass}">${escHtml(coin.trend)}</b></span>
            <span>RSI <b>${Number(coin.rsi).toFixed(1)}</b></span>
            <span>5-bar <b class="${coin.momentum_pct >= 0 ? "text-emerald" : "text-rose"}">${fmtPct(coin.momentum_pct)}</b></span>
            <span>Vol <b>${Number(coin.volume_ratio).toFixed(2)}x</b></span>
            <span>Confidence <b>${Number(coin.confidence).toFixed(0)}%</b></span>
          </div>
          <button type="button" class="btn btn-secondary btn-sm scanner-switch" data-switch-symbol="${escHtml(coin.symbol)}">Switch Pair</button>
        </article>`;
      }).join("");
    } catch (err) {
      state.scannerLoaded = false;
      grid.innerHTML = `<div class="empty-feed">Scanner error: ${escHtml(err.message)}</div>`;
    }
  }

  /* ================= Terminal: Candlestick Canvas ================= */
  async function loadCandles() {
    const button = $("btnRefreshCandles");
    if (!button) return;
    button.disabled = true;
    try {
      const symbol = state.status?.trader?.symbol || state.selectedCoin || "BTCUSDT";
      const params = new URLSearchParams({ symbol, interval: state.candleInterval, limit: "60" });
      const { ok, data } = await apiJson(`/api/trader/candles?${params.toString()}`);
      if (!ok || !data.ok) throw new Error(data.error || "Candles unavailable.");
      state.candles = data;
      state.candleHoverIdx = -1;
      $("candlesTooltip").hidden = true;
      $("candlesMeta").textContent = `${data.symbol} · ${data.interval} · OHLCV · Updated ${data.updated_at}`;
      requestAnimationFrame(drawCandles);
    } catch (err) {
      state.candles = null;
      $("candlesMeta").textContent = `Chart unavailable: ${err.message}`;
      drawCandles();
    } finally {
      button.disabled = false;
    }
  }

  function drawCandles() {
    const canvas = $("candlesCanvas");
    const wrap = $("candlesWrap");
    if (!canvas || !wrap) return;
    const rect = wrap.getBoundingClientRect();
    if (rect.width < 80 || rect.height < 100) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(rect.width * dpr);
    canvas.height = Math.round(rect.height * dpr);
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const w = rect.width, h = rect.height;
    ctx.clearRect(0, 0, w, h);
    const payload = state.candles;
    if (!payload?.candles?.length) {
      ctx.fillStyle = "#64748b";
      ctx.font = '12px "JetBrains Mono", monospace';
      ctx.textAlign = "center";
      ctx.fillText("No candle data available", w / 2, h / 2);
      return;
    }
    const candles = payload.candles;
    const pad = { top: 16, right: 74, bottom: 26, left: 12 };
    const chartLeft = pad.left, chartRight = w - pad.right;
    const chartTop = pad.top, chartBottom = h - pad.bottom;
    const chartWidth = chartRight - chartLeft, chartHeight = chartBottom - chartTop;
    const lows = candles.map((c) => c.low), highs = candles.map((c) => c.high);
    let minPrice = Math.min(...lows), maxPrice = Math.max(...highs);
    const spread = Math.max(maxPrice - minPrice, maxPrice * 0.0001);
    minPrice -= spread * 0.08;
    maxPrice += spread * 0.08;
    const yOf = (price) => chartTop + ((maxPrice - price) / (maxPrice - minPrice)) * chartHeight;
    const step = chartWidth / candles.length;
    const xOf = (i) => chartLeft + step * (i + 0.5);

    ctx.font = '10px "JetBrains Mono", monospace';
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    for (let i = 0; i <= 4; i++) {
      const y = chartTop + (chartHeight * i) / 4;
      const price = maxPrice - ((maxPrice - minPrice) * i) / 4;
      ctx.strokeStyle = "rgba(148,163,184,0.11)";
      ctx.beginPath(); ctx.moveTo(chartLeft, y); ctx.lineTo(chartRight, y); ctx.stroke();
      ctx.fillStyle = "#8492a6";
      ctx.fillText(fmtPrice(price), w - 5, y);
    }
    const drawEma = (values, color) => {
      ctx.beginPath();
      let started = false;
      values.forEach((value, index) => {
        if (value == null || !Number.isFinite(Number(value))) return;
        const x = xOf(index), y = yOf(Number(value));
        if (!started) { ctx.moveTo(x, y); started = true; }
        else ctx.lineTo(x, y);
      });
      ctx.strokeStyle = color; ctx.lineWidth = 1.7; ctx.stroke();
    };
    drawEma(payload.ema20 || [], "#a78bfa");
    drawEma(payload.ema10 || [], "#22d3ee");

    candles.forEach((candle, index) => {
      const x = xOf(index), up = candle.close >= candle.open;
      const color = up ? "#10b981" : "#f43f5e";
      const bodyTop = yOf(Math.max(candle.open, candle.close));
      const bodyBottom = yOf(Math.min(candle.open, candle.close));
      const bodyWidth = Math.max(2, Math.min(12, step * 0.66));
      ctx.strokeStyle = color; ctx.fillStyle = color; ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(x, yOf(candle.high)); ctx.lineTo(x, yOf(candle.low)); ctx.stroke();
      ctx.fillRect(x - bodyWidth / 2, bodyTop, bodyWidth, Math.max(1, bodyBottom - bodyTop));
    });
    (payload.markers || []).forEach((marker) => {
      const x = xOf(marker.index), y = yOf(marker.price);
      const entry = marker.type === "entry";
      ctx.fillStyle = entry ? "#38bdf8" : "#fbbf24";
      ctx.beginPath();
      if (entry) {
        ctx.moveTo(x, y - 8); ctx.lineTo(x - 5, y - 1); ctx.lineTo(x + 5, y - 1);
      } else {
        ctx.moveTo(x, y + 8); ctx.lineTo(x - 5, y + 1); ctx.lineTo(x + 5, y + 1);
      }
      ctx.closePath(); ctx.fill();
    });
    ctx.fillStyle = "#64748b"; ctx.textAlign = "left"; ctx.textBaseline = "top";
    ctx.fillText(new Date(candles[0].time).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }), chartLeft, h - 19);
    ctx.textAlign = "right";
    ctx.fillText(new Date(candles[candles.length - 1].time).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }), chartRight, h - 19);

    if (state.candleHoverIdx >= 0 && state.candleHoverIdx < candles.length) {
      const i = state.candleHoverIdx, c = candles[i], x = xOf(i);
      ctx.save(); ctx.strokeStyle = "rgba(56,189,248,0.45)"; ctx.setLineDash([3, 3]);
      ctx.beginPath(); ctx.moveTo(x, chartTop); ctx.lineTo(x, chartBottom); ctx.stroke(); ctx.restore();
      const tooltip = $("candlesTooltip");
      const timeText = new Date(c.time).toLocaleString();
      const ema10 = payload.ema10?.[i] == null ? "—" : fmtPrice(payload.ema10[i]);
      const ema20 = payload.ema20?.[i] == null ? "—" : fmtPrice(payload.ema20[i]);
      tooltip.innerHTML = `<strong>${escHtml(timeText)}</strong><br>O ${fmtPrice(c.open)} · H ${fmtPrice(c.high)}<br>L ${fmtPrice(c.low)} · C ${fmtPrice(c.close)}<br><span class="tooltip-ema">EMA10 ${ema10} · EMA20 ${ema20}</span>`;
      tooltip.hidden = false;
      tooltip.style.left = `${Math.min(w - 210, Math.max(6, x + 12))}px`;
      tooltip.style.top = `${Math.max(6, chartTop + 8)}px`;
    }
  }

  function setupCandlesHover() {
    const canvas = $("candlesCanvas");
    if (!canvas) return;
    canvas.addEventListener("mousemove", (event) => {
      const candles = state.candles?.candles || [];
      if (!candles.length) return;
      const rect = canvas.getBoundingClientRect();
      const chartWidth = Math.max(10, rect.width - 86);
      const x = Math.max(0, Math.min(chartWidth - 1, event.clientX - rect.left - 12));
      state.candleHoverIdx = Math.min(candles.length - 1, Math.floor((x / chartWidth) * candles.length));
      drawCandles();
    });
    canvas.addEventListener("mouseleave", () => {
      state.candleHoverIdx = -1;
      $("candlesTooltip").hidden = true;
      drawCandles();
    });
    if (window.ResizeObserver) new ResizeObserver(drawCandles).observe($("candlesWrap"));
  }

  /* ================= Persisted Settings ================= */
  const DEFAULT_SETTINGS = {
    tp_pct: 0.6,
    sl_pct: 0.3,
    trail_pct: 0.4,
    max_daily_loss_pct: 3,
    check_interval_sec: 60,
    scanner_symbols: "BTCUSDT,ETHUSDT,SOLUSDT",
    leverage: 5,
    max_open_positions: 4,
  };

  function renderSettings(settings) {
    const fields = [
      ["tp_pct", "tpPctInput", "tpPctValue", "%"],
      ["sl_pct", "slPctInput", "slPctValue", "%"],
      ["trail_pct", "trailPctInput", "trailPctValue", "%"],
      ["max_daily_loss_pct", "maxDailyLossInput", "maxDailyLossValue", "%"],
      ["check_interval_sec", "checkIntervalInput", "checkIntervalValue", " sec"],
    ];
    fields.forEach(([key, inputId, outputId, suffix]) => {
      $(inputId).value = String(settings[key]);
      $(outputId).textContent = `${Number(settings[key]).toFixed(key === "check_interval_sec" ? 0 : 2)}${suffix}`;
    });
    $("scannerSymbolsInput").value = settings.scanner_symbols;
    $("leverageInput").value = String(settings.leverage);
    $("maxOpenPositionsInput").value = String(settings.max_open_positions);
  }

  async function loadSettings() {
    try {
      const { data } = await apiJson("/api/settings");
      if (!data.ok) throw new Error(data.error || "Unable to load settings.");
      renderSettings(data.settings);
      state.settingsLoaded = true;
    } catch (err) {
      toast(`Settings could not be loaded: ${err.message}`, "err");
    }
  }

  function readSettingsForm() {
    return {
      tp_pct: Number($("tpPctInput").value),
      sl_pct: Number($("slPctInput").value),
      trail_pct: Number($("trailPctInput").value),
      max_daily_loss_pct: Number($("maxDailyLossInput").value),
      check_interval_sec: Number($("checkIntervalInput").value),
      scanner_symbols: $("scannerSymbolsInput").value,
      leverage: Number($("leverageInput").value),
      max_open_positions: Number($("maxOpenPositionsInput").value),
    };
  }

  async function saveSettings(settings) {
    try {
      const { ok, data } = await apiJson("/api/settings", {
        method: "POST",
        body: JSON.stringify(settings),
      });
      if (!ok || !data.ok) throw new Error(data.error || "Settings were not saved.");
      renderSettings(data.settings);
      state.settingsLoaded = true;
      toast(data.message || "Settings saved.", "ok");
      if ($("scannerGrid")) { state.scannerLoaded = false; loadScanner(); }
    } catch (err) {
      toast(`Settings save failed: ${err.message}`, "err");
    }
  }

  /* ================= Terminal: Indicators & Trades ================= */
  async function loadIndicators(showToast = true) {
    const btn = $("btnRefreshIndicators");
    btn.disabled = true;
    btn.textContent = "Loading…";
    try {
      const sym = state.status?.trader?.symbol || state.selectedCoin || "BTCUSDT";
      const { data } = await apiJson(`/api/trader/indicators?symbol=${encodeURIComponent(sym)}`);
      state.indicatorsLoaded = true;
      if (!data.ok) {
        $("indReason").textContent = data.error || "Unable to load live indicators.";
        if (showToast) toast(data.error || "Market data unavailable", "err");
        return;
      }
      const ind = data.indicators;
      const sig = data.technical_signal || {};
      $("indSymbol").textContent = data.symbol;
      $("indPrice").textContent = fmtPrice(ind.price);
      $("indTrend").textContent = ind.trend;
      $("indTrend").className = `v mono ${ind.trend === "BULLISH" ? "text-emerald" : ind.trend === "BEARISH" ? "text-rose" : "text-muted"}`;
      $("indRsi").textContent = ind.rsi.toFixed(1);
      $("indRsi").className = `v mono ${ind.rsi <= 30 ? "text-emerald" : ind.rsi >= 70 ? "text-rose" : ""}`;
      $("indEmas").textContent = `${ind.ema10.toFixed(2)} / ${ind.ema20.toFixed(2)}`;
      $("indVol").textContent = `${ind.vol_ratio.toFixed(2)}x`;
      $("indMom").textContent = fmtPct(ind.momentum_pct);
      $("indMom").className = `v mono ${ind.momentum_pct > 0 ? "text-emerald" : ind.momentum_pct < 0 ? "text-rose" : ""}`;
      $("indSignal").textContent = `${sig.signal || "HOLD"} (${sig.confidence ?? 0}%)`;
      $("indSignal").className = `v mono ${sig.signal === "BUY" ? "text-emerald" : sig.signal === "SELL" ? "text-rose" : "text-muted"}`;
      $("indMeta").textContent = `Binance 1m / 15m klines • Updated ${data.updated_at}`;

      const trendClass = value => { const text=String(value||"").toUpperCase(); return text.includes("BULL")?"text-emerald":text.includes("BEAR")?"text-rose":"text-muted"; };
      [["mtf5m",ind.trend_5m],["mtf15m",ind.trend],["mtf1h",ind.trend_1h]].forEach(([id,value])=>{ $(id).textContent=value||"UNAVAILABLE"; $(id).className=`v mono ${trendClass(value)}`; });
      $("mtfAlignment").textContent=ind.mtf_alignment||"UNAVAILABLE";
      $("mtfAlignment").className=`v mono ${trendClass(ind.mtf_alignment)}`;
      const regime=String(ind.market_regime||"UNAVAILABLE").replace(/_/g," ");
      $("marketRegime").textContent=regime;
      $("marketRegime").className=`state-chip ${regime.includes("TREND")?"chip-running":"chip-idle"}`;
      $("marketAdx").textContent=ind.adx_15m!==null&&ind.adx_15m!==undefined&&Number.isFinite(Number(ind.adx_15m))?Number(ind.adx_15m).toFixed(1):"—";
      $("marketAtr").textContent=ind.atr_pct_15m!==null&&ind.atr_pct_15m!==undefined&&Number.isFinite(Number(ind.atr_pct_15m))?`${Number(ind.atr_pct_15m).toFixed(2)}%`:"—";
      const confidence=Math.max(0,Math.min(100,Number(sig.confidence)||0));
      $("signalConfidenceValue").textContent=`${confidence.toFixed(0)}%`;
      $("signalConfidenceBar").style.width=`${confidence}%`;
      $("indReason").textContent = sig.reason || "—";
      if (showToast) toast(`Indicators refreshed for ${data.symbol}`, "ok");
    } catch (err) {
      $("indReason").textContent = `Error: ${err.message}`;
    } finally {
      btn.disabled = false;
      btn.textContent = "Refresh Indicators";
    }
  }

  async function loadTrades() {
    const sym = $("filterSymbol").value.trim();
    const side = $("filterSide").value;
    const result = $("filterResult").value;
    const params = new URLSearchParams({ limit: "200" });
    if (sym) params.set("symbol", sym);
    if (side) params.set("side", side);
    if (result) params.set("result", result);

    try {
      const { data } = await apiJson(`/api/trades?${params.toString()}`);
      state.trades = data.trades || [];
      $("tradeCountMeta").textContent = `${data.total || 0} matching trade(s)`;
      renderTradesTable();
    } catch (err) {
      toast(`Failed to load trades: ${err.message}`, "err");
    }
  }

  function renderTradesTable() {
    const tbody = $("tradesTbody");
    if (!tbody) return;
    if (!state.trades.length) {
      tbody.innerHTML = '<tr><td colspan="8" class="td-empty">No closed trades match the current filter.</td></tr>';
      return;
    }

    const key = state.sortKey;
    const dir = state.sortDir === "asc" ? 1 : -1;
    const sorted = [...state.trades].sort((a, b) => {
      const va = a[key];
      const vb = b[key];
      if (typeof va === "number" && typeof vb === "number") return (va - vb) * dir;
      return String(va || "").localeCompare(String(vb || "")) * dir;
    });

    tbody.innerHTML = sorted
      .map((t) => {
        const cls = t.pnl_pct > 0 ? "text-emerald" : t.pnl_pct < 0 ? "text-rose" : "";
        return `
        <tr>
          <td class="mono">${escHtml(t.timestamp)}</td>
          <td class="mono"><strong>${escHtml(t.symbol)}</strong></td>
          <td><span class="state-chip ${t.side === "LONG" ? "chip-long" : "chip-short"}">${escHtml(t.side)}</span></td>
          <td class="num">${fmtPrice(t.entry_price)}</td>
          <td class="num">${fmtPrice(t.exit_price)}</td>
          <td class="num ${cls}">${fmtPct(t.pnl_pct)}</td>
          <td class="num ${cls}">${fmtUsd(t.pnl_usd, true)}</td>
          <td class="td-reason" title="${escHtml(t.reason)}">${escHtml(t.reason)}</td>
        </tr>`;
      })
      .join("");
  }

  function exportTradesCsv() {
    if (!state.trades.length) {
      toast("No filtered trade rows to export.", "info");
      return;
    }
    const columns = [
      ["timestamp", "Timestamp"], ["symbol", "Symbol"], ["side", "Side"],
      ["entry_price", "Entry Price"], ["exit_price", "Exit Price"],
      ["pnl_pct", "P&L Percent"], ["pnl_usd", "P&L USD"],
      ["leverage", "Leverage"], ["margin", "Virtual Margin"],
      ["result", "Result"], ["reason", "Exit Reason"]
    ];
    const quote = (value) => {
      const raw = String(value ?? "");
      const safe = typeof value === "string" && /^[\\s]*[=+@-]/.test(raw) ? `'${raw}` : raw;
      return `"${safe.replace(/"/g, '""')}"`;
    };
    const rows = [columns.map(([, label]) => quote(label)).join(",")];
    state.trades.forEach((trade) => rows.push(columns.map(([key]) => quote(trade[key])).join(",")));
    const blob = new Blob(["\uFEFF" + rows.join("\r\n")], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `stark-paper-trades-${new Date().toISOString().slice(0, 10)}.csv`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
    toast(`Exported ${state.trades.length} filtered paper trade(s).`, "ok");
  }

  /* ================= Safe Markdown Renderer (Chat) ================= */
  function renderMarkdown(raw) {
    const src = String(raw || "");
    const parts = [];
    const codeRe = /```([\w+-]*)\n?([\s\S]*?)```/g;
    let lastIdx = 0;
    let match;

    while ((match = codeRe.exec(src)) !== null) {
      if (match.index > lastIdx) {
        parts.push(renderInlineBlock(src.slice(lastIdx, match.index)));
      }
      const lang = escHtml(match[1] || "code");
      const code = match[2].replace(/\n$/, "");
      const encoded = encodeURIComponent(code);
      parts.push(
        `<div class="code-block"><div class="code-head"><span>${lang}</span><button type="button" class="copy-btn" data-copy="${encoded}">Copy</button></div><pre><code>${escHtml(code)}</code></pre></div>`
      );
      lastIdx = codeRe.lastIndex;
    }
    if (lastIdx < src.length) {
      parts.push(renderInlineBlock(src.slice(lastIdx)));
    }
    return parts.join("");
  }

  function renderInlineBlock(text) {
    const lines = text.split("\n");
    const out = [];
    let inList = false;

    const inlineFmt = (s) =>
      escHtml(s)
        .replace(/`([^`]+)`/g, "<code>$1</code>")
        .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
        .replace(/\*([^*\n]+)\*/g, "<em>$1</em>");

    for (const rawLine of lines) {
      const line = rawLine.trimEnd();
      if (/^#{1,4}\s+/.test(line)) {
        if (inList) { out.push("</ul>"); inList = false; }
        out.push(`<h4>${inlineFmt(line.replace(/^#{1,4}\s+/, ""))}</h4>`);
      } else if (/^\s*[-*•]\s+/.test(line)) {
        if (!inList) { out.push("<ul>"); inList = true; }
        out.push(`<li>${inlineFmt(line.replace(/^\s*[-*•]\s+/, ""))}</li>`);
      } else if (!line.trim()) {
        if (inList) { out.push("</ul>"); inList = false; }
      } else {
        if (inList) { out.push("</ul>"); inList = false; }
        out.push(`<p>${inlineFmt(line)}</p>`);
      }
    }
    if (inList) out.push("</ul>");
    return out.join("");
  }

  /* ================= AI Chat Console ================= */
  async function loadChatHistory() {
    try {
      const { data } = await apiJson("/api/chat/history");
      state.chatLoaded = true;
      const msgs = data.messages || [];
      if (msgs.length) {
        $("chatMessages").innerHTML = "";
        msgs.forEach((m) => appendChatBubble(m));
      }
    } catch (_) {
      // keep welcome state
    }
  }

  function appendChatBubble(msg) {
    const box = $("chatMessages");
    const welcome = box.querySelector(".chat-welcome");
    if (welcome) welcome.remove();

    const div = document.createElement("div");
    div.className = `msg msg-${msg.role === "user" ? "user" : "assistant"}`;
    const isFallback = msg.source === "fallback";
    const head =
      msg.role === "user"
        ? `<div class="msg-head"><span>You</span><span class="mono">${escHtml(msg.time || "")}</span></div>`
        : `<div class="msg-head"><span class="route-badge ${isFallback ? "route-fallback" : ""}">${escHtml(msg.agent || "Stark Agent AI")}${isFallback ? " (fallback)" : ""}</span><span class="mono">${escHtml(msg.time || "")}</span></div>`;

    const body = msg.role === "user" ? escHtml(msg.content).replace(/\n/g, "<br>") : renderMarkdown(msg.content);
    div.innerHTML = `${head}<div class="msg-bubble">${body}</div>`;
    box.appendChild(div);
    box.scrollTop = box.scrollHeight;
    return div;
  }

  async function sendChat(text) {
    const clean = (text || "").trim();
    if (!clean) return;
    const input = $("chatInput");
    const btn = $("chatSendBtn");
    const now = new Date().toTimeString().slice(0, 8);

    appendChatBubble({ role: "user", content: clean, time: now });
    input.value = "";
    input.style.height = "";
    btn.disabled = true;

    const thinking = document.createElement("div");
    thinking.className = "msg msg-assistant";
    thinking.innerHTML = `<div class="msg-head"><span class="route-badge">Routing…</span></div><div class="msg-bubble"><div class="typing-dots"><span></span><span></span><span></span></div></div>`;
    $("chatMessages").appendChild(thinking);
    $("chatMessages").scrollTop = $("chatMessages").scrollHeight;

    try {
      const { ok, data } = await apiJson("/api/chat", {
        method: "POST",
        body: JSON.stringify({ message: clean }),
      });
      thinking.remove();
      if (!ok) {
        toast(data.error || "Chat request failed", "err");
        return;
      }
      if (clean.toLowerCase() === "clear" || clean.toLowerCase() === "reset") {
        resetChatDom();
        toast("Chat memory cleared.", "info");
        return;
      }
      appendChatBubble({
        role: "assistant",
        content: data.reply,
        time: data.time,
        agent: data.agent,
        source: data.source,
      });
      fetchStatus();
    } catch (err) {
      thinking.remove();
      toast(`Chat error: ${err.message}`, "err");
    } finally {
      btn.disabled = false;
      input.focus();
    }
  }

  function resetChatDom() {
    $("chatMessages").innerHTML = `
      <div class="chat-welcome">
        <h3>Stark Agent Online</h3>
        <p>Conversation cleared. Chat naturally or tap a quick prompt chip above.</p>
      </div>`;
  }

  async function clearChat() {
    try {
      await apiJson("/api/chat/clear", { method: "POST" });
      resetChatDom();
      toast("Conversation memory cleared.", "info");
      fetchStatus();
    } catch (err) {
      toast(`Clear failed: ${err.message}`, "err");
    }
  }

  /* ================= Keys Health ================= */
  async function loadKeysStatus() {
    try {
      const { data } = await apiJson("/api/keys/status");
      state.keysLoaded = true;
      renderKeysStatus(data);
    } catch (err) {
      toast(`Failed to load key status: ${err.message}`, "err");
    }
  }

  function renderChain(containerId, models) {
    const el = $(containerId);
    if (!el) return;
    if (!models || !models.length) {
      el.innerHTML = '<span class="text-muted">None configured</span>';
      return;
    }
    el.innerHTML = models
      .map((m, i) => `${i > 0 ? '<span class="chain-arrow">→</span>' : ""}<span class="model-pill ${i === 0 ? "primary" : ""}">${escHtml(m)}</span>`)
      .join("");
  }

  function renderKeysStatus(data) {
    $("envStatusVal").textContent = data.env_exists ? "DETECTED (.env)" : "MISSING (.env)";
    $("envStatusVal").className = `v mono ${data.env_exists ? "text-emerald" : "text-amber"}`;
    $("gemKeySummary").textContent = `${data.gemini_ready} / ${data.gemini_keys} ready`;
    $("orKeySummary").textContent = `${data.openrouter_ready} / ${data.openrouter_keys} ready`;
    $("lastActiveModel").textContent = data.last_model ? `${data.last_provider}: ${data.last_model}` : "None yet";

    renderChain("geminiChain", data.gemini_models);
    renderChain("openrouterChain", data.openrouter_models);

    const lastResults = data.last_test?.results || [];
    if (data.last_test?.tested_at) {
      $("keysTestedMeta").textContent = `Last live probe at ${data.last_test.tested_at} • Raw API keys are never exposed.`;
    }
    const resultMap = new Map(lastResults.map((r) => [`${r.provider}:${r.label}`, r]));

    const tbody = $("keysTbody");
    const keys = data.keys || [];
    if (!keys.length) {
      tbody.innerHTML = '<tr><td colspan="7" class="td-empty">No Gemini or OpenRouter API keys found in .env.</td></tr>';
      return;
    }

    tbody.innerHTML = keys
      .map((k) => {
        const probe = resultMap.get(`${k.provider}:${k.label}`);
        let statusHtml = '<span class="state-chip chip-idle">UNTESTED</span>';
        let modelText = "—";
        let latencyText = "—";
        let details = "Click Run Key Health Check";

        if (probe) {
          statusHtml = probe.ok
            ? '<span class="state-chip chip-running">OK</span>'
            : '<span class="state-chip chip-short">FAIL</span>';
          modelText = probe.model || "—";
          latencyText = probe.latency_ms != null ? `${probe.latency_ms.toFixed(0)} ms` : "—";
          details = probe.ok
            ? "Verified live"
            : `${probe.status_code ? "HTTP " + probe.status_code : "ERR"} (${probe.error_kind || "error"}): ${probe.message || ""}`;
        } else if (k.in_cooldown) {
          statusHtml = '<span class="state-chip chip-warn">COOLDOWN</span>';
          details = `Cooling down (${k.cooldown_secs}s left)`;
        } else if (k.cooling_models && k.cooling_models.length) {
          statusHtml = '<span class="state-chip chip-warn">PARTIAL</span>';
          details = `Cooling: ${k.cooling_models.join(", ")}`;
        }

        return `
        <tr>
          <td class="mono"><strong>${escHtml(k.provider.toUpperCase())}</strong></td>
          <td class="mono">${escHtml(k.label)}</td>
          <td class="mono text-cyan">${escHtml(k.masked_key)}</td>
          <td>${statusHtml}</td>
          <td class="mono">${escHtml(modelText)}</td>
          <td class="num">${escHtml(latencyText)}</td>
          <td class="td-reason" title="${escHtml(details)}">${escHtml(details)}</td>
        </tr>`;
      })
      .join("");
  }

  async function runKeyHealthTest() {
    const btn = $("btnRunKeyTest");
    const quickBtn = $("btnQuickKeyTest");
    const spinner = $("keyTestSpinner");
    const txt = $("keyTestBtnText");

    btn.disabled = true;
    quickBtn.disabled = true;
    spinner.hidden = false;
    txt.textContent = "Probing Keys…";

    try {
      const { data } = await apiJson("/api/keys/test", { method: "POST" });
      const sum = data.summary || { working: 0, total: 0 };
      toast(`Key test done: ${sum.working}/${sum.total} working`, sum.working > 0 ? "ok" : "err");
      await loadKeysStatus();
      await fetchStatus();
    } catch (err) {
      toast(`Key test failed: ${err.message}`, "err");
    } finally {
      btn.disabled = false;
      quickBtn.disabled = false;
      spinner.hidden = true;
      txt.textContent = "Run Key Health Check";
    }
  }

  /* ================= Event Listeners ================= */
  function bindEvents() {
    document.querySelectorAll(".nav-item, .bottom-nav-item").forEach((btn) => {
      btn.addEventListener("click", () => switchView(btn.dataset.view));
    });

    $("sidebarToggle").addEventListener("click", () => {
      $("sidebar").classList.toggle("collapsed");
      setTimeout(() => { if (state.view === "overview") drawEquityChart(); }, 280);
    });

    $("globalRefreshBtn").addEventListener("click", async () => {
      await fetchStatus();
      if (state.view === "terminal") loadTrades();
      if (state.view === "keys") loadKeysStatus();
      if (state.view === "overview") { loadScanner(); loadPerformanceAnalytics(); }
      if (state.view === "terminal") loadCandles();
      if (state.view === "settings") loadSettings();
      toast("Telemetry synced.", "info");
    });

    $("bannerToggleTraderBtn").addEventListener("click", () => {
      if (state.status?.trader?.running) stopTrader();
      else startTrader(state.selectedCoin);
    });

    $("btnStartTrader").addEventListener("click", () => startTrader(state.selectedCoin));
    $("btnStopTrader").addEventListener("click", stopTrader);
    $("openPositionsContainer").addEventListener("click", (event) => {
      const button = event.target.closest("[data-force-close-symbol]");
      if (button) forceClosePosition(button.dataset.forceCloseSymbol, button);
    });

    document.querySelectorAll(".coin-pill").forEach((pill) => {
      pill.addEventListener("click", () => {
        const coin = pill.dataset.coin;
        state.selectedCoin = coin;
        document.querySelectorAll(".coin-pill").forEach((p) => p.classList.toggle("active", p === pill));
        startTrader(coin);
      });
    });

    $("customCoinForm").addEventListener("submit", (e) => {
      e.preventDefault();
      const val = $("customCoinInput").value.trim().toUpperCase();
      if (!val) return;
      startTrader(val);
      $("customCoinInput").value = "";
    });

    $("btnQuickKeyTest").addEventListener("click", () => {
      switchView("keys");
      runKeyHealthTest();
    });
    $("btnRunKeyTest").addEventListener("click", runKeyHealthTest);

    $("btnResetMemory").addEventListener("click", () => { $("resetModal").hidden = false; });
    $("cancelResetBtn").addEventListener("click", () => { $("resetModal").hidden = true; });
    $("resetModal").addEventListener("click", (e) => {
      if (e.target === $("resetModal")) $("resetModal").hidden = true;
    });
    $("confirmResetBtn").addEventListener("click", resetTraderMemory);

    $("btnRefreshScanner").addEventListener("click", loadScanner);
    $("btnRefreshPerformance").addEventListener("click", () => loadPerformanceAnalytics(true));
    $("scannerGrid").addEventListener("click", (event) => {
      const button = event.target.closest("[data-switch-symbol]");
      if (button) startTrader(button.dataset.switchSymbol);
    });

    $("btnRefreshCandles").addEventListener("click", loadCandles);
    document.querySelectorAll("[data-interval]").forEach((button) => {
      button.addEventListener("click", () => {
        state.candleInterval = button.dataset.interval;
        document.querySelectorAll("[data-interval]").forEach((item) => item.classList.toggle("active", item === button));
        loadCandles();
      });
    });

    $("settingsForm").addEventListener("submit", (event) => {
      event.preventDefault();
      saveSettings(readSettingsForm());
    });
    $("btnRestoreSettings").addEventListener("click", () => saveSettings({ ...DEFAULT_SETTINGS }));
    [
      ["tpPctInput", "tpPctValue", "%"],
      ["slPctInput", "slPctValue", "%"],
      ["trailPctInput", "trailPctValue", "%"],
      ["maxDailyLossInput", "maxDailyLossValue", "%"],
      ["checkIntervalInput", "checkIntervalValue", " sec"],
    ].forEach(([inputId, outputId, suffix]) => {
      $(inputId).addEventListener("input", () => {
        const digits = inputId === "checkIntervalInput" ? 0 : 2;
        $(outputId).textContent = `${Number($(inputId).value).toFixed(digits)}${suffix}`;
      });
    });

    // Terminal filters & sorting
    $("btnRefreshIndicators").addEventListener("click", () => loadIndicators(true));
    $("btnExportTrades").addEventListener("click", exportTradesCsv);
    ["filterSymbol", "filterSide", "filterResult"].forEach((id) => {
      $(id).addEventListener("input", loadTrades);
      $(id).addEventListener("change", loadTrades);
    });
    document.querySelectorAll("#tradesTable th[data-sort]").forEach((th) => {
      th.addEventListener("click", () => {
        const key = th.dataset.sort;
        if (state.sortKey === key) state.sortDir = state.sortDir === "asc" ? "desc" : "asc";
        else { state.sortKey = key; state.sortDir = "desc"; }
        renderTradesTable();
      });
    });
    document.querySelectorAll("#eventTagFilters .chip-filter").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.eventFilter = btn.dataset.tag;
        document.querySelectorAll("#eventTagFilters .chip-filter").forEach((b) => b.classList.toggle("active", b === btn));
        renderEvents(state.status?.events || []);
      });
    });

    // Chat
    $("chatForm").addEventListener("submit", (e) => {
      e.preventDefault();
      sendChat($("chatInput").value);
    });
    $("chatInput").addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        sendChat($("chatInput").value);
      }
    });
    $("chatInput").addEventListener("input", function () {
      this.style.height = "auto";
      this.style.height = Math.min(140, this.scrollHeight) + "px";
    });
    $("btnClearChat").addEventListener("click", clearChat);
    document.querySelectorAll(".prompt-chip").forEach((chip) => {
      chip.addEventListener("click", () => sendChat(chip.dataset.prompt));
    });
    $("chatMessages").addEventListener("click", async (e) => {
      const btn = e.target.closest(".copy-btn");
      if (!btn) return;
      try {
        const code = decodeURIComponent(btn.dataset.copy || "");
        await navigator.clipboard.writeText(code);
        btn.textContent = "Copied!";
        setTimeout(() => (btn.textContent = "Copy"), 1500);
      } catch (_) {
        toast("Copy not permitted in this browser context.", "err");
      }
    });
  }

  document.addEventListener("DOMContentLoaded", () => {
    bindEvents();
    setupChartHover();
    setupCandlesHover();
    startRealtime();
    // The overview is the initial active view, so hydrate its panels on first load.
    loadScanner();
    loadPerformanceAnalytics();
  });
})();
