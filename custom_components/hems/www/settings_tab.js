import {
  ADVANCED_SETTINGS_FIELDS,
  ALGORITHM_FIELDS,
  BATTERY_ENTITY_KEYS,
  BATTERY_FIELDS,
  DEBIT_STRATEGY_FIELDS,
  ENTITY_FIELDS,
  LOCATION_FIELDS,
  POWER_SENSOR_KEYS,
  POWER_UNITS,
  SETTINGS_DESCRIPTIONS,
} from "./constants.js";

export function renderSettings(panel) {
  const t = (key, params) => panel._t(key, params);
  const settings = panel._settingsDraft || panel._entry.settings;
  let coordinatesEdited = false;
  const form = document.createElement("form");
  form.className = "card settings-section";
  form.innerHTML = `
    <h2>${t("settings.heading")}</h2>
    <div class="settings-grid" id="settings-fields"></div>
    <div class="form-actions">
      <button class="primary" type="submit" ${panel._loading ? "disabled" : ""}>${t("settings.save")}</button>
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
    if (options.description) {
      const descEl = document.createElement("p");
      descEl.className = "field-description";
      descEl.textContent = options.description;
      label.append(descEl);
    }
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

  const locationGroup = createSettingsGroup(t("settings.group_location"));
  addInput(
    "latitude",
    t("settings.latitude"),
    settings.latitude ?? panel._entry.effective_coordinates.latitude,
    {
      min: -90,
      max: 90,
      required: false,
      description: t("settings.desc_latitude"),
      container: locationGroup.fields,
    },
  );
  addInput(
    "longitude",
    t("settings.longitude"),
    settings.longitude ?? panel._entry.effective_coordinates.longitude,
    {
      min: -180,
      max: 180,
      required: false,
      description: t("settings.desc_longitude"),
      container: locationGroup.fields,
    },
  );
  addInput(
    "panel_tilt_degrees",
    t("settings.panel_tilt_degrees"),
    settings.panel_tilt_degrees,
    {
      min: 0,
      max: 90,
      description: t("settings.desc_panel_tilt_degrees"),
      container: locationGroup.fields,
    },
  );
  fields.append(locationGroup.group);

  const batteryGroup = createSettingsGroup(t("settings.group_battery"));
  const entityPickers = new Map();
  const powerUnitSelects = new Map();
  for (const [key, labelText, domain, required = true] of ENTITY_FIELDS) {
    const localizedLabel = t(`settings.entity_${key}`) || labelText;
    const isBatteryEntity = BATTERY_ENTITY_KEYS.has(key);
    const sensorGroup = isBatteryEntity ? null : createSettingsGroup(localizedLabel);
    const container = isBatteryEntity ? batteryGroup.fields : sensorGroup.fields;
    const label = document.createElement("label");
    label.textContent = localizedLabel;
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
    if (SETTINGS_DESCRIPTIONS[key]) {
      const descEl = document.createElement("p");
      descEl.className = "field-description";
      descEl.textContent = t(`settings.desc_${key}`);
      label.append(descEl);
    }
    container.append(label);

    if (key !== "state_of_charge") {
      const unitLabel = document.createElement("label");
      unitLabel.textContent = t("settings.unit");
      const unitSelect = document.createElement("select");
      unitSelect.name = `power_units.${key}`;
      unitSelect.disabled = panel._loading;
      let autoOption = null;
      const unitKeyMap = {
        auto: "settings.power_unit_auto",
        W: "settings.power_unit_w",
        kW: "settings.power_unit_kw",
      };
      for (const [value, unitText] of POWER_UNITS) {
        const option = document.createElement("option");
        option.value = value;
        option.textContent = unitKeyMap[value] ? t(unitKeyMap[value]) : unitText;
        if (value === "auto") {
          autoOption = option;
        }
        unitSelect.append(option);
      }
      updateAutoOption = () => {
        if (!autoOption) return;
        const detected = panel._detectPowerUnit(picker.value);
        autoOption.textContent = detected
          ? t("settings.power_unit_auto_detected", { unit: detected })
          : t("settings.power_unit_auto_missing");
      };
      updateAutoOption();
      unitSelect.value = settings.power_units[key] || "auto";
      powerUnitSelects.set(key, unitSelect);
      unitLabel.append(unitSelect);
      const unitDescEl = document.createElement("p");
      unitDescEl.className = "field-description";
      unitDescEl.textContent = t("settings.desc_power_unit");
      unitLabel.append(unitDescEl);
      container.append(unitLabel);
    }

    if (sensorGroup) {
      fields.append(sensorGroup.group);
    }
  }
  fields.append(batteryGroup.group);

  const isExternalAlgorithmField = (key) =>
    ADVANCED_SETTINGS_FIELDS.has(key) ||
    Object.values(DEBIT_STRATEGY_FIELDS).some((keys) => keys.has(key));

  for (const [key, labelText, min, max, step, required = true] of ALGORITHM_FIELDS) {
    if (isExternalAlgorithmField(key)) {
      continue;
    }
    const container = BATTERY_FIELDS.has(key)
      ? batteryGroup.fields
      : LOCATION_FIELDS.has(key)
        ? locationGroup.fields
        : fields;
    addInput(`algorithm.${key}`, t(`settings.field_${key}`) || labelText, settings.algorithm[key], {
      min,
      max,
      step,
      required,
      description: SETTINGS_DESCRIPTIONS[key] ? t(`settings.desc_${key}`) : undefined,
      container,
    });
  }

  const readForm = () => ({
    power_units: Object.fromEntries(
      POWER_SENSOR_KEYS.map((key) => [key, powerUnitSelects.get(key).value]),
    ),
    sensor_unavailable_timeout_seconds:
      settings.sensor_unavailable_timeout_seconds ?? 300,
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
      debit_strategy: settings.algorithm.debit_strategy,
      ...Object.fromEntries(
        ALGORITHM_FIELDS.map(([key]) => [
          key,
          isExternalAlgorithmField(key)
            ? settings.algorithm[key]
            : form.elements.namedItem(`algorithm.${key}`).value,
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
      sensor_unavailable_timeout_seconds: Number(
        raw.sensor_unavailable_timeout_seconds ?? 300,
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
            if (isExternalAlgorithmField(key)) {
              return [key, value === "" || value == null ? null : Number(value)];
            }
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
