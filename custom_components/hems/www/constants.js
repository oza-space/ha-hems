export const DOMAIN = "hems";
export const STATUS_EVENT = `${DOMAIN}_status_updated`;
export const DAY_SIMULATION_STEP_MS = 1_000;
export const DEFAULT_OVERRIDE_DURATION_HOURS = 0.5;

export const ALGORITHM_FIELDS = [
  ["debit_mean_weight", "Debit smoothing weight", 0, 1],
  ["battery_charging_upper_percent", "Charging upper threshold (%)", 0, 100],
  ["battery_charging_lower_percent", "Charging lower threshold (%)", 0, 100],
  ["cutOffTimeBeforeSunset", "Cut-off time before sunset (hours)", 0, 24],
  ["solar_peak_power_kw", "Solar array peak output (kW)", 0.000001, undefined, "any", false],
  ["battery_capacity_kwh", "Usable battery capacity (kWh)", 0.000001, undefined, "any", false],
  ["power_fit_tolerance_kw", "Power fit tolerance (kW)", 0],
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
  "battery_charging_upper_percent",
  "battery_charging_lower_percent",
  "battery_capacity_kwh",
]);

export const BATTERY_ENTITY_KEYS = new Set([
  "battery_charging_power",
  "battery_discharging_power",
  "state_of_charge",
]);

export const LOCATION_FIELDS = new Set([
  "solar_peak_power_kw",
]);

export const ADVANCED_SETTINGS_FIELDS = new Set([
  "cutOffTimeBeforeSunset",
  "power_fit_tolerance_kw",
]);

export const SETTINGS_DESCRIPTIONS = {
  latitude:
    "Site latitude in degrees (-90 to 90). Leave blank to use your Home Assistant location.",
  longitude:
    "Site longitude in degrees (-180 to 180). Leave blank to use your Home Assistant location.",
  panel_tilt_degrees:
    "Solar panel tilt angle from horizontal (0° flat, 90° vertical) used to estimate sun exposure.",
  solar_peak_power_kw:
    "Optional rated peak output of your solar array (kW). Enables daily output prediction.",
  battery_charging_upper_percent:
    "Battery state of charge (%) above which battery charging is paused to free power for devices.",
  battery_charging_lower_percent:
    "Battery state of charge (%) below which battery charging is prioritized over devices.",
  battery_capacity_kwh:
    "Optional usable battery capacity (kWh). Used with solar peak output to reserve charge.",
  import_from_grid_power:
    "Sensor reporting current power drawn from the grid.",
  export_to_grid_power:
    "Sensor reporting current surplus power exported to the grid.",
  battery_charging_power:
    "Sensor reporting current power flowing into the battery.",
  battery_discharging_power:
    "Sensor reporting current power drawn from the battery.",
  state_of_charge:
    "Sensor reporting the battery state of charge (%).",
  solar_production_power:
    "Optional sensor reporting current solar array output.",
  power_unit:
    "Unit of the selected power sensor, or Auto to detect it from the sensor attributes.",
};

export const ADVANCED_SETTINGS_DESCRIPTIONS = {
  debit_strategy:
    "Algorithm used to smooth available surplus power before switching devices.",
  debit_mean_weight:
    "Exponential smoothing factor (0 to 1) for weighted debit. Higher values react faster.",
  pid_kp:
    "Proportional gain reacting to the difference between predicted and current debit.",
  pid_ki:
    "Integral gain correcting sustained surplus or deficit error over time.",
  pid_kd:
    "Derivative gain dampening rapid changes in debit error.",
  pid_prediction_horizon_minutes:
    "How many minutes ahead the measured debit trend is projected for the PID controller.",
  pid_integral_limit_kw:
    "Maximum absolute value (kW) of the PID integral term to prevent windup.",
  pid_max_decrease_kw_per_minute:
    "Maximum rate (kW/min) at which the PID controller may lower usable debit.",
  pid_max_increase_kw_per_minute:
    "Maximum rate (kW/min) at which the PID controller may raise usable debit.",
  pid_deficit_persistence_minutes:
    "Minutes a deficit must persist before the PID controller sheds an active device group.",
  cutOffTimeBeforeSunset:
    "How many hours before local sunset solar production time ends. Once within this window (or after sunset), the battery stays prioritized for charging over managed devices. Set to 0 to treat all daylight hours as solar production time.",
  power_fit_tolerance_kw:
    "Small extra margin (kW) allowed above available solar power when fitting devices or switching modes. Prevents unnecessary switching or shedding from rounding or minor sensor jitter. Default is 0.01 kW (10 W); set to 0 for strict matching.",
  sensor_unavailable_timeout_seconds:
    "How long (in seconds) required sensors can stay unavailable or unknown before all managed devices are shed for safety. Default is 300 seconds (5 minutes); set to 0 to shed immediately.",
};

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
  ["import_from_grid_power", "Import from grid power", "sensor", true],
  ["export_to_grid_power", "Export to grid power", "sensor", true],
  ["battery_charging_power", "Battery charging power", "sensor", true],
  ["battery_discharging_power", "Battery discharging power", "sensor", true],
  ["state_of_charge", "Battery state of charge", "sensor", true],
  ["solar_production_power", "Solar production power (optional)", "sensor", false],
];

export const POWER_SENSOR_KEYS = ENTITY_FIELDS.map(([key]) => key).filter(
  (key) => key !== "state_of_charge",
);

export const PANEL_STYLES = `
  :host { display: block; color: var(--primary-text-color); }
  main { max-width: 1400px; margin: 0 auto; padding: 24px; }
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
  ha-entity-picker { display: block; width: 100%; min-width: 0; max-width: 100%; box-sizing: border-box; }
  select { min-width: 190px; }
  form { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 14px; margin-top: 20px; }
  label { display: grid; gap: 6px; min-width: 0; }
  .field-description { margin: 0; font-size: .85rem; color: var(--secondary-text-color); line-height: 1.4; }
  .check { display: flex; align-items: center; gap: 8px; }
  [hidden] { display: none !important; }
  .form-actions { grid-column: 1 / -1; display: flex; gap: 10px; }
  .form-actions #remove { margin-left: auto; }
  .settings-section { grid-template-columns: minmax(0, 1fr); margin-top: 20px; }
  .settings-section select, .settings-section input[type="text"], .settings-section input[type="number"], .settings-section input[type="date"] { width: 100%; min-width: 0; max-width: 100%; }
  .settings-grid { display: grid; grid-template-columns: minmax(0, 1fr); gap: 14px; min-width: 0; }
  .settings-section h2 { margin-top: 0; }
  .settings-group { grid-column: 1 / -1; box-sizing: border-box; width: 100%; min-width: 0; max-width: 100%; margin: 0; padding: 14px; border: 1px solid var(--divider-color); border-radius: 6px; }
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
  .priorities-status-bar { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; padding: 10px 14px; margin-bottom: 16px; }
  .priorities-status-bar p { margin: 0; font-size: .9rem; }
  .priorities-top-grid { display: grid; grid-template-columns: minmax(0, 1fr) 240px; gap: 16px; align-items: start; }
  .priorities-table-card { min-width: 0; padding: 14px; }
  .priorities-table { width: 100%; border-collapse: collapse; table-layout: fixed; }
  .priorities-table th, .priorities-table td { padding: 6px 8px; border-bottom: 1px solid var(--divider-color); vertical-align: middle; }
  .priorities-table th.col-timeline, .priorities-table td.col-timeline { min-width: 0; }
  .priorities-table th.col-actions, .priorities-table td.col-actions { width: 98px; white-space: nowrap; text-align: right; }
  .priorities-table td.col-actions .actions { justify-content: flex-end; gap: 4px; }
  .status-dot { flex: 0 0 8px; width: 8px; height: 8px; border-radius: 50%; background: var(--secondary-text-color, #9e9e9e); opacity: 0.75; }
  .status-dot.is-enabled { background: #66d17a; opacity: 1; }
  .status-dot.is-override-off { background: #ff6b6b; opacity: 1; }
  .preset-name { color: #f1f1f1; font-size: .88rem; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .preset-name.is-enabled { color: #66d17a; }
  .preset-name.is-override-off { color: #ff6b6b; }
  .icon-btn { width: 28px; height: 28px; padding: 0; display: inline-flex; align-items: center; justify-content: center; border-radius: 5px; }
  .icon-btn svg { width: 16px; height: 16px; display: block; fill: currentColor; }
  .timeline-bar { position: relative; display: flex; align-items: center; height: 28px; border-radius: 4px; overflow: hidden; background: var(--timeline-gap-bg, rgba(128, 128, 128, 0.18)); }
  .timeline-seg { position: absolute; top: 0; bottom: 0; pointer-events: none; }
  .timeline-coverage-ok { background: var(--hems-timeline-off, rgba(168, 168, 168, 0.62)); z-index: 0; }
  .timeline-coverage-unhealthy { background: var(--hems-timeline-unhealthy, rgba(96, 96, 96, 0.78)); z-index: 0; }
  .timeline-interval-on { background: var(--hems-timeline-on, #f5b400); z-index: 1; }
  .timeline-label { position: relative; z-index: 2; display: inline-flex; align-items: center; gap: 6px; margin-left: 4px; padding: 2px 8px; border-radius: 4px; background: var(--hems-timeline-unhealthy, rgba(96, 96, 96, 0.78)); max-width: calc(100% - 8px); min-width: 0; box-sizing: border-box; }
  .timeline-warn { cursor: help; flex: 0 0 auto; font-size: .85rem; }
  .timeline-axis-cell { padding: 4px 8px 2px; border-bottom: 0; }
  .timeline-axis { position: relative; height: 16px; font-size: .75rem; color: var(--secondary-text-color); user-select: none; }
  .timeline-axis span { position: absolute; top: 0; transform: translateX(-50%); white-space: nowrap; }
  .timeline-axis span.edge-start { transform: translateX(0); }
  .timeline-axis span.edge-end { transform: translateX(-100%); }
  .priorities-add-bar { margin-top: 12px; flex-wrap: wrap; }
  .priorities-add-bar select { min-width: 0; flex: 1 1 160px; max-width: 100%; }
  .instant-values-card { padding: 14px; }
  .instant-values-card h2 { margin: 0 0 10px; font-size: 1rem; font-weight: 600; }
  .instant-values-list { display: flex; flex-direction: column; gap: 8px; margin: 0; }
  .instant-value-row { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; padding: 8px 10px; border-radius: 6px; background: var(--secondary-background-color); }
  .instant-value-row dt { color: var(--secondary-text-color); font-size: .88rem; margin: 0; }
  .instant-value-row dd { margin: 0; font-size: 1rem; font-weight: 600; font-variant-numeric: tabular-nums; white-space: nowrap; }
  .priorities-charts-section { margin-top: 16px; display: grid; gap: 16px; }
  .history-chart-card { padding: 14px 16px; }
  .history-chart-header { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; flex-wrap: wrap; margin-bottom: 6px; }
  .history-chart-header h3 { margin: 0; font-size: 1rem; font-weight: 600; }
  .history-chart-legend { display: flex; gap: 14px; flex-wrap: wrap; color: var(--secondary-text-color); font-size: .82rem; }
  .history-chart-legend span { display: inline-flex; align-items: center; gap: 6px; }
  .history-chart-legend i { display: inline-block; width: 14px; height: 3px; border-radius: 2px; }
  .history-chart-svg { display: block; width: 100%; height: auto; max-height: 200px; }
  .history-chart-empty { margin: 8px 0 0; font-size: .88rem; }
  @media (max-width: 960px) {
    .simulation-layout { grid-template-columns: 1fr; }
    .priorities-top-grid { grid-template-columns: 1fr; }
    .instant-values-list { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); }
  }
  @media (max-width: 600px) {
    main { padding: 12px; }
    .toolbar { align-items: stretch; }
    .priorities-table-card { padding: 10px; }
    .priorities-table th, .priorities-table td { padding: 5px 4px; }
    .priorities-table th.col-actions, .priorities-table td.col-actions { width: 88px; }
    .priorities-table td.col-actions .actions { gap: 2px; }
    .icon-btn { width: 26px; height: 26px; }
    .timeline-axis span:nth-child(even) { display: none; }
  }
`;
