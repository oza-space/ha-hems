import { DEFAULT_OVERRIDE_DURATION_HOURS } from "./constants.js";

const WINDOW_SECONDS = 86400;
const GAP_BREAK_SECONDS = 180;
const SVG_NS = "http://www.w3.org/2000/svg";

const ICON_GEAR = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 15.5A3.5 3.5 0 0 1 8.5 12 3.5 3.5 0 0 1 12 8.5a3.5 3.5 0 0 1 3.5 3.5 3.5 3.5 0 0 1-3.5 3.5m7.43-2.53c.04-.32.07-.64.07-.97s-.03-.66-.07-1l2.11-1.63c.19-.15.24-.42.12-.64l-2-3.46c-.12-.22-.39-.31-.61-.22l-2.49 1c-.52-.39-1.06-.73-1.69-.98l-.37-2.65A.506.506 0 0 0 14 2h-4c-.25 0-.46.18-.5.42l-.37 2.65c-.63.25-1.17.59-1.69.98l-2.49-1c-.22-.09-.49 0-.61.22l-2 3.46c-.13.22-.07.49.12.64L4.57 11c-.04.34-.07.67-.07 1s.03.65.07.97l-2.11 1.66c-.19.15-.25.42-.12.64l2 3.46c.12.22.39.3.61.22l2.49-1.01c.52.4 1.06.74 1.69.99l.37 2.65c.04.24.25.42.5.42h4c.25 0 .46-.18.5-.42l.37-2.65c.63-.26 1.17-.59 1.69-.99l2.49 1.01c.22.08.49 0 .61-.22l2-3.46c.12-.22.07-.49-.12-.64l-2.11-1.66Z"/></svg>`;
const ICON_UP = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 15l5-5 5 5H7z"/></svg>`;
const ICON_DOWN = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 10l5 5 5-5H7z"/></svg>`;

const INSTANT_METRICS = [
  { key: "solar_production_kw", labelKey: "priorities.metric_solar_production_kw" },
  { key: "weighted_debit_kw", labelKey: "priorities.metric_weighted_debit_kw" },
  { key: "import_from_grid_kw", labelKey: "priorities.metric_import_from_grid_kw" },
  { key: "export_to_grid_kw", labelKey: "priorities.metric_export_to_grid_kw" },
  { key: "battery_charging_kw", labelKey: "priorities.metric_battery_charging_kw" },
  { key: "battery_discharging_kw", labelKey: "priorities.metric_battery_discharging_kw" },
];

function svgEl(tag, attrs = {}, text = "") {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    el.setAttribute(k, String(v));
  }
  if (text) {
    el.textContent = text;
  }
  return el;
}

function formatKw(value) {
  if (value === null || value === undefined || !Number.isFinite(Number(value))) {
    return "—";
  }
  return `${Number(value).toFixed(2)} kW`;
}

function formatTimeShort(epochSec) {
  const d = new Date(epochSec * 1000);
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

function formatDurationSeconds(totalSec, t) {
  const sec = Math.max(0, Math.round(totalSec));
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  if (h > 0) {
    return t("common.duration_hm", { h, m });
  }
  return t("common.duration_m", { m });
}

function getEffectiveHistory(panel) {
  const nowSec = Math.floor(Date.now() / 1000);
  const cached = panel._historyByEntry?.[panel._entry?.entry_id];
  if (!cached) {
    return {
      window_start: nowSec - WINDOW_SECONDS,
      window_end: nowSec,
      samples: [],
      intervals: {},
      coverage: [],
    };
  }
  const windowEnd = Math.max(cached.window_end || nowSec, nowSec);
  return {
    ...cached,
    window_start: windowEnd - WINDOW_SECONDS,
    window_end: windowEnd,
  };
}

function computeActiveOverrides(panel) {
  if (panel._overrideExpiryTimer) {
    clearTimeout(panel._overrideExpiryTimer);
    panel._overrideExpiryTimer = null;
  }
  const now = Date.now();
  let nextExpiryMs = Infinity;
  const activeOverrides = (panel._entry.device_overrides || []).filter((item) => {
    if (item.expires_at == null) {
      return true;
    }
    const expiresMs = new Date(item.expires_at).getTime();
    if (expiresMs > now) {
      if (expiresMs < nextExpiryMs) {
        nextExpiryMs = expiresMs;
      }
      return true;
    }
    return false;
  });
  if (Number.isFinite(nextExpiryMs)) {
    const delay = Math.max(0, nextExpiryMs - now) + 50;
    panel._overrideExpiryTimer = setTimeout(() => {
      panel._overrideExpiryTimer = null;
      if (panel._openOverrideId !== null) {
        updatePrioritiesLive(panel);
      } else {
        panel._render();
      }
    }, Math.min(delay, 2147483647));
  }
  return activeOverrides;
}

function renderNotices(panel, container) {
  const t = (key, params) => panel._t(key, params);
  container.replaceChildren();
  if (panel._entry.enabled === false) {
    container.append(
      panel._notice(
        t("status.automation_disabled"),
        "error",
      ),
    );
  }
  if (panel._entry.sensor_warnings?.length) {
    container.append(
      panel._notice(`⚠️ ${panel._entry.sensor_warnings.join(" | ")}`, "error"),
    );
  }
}

function createIconButton(svgHtml, label, onClick, disabled = false) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "icon-btn";
  btn.setAttribute("aria-label", label);
  btn.title = label;
  btn.innerHTML = svgHtml;
  btn.disabled = disabled;
  btn.addEventListener("click", onClick);
  return btn;
}

function buildPresetLabel(profile, rowWarnings, activeOverrides, enabledIds) {
  const label = document.createElement("div");
  label.className = "timeline-label";

  const dot = document.createElement("span");
  dot.className = "status-dot";
  const name = document.createElement("span");
  name.className = "preset-name";
  name.textContent = profile.profile_id;
  name.title = profile.profile_id;

  const activeOverride = activeOverrides.find((item) =>
    item.enabled
      ? item.profile_id === profile.profile_id
      : item.device_group_id === profile.device_group_id ||
        item.profile_id === profile.profile_id,
  );
  if (activeOverride) {
    const cls = activeOverride.enabled ? "is-enabled" : "is-override-off";
    dot.classList.add(cls);
    name.classList.add(cls);
  } else if (enabledIds.has(profile.profile_id)) {
    dot.classList.add("is-enabled");
    name.classList.add("is-enabled");
  }

  label.append(dot, name);
  if (rowWarnings.length > 0) {
    const warn = document.createElement("span");
    warn.className = "timeline-warn";
    warn.textContent = "⚠️";
    warn.title = rowWarnings.map((w) => w.message).join("\n");
    label.append(warn);
  }

  return label;
}

function buildTimelineBarContent(bar, profile, history, t) {
  bar.replaceChildren();
  const winStart = history.window_start;
  const winEnd = history.window_end;
  const span = Math.max(1, winEnd - winStart);

  const appendSegment = (start, end, className) => {
    const cs = Math.max(winStart, start);
    const ce = Math.min(winEnd, end);
    if (ce <= cs) return 0;
    const seg = document.createElement("span");
    seg.className = `timeline-seg ${className}`;
    seg.style.left = `${((cs - winStart) / span) * 100}%`;
    seg.style.width = `${((ce - cs) / span) * 100}%`;
    bar.append(seg);
    return ce - cs;
  };

  for (const cov of history.coverage || []) {
    const end = cov.end ?? winEnd;
    const cls =
      cov.status === "unhealthy"
        ? "timeline-coverage-unhealthy"
        : "timeline-coverage-ok";
    appendSegment(cov.start, end, cls);
  }

  let totalActiveSec = 0;
  for (const interval of history.intervals?.[profile.profile_id] || []) {
    const end = interval.end ?? winEnd;
    totalActiveSec += appendSegment(interval.start, end, "timeline-interval-on");
  }

  bar.title = t("priorities.active_tooltip", {
    duration: formatDurationSeconds(totalActiveSec, t),
  });
  return totalActiveSec;
}

function updateTimelineRow(
  rowContent,
  profile,
  history,
  rowWarnings,
  activeOverrides,
  enabledIds,
  t,
) {
  const nextLabel = buildPresetLabel(
    profile,
    rowWarnings,
    activeOverrides,
    enabledIds,
  );
  const existingLabel = rowContent.querySelector(".timeline-label");
  if (existingLabel) {
    existingLabel.replaceWith(nextLabel);
  } else {
    rowContent.prepend(nextLabel);
  }

  let bar = rowContent.querySelector(".timeline-bar");
  if (!bar) {
    bar = document.createElement("div");
    bar.className = "timeline-bar";
    rowContent.append(bar);
  }
  buildTimelineBarContent(bar, profile, history, t);
}

function renderTimeAxis(axisEl, windowStart, windowEnd, t) {
  axisEl.replaceChildren();
  const span = Math.max(1, windowEnd - windowStart);
  const steps = 6;
  for (let i = 0; i <= steps; i += 1) {
    const tick = document.createElement("span");
    const pct = (i / steps) * 100;
    tick.style.left = `${pct}%`;
    if (i === 0) {
      tick.className = "edge-start";
    } else if (i === steps) {
      tick.className = "edge-end";
    }
    tick.textContent =
      i === steps ? t("status.now") : formatTimeShort(windowStart + (span * i) / steps);
    axisEl.append(tick);
  }
}

const BATTERY_METRIC_KEYS = new Set([
  "battery_charging_kw",
  "battery_discharging_kw",
]);

function renderInstantValues(listEl, entry, t) {
  const values = entry.instant_values || {};
  const hasSolarConfigured = Boolean(
    entry.settings?.sensor_entities?.solar_production_power,
  );
  const hasBattery = Boolean(entry.settings?.algorithm?.battery_enabled);
  const visibleMetrics = hasBattery
    ? INSTANT_METRICS
    : INSTANT_METRICS.filter((metric) => !BATTERY_METRIC_KEYS.has(metric.key));

  const keysMatch =
    listEl.children.length === visibleMetrics.length &&
    visibleMetrics.every(
      (metric, idx) => listEl.children[idx].dataset.metricKey === metric.key,
    );
  if (!keysMatch) {
    listEl.replaceChildren();
    for (const metric of visibleMetrics) {
      const row = document.createElement("div");
      row.className = "instant-value-row";
      row.dataset.metricKey = metric.key;
      const dt = document.createElement("dt");
      dt.textContent = t(metric.labelKey);
      const dd = document.createElement("dd");
      row.append(dt, dd);
      listEl.append(row);
    }
  }

  visibleMetrics.forEach((metric, idx) => {
    const row = listEl.children[idx];
    const dt = row.querySelector("dt");
    dt.textContent = t(metric.labelKey);
    const dd = row.querySelector("dd");
    const raw = values[metric.key];
    dd.textContent = formatKw(raw);
    if (metric.key === "solar_production_kw" && !hasSolarConfigured) {
      dd.title = t("status.not_configured");
    } else if (raw === null || raw === undefined) {
      dd.title = t("status.unavailable");
    } else {
      dd.removeAttribute("title");
    }
  });
}

function buildSegmentedPath(points, xOf, yOf) {
  let d = "";
  let prevT = null;
  for (const pt of points) {
    if (pt.v === null || pt.v === undefined || !Number.isFinite(pt.v)) {
      prevT = null;
      continue;
    }
    const x = xOf(pt.t).toFixed(1);
    const y = yOf(pt.v).toFixed(1);
    if (prevT === null || pt.t - prevT > GAP_BREAK_SECONDS) {
      d += `M${x},${y}`;
    } else {
      d += `L${x},${y}`;
    }
    prevT = pt.t;
  }
  return d;
}

function buildSegmentedAreaPaths(points, xOf, yOf, yZero, predicate) {
  // Split into contiguous non-null segments within GAP_BREAK_SECONDS
  const segments = [];
  let current = [];
  let prevT = null;
  for (const pt of points) {
    if (pt.v === null || pt.v === undefined || !Number.isFinite(pt.v)) {
      if (current.length) segments.push(current);
      current = [];
      prevT = null;
      continue;
    }
    if (prevT !== null && pt.t - prevT > GAP_BREAK_SECONDS) {
      if (current.length) segments.push(current);
      current = [];
    }
    current.push(pt);
    prevT = pt.t;
  }
  if (current.length) segments.push(current);

  const areaPaths = [];
  const linePaths = [];
  for (const seg of segments) {
    if (seg.length === 0) continue;
    let hasMatch = false;
    let lineD = "";
    let areaD = "";
    for (let idx = 0; idx < seg.length; idx += 1) {
      const pt = seg[idx];
      const v = predicate(pt.v) ? pt.v : 0;
      if (predicate(pt.v)) hasMatch = true;
      const x = xOf(pt.t).toFixed(1);
      const y = yOf(v).toFixed(1);
      if (idx === 0) {
        lineD += `M${x},${y}`;
        areaD += `M${x},${yZero.toFixed(1)}L${x},${y}`;
      } else {
        lineD += `L${x},${y}`;
        areaD += `L${x},${y}`;
      }
    }
    if (hasMatch) {
      const lastX = xOf(seg[seg.length - 1].t).toFixed(1);
      areaD += `L${lastX},${yZero.toFixed(1)}Z`;
      areaPaths.push(areaD);
      linePaths.push(lineD);
    }
  }
  return { areaPaths, linePaths };
}

function appendChartFrame(svg, plot, winStart, winEnd, minKw, maxKw, t) {
  const span = Math.max(1, winEnd - winStart);
  const rangeKw = Math.max(0.001, maxKw - minKw);
  const xOf = (t) => plot.left + ((plot.right - plot.left) * (t - winStart)) / span;
  const yOf = (v) => plot.bottom - ((plot.bottom - plot.top) * (v - minKw)) / rangeKw;

  for (let step = 0; step <= 4; step += 1) {
    const y = plot.bottom - ((plot.bottom - plot.top) * step) / 4;
    const kw = minKw + (rangeKw * step) / 4;
    svg.append(
      svgEl("line", {
        x1: plot.left,
        x2: plot.right,
        y1: y,
        y2: y,
        stroke: "var(--divider-color)",
        "stroke-width": 1,
      }),
      svgEl(
        "text",
        {
          x: plot.left - 8,
          y: y + 4,
          fill: "var(--secondary-text-color)",
          "font-size": 11,
          "text-anchor": "end",
        },
        kw.toFixed(1),
      ),
    );
  }

  if (minKw <= 0 && maxKw >= 0) {
    const yZero = yOf(0);
    svg.append(
      svgEl("line", {
        x1: plot.left,
        x2: plot.right,
        y1: yZero,
        y2: yZero,
        stroke: "var(--secondary-text-color)",
        "stroke-width": 1.5,
        "stroke-opacity": 0.65,
      }),
    );
  }

  const xTicks = 6;
  for (let i = 0; i <= xTicks; i += 1) {
    const tVal = winStart + (span * i) / xTicks;
    const x = xOf(tVal);
    svg.append(
      svgEl(
        "text",
        {
          x,
          y: plot.bottom + 18,
          fill: "var(--secondary-text-color)",
          "font-size": 11,
          "text-anchor": i === 0 ? "start" : i === xTicks ? "end" : "middle",
        },
        i === xTicks ? t("status.now") : formatTimeShort(tVal),
      ),
    );
  }

  return { xOf, yOf };
}

function createChartCard(title, legendItems) {
  const card = document.createElement("section");
  card.className = "card history-chart-card";
  const header = document.createElement("div");
  header.className = "history-chart-header";
  const h3 = document.createElement("h3");
  h3.textContent = title;
  const legend = document.createElement("div");
  legend.className = "history-chart-legend";
  for (const item of legendItems) {
    const span = document.createElement("span");
    const swatch = document.createElement("i");
    swatch.style.background = item.color;
    span.append(swatch, document.createTextNode(item.label));
    legend.append(span);
  }
  header.append(h3, legend);
  card.append(header);
  return card;
}

function renderProducedDebitChart(history, hasSolarConfigured, t) {
  const samples = (history.samples || []).filter(
    (s) => s.t >= history.window_start && s.t <= history.window_end,
  );
  // Keep anchor sample if present before window_start
  const allSamples = history.samples || [];
  const hasSolarData = allSamples.some((s) => s.p !== null && s.p !== undefined);

  const legendItems = [];
  if (hasSolarData) {
    legendItems.push({ label: t("priorities.chart_produced"), color: "var(--primary-color, #03a9f4)" });
  } else if (!hasSolarConfigured) {
    legendItems.push({ label: t("priorities.chart_produced_unconfigured"), color: "transparent" });
  }
  legendItems.push({ label: t("priorities.chart_debit"), color: "var(--warning-color, #ff9800)" });

  const card = createChartCard(t("priorities.chart_prod_debit_title"), legendItems);
  const svg = svgEl("svg", {
    class: "history-chart-svg",
    viewBox: "0 0 1100 180",
    role: "img",
    "aria-label": t("priorities.chart_prod_debit_aria"),
  });
  const plot = { left: 52, right: 1084, top: 14, bottom: 148 };

  const vals = [];
  for (const s of allSamples) {
    if (hasSolarData && s.p !== null && s.p !== undefined) vals.push(s.p);
    if (s.d !== null && s.d !== undefined) vals.push(s.d);
  }
  const minKw = vals.length ? Math.min(0, ...vals) : 0;
  const maxKw = vals.length ? Math.max(1, ...vals) : 1;
  const { xOf, yOf } = appendChartFrame(
    svg,
    plot,
    history.window_start,
    history.window_end,
    minKw,
    maxKw,
    t,
  );

  if (vals.length) {
    const clipId = "hems-clip-prod-debit";
    const defs = svgEl("defs");
    const clip = svgEl("clipPath", { id: clipId });
    clip.append(
      svgEl("rect", {
        x: plot.left,
        y: plot.top,
        width: plot.right - plot.left,
        height: plot.bottom - plot.top,
      }),
    );
    defs.append(clip);
    svg.append(defs);

    const group = svgEl("g", { "clip-path": `url(#${clipId})` });
    if (hasSolarData) {
      const pPath = buildSegmentedPath(
        allSamples.map((s) => ({ t: s.t, v: s.p })),
        xOf,
        yOf,
      );
      if (pPath) {
        group.append(
          svgEl("path", {
            d: pPath,
            fill: "none",
            stroke: "var(--primary-color, #03a9f4)",
            "stroke-width": 2,
            "vector-effect": "non-scaling-stroke",
          }),
        );
      }
    }
    const dPath = buildSegmentedPath(
      allSamples.map((s) => ({ t: s.t, v: s.d })),
      xOf,
      yOf,
    );
    if (dPath) {
      group.append(
        svgEl("path", {
          d: dPath,
          fill: "none",
          stroke: "var(--warning-color, #ff9800)",
          "stroke-width": 2,
          "vector-effect": "non-scaling-stroke",
        }),
      );
    }
    svg.append(group);
  }

  card.append(svg);
  if (!samples.length && !vals.length) {
    const empty = document.createElement("p");
    empty.className = "muted history-chart-empty";
    empty.textContent = t("status.no_data");
    card.append(empty);
  }
  return card;
}

function renderBipolarChart({
  title,
  ariaLabel,
  clipId,
  history,
  points,
  posLabel,
  posColor,
  negLabel,
  negColor,
  t,
}) {
  const card = createChartCard(title, [
    { label: posLabel, color: posColor },
    { label: negLabel, color: negColor },
  ]);
  const svg = svgEl("svg", {
    class: "history-chart-svg",
    viewBox: "0 0 1100 180",
    role: "img",
    "aria-label": ariaLabel,
  });
  const plot = { left: 52, right: 1084, top: 14, bottom: 148 };

  const vals = points
    .map((p) => p.v)
    .filter((v) => v !== null && v !== undefined && Number.isFinite(v));
  const minKw = vals.length ? Math.min(-1, ...vals) : -1;
  const maxKw = vals.length ? Math.max(1, ...vals) : 1;
  const { xOf, yOf } = appendChartFrame(
    svg,
    plot,
    history.window_start,
    history.window_end,
    minKw,
    maxKw,
    t,
  );

  if (vals.length) {
    const yZero = yOf(0);
    const defs = svgEl("defs");
    const clip = svgEl("clipPath", { id: clipId });
    clip.append(
      svgEl("rect", {
        x: plot.left,
        y: plot.top,
        width: plot.right - plot.left,
        height: plot.bottom - plot.top,
      }),
    );
    defs.append(clip);
    svg.append(defs);

    const group = svgEl("g", { "clip-path": `url(#${clipId})` });
    const pos = buildSegmentedAreaPaths(points, xOf, yOf, yZero, (v) => v > 0);
    for (const d of pos.areaPaths) {
      group.append(svgEl("path", { d, fill: posColor, "fill-opacity": 0.22 }));
    }
    for (const d of pos.linePaths) {
      group.append(
        svgEl("path", {
          d,
          fill: "none",
          stroke: posColor,
          "stroke-width": 2,
          "vector-effect": "non-scaling-stroke",
        }),
      );
    }

    const neg = buildSegmentedAreaPaths(points, xOf, yOf, yZero, (v) => v < 0);
    for (const d of neg.areaPaths) {
      group.append(svgEl("path", { d, fill: negColor, "fill-opacity": 0.22 }));
    }
    for (const d of neg.linePaths) {
      group.append(
        svgEl("path", {
          d,
          fill: "none",
          stroke: negColor,
          "stroke-width": 2,
          "vector-effect": "non-scaling-stroke",
        }),
      );
    }
    svg.append(group);
  }

  card.append(svg);
  if (!vals.length) {
    const empty = document.createElement("p");
    empty.className = "muted history-chart-empty";
    empty.textContent = t("status.no_data");
    card.append(empty);
  }
  return card;
}

export function renderHistoryCharts(container, history, entry, t = (k) => k) {
  container.replaceChildren();
  const hasSolarConfigured = Boolean(
    entry?.settings?.sensor_entities?.solar_production_power,
  );
  const allSamples = history.samples || [];

  const gridPoints = allSamples.map((s) => {
    const e = s.e;
    const i = s.i;
    if ((e === null || e === undefined) && (i === null || i === undefined)) {
      return { t: s.t, v: null };
    }
    return { t: s.t, v: (e ?? 0) - (i ?? 0) };
  });

  const batteryPoints = allSamples.map((s) => {
    const c = s.c;
    const x = s.x;
    if ((c === null || c === undefined) && (x === null || x === undefined)) {
      return { t: s.t, v: null };
    }
    return { t: s.t, v: (c ?? 0) - (x ?? 0) };
  });

  const hasBattery = Boolean(entry?.settings?.algorithm?.battery_enabled);
  const charts = [
    renderProducedDebitChart(history, hasSolarConfigured, t),
    renderBipolarChart({
      title: t("priorities.chart_net_grid_title"),
      ariaLabel: t("priorities.chart_net_grid_aria"),
      clipId: "hems-clip-net-grid",
      history,
      points: gridPoints,
      posLabel: t("priorities.chart_export_pos"),
      posColor: "var(--success-color, #4caf50)",
      negLabel: t("priorities.chart_import_neg"),
      negColor: "var(--error-color, #f44336)",
      t,
    }),
  ];
  if (hasBattery) {
    charts.push(
      renderBipolarChart({
        title: t("priorities.chart_net_battery_title"),
        ariaLabel: t("priorities.chart_net_battery_aria"),
        clipId: "hems-clip-net-battery",
        history,
        points: batteryPoints,
        posLabel: t("priorities.chart_charging_pos"),
        posColor: "var(--info-color, #2196f3)",
        negLabel: t("priorities.chart_discharging_neg"),
        negColor: "var(--warning-color, #ff9800)",
        t,
      }),
    );
  }
  container.append(...charts);
}

function getRowWarnings(entry, profile) {
  return (entry.entity_warnings || []).filter(
    (w) =>
      w.profile_id === profile.profile_id ||
      (w.group_id === profile.device_group_id &&
        (!w.preset_name ||
          w.preset_name === "off" ||
          w.preset_name === profile.preset_name)),
  );
}

export function updatePrioritiesLive(panel) {
  const t = (key, params) => panel._t(key, params);
  const root = panel.shadowRoot;
  const noticesEl = root.querySelector("#priorities-notices");
  if (!noticesEl) {
    panel._render();
    return;
  }

  renderNotices(panel, noticesEl);

  const switchInput = root.querySelector("#main-automation-switch");
  if (switchInput) {
    switchInput.checked = panel._entry.enabled !== false;
    switchInput.disabled = panel._loading || !panel._isAdmin;
  }
  const timeEl = root.querySelector("#priorities-last-updated");
  if (timeEl) {
    const lastUpdated = panel._entry.last_updated
      ? new Date(panel._entry.last_updated).toLocaleString()
      : t("status.never");
    timeEl.textContent = t("status.last_updated", { time: lastUpdated });
  }

  const instantList = root.querySelector("#instant-values-list");
  if (instantList) {
    renderInstantValues(instantList, panel._entry, t);
  }

  const history = getEffectiveHistory(panel);
  const activeOverrides = computeActiveOverrides(panel);
  const enabledIds = new Set(panel._entry.enabled_profile_ids || []);
  const profilesById = new Map(
    (panel._entry.devices || []).map((p) => [p.profile_id, p]),
  );

  root.querySelectorAll(".timeline-row-content[data-profile-id]").forEach((rowContent) => {
    const pid = rowContent.dataset.profileId;
    const profile = profilesById.get(pid);
    if (!profile) return;
    updateTimelineRow(
      rowContent,
      profile,
      history,
      getRowWarnings(panel._entry, profile),
      activeOverrides,
      enabledIds,
      t,
    );
  });

  const axisEl = root.querySelector("#timeline-axis");
  if (axisEl) {
    renderTimeAxis(axisEl, history.window_start, history.window_end, t);
  }

  const chartsEl = root.querySelector("#priorities-charts");
  if (chartsEl) {
    renderHistoryCharts(chartsEl, history, panel._entry, t);
  }
}

export function renderPriorities(panel, content) {
  const t = (key, params) => panel._t(key, params);
  const noticesEl = document.createElement("div");
  noticesEl.id = "priorities-notices";
  renderNotices(panel, noticesEl);
  content.append(noticesEl);

  // Compact top status bar
  const statusBar = document.createElement("section");
  statusBar.className = "card priorities-status-bar";
  const switchLabel = document.createElement("label");
  switchLabel.className = "check";
  const switchInput = document.createElement("input");
  switchInput.type = "checkbox";
  switchInput.id = "main-automation-switch";
  switchInput.checked = panel._entry.enabled !== false;
  switchInput.disabled = panel._loading || !panel._isAdmin;
  switchInput.addEventListener("change", () => {
    panel._saveSettings({
      ...panel._entry.settings,
      enabled: switchInput.checked,
    });
  });
  switchLabel.append(switchInput, document.createTextNode(t("status.automation_enabled")));
  const lastUpdated = panel._entry.last_updated
    ? new Date(panel._entry.last_updated).toLocaleString()
    : t("status.never");
  const timeEl = document.createElement("p");
  timeEl.id = "priorities-last-updated";
  timeEl.className = "muted";
  timeEl.textContent = t("status.last_updated", { time: lastUpdated });
  statusBar.append(switchLabel, timeEl);
  content.append(statusBar);

  // Top 2-column grid
  const topGrid = document.createElement("div");
  topGrid.className = "priorities-top-grid";

  const history = getEffectiveHistory(panel);
  const activeOverrides = computeActiveOverrides(panel);
  const enabledIds = new Set(panel._entry.enabled_profile_ids || []);

  // Left: compact priority table + timeline bars
  const tableCard = document.createElement("section");
  tableCard.className = "card priorities-table-card";
  const table = document.createElement("table");
  table.className = "priorities-table";
  table.innerHTML = `
    <thead><tr>
      <th class="col-timeline">${t("priorities.col_timeline")}</th>
      <th class="col-actions">${t("priorities.col_actions")}</th>
    </tr></thead>`;
  const body = document.createElement("tbody");

  const availablePresets = [];
  const presetMeta = new Map();
  for (const group of panel._entry.variable_groups || []) {
    const groupId = group.deviceId || group.id;
    if (!groupId) continue;
    for (const preset of (group.presets || []).slice(1)) {
      if (preset.name === undefined || preset.name === null) continue;
      const presetId = `${groupId}_${preset.name}`;
      if (!availablePresets.includes(presetId)) {
        availablePresets.push(presetId);
        presetMeta.set(presetId, { group_id: groupId, preset_name: String(preset.name) });
      }
    }
  }

  const devices = panel._entry.devices || [];
  if (devices.length === 0) {
    const emptyRow = document.createElement("tr");
    const emptyCell = document.createElement("td");
    emptyCell.colSpan = 2;
    emptyCell.className = "muted";
    emptyCell.textContent =
      availablePresets.length === 0
        ? t("priorities.empty_no_devices")
        : t("priorities.empty_no_presets");
    emptyRow.append(emptyCell);
    body.append(emptyRow);
  }

  devices.forEach((profile, index) => {
    const row = document.createElement("tr");

    const timelineCell = document.createElement("td");
    timelineCell.className = "col-timeline";
    const rowContent = document.createElement("div");
    rowContent.className = "timeline-row-content";
    rowContent.dataset.profileId = profile.profile_id;
    updateTimelineRow(
      rowContent,
      profile,
      history,
      getRowWarnings(panel._entry, profile),
      activeOverrides,
      enabledIds,
      t,
    );
    timelineCell.append(rowContent);
    row.append(timelineCell);

    const actionsCell = document.createElement("td");
    actionsCell.className = "col-actions";
    const group = document.createElement("div");
    group.className = "actions";
    const isOverrideOpen = panel._openOverrideId === profile.profile_id;
    const overrideBtn = createIconButton(
      ICON_GEAR,
      t("priorities.edit_aria", { id: profile.profile_id }),
      () => {
        panel._openOverrideId = isOverrideOpen ? null : profile.profile_id;
        panel._render();
      },
      panel._loading,
    );
    if (isOverrideOpen) {
      overrideBtn.classList.add("active");
    }
    group.append(overrideBtn);
    if (panel._isAdmin) {
      group.append(
        createIconButton(
          ICON_UP,
          t("priorities.move_up_aria", { id: profile.profile_id }),
          () => panel._move(index, -1),
          panel._loading || index === 0,
        ),
        createIconButton(
          ICON_DOWN,
          t("priorities.move_down_aria", { id: profile.profile_id }),
          () => panel._move(index, 1),
          panel._loading || index === devices.length - 1,
        ),
      );
    }
    actionsCell.append(group);
    row.append(actionsCell);
    body.append(row);

    if (isOverrideOpen) {
      const subRow = document.createElement("tr");
      const subCell = document.createElement("td");
      subCell.colSpan = 2;
      const menu = document.createElement("div");
      menu.className = "override-submenu";

      const durationSelect = document.createElement("select");
      durationSelect.setAttribute(
        "aria-label",
        t("priorities.override_duration_aria", { id: profile.profile_id }),
      );
      const options = [
        { value: "1", label: t("common.min_short", { count: 1 }) },
        { value: "5", label: t("common.min_short", { count: 5 }) },
        { value: "10", label: t("common.min_short", { count: 10 }) },
        { value: "20", label: t("common.min_short", { count: 20 }) },
        { value: "30", label: t("common.min_short", { count: 30 }) },
        { value: "40", label: t("common.min_short", { count: 40 }) },
        { value: "50", label: t("common.min_short", { count: 50 }) },
      ];
      for (let h = 1; h <= 24; h += 1) {
        options.push({ value: String(h * 60), label: t("common.hour_short", { count: h }) });
      }
      options.push({ value: "infinite", label: t("common.infinite") });
      for (const optDef of options) {
        const opt = document.createElement("option");
        opt.value = optDef.value;
        opt.textContent = optDef.label;
        durationSelect.append(opt);
      }
      durationSelect.value =
        panel._overrideDurations[profile.profile_id] ??
        String(DEFAULT_OVERRIDE_DURATION_HOURS * 60);
      durationSelect.disabled = panel._loading;
      durationSelect.addEventListener("change", () => {
        panel._overrideDurations[profile.profile_id] = durationSelect.value;
      });

      const applyOverride = (enable) => {
        const val = durationSelect.value;
        panel._overrideDurations[profile.profile_id] = val;
        panel._openOverrideId = null;
        const hours = val === "infinite" ? null : Number(val) / 60;
        panel._setDeviceOverride(profile, enable, hours);
      };

      const onBtn = panel._button(t("common.on"), () => applyOverride(true), panel._loading);
      const offBtn = panel._button(t("common.off"), () => applyOverride(false), panel._loading);
      menu.append(durationSelect, onBtn, offBtn);
      if (panel._isAdmin) {
        const removeBtn = panel._button(
          t("common.remove"),
          () => {
            panel._openOverrideId = null;
            const nextDevices = devices.filter((_, i) => i !== index);
            panel._saveDevices(
              nextDevices,
              t("priorities.removed_success", { id: profile.profile_id }),
            );
          },
          panel._loading,
        );
        removeBtn.style.marginLeft = "auto";
        menu.append(removeBtn);
      }
      subCell.append(menu);
      subRow.append(subCell);
      body.append(subRow);
    }
  });

  // Shared time axis row aligned with timeline column
  const axisRow = document.createElement("tr");
  const axisCell = document.createElement("td");
  axisCell.className = "timeline-axis-cell";
  const axisEl = document.createElement("div");
  axisEl.id = "timeline-axis";
  axisEl.className = "timeline-axis";
  renderTimeAxis(axisEl, history.window_start, history.window_end, t);
  axisCell.append(axisEl);
  const axisSpacer = document.createElement("td");
  axisSpacer.className = "timeline-axis-cell";
  axisRow.append(axisCell, axisSpacer);
  body.append(axisRow);

  table.append(body);
  tableCard.append(table);

  // Add preset bar (admin only)
  if (panel._isAdmin) {
    const usedIds = new Set(devices.map((d) => d.profile_id));
    const addablePresets = availablePresets.filter((id) => !usedIds.has(id));
    const addBar = document.createElement("div");
    addBar.className = "actions priorities-add-bar";
    const addSelect = document.createElement("select");
    addSelect.setAttribute("aria-label", t("priorities.add_preset_aria"));
    for (const optionId of addablePresets) {
      const opt = document.createElement("option");
      opt.value = optionId;
      opt.textContent = optionId;
      addSelect.append(opt);
    }
    addSelect.disabled = panel._loading || addablePresets.length === 0;
    const addBtn = panel._button(
      t("priorities.add_preset"),
      () => {
        const presetId = addSelect.value;
        if (!presetId) return;
        const meta = presetMeta.get(presetId) || {};
        const nextDevices = [
          ...devices,
          {
            profile_id: presetId,
            device_group_id: meta.group_id || presetId,
            preset_name: meta.preset_name || "",
          },
        ];
        panel._saveDevices(nextDevices, t("priorities.added_success", { id: presetId }));
      },
      panel._loading || addablePresets.length === 0,
    );
    addBtn.classList.add("primary");
    addBar.append(addSelect, addBtn);
    if (addablePresets.length === 0) {
      const hint = document.createElement("span");
      hint.className = "muted";
      hint.textContent =
        availablePresets.length === 0
          ? t("priorities.hint_add_device_first")
          : t("priorities.hint_all_presets_added");
      addBar.append(hint);
    }
    tableCard.append(addBar);
  }

  // Right: single-column instant values
  const instantCard = document.createElement("section");
  instantCard.className = "card instant-values-card";
  const instantHeading = document.createElement("h2");
  instantHeading.textContent = t("priorities.instant_values");
  const instantList = document.createElement("dl");
  instantList.id = "instant-values-list";
  instantList.className = "instant-values-list";
  renderInstantValues(instantList, panel._entry, t);
  instantCard.append(instantHeading, instantList);

  topGrid.append(tableCard, instantCard);
  content.append(topGrid);

  // Bottom full-width charts section
  const chartsSection = document.createElement("div");
  chartsSection.id = "priorities-charts";
  chartsSection.className = "priorities-charts-section";
  renderHistoryCharts(chartsSection, history, panel._entry, t);
  content.append(chartsSection);
}
