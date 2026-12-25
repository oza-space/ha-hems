const DOMAIN = "sol_assistant_2";
const STATUS_EVENT = `${DOMAIN}_status_updated`;
const DAY_SIMULATION_STEP_MS = 1_000;
const ALGORITHM_FIELDS = [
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
const DEBIT_STRATEGIES = [
  ["weighted", "Weighted debit"],
  ["pid", "PID controller"],
];
const BATTERY_FIELDS = new Set([
  "battery_charging_limit_kw",
  "battery_state_threshold_percent",
  "battery_charging_upper_percent",
  "battery_charging_lower_percent",
  "battery_capacity_kwh",
  "battery_charge_safety_coefficient",
]);
const LOCATION_FIELDS = new Set([
  "minimum_panel_production_percent",
  "solar_peak_power_kw",
]);
const DEBIT_STRATEGY_FIELDS = {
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
const POWER_UNITS = [
  ["auto", "Auto (detect from sensor)"],
  ["W", "Watt (W)"],
  ["kW", "Kilowatt (kW)"],
];
const POWER_UNIT_SCALES = {
  W: 0.001,
  kW: 1,
};
const DETECTED_POWER_UNIT_SCALES = {
  mW: 0.000001,
  W: 0.001,
  w: 0.001,
  kW: 1,
  kw: 1,
  KW: 1,
  MW: 1000,
};
const ENTITY_FIELDS = [
  ["load_consumption_power", "Load consumption power", "sensor"],
  ["import_from_grid_power", "Import from grid power", "sensor"],
  ["export_to_grid_power", "Export to grid power", "sensor"],
  ["battery_charging_power", "Battery charging power", "sensor"],
  ["battery_discharging_power", "Battery discharging power", "sensor"],
  ["state_of_charge", "Battery state of charge", "sensor"],
];
const SUPPORTED_ENTITY_DOMAINS = [
  "switch",
  "input_boolean",
  "automation",
  "input_select",
  "input_number",
  "climate",
];
const POWER_SENSOR_KEYS = ENTITY_FIELDS.map(([key]) => key).filter(
  (key) => key !== "state_of_charge",
);

class SolAssistant2Panel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._entries = [];
    this._selectedEntryId = "";
    this._draft = null;
    this._editingId = null;
    this._message = "";
    this._error = "";
    this._loading = false;
    this._overrideHours = {};
    this._overrideDurations = {};
    this._openOverrideId = null;
    this._settingsDraft = null;
    this._activeTab = "devices";
    this._eventUnsubscribe = null;
    this._dryRunInputs = null;
    this._dryRunEntryId = "";
    this._dryRunSession = null;
    this._dryRunQueue = Promise.resolve();
    this._dryRunResult = null;
    this._dryRunError = "";
    this._dryRunPending = false;
    this._dryRunSequence = 0;
    this._dryRunTimer = null;
    this._dryRunConfigSignature = "";
    this._daySimulationResult = null;
    this._daySimulationError = "";
    this._daySimulationPending = false;
    this._daySimulationIndex = 0;
    this._daySimulationPlaying = false;
    this._daySimulationTimer = null;
  }

  connectedCallback() {
    this._start();
  }

  set hass(hass) {
    this._hass = hass;
    this.shadowRoot
      .querySelectorAll("ha-entity-picker")
      .forEach((picker) => {
        picker.hass = hass;
      });
    this._start();
  }

  _start() {
    if (!this.isConnected || !this._hass) {
      return;
    }
    if (this._started) {
      return;
    }
    this._started = true;
    this._load();
    this._subscribe();
  }

  disconnectedCallback() {
    this._eventUnsubscribe?.();
    this._stopDaySimulationPlayback();
    this._started = false;
  }

  get _entry() {
    return this._entries.find(
      (entry) => entry.entry_id === this._selectedEntryId,
    );
  }

  async _load({ preserveDryRun = false } = {}) {
    if (!this._hass || this._loading) {
      return;
    }
    const previousEntryId = this._selectedEntryId;
    const previousEntry = this._entry;
    const previousConfigSignature = previousEntry
      ? JSON.stringify({
          devices: previousEntry.devices,
          settings: previousEntry.settings,
        })
      : "";
    const previousError = this._error;
    let loaded = false;
    this._loading = true;
    try {
      const result = await this._hass.callWS({
        type: `${DOMAIN}/get_config`,
      });
      this._entries = result.entries;
      if (!this._entries.some((entry) => entry.entry_id === this._selectedEntryId)) {
        this._selectedEntryId = this._entries[0]?.entry_id ?? "";
      }
      this._error = "";
      loaded = true;
    } catch (error) {
      this._error = error.message || "Could not load Sol Assistant 2 settings.";
    } finally {
      this._loading = false;
      const currentEntry = this._entry;
      const currentConfigSignature = currentEntry
        ? JSON.stringify({
            devices: currentEntry.devices,
            settings: currentEntry.settings,
          })
        : "";
      const canPreserveDryRun =
        preserveDryRun &&
        loaded &&
        this._activeTab === "dry-run" &&
        previousEntryId === this._selectedEntryId &&
        previousError === this._error;
      if (canPreserveDryRun) {
        if (previousConfigSignature !== currentConfigSignature) {
          this._dryRunConfigSignature = currentConfigSignature;
          this._dryRunSession = {
            entryId: this._entry.entry_id,
            enabledProfileIds: [],
          };
          const solarInput = this.shadowRoot.querySelector(
            'input[name="solar_production_kw"]',
          );
          if (solarInput) {
            solarInput.max = String(
              Math.max(
                20,
                Math.ceil(this._dryRunInputs.solar_production_kw),
                Math.ceil(this._entry.settings.algorithm.solar_peak_power_kw || 0),
              ),
            );
          }
          this._scheduleDryRun();
        }
      } else {
        this._render();
      }
    }
  }

  async _subscribe() {
    try {
      const unsubscribe = await this._hass.connection.subscribeEvents(
        (event) => {
          const entry = this._entries.find(
            (item) => item.entry_id === event.data.entry_id,
          );
          if (!entry) {
            return;
          }
          entry.enabled_profile_ids = event.data.enabled_profile_ids;
          entry.enabled_device_power_kw = event.data.enabled_device_power_kw;
          if ("enabled" in event.data) {
            entry.enabled = event.data.enabled;
          }
          if ("dry_run_mode" in event.data) {
            entry.dry_run_mode = event.data.dry_run_mode;
          }
          if ("device_states" in event.data) {
            entry.device_states = event.data.device_states;
          }
          entry.available = true;
          entry.last_updated = event.data.last_updated;
          if (this._activeTab === "priorities" || this._activeTab === "devices") {
            this._render();
          }
        },
        STATUS_EVENT,
      );
      if (this.isConnected) {
        this._eventUnsubscribe = unsubscribe;
      } else {
        unsubscribe();
      }
    } catch (error) {
      this._error = error.message || "Could not subscribe to live status updates.";
      this._render();
    }
  }

  _render() {
    const root = this.shadowRoot;
    root.innerHTML = `
      <style>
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
        .simulation-results { margin-top: 20px; }
        .simulation-values { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 12px; margin: 0 0 20px; }
        .simulation-value { padding: 12px; border-radius: 6px; background: var(--secondary-background-color); }
        .simulation-value dt { color: var(--secondary-text-color); font-size: .9rem; }
        .simulation-value dd { margin: 4px 0 0; font-size: 1.15rem; font-weight: 600; }
        .day-simulation { margin-top: 20px; }
        .day-generation-controls { display: flex; align-items: end; gap: 12px; flex-wrap: wrap; }
        .test-time-controls { display: flex; align-items: end; gap: 12px; }
        .solar-production-curve { display: block; width: 100%; max-height: 280px; margin: 12px 0 20px; }
        .simulation-chart-legend { display: flex; gap: 16px; flex-wrap: wrap; margin: -12px 0 20px; color: var(--secondary-text-color); font-size: .9rem; }
        .simulation-chart-legend span { display: inline-flex; align-items: center; gap: 6px; }
        .simulation-chart-legend i { width: 16px; height: 3px; background: var(--primary-color); }
        .simulation-chart-legend .debit-legend { background: var(--warning-color, #ff9800); }
        tr.simulated-enabled-row { background: color-mix(in srgb, var(--success-color, #2e7d32) 14%, transparent); }
        tr.simulated-enabled-row td { color: var(--success-color, #2e7d32); }
        @media (max-width: 600px) { main { padding: 16px; } .toolbar { align-items: stretch; } }
      </style>
      <main>
        <h1>Sol Assistant 2</h1>
        <div class="toolbar">
          <label class="entry-selector">Configuration
            <select id="entry-selector"></select>
          </label>
          <div class="actions">
            <button id="refresh">Refresh status</button>
            <button id="add" class="primary">Add profile</button>
          </div>
        </div>
        <nav class="tabs" aria-label="Sol Assistant 2 settings">
          <button type="button" id="priorities-tab">Priorities</button>
          <button type="button" id="devices-tab">Devices</button>
          <button type="button" id="advanced-tab">Settings</button>
          <button type="button" id="dry-run-tab">Simulator</button>
        </nav>
        <div id="notice"></div>
        <section id="content"></section>
      </main>`;

    const notice = root.querySelector("#notice");
    if (this._error) {
      notice.append(this._notice(this._error, "error"));
    } else if (this._message) {
      notice.append(this._notice(this._message, "success"));
    }

    const selector = root.querySelector("#entry-selector");
    selector.replaceChildren();
    for (const entry of this._entries) {
      const option = document.createElement("option");
      option.value = entry.entry_id;
      option.textContent = entry.title;
      selector.append(option);
    }
    selector.closest(".entry-selector").hidden = this._entries.length < 2;
    selector.value = this._selectedEntryId;
    selector.disabled = this._loading || this._entries.length < 2;
    selector.addEventListener("change", () => {
      this._stopDaySimulationPlayback();
      this._selectedEntryId = selector.value;
      this._draft = null;
      this._editingId = null;
      this._settingsDraft = null;
      this._activeTab = "priorities";
      this._render();
    });

    const prioritiesTab = root.querySelector("#priorities-tab");
    const devicesTab = root.querySelector("#devices-tab");
    const dryRunTab = root.querySelector("#dry-run-tab");
    const advancedTab = root.querySelector("#advanced-tab");
    prioritiesTab.classList.toggle("active", this._activeTab === "priorities");
    devicesTab.classList.toggle("active", this._activeTab === "devices");
    dryRunTab.classList.toggle("active", this._activeTab === "dry-run");
    advancedTab.classList.toggle("active", this._activeTab === "advanced");
    prioritiesTab.addEventListener("click", () => {
      this._stopDaySimulationPlayback();
      this._activeTab = "priorities";
      this._draft = null;
      this._editingId = null;
      this._render();
    });
    devicesTab.addEventListener("click", () => {
      this._stopDaySimulationPlayback();
      this._activeTab = "devices";
      this._draft = null;
      this._editingId = null;
      this._render();
    });
    dryRunTab.addEventListener("click", () => {
      this._activeTab = "dry-run";
      this._draft = null;
      this._editingId = null;
      this._render();
    });
    advancedTab.addEventListener("click", () => {
      this._stopDaySimulationPlayback();
      this._activeTab = "advanced";
      this._draft = null;
      this._editingId = null;
      this._render();
    });

    const refresh = root.querySelector("#refresh");
    refresh.disabled = this._loading;
    refresh.addEventListener("click", () => this._refreshStatus());
    const add = root.querySelector("#add");
    add.hidden =
      !this._entry ||
      !["devices", "dry-run"].includes(this._activeTab);
    add.disabled = this._loading;
    add.addEventListener("click", () => {
      this._stopDaySimulationPlayback();
      this._activeTab = "devices";
      this._editingId = null;
      this._draft = {
        profile_id: "",
        device_group_id: "",
        variable_power: false,
        max_power_kw: 1,
      };
      this._render();
    });

    const content = root.querySelector("#content");
    if (!this._entry) {
      content.append(
        this._notice(
          "No Sol Assistant 2 configuration is currently loaded.",
          "muted",
        ),
      );
      return;
    }

    if (this._activeTab === "advanced") {
      content.append(this._renderSettings());
    } else if (this._activeTab === "dry-run") {
      this._renderDryRun(content);
    } else if (this._activeTab === "devices") {
      this._renderDevices(content);
    } else {
      this._renderPriorities(content);
    }
  }

  _renderPriorities(content) {
    if (this._entry.enabled === false) {
      content.append(
        this._notice(
          "Automation is disabled. Sol Assistant 2 is not calculating or controlling any devices.",
          "error",
        ),
      );
    }
    if (this._entry.dry_run_mode) {
      content.append(
        this._notice(
          "Dry-run mode is active. No real Home Assistant entities are being controlled; states shown below are simulated.",
          "success",
        ),
      );
    }
    content.append(this._statusCard());

    const card = document.createElement("section");
    card.className = "card table-wrap";
    const table = document.createElement("table");
    table.innerHTML = `
      <thead><tr>
        <th>Priority</th><th>Preset</th><th>Actions</th>
      </tr></thead>`;
    const body = document.createElement("tbody");

    const availablePresets = [];
    const presetMeta = new Map();
    for (const group of this._entry.variable_groups || []) {
      const groupId = group.deviceId || group.id;
      if (!groupId) continue;
      for (const preset of (group.presets || []).slice(1)) {
        if (preset.name === undefined || preset.name === null) continue;
        const presetId = `${groupId}_${preset.name}`;
        if (!availablePresets.includes(presetId)) {
          availablePresets.push(presetId);
          presetMeta.set(presetId, { max_power_kw: preset.max_power_kw, group_id: groupId });
        }
      }
    }

    (this._entry.devices || []).forEach((profile, index) => {
      const row = document.createElement("tr");
      const isPermEnabled = profile.enabled !== false;
      if (!isPermEnabled) {
        row.style.opacity = "0.55";
      }

      const priorityCell = document.createElement("td");
      priorityCell.textContent = String(index + 1);
      row.append(priorityCell);

      const presetCell = document.createElement("td");
      presetCell.textContent = profile.profile_id;
      const rowWarnings = (this._entry.entity_warnings || []).filter(
        (w) =>
          w.profile_id === profile.profile_id ||
          (w.group_id && profile.profile_id.startsWith(`${w.group_id}:`)),
      );
      if (rowWarnings.length > 0) {
        const warnBadge = document.createElement("span");
        warnBadge.textContent = " ⚠️";
        warnBadge.title = rowWarnings.map((w) => w.message).join("\n");
        warnBadge.style.cursor = "help";
        presetCell.append(warnBadge);
      }
      row.append(presetCell);

      const actionsCell = document.createElement("td");
      const group = document.createElement("div");
      group.className = "actions";
      const isOverrideOpen = this._openOverrideId === profile.profile_id;
      const overrideBtn = this._button(
        "Override",
        () => {
          this._openOverrideId = isOverrideOpen ? null : profile.profile_id;
          this._render();
        },
        this._loading,
      );
      if (isOverrideOpen) {
        overrideBtn.classList.add("active");
      }
      group.append(
        overrideBtn,
        this._button("Up", () => this._move(index, -1), index === 0),
        this._button(
          "Down",
          () => this._move(index, 1),
          index === this._entry.devices.length - 1,
        ),
        this._button(
          "Remove",
          () => {
            const nextDevices = this._entry.devices.filter((_, i) => i !== index);
            this._saveDevices(
              nextDevices,
              `${profile.profile_id} removed from priorities.`,
            );
          },
          this._loading,
        ),
      );
      actionsCell.append(group);
      row.append(actionsCell);
      body.append(row);

      if (isOverrideOpen) {
        const subRow = document.createElement("tr");
        const subCell = document.createElement("td");
        subCell.colSpan = 3;
        const menu = document.createElement("div");
        menu.className = "override-submenu";

        const durationSelect = document.createElement("select");
        durationSelect.setAttribute(
          "aria-label",
          `Override duration for ${profile.profile_id}`,
        );
        const options = [
          { value: "indefinite", label: "Indefinite" },
          { value: "5", label: "5 min" },
          { value: "10", label: "10 min" },
          { value: "20", label: "20 min" },
          { value: "30", label: "30 min" },
          { value: "40", label: "40 min" },
          { value: "50", label: "50 min" },
        ];
        for (let h = 1; h <= 24; h += 1) {
          options.push({ value: String(h * 60), label: `${h}h` });
        }
        for (const optDef of options) {
          const opt = document.createElement("option");
          opt.value = optDef.value;
          opt.textContent = optDef.label;
          durationSelect.append(opt);
        }
        const currentDuration =
          this._overrideDurations[profile.profile_id] ?? "30";
        durationSelect.value = currentDuration;
        durationSelect.disabled = this._loading;
        durationSelect.addEventListener("change", () => {
          this._overrideDurations[profile.profile_id] = durationSelect.value;
        });

        const applyOverride = (enable) => {
          const val = durationSelect.value;
          this._overrideDurations[profile.profile_id] = val;
          this._openOverrideId = null;
          if (val === "indefinite") {
            const nextDevices = this._entry.devices.map((item, i) =>
              i === index ? { ...item, enabled: enable } : item,
            );
            this._saveDevices(
              nextDevices,
              enable
                ? `${profile.profile_id} enabled indefinitely.`
                : `${profile.profile_id} disabled indefinitely.`,
            );
          } else {
            const hours = Number(val) / 60;
            this._setDeviceOverride(profile, enable, hours);
          }
        };

        const enableBtn = this._button(
          "Enable",
          () => applyOverride(true),
          this._loading,
        );
        const disableBtn = this._button(
          "Disable",
          () => applyOverride(false),
          this._loading,
        );
        menu.append(durationSelect, enableBtn, disableBtn);
        subCell.append(menu);
        subRow.append(subCell);
        body.append(subRow);
      }
    });

    table.append(body);
    card.append(table);

    const usedIds = new Set((this._entry.devices || []).map((d) => d.profile_id));
    const addablePresets = availablePresets.filter((id) => !usedIds.has(id));
    const addBar = document.createElement("div");
    addBar.className = "actions";
    addBar.style.marginTop = "14px";
    const addSelect = document.createElement("select");
    addSelect.setAttribute("aria-label", "Preset to add");
    for (const optionId of addablePresets) {
      const opt = document.createElement("option");
      opt.value = optionId;
      opt.textContent = optionId;
      addSelect.append(opt);
    }
    addSelect.disabled = this._loading || addablePresets.length === 0;
    const addBtn = this._button(
      "Add preset",
      () => {
        const presetId = addSelect.value;
        if (!presetId) return;
        const meta = presetMeta.get(presetId) || {};
        const maxPower =
          typeof meta.max_power_kw === "number" && meta.max_power_kw > 0
            ? meta.max_power_kw
            : 1.0;
        const nextDevices = [
          ...(this._entry.devices || []),
          {
            profile_id: presetId,
            device_group_id: meta.group_id || presetId,
            max_power_kw: maxPower,
            entity_id: null,
            mode_value: null,
            enabled: true,
          },
        ];
        this._saveDevices(nextDevices, `${presetId} added to priorities.`);
      },
      this._loading || addablePresets.length === 0,
    );
    addBtn.classList.add("primary");
    addBar.append(addSelect, addBtn);
    if (addablePresets.length === 0) {
      const hint = document.createElement("span");
      hint.className = "muted";
      hint.textContent = "All presets are already in the priority list.";
      addBar.append(hint);
    }
    card.append(addBar);

    content.append(card);
  }

  _renderDevices(content) {
    if (this._entry.enabled === false) {
      content.append(
        this._notice(
          "Automation is disabled. Sol Assistant 2 is not calculating or controlling any devices.",
          "error",
        ),
      );
    }
    if (this._entry.dry_run_mode) {
      content.append(
        this._notice(
          "Dry-run mode is active. No real Home Assistant entities are being controlled; states shown below are simulated.",
          "success",
        ),
      );
    }
    content.append(this._statusCard());
    const entityWarnings = this._entry.entity_warnings || [];
    if (entityWarnings.length > 0) {
      content.append(
        this._notice(
          `⚠️ ${entityWarnings.length} broken or missing entity warning(s) detected in ${this._entry.devices_yaml_path || "hems_devices.yaml"}. Integration is still running; please review and fix the flagged items below.`,
          "error",
        ),
      );
    }
    this._renderVariableGroups(content);
  }

  _renderVariableGroups(content) {
    const groups = this._entry.variable_groups || [];
    const card = document.createElement("section");
    card.className = "card";
    const header = document.createElement("h2");
    header.textContent = "Device Groups";
    card.append(header);

    if (!this._expandedGroups) {
      this._expandedGroups = new Set();
    }
    if (!this._expandedPresets) {
      this._expandedPresets = new Set();
    }

    if (!groups.length) {
      card.append(
        this._notice(
          "No device groups configured yet.",
          "muted",
        ),
      );
      content.append(card);
      return;
    }

    groups.forEach((group, groupIndex) => {
      const groupId = group.deviceId || group.id || `group_${groupIndex + 1}`;
      const groupDetails = document.createElement("details");
      groupDetails.open = this._expandedGroups.has(groupId);
      groupDetails.style.marginBottom = "10px";
      groupDetails.style.border = "1px solid var(--divider-color)";
      groupDetails.style.borderRadius = "6px";
      groupDetails.style.padding = "8px 12px";
      groupDetails.addEventListener("toggle", () => {
        if (groupDetails.open) {
          this._expandedGroups.add(groupId);
        } else {
          this._expandedGroups.delete(groupId);
        }
      });

      const groupSummary = document.createElement("summary");
      groupSummary.style.cursor = "pointer";
      groupSummary.style.fontWeight = "600";
      const presetCount = (group.presets || []).length;
      const groupWarnings = (this._entry.entity_warnings || []).filter(
        (w) => w.group_id === groupId,
      );
      groupSummary.textContent = `${groupWarnings.length ? "⚠️ " : ""}${groupId} — ${presetCount} preset${presetCount === 1 ? "" : "s"}`;
      if (groupWarnings.length) {
        groupSummary.title = groupWarnings.map((w) => w.message).join("\n");
      }
      groupDetails.append(groupSummary);

      if (groupWarnings.length) {
        const warnNotice = this._notice(
          groupWarnings.map((w) => `⚠️ ${w.message}`).join(" | "),
          "error",
        );
        warnNotice.style.marginTop = "8px";
        groupDetails.append(warnNotice);
      }

      const presetsWrap = document.createElement("div");
      presetsWrap.style.marginTop = "10px";
      presetsWrap.style.marginLeft = "12px";

      (group.presets || []).forEach((preset, presetIndex) => {
        const presetDisplayName = preset.name === "" ? "(default)" : preset.name;
        const presetKey = `${groupId}:${preset.name}`;
        const presetDetails = document.createElement("details");
        presetDetails.open = this._expandedPresets.has(presetKey);
        presetDetails.style.marginBottom = "8px";
        presetDetails.style.border = "1px solid var(--divider-color)";
        presetDetails.style.borderRadius = "6px";
        presetDetails.style.padding = "6px 10px";
        presetDetails.addEventListener("toggle", () => {
          if (presetDetails.open) {
            this._expandedPresets.add(presetKey);
          } else {
            this._expandedPresets.delete(presetKey);
          }
        });

        const presetSummary = document.createElement("summary");
        presetSummary.style.cursor = "pointer";
        const powerSuffix =
          preset.max_power_kw !== undefined && preset.max_power_kw !== null
            ? ` — ${preset.max_power_kw} kW`
            : "";
        const actionCount = (preset.actions || []).length;
        presetSummary.textContent = `${presetDisplayName}${powerSuffix} (${actionCount} action${actionCount === 1 ? "" : "s"})`;
        presetDetails.append(presetSummary);

        const editor = document.createElement("div");
        editor.style.marginTop = "8px";
        editor.style.display = "grid";
        editor.style.gap = "8px";

        const nameLabel = document.createElement("label");
        nameLabel.textContent = "Preset name";
        const nameInput = document.createElement("input");
        nameInput.type = "text";
        nameInput.value = preset.name ?? "";
        nameLabel.append(nameInput);
        editor.append(nameLabel);

        const powerLabel = document.createElement("label");
        powerLabel.textContent = "Max power (kW)";
        const powerInput = document.createElement("input");
        powerInput.type = "number";
        powerInput.step = "any";
        powerInput.value =
          preset.max_power_kw === undefined || preset.max_power_kw === null
            ? ""
            : String(preset.max_power_kw);
        powerLabel.append(powerInput);
        editor.append(powerLabel);

        const actionsHeading = document.createElement("div");
        actionsHeading.style.fontWeight = "600";
        actionsHeading.style.marginTop = "4px";
        actionsHeading.textContent = "Actions";
        editor.append(actionsHeading);

        const actionRows = [];
        const actionsContainer = document.createElement("div");
        actionsContainer.style.display = "grid";
        actionsContainer.style.gap = "8px";

        const renderActionRow = (actionObj = {}) => {
          const row = document.createElement("div");
          row.style.border = "1px solid var(--divider-color)";
          row.style.borderRadius = "6px";
          row.style.padding = "8px";
          row.style.display = "grid";
          row.style.gap = "6px";

          const serviceLabel = document.createElement("label");
          serviceLabel.textContent = "Action (service)";
          const serviceInput = document.createElement("input");
          serviceInput.type = "text";
          serviceInput.placeholder = "e.g. switch.turn_on";
          serviceInput.value = actionObj.action || "";
          serviceLabel.append(serviceInput);
          row.append(serviceLabel);

          const entityLabel = document.createElement("label");
          entityLabel.textContent = "Target entity_id";
          const entityInput = document.createElement("input");
          entityInput.type = "text";
          entityInput.placeholder = "e.g. switch.evcharger";
          entityInput.value = (actionObj.target && actionObj.target.entity_id) || "";
          entityLabel.append(entityInput);
          row.append(entityLabel);

          const dataLabel = document.createElement("label");
          dataLabel.textContent = "Data (JSON, optional)";
          const dataInput = document.createElement("input");
          dataInput.type = "text";
          dataInput.placeholder = '{"value": 10}';
          dataInput.value =
            actionObj.data && Object.keys(actionObj.data).length
              ? JSON.stringify(actionObj.data)
              : "";
          dataLabel.append(dataInput);
          row.append(dataLabel);

          const rowEntry = { row, serviceInput, entityInput, dataInput };
          actionRows.push(rowEntry);

          const removeActionBtn = this._button("Remove action", () => {
            const idx = actionRows.indexOf(rowEntry);
            if (idx !== -1) actionRows.splice(idx, 1);
            row.remove();
          });
          row.append(removeActionBtn);

          actionsContainer.append(row);
        };

        (preset.actions || []).forEach((actionObj) => renderActionRow(actionObj));
        editor.append(actionsContainer);

        const addActionBtn = this._button("Add action", () => {
          renderActionRow({ action: "", target: { entity_id: "" } });
        });
        editor.append(addActionBtn);

        const btnRow = document.createElement("div");
        btnRow.className = "actions";
        btnRow.append(
          this._button(
            "Save preset",
            () => {
              const nextActions = [];
              for (const entry of actionRows) {
                const actionName = entry.serviceInput.value.trim();
                if (!actionName) continue;
                const actionObj = {
                  action: actionName,
                  target: { entity_id: entry.entityInput.value.trim() },
                };
                const rawData = entry.dataInput.value.trim();
                if (rawData) {
                  try {
                    const parsed = JSON.parse(rawData);
                    if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
                      actionObj.data = parsed;
                    }
                  } catch {
                    this._error = `Invalid JSON in action data for ${actionName}.`;
                    this._render();
                    return;
                  }
                }
                nextActions.push(actionObj);
              }
              const nextName = nameInput.value.trim();
              const nextPreset = {
                name: nextName,
                actions: nextActions,
              };
              const rawPower = powerInput.value.trim();
              if (rawPower !== "") {
                const num = Number(rawPower);
                if (!Number.isNaN(num)) {
                  nextPreset.max_power_kw = num;
                }
              }
              const nextGroups = groups.map((g, gi) => {
                if (gi !== groupIndex) return g;
                return {
                  ...g,
                  deviceId: groupId,
                  presets: (g.presets || []).map((p, pi) =>
                    pi === presetIndex ? nextPreset : p,
                  ),
                };
              });
              this._expandedPresets.delete(presetKey);
              this._expandedPresets.add(`${groupId}:${nextName}`);
              this._saveVariableGroups(nextGroups, `Preset ${nextName || "(default)"} saved.`);
            },
            this._loading,
          ),
          this._button(
            "Remove preset",
            () => {
              const nextGroups = groups.map((g, gi) => {
                if (gi !== groupIndex) return g;
                return {
                  ...g,
                  deviceId: groupId,
                  presets: (g.presets || []).filter((_, pi) => pi !== presetIndex),
                };
              });
              this._expandedPresets.delete(presetKey);
              this._saveVariableGroups(nextGroups, `Preset ${presetDisplayName} removed.`);
            },
            this._loading,
          ),
        );
        editor.append(btnRow);
        presetDetails.append(editor);
        presetsWrap.append(presetDetails);
      });

      const addBtn = this._button(
        "Add preset",
        () => {
          const newName = `preset_${(group.presets || []).length + 1}`;
          const nextGroups = groups.map((g, gi) => {
            if (gi !== groupIndex) return g;
            return {
              ...g,
              deviceId: groupId,
              presets: [
                ...(g.presets || []),
                { name: newName, max_power_kw: 0, actions: [] },
              ],
            };
          });
          this._expandedGroups.add(groupId);
          this._expandedPresets.add(`${groupId}:${newName}`);
          this._saveVariableGroups(nextGroups, `Preset ${newName} added.`);
        },
        this._loading,
      );
      presetsWrap.append(addBtn);
      groupDetails.append(presetsWrap);
      card.append(groupDetails);
    });

    content.append(card);
  }

  async _saveVariableGroups(variableGroups, successMessage) {
    if (!this._entry || !this._hass) return;
    this._loading = true;
    this._error = null;
    this._message = null;
    this._render();
    try {
      await this._hass.callWS({
        type: "sol_assistant_2/save_variable_groups",
        entry_id: this._entry.entry_id,
        variable_groups: variableGroups,
      });
      this._entry = { ...this._entry, variable_groups: variableGroups };
      this._message = successMessage;
    } catch (err) {
      this._error = err?.message || "Failed to save variable device groups.";
    } finally {
      this._loading = false;
      this._render();
    }
  }

  _renderDeviceTable(content) {
    const card = document.createElement("section");
    card.className = "card table-wrap";
    const table = document.createElement("table");
    table.innerHTML = `
      <thead><tr>
        <th>Priority</th><th>Profile ID</th><th>Entity</th>
        <th>Power (kW)</th><th>${this._entry.dry_run_mode ? "Simulated state" : "Live state"}</th><th>Actions</th>
      </tr></thead>`;
    const body = document.createElement("tbody");
    const enabled = new Set(this._entry.enabled_profile_ids || []);
    const deviceStates = this._entry.device_states || {};
    this._entry.devices.forEach((profile, index) => {
      const row = document.createElement("tr");
      if (enabled.has(profile.profile_id)) {
        row.className = "enabled-device-row";
      }
      const priority = document.createElement("td");
      priority.textContent = String(index + 1);
      row.append(priority);

      const profileId = document.createElement("td");
      const profileLabel = document.createElement("div");
      profileLabel.className = "actions";
      profileLabel.append(document.createTextNode(profile.profile_id));
      profileId.append(profileLabel);
      row.append(profileId);

      const entityCell = document.createElement("td");
      if (profile.entity_id) {
        entityCell.textContent =
          profile.mode_value != null && profile.mode_value !== ""
            ? `${profile.entity_id} (${profile.mode_value})`
            : profile.entity_id;
      } else {
        entityCell.textContent = "Unbound";
        entityCell.className = "muted";
      }
      row.append(entityCell);

      const power = document.createElement("td");
      power.textContent = String(profile.max_power_kw);
      row.append(power);

      const liveState = document.createElement("td");
      const simInfo = deviceStates[profile.profile_id];
      const isEnabled = enabled.has(profile.profile_id);
      if (this._entry.dry_run_mode || simInfo?.simulated) {
        liveState.textContent = isEnabled ? "Enabled (simulated)" : "Not enabled (simulated)";
      } else {
        liveState.textContent = isEnabled ? "Enabled" : "Not enabled";
      }
      row.append(liveState);

      const actions = document.createElement("td");
      const group = document.createElement("div");
      group.className = "actions";
      group.append(
        this._button("Edit", () => {
          this._stopDaySimulationPlayback();
          this._activeTab = "devices";
          this._edit(profile);
        }, this._loading),
        this._button("Up", () => {
          this._stopDaySimulationPlayback();
          this._activeTab = "devices";
          this._move(index, -1);
        }, index === 0),
        this._button(
          "Down",
          () => {
            this._stopDaySimulationPlayback();
            this._activeTab = "devices";
            this._move(index, 1);
          },
          index === this._entry.devices.length - 1,
        ),
      );
      actions.append(group);
      row.append(actions);
      body.append(row);

      if (this._editingId === profile.profile_id && this._draft) {
        const formRow = document.createElement("tr");
        const formCell = document.createElement("td");
        formCell.colSpan = 6;
        formCell.append(this._renderForm());
        formRow.append(formCell);
        body.append(formRow);
      }
    });
    table.append(body);
    card.append(table);
    content.append(card);

    if (this._draft && this._editingId === null) {
      content.append(this._renderForm());
    }
  }

  _renderDryRun(content) {
    const entryChanged = this._dryRunEntryId !== this._entry.entry_id;
    const configSignature = JSON.stringify({
      devices: this._entry.devices,
      settings: this._entry.settings,
    });
    const configChanged = this._dryRunConfigSignature !== configSignature;
    if (entryChanged) {
      const inputs = this._initialDryRunInputs();
      this._dryRunInputs = inputs;
      this._dryRunEntryId = this._entry.entry_id;
    }
    if (entryChanged || configChanged) {
      this._dryRunSession = {
        entryId: this._entry.entry_id,
        enabledProfileIds: [],
      };
      this._dryRunConfigSignature = configSignature;
      this._dryRunResult = null;
      this._dryRunError = "";
      this._daySimulationResult = null;
      this._daySimulationError = "";
      this._stopDaySimulationPlayback();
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
    dayButton.textContent = this._daySimulationPending
      ? "Simulating day..."
      : "Simulate full day";
    dayButton.disabled = this._daySimulationPending;
    dayButton.addEventListener("click", () => {
      this._runDaySimulation(weatherSelect.value);
    });
    dayControls.append(weatherLabel, dayButton);
    section.append(dayControls);
    const dayResults = document.createElement("div");
    dayResults.id = "day-simulation-results";
    dayResults.className = "day-simulation";
    section.append(dayResults);

    const [testYear, initialMonth, initialDay] = this._dryRunInputs.test_date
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
    timeValue.textContent = this._formatDryRunTime(
      this._dryRunInputs.test_time_hours,
    );
    timeHeading.append(timeTitle, timeValue);
    const timeInput = document.createElement("input");
    timeInput.type = "range";
    timeInput.name = "test_time_hours";
    timeInput.min = "0";
    timeInput.max = "24";
    timeInput.step = "0.0166667";
    timeInput.value = String(this._dryRunInputs.test_time_hours);
    timeInput.setAttribute("aria-label", "Test time (24:00 is midnight)");
    timeInput.addEventListener("input", () => {
      this._stopDaySimulationPlayback();
      this._dryRunInputs.test_time_hours = Number(timeInput.value);
      timeValue.textContent = this._formatDryRunTime(
        this._dryRunInputs.test_time_hours,
      );
      this._daySimulationIndex = this._findDaySimulationSampleIndex(
        this._dryRunInputs.test_time_hours,
      );
      this._updateDaySimulationSample();
      this._scheduleDryRun();
    });
    timeLabel.append(timeHeading, timeInput);
    const timeControls = document.createElement("div");
    timeControls.className = "test-time-controls";
    const playButton = document.createElement("button");
    playButton.type = "button";
    playButton.id = "day-simulation-play-toggle";
    playButton.textContent = "Play full-day replay";
    playButton.addEventListener("click", () => {
      if (this._daySimulationPlaying) {
        this._stopDaySimulationPlayback();
        this._updateDaySimulationSample();
      } else {
        this._startDaySimulationPlayback();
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
      this._dryRunInputs.test_date =
        `${testYear}-${String(month).padStart(2, "0")}-${String(selectedDay).padStart(2, "0")}`;
      this._stopDaySimulationPlayback();
      this._daySimulationResult = null;
      this._daySimulationError = "";
      this._renderDaySimulationResults();
      this._scheduleDryRun();
    };
    monthInput.addEventListener("change", updateTestDate);
    daySelect.addEventListener("change", updateTestDate);
    dateTimeGroup.append(dateControls);
    section.append(dateTimeGroup);

    const controls = document.createElement("div");
    controls.className = "range-grid";
    const solarRangeMax = Math.max(
      20,
      Math.ceil(this._dryRunInputs.solar_production_kw),
      Math.ceil(this._entry.settings.algorithm.solar_peak_power_kw || 0),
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
      value.textContent = `${this._dryRunInputs[key].toFixed(1)} ${unit}`;
      heading.append(title, value);

      const slider = document.createElement("input");
      slider.type = "range";
      slider.name = key;
      slider.min = String(min);
      slider.max = String(max);
      slider.step = String(step);
      slider.value = String(this._dryRunInputs[key]);
      slider.setAttribute("aria-label", labelText);
      slider.addEventListener("input", () => {
        this._dryRunInputs[key] = Number(slider.value);
        value.textContent = `${this._dryRunInputs[key].toFixed(1)} ${unit}`;
        this._scheduleDryRun();
      });
      label.append(heading, slider);
      controls.append(label);
    }
    section.append(controls);

    const results = document.createElement("div");
    results.id = "dry-run-results";
    results.className = "simulation-results";
    results.setAttribute("aria-live", "polite");
    section.append(results);
    content.append(section);

    this._renderDryRunResults();
    this._renderDaySimulationResults();
    if (entryChanged || configChanged) {
      this._scheduleDryRun();
    }
  }

  _detectPowerUnit(entityId) {
    const raw = this._hass?.states?.[entityId]?.attributes?.unit_of_measurement;
    if (typeof raw !== "string") {
      return null;
    }
    const unit = raw.trim();
    return Object.hasOwn(DETECTED_POWER_UNIT_SCALES, unit) ? unit : null;
  }

  _initialDryRunInputs() {
    const now = new Date();
    const settings = this._entry.settings;
    const states = this._hass.states || {};
    const readPower = (key) => {
      const entityId = settings.sensor_entities[key];
      const value = Number(states[entityId]?.state);
      const configuredUnit = settings.power_units[key];
      const detectedUnit =
        configuredUnit === "auto" ? this._detectPowerUnit(entityId) : null;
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

  _formatDryRunTime(hours) {
    if (hours === 24) {
      return "24:00";
    }
    const minutes = Math.round(hours * 60);
    return `${String(Math.floor(minutes / 60)).padStart(2, "0")}:${String(minutes % 60).padStart(2, "0")}`;
  }

  async _refreshStatus() {
    if (!this._entry || this._loading) {
      return;
    }
    const entryId = this._entry.entry_id;
    this._loading = true;
    this._render();
    try {
      await this._hass.callWS({
        type: `${DOMAIN}/refresh_status`,
        entry_id: entryId,
      });
      this._loading = false;
      await this._load({ preserveDryRun: true });
    } catch (error) {
      this._error = error.message || "Could not refresh device status.";
    } finally {
      this._loading = false;
      this._render();
    }
  }

  _scheduleDryRun() {
    window.clearTimeout(this._dryRunTimer);
    this._dryRunSequence += 1;
    const sequence = this._dryRunSequence;
    this._dryRunError = "";
    this._dryRunPending = true;
    this._renderDryRunResults();
    this._dryRunTimer = window.setTimeout(
      () => this._runDryRun(sequence),
      180,
    );
  }

  async _runDryRun(sequence) {
    const session = this._dryRunSession;
    const input = { ...this._dryRunInputs };
    this._dryRunQueue = this._dryRunQueue.then(async () => {
      try {
        const result = await this._hass.callWS({
          type: `${DOMAIN}/simulate`,
          entry_id: session.entryId,
          enabled_profile_ids: [...session.enabledProfileIds],
          ...input,
        });
        session.enabledProfileIds = result.enabled_profile_ids;
        if (
          sequence !== this._dryRunSequence ||
          session !== this._dryRunSession
        ) {
          return;
        }
        this._dryRunResult = result;
        this._dryRunInputs.extra_load_kw = result.extra_load_kw;
      } catch (error) {
        if (
          sequence !== this._dryRunSequence ||
          session !== this._dryRunSession
        ) {
          return;
        }
        this._dryRunError = error.message || "Could not calculate the dry run.";
      } finally {
        if (
          sequence === this._dryRunSequence &&
          session === this._dryRunSession
        ) {
          this._dryRunPending = false;
          this._renderDryRunResults();
        }
      }
    });
  }

  _renderDryRunResults() {
    const container = this.shadowRoot.querySelector("#dry-run-results");
    if (!container) {
      return;
    }
    if (this._dryRunError) {
      let error = container.querySelector("#dry-run-error");
      if (!error) {
        error = this._notice(this._dryRunError, "error");
        error.id = "dry-run-error";
        container.prepend(error);
      } else {
        error.textContent = this._dryRunError;
      }
      return;
    }
    container.querySelector("#dry-run-error")?.remove();
    if (this._dryRunPending || !this._dryRunResult) {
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

    const result = this._dryRunResult;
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
    const activeDaySample = this._daySimulationResult?.samples?.[
      this._daySimulationIndex
    ];
    if (activeDaySample) {
      this._updateDryRunMetrics(activeDaySample);
    }

    let table = container.querySelector(".simulation-table");
    if (!table) {
      const heading = document.createElement("h2");
      heading.textContent = "Automatic device preview";
      container.append(heading);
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
      container.append(tableWrap);
    }
    const body = table.tBodies[0];
    const profiles = this._entry.devices;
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
    for (const group of this._entry.variable_groups || []) {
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

  async _runDaySimulation(weatherProfile) {
    this._stopDaySimulationPlayback();
    this._daySimulationError = "";
    this._daySimulationPending = true;
    this._daySimulationIndex = 0;
    this._renderDaySimulationResults();
    const button = this.shadowRoot.querySelector("#day-simulation-run");
    if (button) {
      button.disabled = true;
      button.textContent = "Simulating day...";
    }
    try {
      this._daySimulationResult = await this._hass.callWS({
        type: `${DOMAIN}/simulate_day`,
        entry_id: this._entry.entry_id,
        test_date: this._dryRunInputs.test_date,
        weather_profile: weatherProfile,
        battery_soc_percent: this._dryRunInputs.battery_soc_percent,
        extra_load_kw: this._dryRunInputs.extra_load_kw,
      });
      this._daySimulationIndex = 0;
    } catch (error) {
      this._daySimulationError =
        error.message || "Could not simulate the selected day.";
    } finally {
      this._daySimulationPending = false;
      this._renderDaySimulationResults();
      const currentButton = this.shadowRoot.querySelector("#day-simulation-run");
      if (currentButton) {
        currentButton.disabled = false;
        currentButton.textContent = "Simulate full day";
      }
      if (this._daySimulationResult) {
        this._startDaySimulationPlayback();
      }
    }
  }

  _startDaySimulationPlayback() {
    const samples = this._daySimulationResult?.samples || [];
    if (samples.length < 2 || this._daySimulationPlaying) {
      return;
    }
    if (
      this._daySimulationIndex < 0 ||
      this._daySimulationIndex >= samples.length - 1
    ) {
      this._daySimulationIndex = 0;
    }
    this._daySimulationPlaying = true;
    this._updateDaySimulationPlaybackButton();
    this._daySimulationTimer = setInterval(() => {
      this._daySimulationIndex += 1;
      if (this._daySimulationIndex >= samples.length - 1) {
        this._stopDaySimulationPlayback();
      }
      this._updateDaySimulationSample();
      this._scheduleDryRun();
    }, DAY_SIMULATION_STEP_MS);
    this._updateDaySimulationSample();
    this._scheduleDryRun();
  }

  _stopDaySimulationPlayback() {
    if (this._daySimulationTimer !== null) {
      clearInterval(this._daySimulationTimer);
      this._daySimulationTimer = null;
    }
    this._daySimulationPlaying = false;
    this._updateDaySimulationPlaybackButton();
  }

  _updateDaySimulationPlaybackButton() {
    const button = this.shadowRoot.querySelector(
      "#day-simulation-play-toggle",
    );
    if (!button) {
      return;
    }
    button.textContent = this._daySimulationPlaying
      ? "Pause"
      : "Play full-day replay";
    button.disabled =
      this._daySimulationPending ||
      (this._daySimulationResult?.samples?.length ?? 0) < 2;
  }

  _findDaySimulationSampleIndex(hours) {
    const selectedMinutes = Math.round(hours * 60);
    const samples = this._daySimulationResult?.samples ?? [];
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

  _updateDaySimulationSample() {
    const result = this._daySimulationResult;
    const sample = result?.samples?.[this._daySimulationIndex];
    if (!sample) {
      if (this._dryRunResult) {
        this._updateSimulationPreviewTable(
          this._dryRunResult.enabled_profile_ids,
        );
      }
      this._updateSolarCurveCursor();
      return;
    }
    const hours = Number(sample.time.slice(11, 13));
    const minutes = Number(sample.time.slice(14, 16));
    this._dryRunInputs.test_time_hours = hours + minutes / 60;
    const testTime = this.shadowRoot.querySelector('[name="test_time_hours"]');
    if (testTime) {
      testTime.value = String(this._dryRunInputs.test_time_hours);
      const value = testTime.closest(".range-control")
        ?.querySelector(".range-heading strong");
      if (value) {
        value.textContent = this._formatDryRunTime(
          this._dryRunInputs.test_time_hours,
        );
      }
    }

    for (const [key, rawValue] of [
      ["solar_production_kw", sample.solar_production_kw],
      ["extra_load_kw", sample.extra_load_kw],
      ["battery_soc_percent", sample.battery_soc_percent],
    ]) {
      this._dryRunInputs[key] = rawValue;
      const input = this.shadowRoot.querySelector(`[name="${key}"]`);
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

    this._updateDryRunMetrics(sample);
    this._updateSimulationPreviewTable(sample.enabled_profile_ids);
    this._updateSolarCurveCursor();
  }

  _updateDryRunMetrics(sample) {
    const values = this.shadowRoot.querySelector(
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

  _updateSimulationPreviewTable(enabledProfileIds) {
    const table = this.shadowRoot.querySelector(".simulation-table");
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

  _renderDaySimulationResults() {
    this._updateDaySimulationPlaybackButton();
    const container = this.shadowRoot.querySelector("#day-simulation-results");
    if (!container) {
      return;
    }
    if (this._daySimulationError) {
      container.replaceChildren(this._notice(this._daySimulationError, "error"));
      return;
    }
    if (this._daySimulationPending) {
      container.textContent =
        "Simulating the selected local day in one-minute steps. This is a read-only preview.";
      return;
    }
    const result = this._daySimulationResult;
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
    this._renderSolarProductionCurve(container, result);
    this._daySimulationIndex = Math.min(
      this._daySimulationIndex,
      result.samples.length - 1,
    );
    this._updateDaySimulationSample();
  }

  _renderSolarProductionCurve(container, result) {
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

  _updateSolarCurveCursor() {
    const cursor = this.shadowRoot.querySelector(
      ".solar-production-curve [data-role='cursor']",
    );
    const samples = this._daySimulationResult?.samples ?? [];
    if (!cursor || samples.length < 2) {
      return;
    }
    const left = 52;
    const right = 884;
    const x =
      left +
      ((right - left) * this._daySimulationIndex) / (samples.length - 1);
    cursor.setAttribute("x1", x.toFixed(1));
    cursor.setAttribute("x2", x.toFixed(1));
  }

  _renderForm() {
    const form = document.createElement("form");
    form.className = "card";
    form.innerHTML = `
      <label>Profile ID
        <input name="profile_id" type="text" required autocomplete="off">
      </label>
      <label class="check">
        <input name="variable_power" type="checkbox"> Variable Power
      </label>
      <label id="group-name-field" ${this._draft.variable_power ? "" : "hidden"}>Group name
        <input name="device_group_id" type="text" autocomplete="off">
      </label>
      <label>Maximum power (kW)
        <input name="max_power_kw" type="number" min="0" step="any" required>
      </label>
      <label id="entity-binding-field">Entity (optional)
        <ha-entity-picker id="profile-entity-picker"></ha-entity-picker>
      </label>
      <label id="mode-value-field">Mode value (for input_select / input_number / optional climate hvac_mode)
        <input name="mode_value" type="text" autocomplete="off" placeholder="Optional">
      </label>
      ${this._editingId !== null ? '<section class="manual-control" id="manual-control"></section>' : ""}
      <div class="form-actions">
        <button class="primary" type="submit" ${this._loading ? "disabled" : ""}>Save profile list</button>
        <button type="button" id="cancel">Cancel</button>
        ${this._editingId !== null ? '<button type="button" id="remove">Remove</button>' : ""}
      </div>`;
    const draft = this._draft;
    if (this._loading) {
      for (const field of form.querySelectorAll("input, button")) {
        field.disabled = true;
      }
    }
    const profileId = form.querySelector('[name="profile_id"]');
    profileId.value = draft.profile_id;
    profileId.readOnly = this._editingId !== null;
    const groupName = form.querySelector('[name="device_group_id"]');
    groupName.value = draft.device_group_id || draft.profile_id;
    groupName.required = draft.variable_power;
    form.querySelector('[name="variable_power"]').checked = draft.variable_power;
    form.querySelector('[name="max_power_kw"]').value = draft.max_power_kw;
    const entityPicker = form.querySelector("#profile-entity-picker");
    entityPicker.hass = this._hass;
    entityPicker.includeDomains = SUPPORTED_ENTITY_DOMAINS;
    entityPicker.value = draft.entity_id || "";
    entityPicker.allowCustomEntity = false;
    entityPicker.disabled = this._loading;
    const modeValueInput = form.querySelector('[name="mode_value"]');
    modeValueInput.value =
      draft.mode_value == null ? "" : String(draft.mode_value);

    if (this._editingId !== null) {
      const profile = this._entry.devices.find(
        (item) => item.profile_id === this._editingId,
      );
      if (profile) {
        this._renderManualControl(form.querySelector("#manual-control"), profile);
      }
    }

    const updateDraft = (event) => {
      if (
        event?.target === profileId &&
        groupName.value === this._draft.profile_id
      ) {
        groupName.value = profileId.value;
      }
      this._draft = {
        profile_id: profileId.value,
        device_group_id: groupName.value,
        variable_power: form.querySelector('[name="variable_power"]').checked,
        max_power_kw: form.querySelector('[name="max_power_kw"]').value,
        entity_id: entityPicker.value || null,
        mode_value: modeValueInput.value.trim() || null,
      };
    };
    form.addEventListener("input", updateDraft);
    entityPicker.addEventListener("value-changed", (event) => {
      entityPicker.value = event.detail.value || "";
      updateDraft();
    });
    form
      .querySelector('[name="variable_power"]')
      .addEventListener("change", (event) => {
        const enabled = event.target.checked;
        const groupNameField = form.querySelector("#group-name-field");
        groupNameField.hidden = !enabled;
        groupName.required = enabled;
        if (enabled && !groupName.value) {
          groupName.value = profileId.value;
        }
        updateDraft();
      });
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      const variablePower = form.querySelector('[name="variable_power"]').checked;
      const rawEntityId = (entityPicker.value || "").trim();
      const rawModeValue = modeValueInput.value.trim();
      let modeValue = rawModeValue ? rawModeValue : null;
      if (rawEntityId.startsWith("input_number.") && modeValue !== null) {
        const parsed = Number(modeValue);
        if (Number.isFinite(parsed)) {
          modeValue = parsed;
        }
      }
      const updated = {
        profile_id: profileId.value,
        device_group_id: variablePower ? groupName.value : profileId.value,
        max_power_kw: Number(form.querySelector('[name="max_power_kw"]').value),
        entity_id: rawEntityId || null,
        mode_value: modeValue,
      };
      const profiles = [...this._entry.devices];
      if (this._editingId === null) {
        profiles.push(updated);
      } else {
        const index = profiles.findIndex(
          (profile) => profile.profile_id === this._editingId,
        );
        profiles[index] = updated;
      }
      this._draft = updated;
      this._save(profiles);
    });
    form.querySelector("#cancel").addEventListener("click", () => {
      this._draft = null;
      this._editingId = null;
      this._render();
    });
    if (this._editingId !== null) {
      const profile = this._entry.devices.find(
        (item) => item.profile_id === this._editingId,
      );
      if (profile) {
        form.querySelector("#remove").addEventListener("click", () => {
          this._remove(profile);
        });
      }
    }
    return form;
  }

  _renderManualControl(container, profile) {
    const activeOverride = (this._entry.device_overrides || []).find(
      (item) =>
        item.device_group_id === profile.device_group_id &&
        new Date(item.expires_at).getTime() > Date.now(),
    );
    const heading = document.createElement("h3");
    heading.textContent = "Manual control";
    const description = document.createElement("p");
    description.className = "muted";
    description.textContent =
      `Controls the whole "${profile.device_group_id}" group. Enable pins this profile mode; Disable locks out all modes.`;
    const durationLabel = document.createElement("label");
    durationLabel.textContent = "Duration (hours)";
    const duration = document.createElement("input");
    duration.type = "number";
    duration.className = "override-hours";
    duration.min = "0";
    duration.step = "any";
    duration.value = String(
      this._overrideHours[profile.device_group_id] ??
        this._entry.settings.override_duration_hours,
    );
    duration.disabled = this._loading;
    duration.setAttribute(
      "aria-label",
      `Override duration in hours for ${profile.device_group_id}`,
    );
    const invalidDuration = () =>
      !Number.isFinite(Number(duration.value)) || Number(duration.value) <= 0;
    const enableButton = this._button(
      "Enable",
      () => this._setDeviceOverride(profile, true, Number(duration.value)),
      invalidDuration(),
    );
    const disableButton = this._button(
      "Disable",
      () => this._setDeviceOverride(profile, false, Number(duration.value)),
      invalidDuration(),
    );
    duration.addEventListener("input", () => {
      this._overrideHours[profile.device_group_id] = duration.value;
      enableButton.disabled = this._loading || invalidDuration();
      disableButton.disabled = this._loading || invalidDuration();
    });
    durationLabel.append(duration);

    const state = document.createElement("p");
    state.className = "override-state";
    if (activeOverride) {
      const expires = new Date(activeOverride.expires_at).toLocaleString();
      state.textContent = activeOverride.enabled
        ? `Manually enabled as ${activeOverride.profile_id} until ${expires}`
        : `Manually disabled until ${expires}`;
    } else {
      state.textContent = "Automatic management is active.";
    }

    const actions = document.createElement("div");
    actions.className = "actions";
    actions.append(enableButton, disableButton);
    container.append(heading, description, durationLabel, state, actions);
  }

  _statusCard() {
    const card = document.createElement("section");
    card.className = "card status";
    const switchLabel = document.createElement("label");
    switchLabel.className = "check";
    const switchInput = document.createElement("input");
    switchInput.type = "checkbox";
    switchInput.id = "main-automation-switch";
    switchInput.checked = this._entry.enabled !== false;
    switchInput.disabled = this._loading;
    switchInput.addEventListener("change", () => {
      this._saveSettings({
        ...this._entry.settings,
        enabled: switchInput.checked,
      });
    });
    switchLabel.append(
      switchInput,
      document.createTextNode("Automation enabled"),
    );
    card.append(switchLabel);
    const lastUpdated = this._entry.last_updated
      ? new Date(this._entry.last_updated).toLocaleString()
      : "Never";
    const time = document.createElement("p");
    time.className = "muted";
    time.textContent = `Last successful update: ${lastUpdated}`;
    card.append(time);
    return card;
  }

  _renderSettings() {
    const settings = this._settingsDraft || this._entry.settings;
    let coordinatesEdited = false;
    const form = document.createElement("form");
    form.className = "card settings-section";
    form.innerHTML = `
      <h2>ADVANCED SETTINGS</h2>
      <div class="settings-grid" id="settings-fields"></div>
      <div class="form-actions">
        <button class="primary" type="submit" ${this._loading ? "disabled" : ""}>Save settings</button>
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
      input.disabled = this._loading;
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
    const dryRunLabel = document.createElement("label");
    dryRunLabel.className = "check";
    const dryRunCheckbox = document.createElement("input");
    dryRunCheckbox.name = "dry_run_mode";
    dryRunCheckbox.type = "checkbox";
    dryRunCheckbox.checked = Boolean(settings.dry_run_mode);
    dryRunCheckbox.disabled = this._loading;
    dryRunLabel.append(
      dryRunCheckbox,
      document.createTextNode("Live dry-run / simulation mode (never call real HA services)"),
    );
    fields.append(dryRunLabel);
    const locationGroup = createSettingsGroup("Location and panel tilt");
    addInput(
      "latitude",
      "Latitude currently used (change to override)",
      settings.latitude ?? this._entry.effective_coordinates.latitude,
      { min: -90, max: 90, required: false, container: locationGroup.fields },
    );
    addInput(
      "longitude",
      "Longitude currently used (change to override)",
      settings.longitude ?? this._entry.effective_coordinates.longitude,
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
    strategySelect.disabled = this._loading;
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
    for (const [key, labelText, domain] of ENTITY_FIELDS) {
      const sensorGroup = createSettingsGroup(labelText);
      const label = document.createElement("label");
      label.textContent = labelText;
      const picker = document.createElement("ha-entity-picker");
      picker.hass = this._hass;
      picker.value = settings.sensor_entities[key];
      picker.includeDomains = [domain];
      picker.required = true;
      picker.disabled = this._loading;
      let updateAutoOption = null;
      picker.addEventListener("value-changed", () => {
        updateAutoOption?.();
        this._settingsDraft = readForm();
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
        unitSelect.disabled = this._loading;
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
          const detected = this._detectPowerUnit(picker.value);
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
      dry_run_mode: form.elements.namedItem("dry_run_mode").checked,
      latitude: coordinatesEdited || settings.latitude != null
        ? form.elements.namedItem("latitude").value
        : null,
      longitude: coordinatesEdited || settings.longitude != null
        ? form.elements.namedItem("longitude").value
        : null,
      panel_tilt_degrees: form.elements.namedItem("panel_tilt_degrees").value,
      sensor_entities: Object.fromEntries(
        ENTITY_FIELDS.map(([key]) => [key, entityPickers.get(key).value || ""]),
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
      this._settingsDraft = readForm();
    });
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      const raw = readForm();
      const updated = {
        ...raw,
        state_of_charge_scale: Number(raw.state_of_charge_scale),
        override_duration_hours: Number(raw.override_duration_hours),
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
      this._settingsDraft = updated;
      this._saveSettings(updated);
    });
    return form;
  }

  async _saveSettings(settings) {
    this._error = "";
    this._message = "";
    this._loading = true;
    this._render();
    try {
      await this._hass.callWS({
        type: `${DOMAIN}/save_settings`,
        entry_id: this._entry.entry_id,
        settings,
      });
      this._settingsDraft = null;
      this._message = "Settings saved.";
      this._loading = false;
      await this._load();
    } catch (error) {
      this._error = error.message || "Could not save settings.";
      this._render();
    } finally {
      this._loading = false;
      this._render();
    }
  }

  _isStatusFresh() {
    return (
      Boolean(this._entry.last_updated) &&
      Date.now() - new Date(this._entry.last_updated).getTime() <= 180000
    );
  }

  async _saveDevices(profiles, successMessage = "Device profiles saved.") {
    return this._save(profiles, successMessage);
  }

  async _save(profiles, successMessage = "Device profiles saved.") {
    this._error = "";
    this._message = "";
    this._loading = true;
    this._render();
    try {
      await this._hass.callWS({
        type: `${DOMAIN}/save_devices`,
        entry_id: this._entry.entry_id,
        devices: profiles,
      });
      this._draft = null;
      this._editingId = null;
      this._message = successMessage;
      this._loading = false;
      await this._load();
    } catch (error) {
      this._error = error.message || "Could not save device profiles.";
      this._render();
    } finally {
      this._loading = false;
      this._render();
    }
  }

  async _setDeviceOverride(profile, enabled, hours) {
    this._error = "";
    this._message = "";
    this._loading = true;
    this._render();
    try {
      await this._hass.callWS({
        type: `${DOMAIN}/set_device_override`,
        entry_id: this._entry.entry_id,
        profile_id: profile.profile_id,
        enabled,
        hours,
      });
      this._loading = false;
      this._message = enabled
        ? `${profile.device_group_id} is manually enabled for ${hours} hour(s).`
        : `${profile.device_group_id} is manually disabled for ${hours} hour(s).`;
      await this._load();
    } catch (error) {
      this._error = error.message || "Could not set the device override.";
    } finally {
      this._loading = false;
      this._render();
    }
  }

  _move(index, offset) {
    const profiles = [...this._entry.devices];
    [profiles[index], profiles[index + offset]] = [
      profiles[index + offset],
      profiles[index],
    ];
    this._save(profiles);
  }

  _edit(profile) {
    this._editingId = profile.profile_id;
    this._draft = {
      ...profile,
      entity_id: profile.entity_id ?? null,
      mode_value: profile.mode_value ?? null,
      variable_power: profile.device_group_id !== profile.profile_id,
    };
    this._render();
  }

  _remove(profile) {
    if (!window.confirm(`Remove profile "${profile.profile_id}"?`)) {
      return;
    }
    this._save(
      this._entry.devices.filter(
        (item) => item.profile_id !== profile.profile_id,
      ),
    );
  }

  _button(label, action, disabled = false) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = label;
    button.disabled = disabled || this._loading;
    button.addEventListener("click", action);
    return button;
  }

  _notice(message, kind) {
    const element = document.createElement("div");
    element.className = `notice ${kind}`;
    element.textContent = message;
    return element;
  }
}

customElements.define("sol-assistant-2-panel", SolAssistant2Panel);
