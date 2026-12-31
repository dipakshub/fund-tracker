(function () {
  const OVERLAY_COLORS = ["#3b82f6", "#f59e0b", "#a855f7", "#ec4899", "#06b6d4", "#f97316"];

  const state = {
    data: null,
    selectedGroup: "Equity",
    selectedCategoryId: "small-cap",
    selectedHorizon: "1W",
    view: "performance",
    scoreAscending: true,
    baseline: "avg",
    mode: "cagr",
    searchQuery: "",
    selectedFundCodes: [],
    currentPage: 1,
    pageSize: 10,
  };

  const el = {
    groupTabs: document.getElementById("groupTabs"),
    horizonTabs: document.getElementById("horizonTabs"),
    categorySelect: document.getElementById("categorySelect"),
    searchInput: document.getElementById("searchInput"),
    btnSelectTop3: document.getElementById("btnSelectTop3"),
    btnSelectTop5: document.getElementById("btnSelectTop5"),
    btnClearSelection: document.getElementById("btnClearSelection"),
    selectionCount: document.getElementById("selectionCount"),
    boardTitle: document.getElementById("boardTitle"),
    boardMeta: document.getElementById("boardMeta"),
    leaderboardBody: document.getElementById("leaderboardBody"),
    paginationInfo: document.getElementById("paginationInfo"),
    pageSizeSelect: document.getElementById("pageSizeSelect"),
    btnPrevPage: document.getElementById("btnPrevPage"),
    pageIndicator: document.getElementById("pageIndicator"),
    btnNextPage: document.getElementById("btnNextPage"),
    metaNavDate: document.getElementById("metaNavDate"),
    metaSchemes: document.getElementById("metaSchemes"),
    metaCategories: document.getElementById("metaCategories"),
    metaGenerated: document.getElementById("metaGenerated"),
    chartTitle: document.getElementById("chartTitle"),
    chartSubtitle: document.getElementById("chartSubtitle"),
    chartStat: document.getElementById("chartStat"),
    chartLegend: document.getElementById("chartLegend"),
    chartContainer: document.getElementById("chartContainer"),
    themeToggle: document.getElementById("themeToggle"),
    themeIcon: document.getElementById("themeIcon"),
    themeLabel: document.getElementById("themeLabel"),
  };

  // Theme handling
  function applyTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    localStorage.setItem("mf_tracker_theme", theme);
    if (theme === "dark") {
      el.themeIcon.textContent = "☀️";
      el.themeLabel.textContent = "Light";
    } else {
      el.themeIcon.textContent = "🌙";
      el.themeLabel.textContent = "Dark";
    }
  }

  const savedTheme = localStorage.getItem("mf_tracker_theme");
  const prefersDark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
  applyTheme(savedTheme || (prefersDark ? "dark" : "light"));

  el.themeToggle.addEventListener("click", () => {
    const current = document.documentElement.getAttribute("data-theme");
    applyTheme(current === "dark" ? "light" : "dark");
  });

  function formatIstTimestamp(isoString) {
    if (!isoString) return "—";
    const dt = new Date(isoString);
    if (Number.isNaN(dt.getTime())) return isoString;
    return dt.toLocaleString("en-IN", {
      timeZone: "Asia/Kolkata",
      day: "2-digit",
      month: "short",
      hour: "2-digit",
      minute: "2-digit",
      hour12: true,
    });
  }

  function escapeHtml(text) {
    const div = document.createElement("div");
    div.textContent = String(text);
    return div.innerHTML;
  }

  function renderMetadata() {
    const meta = state.data.metadata || {};
    el.metaNavDate.textContent = meta.latest_nav_date || "—";
    el.metaSchemes.textContent =
      typeof meta.total_schemes_tracked === "number"
        ? meta.total_schemes_tracked.toLocaleString("en-IN")
        : "—";
    el.metaCategories.textContent =
      typeof meta.total_categories === "number" ? meta.total_categories : "—";
    el.metaGenerated.textContent = formatIstTimestamp(meta.generated_at);
  }

  function renderGroupTabs() {
    const groups = state.data.metadata.groups || ["Equity", "Hybrid", "Debt", "Index & Solution"];
    const availableGroups = groups.filter((g) =>
      state.data.categories.some((c) => c.group === g)
    );
    if (!availableGroups.includes(state.selectedGroup) && availableGroups.length > 0) {
      state.selectedGroup = availableGroups[0];
    }

    el.groupTabs.innerHTML = availableGroups
      .map((g) => {
        const count = state.data.categories.filter((c) => c.group === g).length;
        const active = g === state.selectedGroup ? "active" : "";
        return `<button type="button" class="pill-btn ${active}" data-group="${escapeHtml(g)}">${escapeHtml(g)} (${count})</button>`;
      })
      .join("");

    el.groupTabs.querySelectorAll("button").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.selectedGroup = btn.dataset.group;
        const catsInGroup = state.data.categories.filter(
          (c) => c.group === state.selectedGroup
        );
        if (catsInGroup.length > 0) {
          state.selectedCategoryId = catsInGroup[0].id;
        }
        state.currentPage = 1;
        renderGroupTabs();
        renderCategorySelect();
        renderLeaderboard();
      });
    });
  }

  function renderHorizonTabs() {
    const horizons = state.data.metadata.horizons || [
      { key: "1W", trading_days: 5 },
      { key: "1M", trading_days: 21 },
      { key: "1Q", trading_days: 63 },
      { key: "1Y", trading_days: 252 },
    ];

    el.horizonTabs.innerHTML = horizons
      .map((h) => {
        const active = h.key === state.selectedHorizon ? "active" : "";
        return `<button type="button" class="horizon-btn ${active}" data-horizon="${escapeHtml(h.key)}">${escapeHtml(h.key)}<small>(${h.trading_days}D)</small></button>`;
      })
      .join("");

    el.horizonTabs.querySelectorAll("button").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.selectedHorizon = btn.dataset.horizon;
        state.currentPage = 1;
        renderHorizonTabs();
        renderLeaderboard();
      });
    });
  }

  function renderCategorySelect() {
    const cats = state.data.categories.filter(
      (c) => c.group === state.selectedGroup
    );
    if (!cats.some((c) => c.id === state.selectedCategoryId) && cats.length > 0) {
      state.selectedCategoryId = cats[0].id;
    }

    el.categorySelect.innerHTML = cats
      .map((c) => {
        const selected = c.id === state.selectedCategoryId ? "selected" : "";
        return `<option value="${escapeHtml(c.id)}" ${selected}>${escapeHtml(c.name)} (${c.eligible_schemes} funds)</option>`;
      })
      .join("");
  }

  function rangeColor(t) {
    // t in [0, 1]: 0 -> green (145), 0.5 -> yellow (45), 1.0 -> red (0)
    const clamped = Math.max(0, Math.min(1, t));
    const hue = clamped <= 0.5
      ? 145 - (clamped / 0.5) * (145 - 45)
      : 45 - ((clamped - 0.5) / 0.5) * 45;
    return `hsl(${Math.round(hue)}, 78%, 48%)`;
  }

  function renderRangeBar(value, rangeObj, formatFn) {
    if (typeof value !== "number" || !rangeObj || typeof rangeObj.min !== "number" || typeof rangeObj.max !== "number") {
      return `<span class="range-na">—</span>`;
    }
    const min = rangeObj.min;
    const max = rangeObj.max;
    const t = max > min ? (value - min) / (max - min) : 0.5;
    const pct = Math.max(0, Math.min(100, t * 100));
    const color = rangeColor(t);

    return `
      <div class="range-widget">
        <div class="range-val" style="color:${color}">${escapeHtml(formatFn(value))}</div>
        <div class="range-track-wrap" title="Category range: ${escapeHtml(formatFn(min))} – ${escapeHtml(formatFn(max))}">
          <div class="range-track"></div>
          <div class="range-dot" style="left:${pct.toFixed(1)}%; background:${color};"></div>
        </div>
        <div class="range-bounds">
          <span>${escapeHtml(formatFn(min))}</span>
          <span>${escapeHtml(formatFn(max))}</span>
        </div>
      </div>
    `;
  }

  function formatExpenseRatio(val) {
    return `${Number(val).toFixed(2)}%`;
  }

  function formatAum(val) {
    const n = Number(val);
    if (n >= 1000) {
      return `₹${Math.round(n).toLocaleString("en-IN")} Cr`;
    }
    return `₹${n.toFixed(0)} Cr`;
  }

  function updateSelectionBadge() {
    const count = state.selectedFundCodes.length;
    el.selectionCount.textContent = `${count} plotted`;
    el.btnClearSelection.disabled = count === 0;
  }

  function renderConsistency() {
    const isView = state.view === "consistency";
    document.getElementById("consistencyCard").hidden = !isView;
    document.getElementById("performanceCard").hidden = state.view !== "performance";
    document.querySelectorAll("[data-view]").forEach((b) => {
      const active = b.dataset.view === state.view;
      b.setAttribute("aria-pressed", active);
      b.style.fontWeight = active ? "700" : "400";
      b.style.textDecoration = active ? "underline" : "none";
    });
    const category = state.data.categories.find((c) => c.id === state.selectedCategoryId);
    const data = (category && category.consistency) || { rows: [], eligible: 0 };
    const query = state.searchQuery.trim().toLowerCase();
    document.getElementById("consistencySearch").value = state.searchQuery;
    document.getElementById("consistencyTitle").textContent = category ? `${category.name} · Consistency` : "Consistency";
    document.getElementById("consistencyMeta").textContent = data.as_of
      ? `${data.eligible} eligible funds · 52 weeks + 12 months to ${data.as_of} · Lower score is better · Ranks funds against category peers, not a benchmark comparison or a forecast`
      : "Consistency data appears after the next data update";
    document.getElementById("btnSortScore").textContent = `Total Score ${state.scoreAscending ? "▲" : "▼"}`;

    const ranked = data.rows.filter((r) => r.score !== null);
    if (!state.scoreAscending) ranked.reverse();
    const rows = ranked
      .concat(data.rows.filter((r) => r.score === null))
      .filter((r) => r.name.toLowerCase().includes(query) || r.scheme_code.includes(query));
    const totalPages = Math.max(1, Math.ceil(rows.length / state.pageSize));
    // currentPage is shared, so only clamp it while this view is showing
    if (isView) state.currentPage = Math.min(state.currentPage, totalPages);
    const start = (state.currentPage - 1) * state.pageSize;
    const pageRows = rows.slice(start, start + state.pageSize);
    document.getElementById("consistencyInfo").textContent =
      `Showing ${rows.length ? start + 1 : 0}–${start + pageRows.length} of ${rows.length} ${query ? "matching " : ""}funds`;
    document.getElementById("consistencyIndicator").textContent = `${state.currentPage} / ${totalPages}`;
    document.getElementById("consistencyPrev").disabled = state.currentPage <= 1;
    document.getElementById("consistencyNext").disabled = state.currentPage >= totalPages;
    document.getElementById("consistencyPageSize").value = state.pageSize;

    document.getElementById("consistencyBody").innerHTML = pageRows.length
      ? pageRows.map((r) => {
          const rank = r.rank === null ? "—" : `<span class="rank-pill ${r.rank <= 3 ? `rank-${r.rank}` : ""}">#${r.rank}</span>`;
          const cells = r.score === null
            ? `<td colspan="7">Insufficient History</td>`
            : `<td>${r.score} <span class="fund-sub">(${r.weekly_score} + ${r.monthly_score})</span></td>
               <td>${r.avg_weekly_rank}</td><td>${r.avg_monthly_rank}</td>
               <td>${r.weeks_top10}</td><td>${r.months_top10}</td>
               <td>${pct(r.return_1y)}</td><td>${pct(r.max_drawdown)}</td>`;
          return `<tr><td>${plotCheckbox(r, category)}</td><td>${rank}</td><td><div class="fund-name">${escapeHtml(r.name)}</div></td>${cells}</tr>`;
        }).join("")
      : `<tr><td colspan="10" class="empty-state">No funds to show.</td></tr>`;
  }

  function pct(value) {
    return typeof value === "number" ? `${value.toFixed(2)}%` : "—";
  }

  function plotCheckbox(row, category) {
    const item = ((category.rankings && category.rankings[state.selectedHorizon]) || [])
      .find((r) => r.scheme_code === row.scheme_code);
    const hasSeries = item && Array.isArray(item.series) && item.series.length >= 2;
    const selIdx = state.selectedFundCodes.indexOf(row.scheme_code);
    const color = selIdx === -1 ? "" : `style="accent-color:${OVERLAY_COLORS[selIdx % OVERLAY_COLORS.length]}"`;
    return `<input type="checkbox" class="fund-check" data-code="${escapeHtml(row.scheme_code)}" ${selIdx === -1 ? "" : "checked"} ${color} ${hasSeries || selIdx !== -1 ? "" : `disabled title="Not enough history for this chart period"`} aria-label="Plot ${escapeHtml(row.name)} on chart" />`;
  }

  // Delegated, so it survives every re-render of the table
  document.getElementById("consistencyBody").addEventListener("change", (e) => {
    const code = e.target.dataset.code;
    if (!code) return;
    state.selectedFundCodes = e.target.checked
      ? [...state.selectedFundCodes, code]
      : state.selectedFundCodes.filter((c) => c !== code);
    renderLeaderboard();
  });

  document.querySelectorAll("[data-view]").forEach((b) => {
    b.addEventListener("click", () => {
      state.view = b.dataset.view;
      state.currentPage = 1;
      el.pageSizeSelect.value = state.pageSize;
      el.searchInput.value = state.searchQuery;
      renderLeaderboard();
    });
  });
  document.getElementById("btnSortScore").addEventListener("click", () => {
    state.scoreAscending = !state.scoreAscending;
    state.currentPage = 1;
    renderConsistency();
  });
  document.getElementById("consistencySearch").addEventListener("input", (e) => {
    state.searchQuery = e.target.value;
    state.currentPage = 1;
    renderLeaderboard();
  });

  document.getElementById("consistencyPageSize").addEventListener("change", (e) => {
    state.pageSize = Number(e.target.value) || 10;
    state.currentPage = 1;
    renderLeaderboard();
  });
  for (const [id, step] of [["consistencyPrev", -1], ["consistencyNext", 1]]) {
    document.getElementById(id).addEventListener("click", () => {
      state.currentPage += step;
      renderLeaderboard();
    });
  }

  // Rows for the selected duration and mode, ranked by the value shown
  function listRows(category) {
    const rows = (category.rankings && category.rankings[state.selectedHorizon]) || [];
    if (state.mode === "cagr") return rows.map((r) => ({ ...r, shown: r.return_pct }));
    return rows
      .filter((r) => typeof r.rolling_pct === "number")
      .map((r) => ({ ...r, shown: r.rolling_pct }))
      .sort((a, b) => b.shown - a.shown || a.name.localeCompare(b.name))
      .map((r, i) => ({ ...r, rank: i + 1 }));
  }

  document.querySelectorAll("[data-mode]").forEach((b) => {
    b.addEventListener("click", () => {
      state.mode = b.dataset.mode;
      state.currentPage = 1;
      renderLeaderboard();
    });
  });

  function renderLeaderboard() {
    document.querySelectorAll("[data-mode]").forEach((b) => {
      const active = b.dataset.mode === state.mode;
      b.setAttribute("aria-pressed", active);
      b.style.fontWeight = active ? "700" : "400";
      b.style.textDecoration = active ? "underline" : "none";
    });
    document.getElementById("modeNote").textContent = state.mode === "cagr"
      ? "Simple return up to 1 year, CAGR beyond"
      : "Average weekly return over the duration. Funds without full history are left out. Chart is unchanged.";
    updateSelectionBadge();
    renderConsistency();
    const query = state.searchQuery.trim().toLowerCase();
    const horizonMeta = (state.data.metadata.horizons || []).find(
      (h) => h.key === state.selectedHorizon
    );
    const tradingDays = horizonMeta ? horizonMeta.trading_days : "";

    const category = state.data.categories.find(
      (c) => c.id === state.selectedCategoryId
    );
    if (!category) {
      el.boardTitle.textContent = "No Category Selected";
      el.boardMeta.textContent = "";
      el.leaderboardBody.innerHTML = `<tr><td colspan="6" class="empty-state">No category data available.</td></tr>`;
      return;
    }

    const allRows = listRows(category);
    const totalEligible = allRows.length;
    const ranges = category.ranges || {};

    const filteredRows = query
      ? allRows.filter(
          (r) =>
            r.name.toLowerCase().includes(query) ||
            r.scheme_code.includes(query)
        )
      : allRows;

    const totalRows = filteredRows.length;
    const totalPages = Math.max(1, Math.ceil(totalRows / state.pageSize));
    if (state.currentPage > totalPages) state.currentPage = totalPages;
    const startIdx = (state.currentPage - 1) * state.pageSize;
    const pageRows = filteredRows.slice(startIdx, startIdx + state.pageSize);

    el.boardTitle.textContent = `${category.name} · ${state.selectedHorizon}`;
    const horizon = state.data.metadata.horizons.find((h) => h.key === state.selectedHorizon);
    document.getElementById("returnHeader").textContent = state.mode === "rolling" ? "Avg Weekly Return" : horizon && horizon.trading_days > 252 ? "CAGR" : "Return";
    el.boardMeta.textContent =
      totalEligible > 0
        ? `${totalEligible} eligible funds (${tradingDays} trading days) · Latest NAV ${category.latest_nav_date}`
        : `Requires ${tradingDays} trading days of NAV history`;

    renderChart(category, tradingDays);

    // Pagination controls update
    const showStart = totalRows === 0 ? 0 : startIdx + 1;
    const showEnd = Math.min(totalRows, startIdx + pageRows.length);
    el.paginationInfo.textContent = query
      ? `Showing ${showStart}–${showEnd} of ${totalRows} matching funds (out of ${allRows.length})`
      : `Showing ${showStart}–${showEnd} of ${totalRows} ranked funds`;
    el.pageIndicator.textContent = `${state.currentPage} / ${totalPages}`;
    el.btnPrevPage.disabled = state.currentPage <= 1;
    el.btnNextPage.disabled = state.currentPage >= totalPages;

    if (pageRows.length === 0) {
      const msg = query
        ? `No funds in <strong>${escapeHtml(category.name)}</strong> matched "${escapeHtml(state.searchQuery)}".`
        : `No funds in <strong>${escapeHtml(category.name)}</strong> have ${tradingDays} trading days of NAV history yet.`;
      el.leaderboardBody.innerHTML = `<tr><td colspan="6" class="empty-state">${msg}</td></tr>`;
      return;
    }

    el.leaderboardBody.innerHTML = pageRows.map((item) => renderRow(item, ranges)).join("");
    bindRowCheckboxes();
  }

  function bindRowCheckboxes() {
    el.leaderboardBody.querySelectorAll(".fund-check").forEach((cb) => {
      cb.addEventListener("change", () => {
        const code = cb.dataset.code;
        if (cb.checked) {
          if (!state.selectedFundCodes.includes(code)) {
            state.selectedFundCodes.push(code);
          }
        } else {
          state.selectedFundCodes = state.selectedFundCodes.filter((c) => c !== code);
        }
        renderLeaderboard();
      });
    });
  }

  function formatShortDate(isoDate) {
    const parts = String(isoDate).split("-");
    if (parts.length !== 3) return isoDate;
    return `${parts[2]}/${parts[1]}`;
  }

  document.querySelectorAll("[data-baseline]").forEach((b) => {
    b.addEventListener("click", () => {
      state.baseline = b.dataset.baseline;
      renderLeaderboard();
    });
  });

  function renderChart(category, tradingDays) {
    const average = (category.charts && category.charts[state.selectedHorizon]) || [];
    const bench = category.benchmark;
    const benchValues = (bench && bench.charts[state.selectedHorizon]) || [];
    const hasBench = benchValues.length >= 2 && benchValues.length === average.length;
    const useBench = state.baseline === "benchmark" && hasBench;
    const series = useBench ? average.map((p, i) => [p[0], benchValues[i]]) : average;
    const baseLabel = useBench ? `Benchmark: ${bench.name}` : "Top 10 Avg";
    document.querySelectorAll("[data-baseline]").forEach((b) => {
      const active = (b.dataset.baseline === "benchmark") === useBench;
      b.disabled = b.dataset.baseline === "benchmark" && !hasBench;
      b.title = b.disabled ? "No benchmark data for this category and period" : "";
      b.setAttribute("aria-pressed", active);
      b.style.fontWeight = active ? "700" : "400";
      b.style.textDecoration = active ? "underline" : "none";
    });
    el.chartTitle.textContent = `${category.name} ${useBench ? "Benchmark" : "Top 10 Average"} Return · ${state.selectedHorizon}`;
    el.chartSubtitle.textContent = useBench
      ? `Index fund used as a proxy for the benchmark TRI, across ${tradingDays} trading days`
      : `Equal-weighted cumulative return of Top 10 funds across ${tradingDays} trading days`;

    if (series.length < 2) {
      el.chartStat.textContent = "—";
      el.chartLegend.innerHTML = "";
      el.chartContainer.innerHTML = `<div class="chart-empty">Not enough historical points to plot ${escapeHtml(state.selectedHorizon)} chart.</div>`;
      return;
    }

    const lastVal = series[series.length - 1][1];
    // Horizons beyond 1Y show CAGR; the plotted line stays cumulative
    const isCagr = tradingDays > 252;
    const years = (new Date(series[series.length - 1][0]) - new Date(series[0][0])) / (365.25 * 86400000);
    const deltaPct = isCagr ? (Math.pow(lastVal / 100.0, 1 / years) - 1) * 100 : lastVal - 100.0;
    const unit = isCagr ? " CAGR" : "";
    const isPos = deltaPct >= 0;
    const strokeColor = isPos ? "var(--positive)" : "var(--negative)";
    const fillColor = isPos ? "rgba(5, 150, 105, 0.14)" : "rgba(220, 38, 38, 0.14)";
    const sign = isPos ? "+" : "";

    el.chartStat.innerHTML = `<span style="color:${strokeColor}">${sign}${deltaPct.toFixed(2)}%${unit} (Index ${lastVal.toFixed(2)})</span>`;

    // Collect selected overlay funds from current category & horizon
    const rows = (category.rankings && category.rankings[state.selectedHorizon]) || [];
    const overlays = [];
    state.selectedFundCodes.forEach((code, idx) => {
      const item = rows.find((r) => r.scheme_code === code);
      if (item && Array.isArray(item.series) && item.series.length === series.length) {
        overlays.push({
          code,
          name: item.name,
          color: OVERLAY_COLORS[idx % OVERLAY_COLORS.length],
          pctSeries: item.series.map((v) => v - 100.0),
          returnPct: item.return_pct,
        });
      }
    });

    // Legend strip
    const avgLegend = `<span class="legend-item"><span class="legend-dot" style="background:${strokeColor}"></span>${escapeHtml(baseLabel)} (${sign}${deltaPct.toFixed(2)}%${unit})</span>`;
    const overlayLegends = overlays
      .map((ov) => {
        const ovSign = ov.returnPct >= 0 ? "+" : "";
        return `<span class="legend-item"><span class="legend-dot" style="background:${ov.color}"></span>${escapeHtml(ov.name)} (${ovSign}${ov.returnPct.toFixed(2)}%${unit})</span>`;
      })
      .join("");
    el.chartLegend.innerHTML = avgLegend + overlayLegends;

    const W = 800;
    const H = 210;
    const padL = 56;
    const padR = 24;
    const padT = 22;
    const padB = 28;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;

    const pctSeries = series.map((p) => [p[0], p[1] - 100.0, p[1]]);
    const allPctVals = pctSeries.map((p) => p[1]);
    overlays.forEach((ov) => {
      ov.pctSeries.forEach((v) => allPctVals.push(v));
    });

    let minP = Math.min(0, ...allPctVals);
    let maxP = Math.max(0, ...allPctVals);
    const rawSpan = maxP - minP || 1;
    minP -= rawSpan * 0.12;
    maxP += rawSpan * 0.15;

    const xFor = (i) => padL + (i / (pctSeries.length - 1)) * plotW;
    const yFor = (p) => padT + ((maxP - p) / (maxP - minP)) * plotH;

    const points = pctSeries.map((p, i) => [xFor(i), yFor(p[1]), p[0], p[1], p[2]]);
    const linePath = points
      .map((pt, i) => `${i === 0 ? "M" : "L"}${pt[0].toFixed(2)},${pt[1].toFixed(2)}`)
      .join(" ");
    const areaPath = `${linePath} L${points[points.length - 1][0].toFixed(2)},${(padT + plotH).toFixed(2)} L${points[0][0].toFixed(2)},${(padT + plotH).toFixed(2)} Z`;

    const overlayPathsMarkup = overlays
      .map((ov) => {
        const pathD = ov.pctSeries
          .map((v, i) => `${i === 0 ? "M" : "L"}${xFor(i).toFixed(2)},${yFor(v).toFixed(2)}`)
          .join(" ");
        const dots =
          points.length <= 10
            ? ov.pctSeries
                .map(
                  (v, i) =>
                    `<circle cx="${xFor(i).toFixed(2)}" cy="${yFor(v).toFixed(2)}" r="3.5" fill="${ov.color}" stroke="var(--surface)" stroke-width="1.5" />`
                )
                .join("")
            : "";
        return `<path d="${pathD}" fill="none" stroke="${ov.color}" stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round" />${dots}`;
      })
      .join("");

    // Evenly spaced Y-axis percentage ticks (4 intervals = 5 lines)
    const yTicks = [];
    const tickCount = 4;
    for (let i = 0; i <= tickCount; i++) {
      const val = minP + (i / tickCount) * (maxP - minP);
      yTicks.push(val);
    }
    const zeroY = yFor(0);

    const yGridMarkup = yTicks
      .map((val) => {
        const y = yFor(val);
        const label = `${val >= 0 ? "+" : ""}${val.toFixed(2)}%`;
        return `
          <line x1="${padL}" y1="${y.toFixed(2)}" x2="${W - padR}" y2="${y.toFixed(2)}" stroke="var(--border)" stroke-width="1" opacity="0.6" />
          <text x="${padL - 8}" y="${(y + 4).toFixed(2)}" text-anchor="end" font-size="11" fill="var(--text-muted)">${label}</text>
        `;
      })
      .join("");

    const zeroLineMarkup = `<line x1="${padL}" y1="${zeroY.toFixed(2)}" x2="${W - padR}" y2="${zeroY.toFixed(2)}" stroke="var(--text-muted)" stroke-dasharray="4 4" stroke-width="1.2" opacity="0.7" />`;

    // X-axis ticks: show all dates for <= 10 points (1W), or ~7 evenly spaced DD/MM ticks for longer windows
    const xTickIndices = [];
    if (points.length <= 10) {
      for (let i = 0; i < points.length; i++) xTickIndices.push(i);
    } else {
      const maxTicks = 7;
      for (let i = 0; i < maxTicks; i++) {
        xTickIndices.push(Math.round((i / (maxTicks - 1)) * (points.length - 1)));
      }
    }

    const xGridMarkup = xTickIndices
      .map((idx) => {
        const pt = points[idx];
        const anchor = idx === 0 ? "start" : idx === points.length - 1 ? "end" : "middle";
        return `
          <line x1="${pt[0].toFixed(2)}" y1="${padT}" x2="${pt[0].toFixed(2)}" y2="${padT + plotH}" stroke="var(--border)" stroke-width="1" opacity="0.35" />
          <text x="${pt[0].toFixed(2)}" y="${H - 6}" text-anchor="${anchor}" font-size="11" fill="var(--text-muted)">${escapeHtml(formatShortDate(pt[2]))}</text>
        `;
      })
      .join("");

    // Show data dots & % labels on short windows (1W)
    const pointMarkersMarkup =
      points.length <= 10
        ? points
            .map((pt, idx) => {
              const pVal = pt[3];
              const pSign = pVal >= 0 ? "+" : "";
              const label = idx === 0 ? "0.00%" : `${pSign}${pVal.toFixed(2)}%`;
              const anchor = idx === 0 ? "start" : idx === points.length - 1 ? "end" : "middle";
              return `
                <circle cx="${pt[0].toFixed(2)}" cy="${pt[1].toFixed(2)}" r="4" fill="${strokeColor}" stroke="var(--surface)" stroke-width="2" />
                <text x="${pt[0].toFixed(2)}" y="${Math.max(12, pt[1] - 9).toFixed(2)}" text-anchor="${anchor}" font-size="10.5" font-weight="600" fill="var(--text)">${label}</text>
              `;
            })
            .join("")
        : "";

    el.chartContainer.innerHTML = `
      <div class="chart-tooltip" id="chartTooltip"></div>
      <svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" id="chartSvg">
        ${yGridMarkup}
        ${xGridMarkup}
        ${zeroLineMarkup}
        <path d="${areaPath}" fill="${fillColor}" />
        <path d="${linePath}" fill="none" stroke="${strokeColor}" stroke-width="2.4" stroke-linejoin="round" stroke-linecap="round" />
        ${overlayPathsMarkup}
        ${pointMarkersMarkup}
        <line id="hoverLine" x1="0" y1="${padT}" x2="0" y2="${padT + plotH}" stroke="var(--text-muted)" stroke-width="1" stroke-dasharray="3 3" opacity="0" />
        <circle id="hoverDot" cx="0" cy="0" r="5" fill="${strokeColor}" stroke="var(--surface)" stroke-width="2" opacity="0" />
        <rect x="${padL}" y="${padT}" width="${plotW}" height="${plotH}" fill="transparent" id="hoverZone" />
      </svg>
    `;

    const hoverZone = document.getElementById("hoverZone");
    const hoverLine = document.getElementById("hoverLine");
    const hoverDot = document.getElementById("hoverDot");
    const tooltip = document.getElementById("chartTooltip");
    const svg = document.getElementById("chartSvg");

    function updateHover(clientX) {
      const rect = svg.getBoundingClientRect();
      const relX = ((clientX - rect.left) / rect.width) * W;
      const clamped = Math.max(padL, Math.min(W - padR, relX));
      const ratio = (clamped - padL) / plotW;
      const idx = Math.round(ratio * (points.length - 1));
      const pt = points[idx];
      if (!pt) return;

      hoverLine.setAttribute("x1", pt[0]);
      hoverLine.setAttribute("x2", pt[0]);
      hoverLine.setAttribute("opacity", "1");
      hoverDot.setAttribute("cx", pt[0]);
      hoverDot.setAttribute("cy", pt[1]);
      hoverDot.setAttribute("opacity", "1");

      const dPct = pt[3];
      const dSign = dPct >= 0 ? "+" : "";
      const parts = [`${formatShortDate(pt[2])} · Avg ${dSign}${dPct.toFixed(2)}%`];
      overlays.forEach((ov) => {
        const ovPct = ov.pctSeries[idx];
        if (typeof ovPct === "number") {
          const ovSign = ovPct >= 0 ? "+" : "";
          parts.push(`${ov.name.split(" ")[0]} ${ovSign}${ovPct.toFixed(2)}%`);
        }
      });
      tooltip.textContent = parts.join(" | ");
      tooltip.classList.add("visible");
    }

    hoverZone.addEventListener("mousemove", (e) => updateHover(e.clientX));
    hoverZone.addEventListener("touchmove", (e) => {
      if (e.touches && e.touches[0]) updateHover(e.touches[0].clientX);
    }, { passive: true });
    hoverZone.addEventListener("mouseleave", () => {
      hoverLine.setAttribute("opacity", "0");
      hoverDot.setAttribute("opacity", "0");
      tooltip.classList.remove("visible");
    });
  }

  function renderRow(item, ranges) {
    const rankClass = item.rank <= 3 ? `rank-${item.rank}` : "";
    const isPos = item.shown >= 0;
    const sign = isPos ? "+" : "";
    const retClass = isPos ? "return-pos" : "return-neg";
    const subParts = [
      `NAV ₹${Number(item.latest_nav).toFixed(2)}`,
      `${item.base_date} → ${item.latest_date}`,
      `Code ${item.scheme_code}`,
    ];

    const selIdx = state.selectedFundCodes.indexOf(item.scheme_code);
    const isChecked = selIdx !== -1;
    const colorStyle = isChecked
      ? `style="accent-color:${OVERLAY_COLORS[selIdx % OVERLAY_COLORS.length]}"`
      : "";
    const hasSeries = Array.isArray(item.series) && item.series.length >= 2;
    const disabledAttr = hasSeries ? "" : "disabled title=\"Re-run workflow to enable chart overlay\"";

    const erHtml = renderRangeBar(item.expense_ratio, ranges.expense_ratio, formatExpenseRatio);
    const aumHtml = renderRangeBar(item.aum_cr, ranges.aum_cr, formatAum);

    return `
      <tr>
        <td class="check-cell">
          <input type="checkbox" class="fund-check" data-code="${escapeHtml(item.scheme_code)}" ${isChecked ? "checked" : ""} ${colorStyle} ${disabledAttr} aria-label="Plot ${escapeHtml(item.name)} on chart" />
        </td>
        <td><span class="rank-pill ${rankClass}">#${item.rank}</span></td>
        <td>
          <div class="fund-name">${escapeHtml(item.name)}</div>
          <div class="fund-sub">${escapeHtml(subParts.join(" · "))}</div>
        </td>
        <td class="mobile-range-cell">
          <div class="mobile-ranges">
            <div>
              <div class="mobile-range-label">Expense Ratio</div>
              ${erHtml}
            </div>
            <div>
              <div class="mobile-range-label">Fund Size</div>
              ${aumHtml}
            </div>
          </div>
        </td>
        <td class="col-range">${erHtml}</td>
        <td class="col-range">${aumHtml}</td>
        <td class="return-cell">
          <span class="return-badge ${retClass}">${sign}${item.shown.toFixed(state.mode === "rolling" ? 3 : 2)}%</span>
        </td>
      </tr>
    `;
  }

  function selectTopN(n) {
    const category = state.data.categories.find((c) => c.id === state.selectedCategoryId);
    if (!category) return;
    const rows = listRows(category);
    state.selectedFundCodes = rows
      .slice(0, n)
      .filter((r) => Array.isArray(r.series) && r.series.length >= 2)
      .map((r) => r.scheme_code);
    renderLeaderboard();
  }

  el.btnSelectTop3.addEventListener("click", () => selectTopN(3));
  el.btnSelectTop5.addEventListener("click", () => selectTopN(5));
  el.btnClearSelection.addEventListener("click", () => {
    state.selectedFundCodes = [];
    renderLeaderboard();
  });

  el.pageSizeSelect.addEventListener("change", (e) => {
    state.pageSize = Number(e.target.value) || 10;
    state.currentPage = 1;
    renderLeaderboard();
  });

  el.btnPrevPage.addEventListener("click", () => {
    if (state.currentPage > 1) {
      state.currentPage -= 1;
      renderLeaderboard();
    }
  });

  el.btnNextPage.addEventListener("click", () => {
    state.currentPage += 1;
    renderLeaderboard();
  });

  el.categorySelect.addEventListener("change", (e) => {
    state.selectedCategoryId = e.target.value;
    state.currentPage = 1;
    renderLeaderboard();
  });

  el.searchInput.addEventListener("input", (e) => {
    state.searchQuery = e.target.value;
    state.currentPage = 1;
    renderLeaderboard();
  });

  async function init() {
    try {
      const resp = await fetch("data/rankings.json", { cache: "no-store" });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      state.data = await resp.json();

      // Default UI to Small Cap and 1W if available
      const smallCap = state.data.categories.find((c) => c.id === "small-cap");
      if (smallCap) {
        state.selectedGroup = smallCap.group;
        state.selectedCategoryId = smallCap.id;
      } else if (state.data.categories.length > 0) {
        state.selectedGroup = state.data.categories[0].group;
        state.selectedCategoryId = state.data.categories[0].id;
      }

      renderMetadata();
      renderGroupTabs();
      renderHorizonTabs();
      renderCategorySelect();
      renderLeaderboard();
    } catch (err) {
      el.boardMeta.textContent = "Unable to load rankings.json";
      el.leaderboardBody.innerHTML = `
        <tr>
          <td colspan="3" class="empty-state">
            Could not load <code>data/rankings.json</code> (${escapeHtml(err.message)}).<br />
            Run <code>python scripts/update_rankings.py</code> or serve <code>docs/</code> over HTTP.
          </td>
        </tr>`;
    }
  }

  init();
})();
