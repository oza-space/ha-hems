import {
  DETECTED_POWER_UNIT_SCALES,
  DOMAIN,
  PANEL_STYLES,
  STATUS_EVENT,
} from "./constants.js";
import { renderDevices } from "./devices_tab.js";
import { renderPriorities } from "./priorities_tab.js";
import { renderSettings } from "./settings_tab.js";
import {
  renderDryRun,
  renderDryRunResults,
  stopDaySimulationPlayback,
} from "./simulator_tab.js";

class HemsPanel extends HTMLElement {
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
    this._activeTab =
      window.sessionStorage.getItem(`${DOMAIN}_active_tab`) || "devices";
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
      this._error = error.message || "Could not load Home Energy Management System settings.";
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
      <style>${PANEL_STYLES}</style>
      <main>
        <h1>Home Energy Management System</h1>
        <div class="toolbar">
          <label class="entry-selector">Configuration
            <select id="entry-selector"></select>
          </label>
          <div class="actions">
            <button id="refresh">Refresh status</button>
            <button id="add" class="primary">Add profile</button>
          </div>
        </div>
        <nav class="tabs" aria-label="Home Energy Management System settings">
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
      window.sessionStorage.setItem(`${DOMAIN}_active_tab`, this._activeTab);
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
      window.sessionStorage.setItem(`${DOMAIN}_active_tab`, this._activeTab);
      this._draft = null;
      this._editingId = null;
      this._render();
    });
    devicesTab.addEventListener("click", () => {
      this._stopDaySimulationPlayback();
      this._activeTab = "devices";
      window.sessionStorage.setItem(`${DOMAIN}_active_tab`, this._activeTab);
      this._draft = null;
      this._editingId = null;
      this._render();
    });
    dryRunTab.addEventListener("click", () => {
      this._activeTab = "dry-run";
      window.sessionStorage.setItem(`${DOMAIN}_active_tab`, this._activeTab);
      this._draft = null;
      this._editingId = null;
      this._render();
    });
    advancedTab.addEventListener("click", () => {
      this._stopDaySimulationPlayback();
      this._activeTab = "advanced";
      window.sessionStorage.setItem(`${DOMAIN}_active_tab`, this._activeTab);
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
          "No Home Energy Management System configuration is currently loaded.",
          "muted",
        ),
      );
      return;
    }

    if (this._activeTab === "advanced") {
      content.append(renderSettings(this));
    } else if (this._activeTab === "dry-run") {
      renderDryRun(this, content);
    } else if (this._activeTab === "devices") {
      renderDevices(this, content);
    } else {
      renderPriorities(this, content);
    }
  }

  _stopDaySimulationPlayback() {
    stopDaySimulationPlayback(this);
  }

  async _saveVariableGroups(variableGroups, successMessage) {
    if (!this._entry || !this._hass) return;
    this._loading = true;
    this._error = null;
    this._message = null;
    this._render();
    try {
      const result = await this._hass.callWS({
        type: `${DOMAIN}/save_variable_groups`,
        entry_id: this._entry.entry_id,
        variable_groups: variableGroups,
      });
      this._entries = this._entries.map((item) =>
        item.entry_id === this._entry.entry_id
          ? {
              ...item,
              variable_groups: variableGroups,
              devices: Array.isArray(result?.devices)
                ? result.devices
                : item.devices,
              entity_warnings: Array.isArray(result?.entity_warnings)
                ? result.entity_warnings
                : item.entity_warnings,
            }
          : item,
      );
      this._message = successMessage;
    } catch (err) {
      this._error = err?.message || "Failed to save variable device groups.";
    } finally {
      this._loading = false;
      this._render();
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
    renderDryRunResults(this);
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
          renderDryRunResults(this);
        }
      }
    });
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

  async _applyDeviceAction(profile, enabled) {
    try {
      await this._hass.callWS({
        type: `${DOMAIN}/apply_device_action`,
        entry_id: this._entry.entry_id,
        profile_id: profile.profile_id,
        enabled,
      });
    } catch (error) {
      this._error = error.message || "Could not execute device action.";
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
      const totalMinutes = Math.round(Number(hours) * 60);
      const formattedDuration = `${Math.floor(totalMinutes / 60)}:${String(totalMinutes % 60).padStart(2, "0")}`;
      this._message = enabled
        ? `${profile.device_group_id} turned On and excluded from automation for ${formattedDuration}.`
        : `${profile.device_group_id} turned Off and excluded from automation for ${formattedDuration}.`;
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

customElements.define("hems-panel", HemsPanel);
