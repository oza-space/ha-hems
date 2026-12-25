import {
  DAY_SIMULATION_STEP_MS,
  DETECTED_POWER_UNIT_SCALES,
  DOMAIN,
  POWER_UNIT_SCALES,
} from "./constants.js";

export function renderDryRun(panel, content) {
  const entryChanged = panel._dryRunEntryId !== panel._entry.entry_id;
  const configSignature = JSON.stringify({
    devices: panel._entry.devices,
    settings: panel._entry.settings,
  });
  const configChanged = panel._dryRunConfigSignature !== configSignature;
  if (entryChanged) {
    const inputs = initialDryRunInputs(panel);
    panel._dryRunInputs = inputs;
    panel._dryRunEntryId = panel._entry.entry_id;
  }
  if (entryChanged || configChanged) {
    panel._dryRunSession = {
      entryId: panel._entry.entry_id,
      enabledProfileIds: [],
    };
    panel._dryRunConfigSignature = configSignature;
    panel._dryRunResult = null;
    panel._dryRunError = "";
    panel._daySimulationResult = null;
    panel._daySimulationError = "";
    stopDaySimulationPlayback(panel);
  }

  const section = document.createElement("section");
  section.className = "card";
  const description = document.createElement("p");
  description.className = "muted";
  description.textContent =
    "Choose the test date and time, then adjust the scenario to preview automatic allocation. Extra load represents additional consumers on top of simulated enabled devices and can be set from 0 to 15 kW. Charging mode is estimated from the selected solar window and battery state of charge. When on, solar surplus charges the battery up to 4 kW, with charging above the configured threshold eligible for use; when off, charging is capped at that threshold and never exceeds 4 kW. The preview is stateless, ignores saved overrides, and never controls devices.";
  section.append(description);

  const dayControls = document.createElement("div");
  dayControls.className = "day-generation-controls";
  const dayHelp = document.createElement("p");
  dayHelp.className = "muted";
  dayHelp.textContent =
    "Replays the selected local day in one-minute steps using the configured solar array peak output and the shared allocation engine. Sunrise and sunset are calculated from the selected date and configured coordinates. Overcast days have rapid cloud fluctuations; the mid-morning cloud profile starts clear before cloud cover arrives. Charging is capped at 4 kW.";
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

  const weatherLabel = document.createElement("label");
  weatherLabel.textContent = "Full-day weather profile";
  const weatherSelect = document.createElement("select");
  weatherSelect.name = "weather_profile";
  for (const [value, labelText] of [
    ["clear", "Clear sunny day"],
    ["cloudy", "Cloudy overcast day"],
    ["partly_cloudy", "Cloud cover from mid-morning"],
  ]) {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = labelText;
    weatherSelect.append(option);
  }
  weatherLabel.append(weatherSelect);
  const dayButton = document.createElement("button");
  dayButton.type = "button";
  dayButton.id = "day-simulation-run";
  dayButton.className = "primary";
  dayButton.textContent = panel._daySimulationPending
    ? "Simulating day..."
    : "Simulate full day";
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

  const [testYear, initialMonth, initialDay] = panel._dryRunInputs.test_date
    .split("-")
    .map(Number);
  const dateTimeGroup = document.createElement("fieldset");
  dateTimeGroup.className = "date-time-group";
  const dateTimeLegend = document.createElement("legend");
  dateTimeLegend.textContent = "Test date and time";
  dateTimeGroup.append(dateTimeLegend);
  const dateControls = document.createElement("div");
  dateControls.className = "range-grid";
  const monthLabel = document.createElement("label");
  monthLabel.className = "range-control";
  monthLabel.textContent = "Test month";
  const monthInput = document.createElement("select");
  monthInput.name = "test_month";
  for (let month = 1; month <= 12; month += 1) {
    const option = document.createElement("option");
    option.value = String(month);
    option.textContent = new Intl.DateTimeFormat(undefined, {
      month: "long",
    }).format(new Date(testYear, month - 1, 1));
    monthInput.append(option);
  }
  monthInput.value = String(initialMonth);
  monthLabel.append(monthInput);
  dateControls.append(monthLabel);

  const dayLabel = document.createElement("label");
  dayLabel.className = "range-control";
  const daySelect = document.createElement("select");
  daySelect.name = "test_day";
  daySelect.setAttribute("aria-label", "Test day of month");
  const populateDays = (count, selectedDay) => {
    daySelect.replaceChildren();
    for (let day = 1; day <= count; day += 1) {
      const option = document.createElement("option");
      option.value = String(day);
      option.textContent = String(day);
      daySelect.append(option);
    }
    daySelect.value = String(selectedDay);
  };
  populateDays(new Date(testYear, initialMonth, 0).getDate(), initialDay);
  dayLabel.append("Test day", daySelect);
  dateControls.append(dayLabel);

  const timeLabel = document.createElement("label");
  timeLabel.className = "range-control";
  const timeHeading = document.createElement("span");
  timeHeading.className = "range-heading";
  const timeTitle = document.createElement("span");
  timeTitle.textContent = "Test time";
  const timeValue = document.createElement("strong");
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
  timeInput.setAttribute("aria-label", "Test time (24:00 is midnight)");
  timeInput.addEventListener("input", () => {
    stopDaySimulationPlayback(panel);
    panel._dryRunInputs.test_time_hours = Number(timeInput.value);
    timeValue.textContent = formatDryRunTime(
      panel._dryRunInputs.test_time_hours,
    );
    panel._daySimulationIndex = findDaySimulationSampleIndex(
      panel,
      panel._dryRunInputs.test_time_hours,
    );
    updateDaySimulationSample(panel);
    panel._scheduleDryRun();
  });
  timeLabel.append(timeHeading, timeInput);
  const timeControls = document.createElement("div");
  timeControls.className = "test-time-controls";
  const playButton = document.createElement("button");
  playButton.type = "button";
  playButton.id = "day-simulation-play-toggle";
  playButton.textContent = "Play full-day replay";
  playButton.addEventListener("click", () => {
    if (panel._daySimulationPlaying) {
      stopDaySimulationPlayback(panel);
      updateDaySimulationSample(panel);
    } else {
      startDaySimulationPlayback(panel);
    }
  });
  timeControls.append(timeLabel, playButton);
  dateControls.append(timeControls);

  const updateTestDate = () => {
    const month = Number(monthInput.value);
    const maxDay = new Date(testYear, month, 0).getDate();
    const selectedDay = Math.min(Number(daySelect.value), maxDay);
    if (daySelect.options.length !== maxDay) {
      populateDays(maxDay, selectedDay);
    } else {
      daySelect.value = String(selectedDay);
    }
    panel._dryRunInputs.test_date =
      `${testYear}-${String(month).padStart(2, "0")}-${String(selectedDay).padStart(2, "0")}`;
    stopDaySimulationPlayback(panel);
    panel._daySimulationResult = null;
    panel._daySimulationError = "";
    renderDaySimulationResults(panel);
    panel._scheduleDryRun();
  };
  monthInput.addEventListener("change", updateTestDate);
  daySelect.addEventListener("change", updateTestDate);
  dateTimeGroup.append(dateControls);
  controlsColumn.append(dateTimeGroup);

  const controls = document.createElement("div");
  controls.className = "range-grid";
  const solarRangeMax = Math.max(
    20,
    Math.ceil(panel._dryRunInputs.solar_production_kw),
    Math.ceil(panel._entry.settings.algorithm.solar_peak_power_kw || 0),
  );
  const sliderFields = [
    ["solar_production_kw", "Solar production", solarRangeMax, 0.1, "kW", 0],
    [
      "extra_load_kw",
      "Extra load",
      15,
      0.1,
      "kW",
      0,
    ],
    ["battery_soc_percent", "Battery state of charge", 100, 1, "%", 0],
  ];
  for (const [key, labelText, max, step, unit, min] of sliderFields) {
    const label = document.createElement("label");
    label.className = "range-control";
    const heading = document.createElement("span");
    heading.className = "range-heading";
    const title = document.createElement("span");
    title.textContent = labelText;
    const value = document.createElement("strong");
    value.id = `dry-run-${key}-value`;
    value.textContent = `${panel._dryRunInputs[key].toFixed(1)} ${unit}`;
    heading.append(title, value);

    const slider = document.createElement("input");
    slider.type = "range";
    slider.name = key;
    slider.min = String(min);
    slider.max = String(max);
    slider.step = String(step);
    slider.value = String(panel._dryRunInputs[key]);
    slider.setAttribute("aria-label", labelText);
    slider.addEventListener("input", () => {
      panel._dryRunInputs[key] = Number(slider.value);
      value.textContent = `${panel._dryRunInputs[key].toFixed(1)} ${unit}`;
      panel._scheduleDryRun();
    });
    label.append(heading, slider);
    controls.append(label);
  }
  controlsColumn.append(controls);

  const results = document.createElement("div");
  results.id = "dry-run-results";
  results.className = "simulation-results";
  results.setAttribute("aria-live", "polite");
  controlsColumn.append(results);
  content.append(section);

  renderDryRunResults(panel);
  renderDaySimulationResults(panel);
  if (entryChanged || configChanged) {
    panel._scheduleDryRun();
  }
}

export function initialDryRunInputs(panel) {
  const now = new Date();
  const settings = panel._entry.settings;
  const states = panel._hass.states || {};
  const readPower = (key) => {
    const entityId = settings.sensor_entities[key];
    const value = Number(states[entityId]?.state);
    const configuredUnit = settings.power_units[key];
    const detectedUnit =
      configuredUnit === "auto" ? panel._detectPowerUnit(entityId) : null;
    const scale =
      configuredUnit === "auto"
        ? (DETECTED_POWER_UNIT_SCALES[detectedUnit] ?? 0.001)
        : (POWER_UNIT_SCALES[configuredUnit] ?? 0.001);
    return Number.isFinite(value)
      ? Math.max(0, value * scale)
      : 0;
  };
  const load = readPower("load_consumption_power");
  const solar = Math.max(
    0,
    load +
      readPower("battery_charging_power") +
      readPower("export_to_grid_power") -
      readPower("import_from_grid_power") -
      readPower("battery_discharging_power"),
  );
  const socValue = Number(
    states[settings.sensor_entities.state_of_charge]?.state,
  );
  const soc = Number.isFinite(socValue)
    ? Math.min(
        100,
        Math.max(0, socValue * settings.state_of_charge_scale),
      )
    : 50;
  return {
    solar_production_kw: solar,
    extra_load_kw: 0,
    battery_soc_percent: soc,
    test_date: `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`,
    test_time_hours: Math.min(
      23.75,
      Math.round((now.getHours() * 60 + now.getMinutes()) / 15) / 4,
    ),
  };
}

export function formatDryRunTime(hours) {
  if (hours === 24) {
    return "24:00";
  }
  const minutes = Math.round(hours * 60);
  return `${String(Math.floor(minutes / 60)).padStart(2, "0")}:${String(minutes % 60).padStart(2, "0")}`;
}

export function renderDryRunResults(panel) {
  const container = panel.shadowRoot.querySelector("#dry-run-results");
  if (!container) {
    return;
  }
  if (panel._dryRunError) {
    let error = container.querySelector("#dry-run-error");
    if (!error) {
      error = panel._notice(panel._dryRunError, "error");
      error.id = "dry-run-error";
      container.prepend(error);
    } else {
      error.textContent = panel._dryRunError;
    }
    return;
  }
  container.querySelector("#dry-run-error")?.remove();
  if (panel._dryRunPending || !panel._dryRunResult) {
    if (container.querySelector(".simulation-values")) {
      return;
    }
    let status = container.querySelector(".dry-run-status");
    if (status) {
      return;
    }
    status = document.createElement("p");
    status.className = "muted";
    status.classList.add("dry-run-status");
    status.textContent = "Calculating preview...";
    container.append(status);
    return;
  }
  container.querySelector(".dry-run-status")?.remove();

  const result = panel._dryRunResult;
  let values = container.querySelector(".simulation-values");
  if (!values) {
    values = document.createElement("dl");
    values.className = "simulation-values";
    container.append(values);
  }
  const metrics = [
    ["Test date and time", new Date(result.simulation_time).toLocaleString(), ""],
    ["Solar production", result.solar_production_kw, "kW"],
    ["Extra load", result.extra_load_kw, "kW"],
    ["Total load", result.load_consumption_kw, "kW"],
    ["Grid import", result.import_from_grid_kw, "kW"],
    ["Grid export", result.export_to_grid_kw, "kW"],
    ["Battery charging", result.battery_charging_kw, "kW"],
    ["Battery discharging", result.battery_discharging_kw, "kW"],
    ["Battery state of charge", result.battery_soc_percent, "%"],
    ["Weighted debit (available power)", result.weighted_debit_kw, "kW"],
    ["Battery charging mode", result.battery_set_for_charging ? "On" : "Off", ""],
    ["Solar production window", result.solar_production_time ? "Yes" : "No", ""],
  ];
  if (values.children.length !== metrics.length) {
    values.replaceChildren();
    for (const [label] of metrics) {
      const item = document.createElement("div");
      item.className = "simulation-value";
      const term = document.createElement("dt");
      term.textContent = label;
      const value = document.createElement("dd");
      item.append(term, value);
      values.append(item);
    }
  }
  metrics.forEach(([, rawValue, unit], index) => {
    values.children[index].querySelector("dd").textContent =
      typeof rawValue === "number"
        ? `${rawValue.toFixed(2)} ${unit}`.trim()
        : rawValue;
  });
  const activeDaySample = panel._daySimulationResult?.samples?.[
    panel._daySimulationIndex
  ];
  if (activeDaySample) {
    updateDryRunMetrics(panel, activeDaySample);
  }

  const devicesContainer = panel.shadowRoot.querySelector("#dry-run-devices") || container;
  let table = devicesContainer.querySelector(".simulation-table");
  if (!table) {
    const heading = document.createElement("h2");
    heading.textContent = "Automatic device preview";
    devicesContainer.append(heading);
    const tableWrap = document.createElement("div");
    tableWrap.className = "table-wrap";
    table = document.createElement("table");
    table.className = "simulation-table";
    table.innerHTML = `
      <thead><tr>
        <th>Priority</th><th>Device profile</th><th>Group</th>
        <th>Power (kW)</th><th>Preview</th>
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
      cell.colSpan = 5;
      cell.textContent = "No device profiles are configured.";
    } else {
      profiles.forEach((profile) => {
        const row = body.insertRow();
        row.dataset.profileId = profile.profile_id;
        for (let index = 0; index < 5; index += 1) {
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
  const enabled = new Set(
    activeDaySample?.enabled_profile_ids ?? result.enabled_profile_ids,
  );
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
        : profile.max_power_kw;
    const cells = [
      String(index + 1),
      profile.profile_id,
      groupLabel,
      `${powerKw} kW`,
      isEnabled ? "Enabled" : "Not selected",
    ];
    cells.forEach((text, cellIndex) => {
      row.cells[cellIndex].textContent = text;
    });
  });
}

export async function runDaySimulation(panel, weatherProfile) {
  stopDaySimulationPlayback(panel);
  panel._daySimulationError = "";
  panel._daySimulationPending = true;
  panel._daySimulationIndex = 0;
  renderDaySimulationResults(panel);
  const button = panel.shadowRoot.querySelector("#day-simulation-run");
  if (button) {
    button.disabled = true;
    button.textContent = "Simulating day...";
  }
  try {
    panel._daySimulationResult = await panel._hass.callWS({
      type: `${DOMAIN}/simulate_day`,
      entry_id: panel._entry.entry_id,
      test_date: panel._dryRunInputs.test_date,
      weather_profile: weatherProfile,
      battery_soc_percent: panel._dryRunInputs.battery_soc_percent,
      extra_load_kw: panel._dryRunInputs.extra_load_kw,
    });
    panel._daySimulationIndex = 0;
  } catch (error) {
    panel._daySimulationError =
      error.message || "Could not simulate the selected day.";
  } finally {
    panel._daySimulationPending = false;
    renderDaySimulationResults(panel);
    const currentButton = panel.shadowRoot.querySelector("#day-simulation-run");
    if (currentButton) {
      currentButton.disabled = false;
      currentButton.textContent = "Simulate full day";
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
    panel._scheduleDryRun();
  }, DAY_SIMULATION_STEP_MS);
  updateDaySimulationSample(panel);
  panel._scheduleDryRun();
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
    ? "Pause"
    : "Play full-day replay";
  button.disabled =
    panel._daySimulationPending ||
    (panel._daySimulationResult?.samples?.length ?? 0) < 2;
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
    if (panel._dryRunResult) {
      updateSimulationPreviewTable(
        panel,
        panel._dryRunResult.enabled_profile_ids,
      );
    }
    updateSolarCurveCursor(panel);
    return;
  }
  const hours = Number(sample.time.slice(11, 13));
  const minutes = Number(sample.time.slice(14, 16));
  panel._dryRunInputs.test_time_hours = hours + minutes / 60;
  const testTime = panel.shadowRoot.querySelector('[name="test_time_hours"]');
  if (testTime) {
    testTime.value = String(panel._dryRunInputs.test_time_hours);
    const value = testTime.closest(".range-control")
      ?.querySelector(".range-heading strong");
    if (value) {
      value.textContent = formatDryRunTime(
        panel._dryRunInputs.test_time_hours,
      );
    }
  }

  for (const [key, rawValue] of [
    ["solar_production_kw", sample.solar_production_kw],
    ["extra_load_kw", sample.extra_load_kw],
    ["battery_soc_percent", sample.battery_soc_percent],
  ]) {
    panel._dryRunInputs[key] = rawValue;
    const input = panel.shadowRoot.querySelector(`[name="${key}"]`);
    if (input) {
      input.max = String(Math.max(Number(input.max), rawValue));
      input.value = String(rawValue);
      const value = input.closest(".range-control")
        ?.querySelector(".range-heading strong");
      if (value) {
        value.textContent = `${rawValue.toFixed(1)} ${
          key === "battery_soc_percent" ? "%" : "kW"
        }`;
      }
    }
  }

  updateDryRunMetrics(panel, sample);
  updateSimulationPreviewTable(panel, sample.enabled_profile_ids);
  updateSolarCurveCursor(panel);
}

export function updateDryRunMetrics(panel, sample) {
  const values = panel.shadowRoot.querySelector(
    "#dry-run-results .simulation-values",
  );
  if (!values) {
    return;
  }
  const metrics = new Map([
    ["Test date and time", new Date(sample.time).toLocaleString()],
    ["Solar production", `${sample.solar_production_kw.toFixed(2)} kW`],
    ["Extra load", `${sample.extra_load_kw.toFixed(2)} kW`],
    ["Total load", `${sample.load_consumption_kw.toFixed(2)} kW`],
    ["Grid import", `${sample.import_from_grid_kw.toFixed(2)} kW`],
    ["Grid export", `${sample.export_to_grid_kw.toFixed(2)} kW`],
    ["Battery charging", `${sample.battery_charging_kw.toFixed(2)} kW`],
    ["Battery discharging", `${sample.battery_discharging_kw.toFixed(2)} kW`],
    ["Battery state of charge", `${sample.battery_soc_percent.toFixed(1)} %`],
    [
      "Weighted debit (available power)",
      `${sample.weighted_debit_kw.toFixed(2)} kW`,
    ],
  ]);
  for (const item of values.children) {
    const label = item.querySelector("dt")?.textContent;
    if (metrics.has(label)) {
      item.querySelector("dd").textContent = metrics.get(label);
    }
  }
}

export function updateSimulationPreviewTable(panel, enabledProfileIds) {
  const table = panel.shadowRoot.querySelector(".simulation-table");
  if (!table) {
    return;
  }
  const enabled = new Set(enabledProfileIds);
  for (const row of table.tBodies[0].rows) {
    if (!row.dataset.profileId) {
      continue;
    }
    const isEnabled = enabled.has(row.dataset.profileId);
    row.className = isEnabled ? "simulated-enabled-row" : "";
    row.cells[4].textContent = isEnabled ? "Enabled" : "Not selected";
  }
}

export function renderDaySimulationResults(panel) {
  updateDaySimulationPlaybackButton(panel);
  const container = panel.shadowRoot.querySelector("#day-simulation-results");
  if (!container) {
    return;
  }
  if (panel._daySimulationError) {
    container.replaceChildren(panel._notice(panel._daySimulationError, "error"));
    return;
  }
  if (panel._daySimulationPending) {
    container.textContent =
      "Simulating the selected local day in one-minute steps. This is a read-only preview.";
    return;
  }
  const result = panel._daySimulationResult;
  if (!result) {
    container.replaceChildren();
    return;
  }
  container.replaceChildren();
  const heading = document.createElement("h2");
  heading.textContent = `Full-day replay: ${result.weather_profile.replaceAll("_", " ")}`;
  container.append(heading);
  if (!result.samples.length) {
    return;
  }
  const cutoff = document.createElement("p");
  cutoff.className = "muted";
  cutoff.textContent = result.summary.sunset_cutoff_time
    ? `Estimated local sunset cutoff: ${result.summary.sunset_cutoff_time.slice(11, 16)}`
    : "No sunset crossing occurs on this selected local date.";
  container.append(cutoff);
  renderSolarProductionCurve(container, result);
  panel._daySimulationIndex = Math.min(
    panel._daySimulationIndex,
    result.samples.length - 1,
  );
  updateDaySimulationSample(panel);
}

export function renderSolarProductionCurve(container, result) {
  const namespace = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(namespace, "svg");
  svg.classList.add("solar-production-curve");
  svg.setAttribute("viewBox", "0 0 900 220");
  svg.setAttribute("role", "img");
  svg.setAttribute(
    "aria-label",
    "Solar production and debit controller curves for the selected day, in kilowatts",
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
    ["Solar production", ""],
    ["Debit controller", "debit-legend"],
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
