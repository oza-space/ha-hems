import {
  DAY_SIMULATION_STEP_MS,
  DOMAIN,
} from "./constants.js";

export function renderDryRun(panel, content) {
  const t = (key, params) => panel._t(key, params);
  const entryChanged = panel._dryRunEntryId !== panel._entry.entry_id;
  const configSignature = JSON.stringify({
    devices: panel._entry.devices,
    settings: panel._entry.settings,
  });
  const configChanged = panel._dryRunConfigSignature !== configSignature;
  if (entryChanged) {
    panel._dryRunInputs = initialDryRunInputs(panel);
    panel._dryRunEntryId = panel._entry.entry_id;
  }
  if (entryChanged || configChanged) {
    panel._dryRunConfigSignature = configSignature;
    if (!entryChanged && panel._dryRunInputs) {
      const batteryEnabled = Boolean(
        panel._entry.settings?.algorithm?.battery_enabled,
      );
      if (batteryEnabled) {
        if (!Number.isFinite(panel._dryRunInputs.battery_soc_percent)) {
          panel._dryRunInputs.battery_soc_percent = readBatterySocPercent(panel);
        }
      } else {
        panel._dryRunInputs.battery_soc_percent = null;
      }
    }
    panel._daySimulationResult = null;
    panel._daySimulationError = "";
    panel._daySimulationIndex = 0;
    stopDaySimulationPlayback(panel);
  }

  const section = document.createElement("section");
  section.className = "card";
  const dayHelp = document.createElement("p");
  dayHelp.className = "muted";
  dayHelp.textContent = t("sim.help");
  section.append(dayHelp);

  const layout = document.createElement("div");
  layout.className = "simulation-layout";
  const devicesColumn = document.createElement("div");
  devicesColumn.id = "dry-run-devices";
  devicesColumn.className = "simulation-devices-column";
  const controlsColumn = document.createElement("div");
  controlsColumn.className = "simulation-controls-column";
  layout.append(devicesColumn, controlsColumn);
  section.append(layout);

  const dayControls = document.createElement("div");
  dayControls.className = "day-generation-controls";
  const weatherLabel = document.createElement("label");
  weatherLabel.textContent = t("sim.weather_profile");
  const weatherSelect = document.createElement("select");
  weatherSelect.name = "weather_profile";
  for (const [value, labelKey] of [
    ["clear", "sim.weather_clear"],
    ["slightly_cloudy", "sim.weather_slightly_cloudy"],
    ["cloudy", "sim.weather_cloudy"],
    ["partly_cloudy", "sim.weather_partly_cloudy"],
  ]) {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = t(labelKey);
    weatherSelect.append(option);
  }
  weatherLabel.append(weatherSelect);
  const dayButton = document.createElement("button");
  dayButton.type = "button";
  dayButton.id = "day-simulation-run";
  dayButton.className = "primary";
  dayButton.textContent = panel._daySimulationPending
    ? t("sim.simulating")
    : t("sim.simulate_day");
  dayButton.disabled = panel._daySimulationPending;
  dayButton.addEventListener("click", () => {
    runDaySimulation(panel, weatherSelect.value);
  });
  dayControls.append(weatherLabel, dayButton);
  controlsColumn.append(dayControls);

  const dayResults = document.createElement("div");
  dayResults.id = "day-simulation-results";
  dayResults.className = "day-simulation";
  controlsColumn.append(dayResults);

  const timeControls = document.createElement("div");
  timeControls.className = "test-time-controls";
  const timeLabel = document.createElement("label");
  timeLabel.className = "range-control";
  const timeHeading = document.createElement("span");
  timeHeading.className = "range-heading";
  const timeTitle = document.createElement("span");
  timeTitle.textContent = t("sim.replay_cursor");
  const timeValue = document.createElement("strong");
  timeValue.id = "day-simulation-time-value";
  timeValue.textContent = formatDryRunTime(
    panel._dryRunInputs.test_time_hours,
  );
  timeHeading.append(timeTitle, timeValue);
  const timeInput = document.createElement("input");
  timeInput.type = "range";
  timeInput.name = "test_time_hours";
  timeInput.min = "0";
  timeInput.max = "24";
  timeInput.step = "0.0166667";
  timeInput.value = String(panel._dryRunInputs.test_time_hours);
  timeInput.disabled = (panel._daySimulationResult?.samples?.length ?? 0) < 2;
  timeInput.setAttribute("aria-label", t("sim.replay_cursor_aria"));
  timeInput.addEventListener("input", () => {
    stopDaySimulationPlayback(panel);
    panel._dryRunInputs.test_time_hours = Number(timeInput.value);
    timeValue.textContent = formatDryRunTime(
      panel._dryRunInputs.test_time_hours,
    );
    const sampleIndex = findDaySimulationSampleIndex(
      panel,
      panel._dryRunInputs.test_time_hours,
    );
    if (sampleIndex >= 0) {
      panel._daySimulationIndex = sampleIndex;
    }
    updateDaySimulationSample(panel);
  });
  timeLabel.append(timeHeading, timeInput);
  const playButton = document.createElement("button");
  playButton.type = "button";
  playButton.id = "day-simulation-play-toggle";
  playButton.textContent = t("sim.play");
  playButton.addEventListener("click", () => {
    if (panel._daySimulationPlaying) {
      stopDaySimulationPlayback(panel);
      updateDaySimulationSample(panel);
    } else {
      startDaySimulationPlayback(panel);
    }
  });
  timeControls.append(timeLabel, playButton);
  controlsColumn.append(timeControls);

  const results = document.createElement("div");
  results.id = "dry-run-results";
  results.className = "simulation-results";
  results.setAttribute("aria-live", "polite");
  controlsColumn.append(results);
  content.append(section);

  renderDaySimulationResults(panel);
}

function readBatterySocPercent(panel) {
  const settings = panel._entry.settings;
  const states = panel._hass.states || {};
  const socState = states[settings.sensor_entities.state_of_charge];
  const socValue = Number(socState?.state);
  const socUnit = typeof socState?.attributes?.unit_of_measurement === "string"
    ? socState.attributes.unit_of_measurement.trim()
    : "";
  const socScale = socUnit === "%" ? 1 : (socValue > 0 && socValue <= 1 ? 100 : 1);
  return Number.isFinite(socValue)
    ? Math.min(100, Math.max(0, socValue * socScale))
    : 50;
}

export function initialDryRunInputs(panel) {
  const now = new Date();
  const settings = panel._entry.settings;
  const batteryEnabled = Boolean(settings.algorithm?.battery_enabled);
  const soc = batteryEnabled ? readBatterySocPercent(panel) : null;
  return {
    extra_load_kw: 0,
    battery_soc_percent: soc,
    test_date: `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`,
    test_time_hours: 0,
  };
}

export function formatDryRunTime(hours) {
  if (hours === 24) {
    return "24:00";
  }
  const minutes = Math.round(hours * 60);
  return `${String(Math.floor(minutes / 60)).padStart(2, "0")}:${String(minutes % 60).padStart(2, "0")}`;
}

export function renderSimulationSampleTable(panel, enabledProfileIds = []) {
  const t = (key, params) => panel._t(key, params);
  const devicesContainer = panel.shadowRoot.querySelector("#dry-run-devices");
  if (!devicesContainer) {
    return;
  }
  let table = devicesContainer.querySelector(".simulation-table");
  if (!table) {
    const heading = document.createElement("h2");
    heading.textContent = t("sim.device_preview");
    devicesContainer.append(heading);
    const tableWrap = document.createElement("div");
    tableWrap.className = "table-wrap";
    table = document.createElement("table");
    table.className = "simulation-table";
    table.innerHTML = `
      <thead><tr>
        <th>${t("sim.col_priority")}</th><th>${t("sim.col_profile")}</th><th>${t("sim.col_group")}</th>
        <th>${t("sim.col_power")}</th>
      </tr></thead>`;
    table.append(document.createElement("tbody"));
    tableWrap.append(table);
    devicesContainer.append(tableWrap);
  }
  const body = table.tBodies[0];
  const profiles = panel._entry.devices;
  const rowsMatch = profiles.length === 0
    ? body.rows.length === 1 && body.rows[0].dataset.empty === "true"
    : profiles.length === body.rows.length &&
      profiles.every(
        (profile, index) =>
          body.rows[index].dataset.profileId === profile.profile_id,
      );
  if (!rowsMatch) {
    body.replaceChildren();
    if (profiles.length === 0) {
      const row = body.insertRow();
      row.dataset.empty = "true";
      const cell = row.insertCell();
      cell.colSpan = 4;
      cell.textContent = t("sim.empty_profiles");
    } else {
      profiles.forEach((profile) => {
        const row = body.insertRow();
        row.dataset.profileId = profile.profile_id;
        for (let index = 0; index < 4; index += 1) {
          row.insertCell();
        }
      });
    }
  }
  const presetMetaMap = new Map();
  for (const group of panel._entry.variable_groups || []) {
    const groupId = group.deviceId || group.id;
    if (!groupId) continue;
    for (const preset of group.presets || []) {
      if (preset.name === undefined || preset.name === null) continue;
      presetMetaMap.set(`${groupId}_${preset.name}`, {
        groupId,
        maxPowerKw: preset.max_power_kw,
      });
    }
  }
  const enabled = new Set(enabledProfileIds);
  profiles.forEach((profile, index) => {
    const row = body.rows[index];
    const isEnabled = enabled.has(profile.profile_id);
    row.className = isEnabled ? "simulated-enabled-row" : "";
    const presetMeta = presetMetaMap.get(profile.profile_id);
    const groupLabel =
      profile.device_group_id && profile.device_group_id !== profile.profile_id
        ? profile.device_group_id
        : presetMeta?.groupId || profile.device_group_id;
    const powerKw =
      presetMeta?.maxPowerKw !== undefined && presetMeta?.maxPowerKw !== null
        ? presetMeta.maxPowerKw
        : 0;
    const cells = [
      String(index + 1),
      profile.profile_id,
      groupLabel,
      `${powerKw} kW`,
    ];
    cells.forEach((text, cellIndex) => {
      row.cells[cellIndex].textContent = text;
    });
  });
}

export async function runDaySimulation(panel, weatherProfile) {
  const t = (key, params) => panel._t(key, params);
  stopDaySimulationPlayback(panel);
  panel._daySimulationError = "";
  panel._daySimulationPending = true;
  panel._daySimulationIndex = 0;
  renderDaySimulationResults(panel);
  const button = panel.shadowRoot.querySelector("#day-simulation-run");
  if (button) {
    button.disabled = true;
    button.textContent = t("sim.simulating");
  }
  try {
    const batteryEnabled = Boolean(
      panel._entry.settings?.algorithm?.battery_enabled,
    );
    let batterySocPercent = null;
    if (batteryEnabled) {
      batterySocPercent =
        typeof panel._dryRunInputs.battery_soc_percent === "number" &&
        Number.isFinite(panel._dryRunInputs.battery_soc_percent)
          ? panel._dryRunInputs.battery_soc_percent
          : readBatterySocPercent(panel);
      panel._dryRunInputs.battery_soc_percent = batterySocPercent;
    }
    panel._daySimulationResult = await panel._hass.callWS({
      type: `${DOMAIN}/simulate_day`,
      entry_id: panel._entry.entry_id,
      test_date: panel._dryRunInputs.test_date,
      weather_profile: weatherProfile,
      battery_soc_percent: batterySocPercent,
      extra_load_kw: panel._dryRunInputs.extra_load_kw,
    });
    panel._daySimulationIndex = 0;
  } catch (error) {
    panel._daySimulationError =
      error.message || t("sim.error");
  } finally {
    panel._daySimulationPending = false;
    renderDaySimulationResults(panel);
    const currentButton = panel.shadowRoot.querySelector("#day-simulation-run");
    if (currentButton) {
      currentButton.disabled = false;
      currentButton.textContent = t("sim.simulate_day");
    }
    if (panel._daySimulationResult) {
      startDaySimulationPlayback(panel);
    }
  }
}

export function startDaySimulationPlayback(panel) {
  const samples = panel._daySimulationResult?.samples || [];
  if (samples.length < 2 || panel._daySimulationPlaying) {
    return;
  }
  if (
    panel._daySimulationIndex < 0 ||
    panel._daySimulationIndex >= samples.length - 1
  ) {
    panel._daySimulationIndex = 0;
  }
  panel._daySimulationPlaying = true;
  updateDaySimulationPlaybackButton(panel);
  panel._daySimulationTimer = setInterval(() => {
    panel._daySimulationIndex += 1;
    if (panel._daySimulationIndex >= samples.length - 1) {
      stopDaySimulationPlayback(panel);
    }
    updateDaySimulationSample(panel);
  }, DAY_SIMULATION_STEP_MS);
  updateDaySimulationSample(panel);
}

export function stopDaySimulationPlayback(panel) {
  if (panel._daySimulationTimer !== null) {
    clearInterval(panel._daySimulationTimer);
    panel._daySimulationTimer = null;
  }
  panel._daySimulationPlaying = false;
  updateDaySimulationPlaybackButton(panel);
}

export function updateDaySimulationPlaybackButton(panel) {
  const button = panel.shadowRoot.querySelector(
    "#day-simulation-play-toggle",
  );
  if (!button) {
    return;
  }
  button.textContent = panel._daySimulationPlaying
    ? panel._t("sim.pause")
    : panel._t("sim.play");
  button.disabled =
    panel._daySimulationPending ||
    (panel._daySimulationResult?.samples?.length ?? 0) < 2;
  const cursor = panel.shadowRoot.querySelector('[name="test_time_hours"]');
  if (cursor) {
    cursor.disabled =
      panel._daySimulationPending ||
      (panel._daySimulationResult?.samples?.length ?? 0) < 2;
  }
}

export function findDaySimulationSampleIndex(panel, hours) {
  const selectedMinutes = Math.round(hours * 60);
  const samples = panel._daySimulationResult?.samples ?? [];
  if (selectedMinutes === 24 * 60) {
    return samples.length - 1;
  }
  return (
    samples.findIndex((sample) => {
      const sampleMinutes =
        Number(sample.time.slice(11, 13)) * 60 +
        Number(sample.time.slice(14, 16));
      return sampleMinutes === selectedMinutes;
    }) ?? -1
  );
}

export function updateDaySimulationSample(panel) {
  const result = panel._daySimulationResult;
  const sample = result?.samples?.[panel._daySimulationIndex];
  if (!sample) {
    renderSimulationSampleTable(panel, []);
    updateSolarCurveCursor(panel);
    return;
  }
  const hours = Number(sample.time.slice(11, 13));
  const minutes = Number(sample.time.slice(14, 16));
  panel._dryRunInputs.test_time_hours = hours + minutes / 60;
  const testTime = panel.shadowRoot.querySelector('[name="test_time_hours"]');
  if (testTime) {
    testTime.value = String(panel._dryRunInputs.test_time_hours);
    const value = panel.shadowRoot.querySelector("#day-simulation-time-value");
    if (value) {
      value.textContent = formatDryRunTime(
        panel._dryRunInputs.test_time_hours,
      );
    }
  }

  updateDryRunMetrics(panel, sample);
  renderSimulationSampleTable(panel, sample.enabled_profile_ids);
  updateSolarCurveCursor(panel);
}

export function updateDryRunMetrics(panel, sample) {
  const t = (key, params) => panel._t(key, params);
  const container = panel.shadowRoot.querySelector("#dry-run-results");
  if (!container) {
    return;
  }
  let values = container.querySelector(".simulation-values");
  const batteryEnabled =
    panel._daySimulationResult?.battery_enabled ??
    Boolean(panel._entry.settings?.algorithm?.battery_enabled);
  const formatMetricKw = (value) =>
    value == null ? "—" : `${Number(value).toFixed(2)} kW`;
  const metrics = [
    [t("sim.metric_time"), new Date(sample.time).toLocaleString()],
    [t("sim.metric_solar"), formatMetricKw(sample.solar_production_kw)],
    [t("sim.metric_extra_load"), formatMetricKw(sample.extra_load_kw)],
    [t("sim.metric_total_load"), formatMetricKw(sample.load_consumption_kw)],
    [t("sim.metric_grid_import"), formatMetricKw(sample.import_from_grid_kw)],
    [t("sim.metric_grid_export"), formatMetricKw(sample.export_to_grid_kw)],
  ];
  if (batteryEnabled) {
    metrics.push(
      [t("sim.metric_battery_charging"), formatMetricKw(sample.battery_charging_kw)],
      [t("sim.metric_battery_discharging"), formatMetricKw(sample.battery_discharging_kw)],
      [
        t("sim.metric_battery_soc"),
        sample.battery_soc_percent == null
          ? "—"
          : `${Number(sample.battery_soc_percent).toFixed(1)} %`,
      ],
    );
  }
  metrics.push([
    t("sim.metric_weighted_debit"),
    formatMetricKw(sample.weighted_debit_kw),
  ]);
  if (!values || values.children.length !== metrics.length) {
    container.replaceChildren();
    values = document.createElement("dl");
    values.className = "simulation-values";
    for (const [label] of metrics) {
      const item = document.createElement("div");
      item.className = "simulation-value";
      const term = document.createElement("dt");
      term.textContent = label;
      const value = document.createElement("dd");
      item.append(term, value);
      values.append(item);
    }
    container.append(values);
  }
  metrics.forEach(([, text], index) => {
    values.children[index].querySelector("dd").textContent = text;
  });
}

export function renderDaySimulationResults(panel) {
  const t = (key, params) => panel._t(key, params);
  updateDaySimulationPlaybackButton(panel);
  const container = panel.shadowRoot.querySelector("#day-simulation-results");
  const metricsContainer = panel.shadowRoot.querySelector("#dry-run-results");
  if (!container) {
    return;
  }
  if (panel._daySimulationError) {
    container.replaceChildren(panel._notice(panel._daySimulationError, "error"));
    metricsContainer?.replaceChildren();
    renderSimulationSampleTable(panel, []);
    return;
  }
  if (panel._daySimulationPending) {
    container.textContent = t("sim.simulating_detail");
    metricsContainer?.replaceChildren();
    return;
  }
  const result = panel._daySimulationResult;
  if (!result) {
    container.replaceChildren();
    metricsContainer?.replaceChildren();
    renderSimulationSampleTable(panel, []);
    return;
  }
  container.replaceChildren();
  const weatherKeyMap = {
    clear: "sim.weather_clear",
    slightly_cloudy: "sim.weather_slightly_cloudy",
    cloudy: "sim.weather_cloudy",
    partly_cloudy: "sim.weather_partly_cloudy",
  };
  const profileLabel = weatherKeyMap[result.weather_profile]
    ? t(weatherKeyMap[result.weather_profile])
    : result.weather_profile.replaceAll("_", " ");
  const heading = document.createElement("h2");
  heading.textContent = t("sim.replay_heading", { profile: profileLabel });
  container.append(heading);
  if (!result.samples.length) {
    return;
  }
  const cutoff = document.createElement("p");
  cutoff.className = "muted";
  cutoff.textContent = result.summary.sunset_cutoff_time
    ? t("sim.sunset_cutoff", { time: result.summary.sunset_cutoff_time.slice(11, 16) })
    : t("sim.no_sunset");
  container.append(cutoff);
  renderSolarProductionCurve(container, result, t);
  panel._daySimulationIndex = Math.min(
    panel._daySimulationIndex,
    result.samples.length - 1,
  );
  updateDaySimulationSample(panel);
}

export function renderSolarProductionCurve(container, result, t = (k) => k) {
  const namespace = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(namespace, "svg");
  svg.classList.add("solar-production-curve");
  svg.setAttribute("viewBox", "0 0 900 220");
  svg.setAttribute("role", "img");
  svg.setAttribute(
    "aria-label",
    t("sim.chart_aria"),
  );

  const plot = { left: 52, right: 884, top: 16, bottom: 178 };
  const minKw = Math.min(
    0,
    ...result.samples.map((sample) => sample.weighted_debit_kw),
  );
  const maxKw = Math.max(
    1,
    ...result.samples.map((sample) => sample.solar_production_kw),
    ...result.samples.map((sample) => sample.weighted_debit_kw),
  );
  const rangeKw = maxKw - minKw;
  const valueToY = (value) =>
    plot.bottom - ((plot.bottom - plot.top) * (value - minKw)) / rangeKw;
  const makeElement = (name, attributes, text = "") => {
    const element = document.createElementNS(namespace, name);
    for (const [key, value] of Object.entries(attributes)) {
      element.setAttribute(key, String(value));
    }
    if (text) {
      element.textContent = text;
    }
    return element;
  };

  for (let step = 0; step <= 4; step += 1) {
    const y = plot.bottom - ((plot.bottom - plot.top) * step) / 4;
    const kw = minKw + (rangeKw * step) / 4;
    svg.append(
      makeElement("line", {
        x1: plot.left,
        x2: plot.right,
        y1: y,
        y2: y,
        stroke: "var(--divider-color)",
        "stroke-width": 1,
      }),
      makeElement(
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

  const lastIndex = result.samples.length - 1;
  const points = result.samples
    .map((sample, index) => {
      const x = plot.left + ((plot.right - plot.left) * index) / lastIndex;
      const y = valueToY(sample.solar_production_kw);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
  const debitPoints = result.samples
    .map((sample, index) => {
      const x = plot.left + ((plot.right - plot.left) * index) / lastIndex;
      const y = valueToY(sample.weighted_debit_kw);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
  svg.append(
    makeElement("polyline", {
      points,
      fill: "none",
      stroke: "var(--primary-color)",
      "stroke-width": 2,
      "vector-effect": "non-scaling-stroke",
    }),
    makeElement("polyline", {
      points: debitPoints,
      fill: "none",
      stroke: "var(--warning-color, #ff9800)",
      "stroke-width": 2,
      "vector-effect": "non-scaling-stroke",
    }),
  );

  for (const [hour, label] of [
    [0, "00:00"],
    [6, "06:00"],
    [12, "12:00"],
    [18, "18:00"],
    [24, "24:00"],
  ]) {
    const x = plot.left + ((plot.right - plot.left) * hour) / 24;
    svg.append(
      makeElement(
        "text",
        {
          x,
          y: 205,
          fill: "var(--secondary-text-color)",
          "font-size": 11,
          "text-anchor": "middle",
        },
        label,
      ),
    );
  }

  svg.append(
    makeElement("line", {
      "data-role": "cursor",
      x1: plot.left,
      x2: plot.left,
      y1: plot.top,
      y2: plot.bottom,
      stroke: "var(--error-color)",
      "stroke-width": 1.5,
    }),
  );
  container.append(svg);
  const legend = document.createElement("div");
  legend.className = "simulation-chart-legend";
  for (const [label, className] of [
    [t("sim.legend_solar"), ""],
    [t("sim.legend_debit"), "debit-legend"],
  ]) {
    const item = document.createElement("span");
    const swatch = document.createElement("i");
    if (className) {
      swatch.className = className;
    }
    item.append(swatch, label);
    legend.append(item);
  }
  container.append(legend);
}

export function updateSolarCurveCursor(panel) {
  const cursor = panel.shadowRoot.querySelector(
    ".solar-production-curve [data-role='cursor']",
  );
  const samples = panel._daySimulationResult?.samples ?? [];
  if (!cursor || samples.length < 2) {
    return;
  }
  const left = 52;
  const right = 884;
  const x =
    left +
    ((right - left) * panel._daySimulationIndex) / (samples.length - 1);
  cursor.setAttribute("x1", x.toFixed(1));
  cursor.setAttribute("x2", x.toFixed(1));
}
