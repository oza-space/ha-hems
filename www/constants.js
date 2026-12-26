export const DOMAIN = "hems";
export const STATUS_EVENT = `${DOMAIN}_status_updated`;
export const DAY_SIMULATION_STEP_MS = 1_000;

export const ALGORITHM_FIELDS = [
  ["importing_power_threshold_kw", "Grid import threshold (kW)", 0],
  ["battery_charging_limit_kw", "Battery charging limit (kW)", 0],
  ["battery_state_threshold_percent", "Battery state threshold (%)", 0, 100],
  ["debit_mean_weight", "Debit smoothing weight", 0, 1],
  ["exporting_power_threshold_kw", "Grid export threshold (kW)", 0],
  ["battery_charging_upper_percent", "Charging upper threshold (%)", 0, 100],
  ["battery_charging_lower_percent", "Charging lower threshold (%)", 0, 100],
  ["minimum_panel_production_percent", "Minimum panel direct-sun factor (%)", 0, 100],
  ["solar_peak_power_kw", "Solar array peak output (kW)", 0.000001, undefined, "any", false],
  ["battery_capacity_kwh", "Usable battery capacity (kWh)", 0.000001, undefined, "any", false],
  ["battery_charge_safety_coefficient", "Battery charge safety coefficient", 1],
  ["power_fit_tolerance_kw", "Power fit tolerance (kW)", 0],
  ["debit_precision_digits", "Debit precision (decimal places)", 0, 12, 1],
  ["pid_kp", "PID proportional gain", 0],
  ["pid_ki", "PID integral gain", 0],
  ["pid_kd", "PID derivative gain", 0],
  ["pid_prediction_horizon_minutes", "PID prediction horizon (minutes)", 0],
  ["pid_integral_limit_kw", "PID integral limit (kW)", 0],
  ["pid_max_decrease_kw_per_minute", "PID maximum debit decrease (kW/min)", 0],
  ["pid_max_increase_kw_per_minute", "PID maximum debit increase (kW/min)", 0],
  ["pid_deficit_persistence_minutes", "PID persistent deficit before shedding (minutes)", 0],
];

export const DEBIT_STRATEGIES = [
  ["weighted", "Weighted debit"],
  ["pid", "PID controller"],
];

export const BATTERY_FIELDS = new Set([
  "battery_charging_limit_kw",
  "battery_state_threshold_percent",
  "battery_charging_upper_percent",
  "battery_charging_lower_percent",
  "battery_capacity_kwh",
  "battery_charge_safety_coefficient",
]);

export const LOCATION_FIELDS = new Set([
  "minimum_panel_production_percent",
  "solar_peak_power_kw",
]);

export const DEBIT_STRATEGY_FIELDS = {
  weighted: new Set(["debit_mean_weight"]),
  pid: new Set([
    "pid_kp",
    "pid_ki",
    "pid_kd",
    "pid_prediction_horizon_minutes",
    "pid_integral_limit_kw",
    "pid_max_decrease_kw_per_minute",
    "pid_max_increase_kw_per_minute",
    "pid_deficit_persistence_minutes",
  ]),
};

export const POWER_UNITS = [
  ["auto", "Auto (detect from sensor)"],
  ["W", "Watt (W)"],
  ["kW", "Kilowatt (kW)"],
];

export const POWER_UNIT_SCALES = {
  W: 0.001,
  kW: 1,
};

export const DETECTED_POWER_UNIT_SCALES = {
  mW: 0.000001,
  W: 0.001,
  w: 0.001,
  kW: 1,
  kw: 1,
  KW: 1,
  MW: 1000,
};

export const ENTITY_FIELDS = [
  ["load_consumption_power", "Load consumption power", "sensor"],
  ["import_from_grid_power", "Import from grid power", "sensor"],
  ["export_to_grid_power", "Export to grid power", "sensor"],
  ["battery_charging_power", "Battery charging power", "sensor"],
  ["battery_discharging_power", "Battery discharging power", "sensor"],
  ["state_of_charge", "Battery state of charge", "sensor"],
];

export const SUPPORTED_ENTITY_DOMAINS = [
  "switch",
  "input_boolean",
  "automation",
  "input_select",
  "input_number",
  "climate",
];

export const POWER_SENSOR_KEYS = ENTITY_FIELDS.map(([key]) => key).filter(
  (key) => key !== "state_of_charge",
);

export const PANEL_STYLES = `
  :host { display: block; color: var(--primary-text-color); }
  main { max-width: 1100px; margin: 0 auto; padding: 24px; }
  h1 { margin: 0 0 20px; font-size: 1.8rem; }
  .toolbar, .tabs, .actions, .status-line { display: flex; align-items: center; gap: 12px; }
  .toolbar { justify-content: space-between; flex-wrap: wrap; margin-bottom: 20px; }
  .tabs { border-bottom: 1px solid var(--divider-color); margin-bottom: 20px; }
  .tabs button { border-radius: 6px 6px 0 0; background: transparent; border-bottom: 2px solid transparent; }
  .tabs button.active { background: transparent; color: var(--primary-color); border-bottom-color: var(--primary-color); }
  button, select, input { font: inherit; }
  button { border: 0; border-radius: 6px; padding: 9px 14px; cursor: pointer; color: var(--primary-text-color); background: var(--secondary-background-color); }
  button[disabled] { opacity: .45; cursor: default; }
  button.active, button.primary { color: var(--text-primary-color, white); background: var(--primary-color); }
  .card { background: var(--card-background-color); border-radius: 10px; padding: 18px; box-shadow: var(--ha-card-box-shadow, 0 1px 3px #0002); }
  .notice { margin: 12px 0; padding: 12px; border-radius: 6px; }
  .error { color: var(--error-color); background: var(--secondary-background-color); background: color-mix(in srgb, var(--error-color, #b3261e) 12%, transparent); }
  .success { color: var(--success-color, var(--primary-color)); background: var(--secondary-background-color); background: color-mix(in srgb, var(--success-color, var(--primary-color)) 12%, transparent); }
  .muted { color: var(--secondary-text-color); }
  .status { margin-bottom: 16px; }
  .status strong { font-size: 1.1rem; }
  table { width: 100%; border-collapse: collapse; }
  th, td { padding: 11px 8px; border-bottom: 1px solid var(--divider-color); text-align: left; }
  th { color: var(--secondary-text-color); font-weight: 500; }
  .override-hours { width: 100%; max-width: 160px; }
  .override-state { display: block; margin-bottom: 6px; color: var(--secondary-text-color); }
  .override-submenu { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; padding: 10px 12px; background: var(--secondary-background-color); border-radius: 6px; }
  .override-submenu select { min-width: 130px; }
  .manual-control { grid-column: 1 / -1; padding-top: 12px; border-top: 1px solid var(--divider-color); }
  .manual-control h3 { margin: 0 0 6px; }
  .manual-control p { margin: 6px 0 12px; }
  tr.enabled-device-row { background: color-mix(in srgb, var(--success-color, #2e7d32) 14%, transparent); }
  tr.enabled-device-row td { color: var(--success-color, #2e7d32); }
  tr.override-on-row { background: color-mix(in srgb, var(--success-color, #2e7d32) 14%, transparent); }
  tr.override-on-row td { color: var(--success-color, #2e7d32); }
  tr.override-off-row { background: color-mix(in srgb, var(--error-color, #b3261e) 12%, transparent); }
  tr.override-off-row td { color: var(--error-color, #b3261e); }
  .table-wrap { overflow-x: auto; }
  select, input[type="text"], input[type="number"], input[type="date"] { box-sizing: border-box; padding: 9px; border: 1px solid var(--divider-color); border-radius: 5px; background: var(--card-background-color); color: var(--primary-text-color); }
  ha-entity-picker { width: 100%; }
  select { min-width: 190px; }
  form { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 14px; margin-top: 20px; }
  label { display: grid; gap: 6px; }
  .check { display: flex; align-items: center; gap: 8px; }
  [hidden] { display: none !important; }
  .form-actions { grid-column: 1 / -1; display: flex; gap: 10px; }
  .form-actions #remove { margin-left: auto; }
  .settings-section { margin-top: 20px; }
  .settings-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 14px; }
  .settings-section h2 { margin-top: 0; }
  .settings-group { grid-column: 1 / -1; margin: 0; padding: 14px; border: 1px solid var(--divider-color); border-radius: 6px; }
  .settings-group legend { padding: 0 6px; font-weight: 600; }
  .range-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 18px; }
  .date-time-group { margin: 0 0 18px; padding: 14px; border: 1px solid var(--divider-color); border-radius: 6px; }
  .date-time-group legend { padding: 0 6px; font-weight: 600; }
  .range-control { display: grid; gap: 8px; }
  .range-heading { display: flex; justify-content: space-between; gap: 12px; }
  input[type="range"] { width: 100%; accent-color: var(--primary-color); }
  .simulation-layout { display: grid; grid-template-columns: minmax(320px, 1fr) minmax(0, 1.4fr); gap: 20px; align-items: start; margin-top: 16px; }
  .simulation-devices-column { min-width: 0; }
  .simulation-devices-column h2 { margin-top: 0; }
  .simulation-controls-column { min-width: 0; display: grid; gap: 16px; }
  .simulation-results { margin-top: 0; }
  .simulation-values { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 12px; margin: 0 0 20px; }
  .simulation-value { padding: 12px; border-radius: 6px; background: var(--secondary-background-color); }
  .simulation-value dt { color: var(--secondary-text-color); font-size: .9rem; }
  .simulation-value dd { margin: 4px 0 0; font-size: 1.15rem; font-weight: 600; }
  .day-simulation { margin-top: 0; }
  .day-generation-controls { display: flex; align-items: end; gap: 12px; flex-wrap: wrap; }
  .test-time-controls { display: flex; align-items: end; gap: 12px; }
  .solar-production-curve { display: block; width: 100%; max-height: 280px; margin: 12px 0 20px; }
  .simulation-chart-legend { display: flex; gap: 16px; flex-wrap: wrap; margin: -12px 0 20px; color: var(--secondary-text-color); font-size: .9rem; }
  .simulation-chart-legend span { display: inline-flex; align-items: center; gap: 6px; }
  .simulation-chart-legend i { width: 16px; height: 3px; background: var(--primary-color); }
  .simulation-chart-legend .debit-legend { background: var(--warning-color, #ff9800); }
  tr.simulated-enabled-row { background: color-mix(in srgb, var(--success-color, #2e7d32) 14%, transparent); }
  tr.simulated-enabled-row td { color: var(--success-color, #2e7d32); }
  @media (max-width: 960px) { .simulation-layout { grid-template-columns: 1fr; } }
  @media (max-width: 600px) { main { padding: 16px; } .toolbar { align-items: stretch; } }
`;
