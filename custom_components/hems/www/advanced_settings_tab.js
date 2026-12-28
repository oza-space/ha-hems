import {
  ADVANCED_SETTINGS_DESCRIPTIONS,
  ADVANCED_SETTINGS_FIELDS,
  ALGORITHM_FIELDS,
  DEBIT_STRATEGIES,
  DEBIT_STRATEGY_FIELDS,
} from "./constants.js";

export function renderAdvancedSettings(panel) {
  const t = (key, params) => panel._t(key, params);
  const settings = panel._settingsDraft || panel._entry.settings;
  const form = document.createElement("form");
  form.className = "card settings-section";
  form.innerHTML = `
    <h2>${t("advanced.heading")}</h2>
    <div class="settings-grid" id="advanced-settings-fields"></div>
    <div class="form-actions">
      <button class="primary" type="submit" ${panel._loading ? "disabled" : ""}>${t("advanced.save")}</button>
    </div>`;

  const fields = form.querySelector("#advanced-settings-fields");
  const addField = ({
    name,
    labelText,
    value,
    min,
    max,
    step,
    required = true,
    description,
    container = fields,
  }) => {
    const label = document.createElement("label");
    label.textContent = labelText;
    const input = document.createElement("input");
    input.name = name;
    input.type = "number";
    input.value = value == null ? "" : String(value);
    if (min !== undefined) input.min = String(min);
    if (max !== undefined) input.max = String(max);
    input.step = step || "any";
    input.required = required !== false;
    input.disabled = panel._loading;
    label.append(input);

    if (description) {
      const descEl = document.createElement("p");
      descEl.className = "field-description";
      descEl.textContent = description;
      label.append(descEl);
    }

    container.append(label);
    return { label, input };
  };

  const debitStrategyGroup = document.createElement("fieldset");
  debitStrategyGroup.className = "settings-group";
  const strategyLegend = document.createElement("legend");
  strategyLegend.textContent = t("advanced.debit_strategy");
  const strategyGroupFields = document.createElement("div");
  strategyGroupFields.className = "settings-grid";
  debitStrategyGroup.append(strategyLegend, strategyGroupFields);

  const strategyLabel = document.createElement("label");
  strategyLabel.textContent = t("advanced.debit_strategy");
  const strategySelect = document.createElement("select");
  strategySelect.name = "algorithm.debit_strategy";
  strategySelect.disabled = panel._loading;
  for (const [value, labelText] of DEBIT_STRATEGIES) {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = t(`advanced.strategy_${value}`) || labelText;
    strategySelect.append(option);
  }
  strategySelect.value = settings.algorithm.debit_strategy;
  strategyLabel.append(strategySelect);
  const strategyDescEl = document.createElement("p");
  strategyDescEl.className = "field-description";
  strategyDescEl.textContent = t("advanced.desc_debit_strategy");
  strategyLabel.append(strategyDescEl);
  strategyGroupFields.append(strategyLabel);
  fields.append(debitStrategyGroup);

  const strategyFields = ALGORITHM_FIELDS.filter(([key]) =>
    Object.values(DEBIT_STRATEGY_FIELDS).some((keys) => keys.has(key)),
  );
  const strategyFieldControls = [];
  for (const [key, labelText, min, max, step, required = true] of strategyFields) {
    const strategy = Object.entries(DEBIT_STRATEGY_FIELDS).find(
      ([, keys]) => keys.has(key),
    )?.[0];
    const control = addField({
      name: `algorithm.${key}`,
      labelText: t(`settings.field_${key}`) || labelText,
      value: settings.algorithm[key],
      min,
      max,
      step,
      required,
      description: ADVANCED_SETTINGS_DESCRIPTIONS[key]
        ? t(`advanced.desc_${key}`)
        : undefined,
      container: strategyGroupFields,
    });
    strategyFieldControls.push({ ...control, strategy, required });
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

  addField({
    name: "sensor_unavailable_timeout_seconds",
    labelText: t("advanced.sensor_timeout"),
    value: settings.sensor_unavailable_timeout_seconds ?? 300,
    min: 0,
    step: "1",
    description: t("advanced.desc_sensor_unavailable_timeout_seconds"),
  });

  const advancedFields = ALGORITHM_FIELDS.filter(([key]) =>
    ADVANCED_SETTINGS_FIELDS.has(key),
  );

  for (const [key, labelText, min, max, step, required = true] of advancedFields) {
    addField({
      name: `algorithm.${key}`,
      labelText: t(`settings.field_${key}`) || labelText,
      value: settings.algorithm[key],
      min,
      max,
      step,
      required,
      description: ADVANCED_SETTINGS_DESCRIPTIONS[key]
        ? t(`advanced.desc_${key}`)
        : undefined,
    });
  }

  const managedAlgorithmFields = [...advancedFields, ...strategyFields];

  const readForm = () => ({
    ...settings,
    sensor_unavailable_timeout_seconds: form.elements.namedItem(
      "sensor_unavailable_timeout_seconds",
    ).value,
    algorithm: {
      ...settings.algorithm,
      debit_strategy: strategySelect.value,
      ...Object.fromEntries(
        managedAlgorithmFields.map(([key]) => [
          key,
          form.elements.namedItem(`algorithm.${key}`).value,
        ]),
      ),
    },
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
        raw.sensor_unavailable_timeout_seconds,
      ),
      algorithm: {
        ...raw.algorithm,
        debit_strategy: raw.algorithm.debit_strategy,
        ...Object.fromEntries(
          managedAlgorithmFields.map(([key, , , , , required = true]) => {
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
