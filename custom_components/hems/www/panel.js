import {
  DETECTED_POWER_UNIT_SCALES,
  DOMAIN,
  PANEL_STYLES,
} from "./constants.js";
import {
  ensureLocaleLoaded,
  getLanguage,
  isLocaleLoaded,
  translate,
} from "./i18n.js";
import { renderAdvancedSettings } from "./advanced_settings_tab.js";
import { renderDevices } from "./devices_tab.js";
import {
  renderPriorities,
  updatePrioritiesLive,
} from "./priorities_tab.js";
import { renderSettings } from "./settings_tab.js";
import {
  renderDryRun,
  stopDaySimulationPlayback,
} from "./simulator_tab.js";

class HemsPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._entries = [];
    this._selectedEntryId = "";
    this._message = "";
    this._error = "";
    this._loading = false;
    this._overrideDurations = {};
    this._openOverrideId = null;
    this._settingsDraft = null;
    this._activeTab =
      window.sessionStorage.getItem(`${DOMAIN}_active_tab`) || "priorities";
    this._eventUnsubscribe = null;
    this._dryRunInputs = null;
    this._dryRunEntryId = "";
    this._dryRunConfigSignature = "";
    this._daySimulationResult = null;
    this._daySimulationError = "";
    this._daySimulationPending = false;
    this._daySimulationIndex = 0;
    this._daySimulationPlaying = false;
    this._daySimulationTimer = null;
    this._historyByEntry = {};
    this._historyLoading = new Set();
    this._lastHistoryFetch = {};
    this._historyRefreshTimer = null;
    this._localeLang = "en";
    this._onVisibilityChange = () => {
      if (
        document.visibilityState === "visible" &&
        this._activeTab === "priorities" &&
        this._selectedEntryId
      ) {
        this._fetchHistory(this._selectedEntryId);
      }
    };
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
    const nextLang = getLanguage(hass);
    if (nextLang !== this._localeLang) {
      this._localeLang = nextLang;
      if (!isLocaleLoaded(nextLang)) {
        ensureLocaleLoaded(hass).then(() => {
          if (this.isConnected && this._started) {
            this._render();
          }
        });
      } else if (this.isConnected && this._started) {
        this._render();
      }
    }
    this._start();
  }

  _t(key, params = null) {
    return translate(this._hass, key, params);
  }

  _start() {
    if (!this.isConnected || !this._hass) {
      return;
    }
    if (this._started) {
      return;
    }
    this._started = true;
    this._localeLang = getLanguage(this._hass);
    ensureLocaleLoaded(this._hass).then(() => {
      if (this.isConnected && this._started) {
        this._render();
      }
    });
    document.addEventListener("visibilitychange", this._onVisibilityChange);
    this._historyRefreshTimer = setInterval(() => {
      if (this._activeTab === "priorities" && this._selectedEntryId) {
        this._fetchHistory(this._selectedEntryId, { force: true });
      }
    }, 300_000);
    this._load();
    this._subscribe();
  }

  disconnectedCallback() {
    this._eventUnsubscribe?.();
    this._stopDaySimulationPlayback();
    document.removeEventListener("visibilitychange", this._onVisibilityChange);
    if (this._historyRefreshTimer !== null) {
      clearInterval(this._historyRefreshTimer);
      this._historyRefreshTimer = null;
    }
    this._started = false;
  }

  get _entry() {
    return this._entries.find(
      (entry) => entry.entry_id === this._selectedEntryId,
    );
  }

  get _isAdmin() {
    return Boolean(this._hass?.user?.is_admin);
  }

  async _load() {
    if (!this._hass || this._loading) {
      return;
    }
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
      this._error = error.message || this._t("panel.load_error");
    } finally {
      this._loading = false;
      this._render();
      if (loaded && this._activeTab === "priorities" && this._selectedEntryId) {
        this._fetchHistory(this._selectedEntryId, { force: true });
      }
    }
  }

  async _fetchHistory(entryId, { force = false } = {}) {
    if (!this._hass || !entryId || this._historyLoading.has(entryId)) {
      return;
    }
    const lastFetch = this._lastHistoryFetch[entryId] || 0;
    if (!force && Date.now() - lastFetch < 60_000 && this._historyByEntry[entryId]) {
      return;
    }
    this._historyLoading.add(entryId);
    try {
      const history = await this._hass.callWS({
        type: `${DOMAIN}/get_history`,
        entry_id: entryId,
      });
      this._historyByEntry[entryId] = history;
      this._lastHistoryFetch[entryId] = Date.now();
      if (entryId === this._selectedEntryId && this._activeTab === "priorities") {
        updatePrioritiesLive(this);
      }
    } catch (_error) {
      // Keep existing cached history on transient errors.
    } finally {
      this._historyLoading.delete(entryId);
    }
  }

  _applyLiveHistoryUpdate(entry, eventData) {
    const entryId = entry.entry_id;
    const history = this._historyByEntry[entryId];
    if (!history) {
      return;
    }
    const ts =
      typeof eventData.timestamp === "number"
        ? Math.floor(eventData.timestamp)
        : Math.floor(Date.now() / 1000);
    const cutoff = ts - 86400;
    history.window_end = Math.max(history.window_end || ts, ts);
    history.window_start = history.window_end - 86400;

    // Update coverage
    const covList = Array.isArray(history.coverage) ? history.coverage : [];
    const covStatus =
      entry.enabled === false
        ? null
        : entry.sensor_warnings?.length
          ? "unhealthy"
          : "ok";
    if (covStatus === null) {
      if (covList.length && covList[covList.length - 1].end === null) {
        covList[covList.length - 1].end = ts;
      }
    } else if (
      covList.length &&
      covList[covList.length - 1].status === covStatus &&
      covList[covList.length - 1].end >= ts - 180
    ) {
      covList[covList.length - 1].end = ts;
    } else {
      if (covList.length && covList[covList.length - 1].end > ts) {
        covList[covList.length - 1].end = ts;
      }
      covList.push({ start: ts, end: ts, status: covStatus });
    }
    history.coverage = covList.filter((seg) => seg.end > cutoff);

    // Update intervals
    const intervals = history.intervals || {};
    const enabledSet = new Set(entry.enabled_profile_ids || []);
    const allPids = new Set([...Object.keys(intervals), ...enabledSet]);
    for (const pid of allPids) {
      const segs = Array.isArray(intervals[pid]) ? intervals[pid] : [];
      const last = segs[segs.length - 1];
      if (entry.enabled !== false && enabledSet.has(pid)) {
        if (last && last.end >= ts - 180) {
          last.end = ts;
        } else {
          segs.push({ start: ts, end: ts });
        }
      }
      const kept = segs.filter((seg) => seg.end > cutoff);
      if (kept.length) {
        intervals[pid] = kept;
      } else {
        delete intervals[pid];
      }
    }
    history.intervals = intervals;

    // Append sample if >= 60s since last sample and automation enabled
    if (entry.enabled !== false && eventData.instant_values) {
      const samples = Array.isArray(history.samples) ? history.samples : [];
      const lastSample = samples[samples.length - 1];
      if (!lastSample || ts - lastSample.t >= 60) {
        const iv = eventData.instant_values;
        samples.push({
          t: ts,
          p: iv.solar_production_kw ?? null,
          d: iv.weighted_debit_kw ?? null,
          i: iv.import_from_grid_kw ?? null,
          e: iv.export_to_grid_kw ?? null,
          c: iv.battery_charging_kw ?? null,
          x: iv.battery_discharging_kw ?? null,
        });
      }
      // Keep 1 anchor sample before cutoff
      let firstIn = 0;
      while (firstIn < samples.length && samples[firstIn].t < cutoff) {
        firstIn += 1;
      }
      const keepFrom = Math.max(0, firstIn - 1);
      history.samples = keepFrom > 0 ? samples.slice(keepFrom) : samples;
    }
  }

  async _subscribe() {
    try {
      const unsubscribe = await this._hass.connection.subscribeMessage(
        (data) => {
          const entry = this._entries.find(
            (item) => item.entry_id === data.entry_id,
          );
          if (!entry) {
            return;
          }
          entry.enabled_profile_ids = data.enabled_profile_ids;
          entry.enabled_device_power_kw = data.enabled_device_power_kw;
          if ("enabled" in data) {
            entry.enabled = data.enabled;
          }
          if ("device_states" in data) {
            entry.device_states = data.device_states;
          }
          if ("sensor_warnings" in data) {
            entry.sensor_warnings = data.sensor_warnings;
          }
          if ("effective_coordinates" in data) {
            entry.effective_coordinates = data.effective_coordinates;
          }
          let coordinatesFlagChanged = false;
          if ("using_default_coordinates" in data) {
            coordinatesFlagChanged =
              entry.using_default_coordinates !== data.using_default_coordinates;
            entry.using_default_coordinates = data.using_default_coordinates;
          }
          if ("instant_values" in data) {
            entry.instant_values = data.instant_values;
          }
          entry.available = true;
          entry.last_updated = data.last_updated;
          this._applyLiveHistoryUpdate(entry, data);
          if (entry.entry_id === this._selectedEntryId) {
            if (coordinatesFlagChanged) {
              this._render();
            } else if (this._activeTab === "priorities") {
              updatePrioritiesLive(this);
            }
          }
        },
        { type: `${DOMAIN}/subscribe_status` },
      );
      if (this.isConnected) {
        this._eventUnsubscribe = unsubscribe;
      } else {
        unsubscribe();
      }
    } catch (error) {
      this._error = error.message || this._t("panel.subscribe_error");
      this._render();
    }
  }

  _render() {
    const root = this.shadowRoot;
    root.innerHTML = `
      <style>${PANEL_STYLES}</style>
      <main>
        <h1>${this._t("panel.title")}</h1>
        <div class="toolbar">
          <label class="entry-selector">${this._t("panel.configuration")}
            <select id="entry-selector"></select>
          </label>
        </div>
        <nav class="tabs" aria-label="${this._t("panel.nav_label")}">
          <button type="button" id="priorities-tab">${this._t("panel.tab_priorities")}</button>
          <button type="button" id="devices-tab">${this._t("panel.tab_devices")}</button>
          <button type="button" id="advanced-tab">${this._t("panel.tab_settings")}</button>
          <button type="button" id="advanced-settings-tab">${this._t("panel.tab_advanced_settings")}</button>
          <button type="button" id="dry-run-tab">${this._t("panel.tab_simulator")}</button>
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
    if (this._entry?.using_default_coordinates) {
      const lat = Number(this._entry.effective_coordinates?.latitude ?? 0).toFixed(2);
      const lon = Number(this._entry.effective_coordinates?.longitude ?? 0).toFixed(2);
      notice.append(
        this._notice(
          `⚠️ ${this._t("panel.default_coordinates_warning", {
            latitude: lat,
            longitude: lon,
          })}`,
          "warning",
        ),
      );
    }

    const selector = root.querySelector("#entry-selector");
    selector.replaceChildren();
    for (const entry of this._entries) {
      const option = document.createElement("option");
      option.value = entry.entry_id;
      option.textContent = entry.title;
      selector.append(option);
    }
    selector.closest(".toolbar").hidden = this._entries.length < 2;
    selector.value = this._selectedEntryId;
    selector.disabled = this._loading || this._entries.length < 2;
    selector.addEventListener("change", () => {
      this._stopDaySimulationPlayback();
      this._selectedEntryId = selector.value;
      this._settingsDraft = null;
      this._activeTab = "priorities";
      window.sessionStorage.setItem(`${DOMAIN}_active_tab`, this._activeTab);
      this._render();
      this._fetchHistory(this._selectedEntryId, { force: true });
    });

    const isAdmin = this._isAdmin;
    if (!isAdmin && this._activeTab !== "priorities") {
      this._activeTab = "priorities";
      window.sessionStorage.setItem(`${DOMAIN}_active_tab`, this._activeTab);
    }

    const prioritiesTab = root.querySelector("#priorities-tab");
    const devicesTab = root.querySelector("#devices-tab");
    const dryRunTab = root.querySelector("#dry-run-tab");
    const advancedTab = root.querySelector("#advanced-tab");
    const advancedSettingsTab = root.querySelector("#advanced-settings-tab");
    root.querySelector(".tabs").hidden = !isAdmin;
    prioritiesTab.classList.toggle("active", this._activeTab === "priorities");
    devicesTab.classList.toggle("active", this._activeTab === "devices");
    dryRunTab.classList.toggle("active", this._activeTab === "dry-run");
    advancedTab.classList.toggle("active", this._activeTab === "advanced");
    advancedSettingsTab.classList.toggle(
      "active",
      this._activeTab === "advanced-settings",
    );
    prioritiesTab.addEventListener("click", () => {
      this._stopDaySimulationPlayback();
      this._activeTab = "priorities";
      window.sessionStorage.setItem(`${DOMAIN}_active_tab`, this._activeTab);
      this._render();
      this._fetchHistory(this._selectedEntryId, { force: true });
    });
    devicesTab.addEventListener("click", () => {
      this._stopDaySimulationPlayback();
      this._activeTab = "devices";
      window.sessionStorage.setItem(`${DOMAIN}_active_tab`, this._activeTab);
      this._render();
    });
    dryRunTab.addEventListener("click", () => {
      this._activeTab = "dry-run";
      window.sessionStorage.setItem(`${DOMAIN}_active_tab`, this._activeTab);
      this._render();
    });
    advancedTab.addEventListener("click", () => {
      this._stopDaySimulationPlayback();
      this._activeTab = "advanced";
      window.sessionStorage.setItem(`${DOMAIN}_active_tab`, this._activeTab);
      this._render();
    });
    advancedSettingsTab.addEventListener("click", () => {
      this._stopDaySimulationPlayback();
      this._activeTab = "advanced-settings";
      window.sessionStorage.setItem(`${DOMAIN}_active_tab`, this._activeTab);
      this._render();
    });

    const content = root.querySelector("#content");
    if (!this._entry) {
      content.append(
        this._notice(
          this._t("panel.no_config"),
          "muted",
        ),
      );
      return;
    }

    if (this._activeTab === "advanced") {
      content.append(renderSettings(this));
    } else if (this._activeTab === "advanced-settings") {
      content.append(renderAdvancedSettings(this));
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
      this._error = err?.message || this._t("panel.save_groups_error");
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
      document.createTextNode(this._t("status.automation_enabled")),
    );
    card.append(switchLabel);
    const lastUpdated = this._entry.last_updated
      ? new Date(this._entry.last_updated).toLocaleString()
      : this._t("status.never");
    const time = document.createElement("p");
    time.className = "muted";
    time.textContent = this._t("status.last_successful_update", {
      time: lastUpdated,
    });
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
      this._message = this._t("panel.save_settings_success");
      this._loading = false;
      await this._load();
    } catch (error) {
      this._error = error.message || this._t("panel.save_settings_error");
      this._render();
    } finally {
      this._loading = false;
      this._render();
    }
  }

  async _saveDevices(profiles, successMessage = null) {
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
      this._message = successMessage ?? this._t("panel.save_devices_success");
      this._loading = false;
      await this._load();
    } catch (error) {
      this._error = error.message || this._t("panel.save_devices_error");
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
      if (hours === null) {
        this._message = enabled
          ? this._t("panel.override_on_permanent_success", {
              group: profile.device_group_id,
            })
          : this._t("panel.override_off_permanent_success", {
              group: profile.device_group_id,
            });
      } else {
        const totalMinutes = Math.round(Number(hours) * 60);
        const formattedDuration = `${Math.floor(totalMinutes / 60)}:${String(totalMinutes % 60).padStart(2, "0")}`;
        this._message = enabled
          ? this._t("panel.override_on_success", {
              group: profile.device_group_id,
              duration: formattedDuration,
            })
          : this._t("panel.override_off_success", {
              group: profile.device_group_id,
              duration: formattedDuration,
            });
      }
      await this._load();
    } catch (error) {
      this._error = error.message || this._t("panel.override_error");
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
    this._saveDevices(profiles);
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
