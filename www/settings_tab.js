import {
  ALGORITHM_FIELDS,
  BATTERY_FIELDS,
  DEBIT_STRATEGIES,
  DEBIT_STRATEGY_FIELDS,
  ENTITY_FIELDS,
  LOCATION_FIELDS,
  POWER_SENSOR_KEYS,
  POWER_UNITS,
} from "./constants.js";

export function renderSettings(panel) {
  const settings = panel._settingsDraft || panel._entry.settings;
  let coordinatesEdited = false;
  const form = document.createElement("form");
  form.className = "card settings-section";
  form.innerHTML = `
    <h2>ADVANCED SETTINGS</h2>
    <div class="settings-grid" id="settings-fields"></div>
    <div class="form-actions">
      <button class="primary" type="submit" ${panel._loading ? "disabled" : ""}>Save settings</button>
    </div>`;
  const fields = form.querySelector("#settings-fields");
  const addInput = (name, labelText, value, options = {}) => {
    const label = document.createElement("label");
    label.textContent = labelText;
    const input = document.createElement("input");
    input.name = name;
    input.type = options.type || "number";
    input.value = value == null ? "" : String(value);
    if (options.min !== undefined) input.min = String(options.min);
    if (options.max !== undefined) input.max = String(options.max);
    input.step = options.step || "any";
    input.required = options.required !== false;
    input.disabled = panel._loading;
    label.append(input);
    (options.container ?? fields).append(label);
    return { label, input };
  };

  const createSettingsGroup = (legendText) => {
    const group = document.createElement("fieldset");
    group.className = "settings-group";
    const legend = document.createElement("legend");
    legend.textContent = legendText;
    const groupFields = document.createElement("div");
    groupFields.className = "settings-grid";
    group.append(legend, groupFields);
    return { group, fields: groupFields };
  };

  addInput(
    "override_duration_hours",
    "Default manual override duration (hours)",
    settings.override_duration_hours,
    { min: 0 },
  );
  addInput(
    "sensor_unavailable_timeout_seconds",
    "Sensor unavailable timeout before shedding all devices (seconds)",
    settings.sensor_unavailable_timeout_seconds ?? 300,
    { min: 0, step: "1" },
  );
  const dryRunLabel = document.createElement("label");
  dryRunLabel.className = "check";
  const dryRunCheckbox = document.createElement("input");
  dryRunCheckbox.name = "dry_run_mode";
  dryRunCheckbox.type = "checkbox";
  dryRunCheckbox.checked = Boolean(settings.dry_run_mode);
  dryRunCheckbox.disabled = panel._loading;
  dryRunLabel.append(
    dryRunCheckbox,
    document.createTextNode("Live dry-run / simulation mode (never call real HA services)"),
  );
  fields.append(dryRunLabel);
  const locationGroup = createSettingsGroup("Location and panel tilt");
  addInput(
    "latitude",
    "Latitude currently used (change to override)",
    settings.latitude ?? panel._entry.effective_coordinates.latitude,
    { min: -90, max: 90, required: false, container: locationGroup.fields },
  );
  addInput(
    "longitude",
    "Longitude currently used (change to override)",
    settings.longitude ?? panel._entry.effective_coordinates.longitude,
    { min: -180, max: 180, required: false, container: locationGroup.fields },
  );
  addInput(
    "panel_tilt_degrees",
    "Panel tilt from horizontal (degrees)",
    settings.panel_tilt_degrees,
    { min: 0, max: 90, container: locationGroup.fields },
  );
  fields.append(locationGroup.group);

  const debitStrategyGroup = createSettingsGroup("Debit control strategy");
  const strategyLabel = document.createElement("label");
  strategyLabel.textContent = "Debit control strategy";
  const strategySelect = document.createElement("select");
  strategySelect.name = "algorithm.debit_strategy";
  strategySelect.disabled = panel._loading;
  for (const [value, labelText] of DEBIT_STRATEGIES) {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = labelText;
    strategySelect.append(option);
  }
  strategySelect.value = settings.algorithm.debit_strategy;
  strategyLabel.append(strategySelect);
  debitStrategyGroup.fields.append(strategyLabel);
  fields.append(debitStrategyGroup.group);

  const entityPickers = new Map();
  const powerUnitSelects = new Map();
  for (const [key, labelText, domain, required = true] of ENTITY_FIELDS) {
    const sensorGroup = createSettingsGroup(labelText);
    const label = document.createElement("label");
    label.textContent = labelText;
    const picker = document.createElement("ha-entity-picker");
    picker.hass = panel._hass;
    picker.value = settings.sensor_entities[key] || "";
    picker.includeDomains = [domain];
    picker.required = required;
    picker.disabled = panel._loading;
    let updateAutoOption = null;
    picker.addEventListener("value-changed", () => {
      updateAutoOption?.();
      panel._settingsDraft = readForm();
    });
    entityPickers.set(key, picker);
    label.append(picker);
    sensorGroup.fields.append(label);

    if (key === "state_of_charge") {
      addInput(
        "state_of_charge_scale",
        "Battery state-of-charge sensor scale",
        settings.state_of_charge_scale,
        { min: 0, container: sensorGroup.fields },
      );
    } else {
      const unitLabel = document.createElement("label");
      unitLabel.textContent = "Unit";
      const unitSelect = document.createElement("select");
      unitSelect.name = `power_units.${key}`;
      unitSelect.disabled = panel._loading;
      let autoOption = null;
      for (const [value, unitText] of POWER_UNITS) {
        const option = document.createElement("option");
        option.value = value;
        option.textContent = unitText;
        if (value === "auto") {
          autoOption = option;
        }
        unitSelect.append(option);
      }
      updateAutoOption = () => {
        if (!autoOption) return;
        const detected = panel._detectPowerUnit(picker.value);
        autoOption.textContent = detected
          ? `Auto (detected: ${detected})`
          : "Auto (unit not detected, assuming W)";
      };
      updateAutoOption();
      unitSelect.value = settings.power_units[key] || "auto";
      powerUnitSelects.set(key, unitSelect);
      unitLabel.append(unitSelect);
      sensorGroup.fields.append(unitLabel);
    }

    fields.append(sensorGroup.group);
  }
  const batteryGroup = createSettingsGroup("Battery");
  fields.append(batteryGroup.group);

  const strategyFieldControls = [];
  for (const [key, labelText, min, max, step, required = true] of ALGORITHM_FIELDS) {
    const strategy = Object.entries(DEBIT_STRATEGY_FIELDS).find(
      ([, keys]) => keys.has(key),
    )?.[0] ?? null;
    const container = strategy
      ? debitStrategyGroup.fields
      : BATTERY_FIELDS.has(key)
        ? batteryGroup.fields
        : LOCATION_FIELDS.has(key)
          ? locationGroup.fields
          : fields;
    const control = addInput(`algorithm.${key}`, labelText, settings.algorithm[key], {
      min,
      max,
      step,
      required,
      container,
    });
    if (strategy) {
      strategyFieldControls.push({ ...control, strategy, required });
    }
  }
  const updateDebitStrategyFields = () => {
    const selectedStrategy = strategySelect.value;
    for (const control of strategyFieldControls) {
      const visible = control.strategy === selectedStrategy;
      control.label.hidden = !visible;
      control.input.required = control.required && visible;
    }
  };
  strategySelect.addEventListener("change", updateDebitStrategyFields);
  updateDebitStrategyFields();

  const readForm = () => ({
    power_units: Object.fromEntries(
      POWER_SENSOR_KEYS.map((key) => [key, powerUnitSelects.get(key).value]),
    ),
    state_of_charge_scale: form.elements.namedItem("state_of_charge_scale").value,
    override_duration_hours: form.elements.namedItem("override_duration_hours").value,
    sensor_unavailable_timeout_seconds: form.elements.namedItem(
      "sensor_unavailable_timeout_seconds",
    ).value,
    dry_run_mode: form.elements.namedItem("dry_run_mode").checked,
    latitude: coordinatesEdited || settings.latitude != null
      ? form.elements.namedItem("latitude").value
      : null,
    longitude: coordinatesEdited || settings.longitude != null
      ? form.elements.namedItem("longitude").value
      : null,
    panel_tilt_degrees: form.elements.namedItem("panel_tilt_degrees").value,
    sensor_entities: Object.fromEntries(
      ENTITY_FIELDS.map(([key, , , required = true]) => {
        const value = entityPickers.get(key).value || "";
        return [key, !required && !value.trim() ? null : value];
      }),
    ),
    algorithm: {
      debit_strategy: strategySelect.value,
      ...Object.fromEntries(
        ALGORITHM_FIELDS.map(([key]) => [
          key,
          form.elements.namedItem(`algorithm.${key}`).value,
        ]),
      ),
    },
  });
  form.addEventListener("input", (event) => {
    if (event.target.name === "latitude" || event.target.name === "longitude") {
      coordinatesEdited = true;
    }
  });
  form.addEventListener("input", () => {
    panel._settingsDraft = readForm();
  });
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const raw = readForm();
    const updated = {
      ...raw,
      state_of_charge_scale: Number(raw.state_of_charge_scale),
      override_duration_hours: Number(raw.override_duration_hours),
      sensor_unavailable_timeout_seconds: Number(
        raw.sensor_unavailable_timeout_seconds,
      ),
      latitude: raw.latitude === null || raw.latitude === ""
        ? null
        : Number(raw.latitude),
      longitude: raw.longitude === null || raw.longitude === ""
        ? null
        : Number(raw.longitude),
      panel_tilt_degrees: Number(raw.panel_tilt_degrees),
      algorithm: {
        debit_strategy: raw.algorithm.debit_strategy,
        ...Object.fromEntries(
          ALGORITHM_FIELDS.map(([key, , , , , required = true]) => {
            const value = raw.algorithm[key];
            return [key, !required && value === "" ? null : Number(value)];
          }),
        ),
      },
    };
    panel._settingsDraft = updated;
    panel._saveSettings(updated);
  });
  return form;
}
