import { SUPPORTED_ENTITY_DOMAINS } from "./constants.js";

export function renderDevices(panel, content) {
  if (panel._entry.enabled === false) {
    content.append(
      panel._notice(
        "Automation is disabled. Home Energy Management System is not calculating or controlling any devices.",
        "error",
      ),
    );
  }
  if (panel._entry.dry_run_mode) {
    content.append(
      panel._notice(
        "Dry-run mode is active. No real Home Assistant entities are being controlled; states shown below are simulated.",
        "success",
      ),
    );
  }
  content.append(panel._statusCard());
  const entityWarnings = panel._entry.entity_warnings || [];
  if (entityWarnings.length > 0) {
    const knownGroupIds = new Set(
      (panel._entry.variable_groups || []).map(
        (g, i) => g.deviceId || g.id || `group_${i + 1}`,
      ),
    );
    const unmatchedWarnings = entityWarnings.filter(
      (w) => !w.group_id || !knownGroupIds.has(w.group_id),
    );
    const details = unmatchedWarnings.length
      ? ` Unmatched: ${unmatchedWarnings.map((w) => w.message).join(" | ")}`
      : "";
    content.append(
      panel._notice(
        `⚠️ ${entityWarnings.length} broken or missing entity warning(s) detected in ${panel._entry.devices_yaml_path || "hems_config.yaml"}. Integration is still running; please review and fix the flagged items below.${details}`,
        "error",
      ),
    );
  }
  renderVariableGroups(panel, content);
}

export function renderVariableGroups(panel, content) {
  const groups = panel._entry.variable_groups || [];
  const card = document.createElement("section");
  card.className = "card";
  const headerRow = document.createElement("div");
  headerRow.className = "actions";
  headerRow.style.justifyContent = "space-between";
  headerRow.style.alignItems = "center";
  headerRow.style.marginBottom = "10px";
  const header = document.createElement("h2");
  header.style.margin = "0";
  header.textContent = "Device Groups";
  const addGroupBtn = panel._button(
    "Add device",
    () => {
      panel._addingGroup = !panel._addingGroup;
      panel._render();
    },
    panel._loading,
  );
  addGroupBtn.className = "primary";
  headerRow.append(header, addGroupBtn);
  card.append(headerRow);

  if (panel._addingGroup) {
    const existingIds = new Set(
      groups.map((g, i) => g.deviceId || g.id || `group_${i + 1}`),
    );
    let nextIndex = groups.length + 1;
    let defaultGroupId = `device_${nextIndex}`;
    while (existingIds.has(defaultGroupId)) {
      nextIndex += 1;
      defaultGroupId = `device_${nextIndex}`;
    }

    const addForm = document.createElement("div");
    addForm.style.marginBottom = "12px";
    addForm.style.border = "1px solid var(--divider-color)";
    addForm.style.borderRadius = "6px";
    addForm.style.padding = "10px 12px";
    addForm.style.display = "grid";
    addForm.style.gap = "8px";

    const idLabel = document.createElement("label");
    idLabel.textContent = "Device ID";
    const idInput = document.createElement("input");
    idInput.type = "text";
    idInput.value = defaultGroupId;
    idInput.autocomplete = "off";
    idLabel.append(idInput);
    addForm.append(idLabel);

    const entityLabel = document.createElement("label");
    entityLabel.textContent = "Entity to manage (optional)";
    const entityPicker = document.createElement("ha-entity-picker");
    entityPicker.hass = panel._hass;
    entityPicker.allowCustomEntity = true;
    entityLabel.append(entityPicker);
    addForm.append(entityLabel);

    const formActions = document.createElement("div");
    formActions.className = "actions";
    const createBtn = panel._button(
      "Create device",
      () => {
        const newGroupId = idInput.value.trim();
        if (!newGroupId) {
          panel._error = "Device ID cannot be empty.";
          panel._render();
          return;
        }
        if (existingIds.has(newGroupId)) {
          panel._error = `Device ID "${newGroupId}" already exists.`;
          panel._render();
          return;
        }
        const entityId = (entityPicker.value || "").trim();
        let offActions = [];
        let onActions = [];
        if (entityId) {
          const domain = entityId.includes(".") ? entityId.split(".")[0] : "";
          const domainServices = domain && panel._hass?.services?.[domain];
          const offAction = domainServices?.turn_off
            ? `${domain}.turn_off`
            : "homeassistant.turn_off";
          const onAction = domainServices?.turn_on
            ? `${domain}.turn_on`
            : "homeassistant.turn_on";
          offActions = [{ action: offAction, target: { entity_id: entityId } }];
          onActions = [{ action: onAction, target: { entity_id: entityId } }];
        }
        const nextGroups = [
          ...groups,
          {
            deviceId: newGroupId,
            presets: [
              { name: "off", actions: offActions },
              { name: "on", max_power_kw: 1, actions: onActions },
            ],
          },
        ];
        panel._addingGroup = false;
        panel._expandedGroups.add(newGroupId);
        panel._saveVariableGroups(nextGroups, `Device ${newGroupId} added.`);
      },
      panel._loading,
    );
    createBtn.className = "primary";
    const cancelBtn = panel._button(
      "Cancel",
      () => {
        panel._addingGroup = false;
        panel._render();
      },
      panel._loading,
    );
    formActions.append(createBtn, cancelBtn);
    addForm.append(formActions);
    card.append(addForm);
  }

  if (!panel._expandedGroups) {
    panel._expandedGroups = new Set();
  }
  if (!panel._expandedPresets) {
    panel._expandedPresets = new Set();
  }

  if (!groups.length) {
    card.append(
      panel._notice(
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
    groupDetails.open = panel._expandedGroups.has(groupId);
    groupDetails.style.marginBottom = "10px";
    groupDetails.style.border = "1px solid var(--divider-color)";
    groupDetails.style.borderRadius = "6px";
    groupDetails.style.padding = "8px 12px";
    groupDetails.addEventListener("toggle", () => {
      if (groupDetails.open) {
        panel._expandedGroups.add(groupId);
      } else {
        panel._expandedGroups.delete(groupId);
      }
    });

    const groupSummary = document.createElement("summary");
    groupSummary.style.cursor = "pointer";
    groupSummary.style.fontWeight = "600";
    const presetCount = (group.presets || []).filter(
      (p) => (p.name || "").trim().toLowerCase() !== "off",
    ).length;
    const groupWarnings = (panel._entry.entity_warnings || []).filter(
      (w) => w.group_id === groupId,
    );
    groupSummary.textContent = `${groupWarnings.length ? "⚠️ " : ""}${groupId} — ${presetCount} preset${presetCount === 1 ? "" : "s"}`;
    if (groupWarnings.length) {
      groupSummary.title = groupWarnings.map((w) => w.message).join("\n");
    }
    groupDetails.append(groupSummary);

    if (groupWarnings.length) {
      const warnNotice = panel._notice(
        groupWarnings.map((w) => `⚠️ ${w.message}`).join(" | "),
        "error",
      );
      warnNotice.style.marginTop = "8px";
      groupDetails.append(warnNotice);
    }

    const groupIdRow = document.createElement("div");
    groupIdRow.className = "actions";
    groupIdRow.style.marginTop = "10px";
    groupIdRow.style.alignItems = "center";
    groupIdRow.style.flexWrap = "wrap";

    if (panel._editingGroupId === groupId) {
      const groupIdLabel = document.createElement("label");
      groupIdLabel.textContent = "Device ID";
      const groupIdInput = document.createElement("input");
      groupIdInput.type = "text";
      groupIdInput.value = groupId;
      groupIdInput.setAttribute("aria-label", `Device ID for ${groupId}`);
      groupIdLabel.append(groupIdInput);

      const saveGroupIdBtn = panel._button(
        "Save",
        () => {
          const nextGroupId = groupIdInput.value.trim();
          if (!nextGroupId) {
            panel._error = "Device ID cannot be empty.";
            panel._render();
            return;
          }
          if (nextGroupId === groupId) {
            panel._editingGroupId = null;
            panel._render();
            return;
          }
          const duplicate = groups.some(
            (g, gi) => gi !== groupIndex && (g.deviceId || g.id) === nextGroupId,
          );
          if (duplicate) {
            panel._error = `Device ID "${nextGroupId}" already exists.`;
            panel._render();
            return;
          }
          const nextGroups = groups.map((g, gi) =>
            gi === groupIndex ? { ...g, deviceId: nextGroupId } : g,
          );
          panel._expandedGroups.delete(groupId);
          panel._expandedGroups.add(nextGroupId);
          const nextExpandedPresets = new Set();
          for (const key of panel._expandedPresets) {
            if (key.startsWith(`${groupId}:`)) {
              nextExpandedPresets.add(`${nextGroupId}:${key.slice(groupId.length + 1)}`);
            } else {
              nextExpandedPresets.add(key);
            }
          }
          panel._expandedPresets = nextExpandedPresets;
          panel._editingGroupId = null;
          panel._saveVariableGroups(
            nextGroups,
            `Device ID updated from ${groupId} to ${nextGroupId}.`,
          );
        },
        panel._loading,
      );
      const cancelGroupIdBtn = panel._button(
        "Cancel",
        () => {
          panel._editingGroupId = null;
          panel._render();
        },
        panel._loading,
      );
      groupIdRow.append(groupIdLabel, saveGroupIdBtn, cancelGroupIdBtn);
    } else {
      const groupIdText = document.createElement("span");
      groupIdText.innerHTML = `<strong>Device ID:</strong> `;
      groupIdText.append(document.createTextNode(groupId));
      const editGroupIdBtn = panel._button(
        "Edit",
        () => {
          panel._editingGroupId = groupId;
          panel._render();
        },
        panel._loading,
      );
      const deleteGroupBtn = panel._button(
        "Delete device",
        () => {
          if (!window.confirm(`Delete device "${groupId}"?`)) {
            return;
          }
          const nextGroups = groups.filter((_, gi) => gi !== groupIndex);
          panel._expandedGroups.delete(groupId);
          for (const key of Array.from(panel._expandedPresets)) {
            if (key.startsWith(`${groupId}:`)) {
              panel._expandedPresets.delete(key);
            }
          }
          if (panel._editingGroupId === groupId) {
            panel._editingGroupId = null;
          }
          panel._saveVariableGroups(nextGroups, `Device ${groupId} deleted.`);
        },
        panel._loading,
      );
      groupIdRow.append(groupIdText, editGroupIdBtn, deleteGroupBtn);
    }
    groupDetails.append(groupIdRow);

    const presetsWrap = document.createElement("div");
    presetsWrap.style.marginTop = "10px";
    presetsWrap.style.marginLeft = "12px";

    (group.presets || []).forEach((preset, presetIndex) => {
      const presetDisplayName = preset.name === "" ? "(default)" : preset.name;
      const presetKey = `${groupId}:${preset.name}`;
      const presetDetails = document.createElement("details");
      presetDetails.open = panel._expandedPresets.has(presetKey);
      presetDetails.style.marginBottom = "8px";
      presetDetails.style.border = "1px solid var(--divider-color)";
      presetDetails.style.borderRadius = "6px";
      presetDetails.style.padding = "6px 10px";
      presetDetails.addEventListener("toggle", () => {
        if (presetDetails.open) {
          panel._expandedPresets.add(presetKey);
        } else {
          panel._expandedPresets.delete(presetKey);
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

        const entityLabel = document.createElement("label");
        entityLabel.textContent = "Target entity_id";
        const entityPicker = document.createElement("ha-entity-picker");
        entityPicker.hass = panel._hass;
        entityPicker.value = (actionObj.target && actionObj.target.entity_id) || "";
        entityPicker.allowCustomEntity = true;
        entityLabel.append(entityPicker);
        row.append(entityLabel);

        const serviceLabel = document.createElement("label");
        serviceLabel.textContent = "Action (service)";
        const serviceSelect = document.createElement("select");
        const populateActions = (entityId, preferredAction) => {
          const currentValue =
            preferredAction !== undefined ? preferredAction : serviceSelect.value;
          serviceSelect.replaceChildren();
          const domain = entityId && entityId.includes(".") ? entityId.split(".")[0] : "";
          const domainServices = domain && panel._hass?.services?.[domain];
          const serviceNames = domainServices
            ? Object.keys(domainServices)
                .sort()
                .map((svc) => `${domain}.${svc}`)
            : [];

          const placeholder = document.createElement("option");
          placeholder.value = "";
          placeholder.textContent = domain ? "Select action" : "Select an entity first";
          serviceSelect.append(placeholder);

          for (const fullName of serviceNames) {
            const option = document.createElement("option");
            option.value = fullName;
            option.textContent = fullName;
            serviceSelect.append(option);
          }

          if (currentValue && !serviceNames.includes(currentValue)) {
            const existingOption = document.createElement("option");
            existingOption.value = currentValue;
            existingOption.textContent = currentValue;
            serviceSelect.append(existingOption);
          }

          serviceSelect.value = currentValue || "";
          serviceSelect.disabled = !domain && !currentValue;
        };
        populateActions(entityPicker.value, actionObj.action || "");
        entityPicker.addEventListener("value-changed", (ev) => {
          const nextEntityId = ev.detail?.value ?? entityPicker.value ?? "";
          populateActions(nextEntityId);
        });
        serviceLabel.append(serviceSelect);
        row.append(serviceLabel);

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

        const rowEntry = { row, serviceSelect, entityPicker, dataInput };
        actionRows.push(rowEntry);

        const removeActionBtn = panel._button("Remove action", () => {
          const idx = actionRows.indexOf(rowEntry);
          if (idx !== -1) actionRows.splice(idx, 1);
          row.remove();
        });
        row.append(removeActionBtn);

        actionsContainer.append(row);
      };

      (preset.actions || []).forEach((actionObj) => renderActionRow(actionObj));
      editor.append(actionsContainer);

      const addActionBtn = panel._button("Add action", () => {
        renderActionRow({ action: "", target: { entity_id: "" } });
      });
      editor.append(addActionBtn);

      const btnRow = document.createElement("div");
      btnRow.className = "actions";
      btnRow.append(
        panel._button(
          "Save preset",
          () => {
            const nextActions = [];
            for (const entry of actionRows) {
              const actionName = (entry.serviceSelect.value || "").trim();
              if (!actionName) continue;
              const actionObj = {
                action: actionName,
                target: { entity_id: (entry.entityPicker.value || "").trim() },
              };
              const rawData = entry.dataInput.value.trim();
              if (rawData) {
                try {
                  const parsed = JSON.parse(rawData);
                  if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
                    actionObj.data = parsed;
                  }
                } catch {
                  panel._error = `Invalid JSON in action data for ${actionName}.`;
                  panel._render();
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
            panel._expandedPresets.delete(presetKey);
            panel._expandedPresets.add(`${groupId}:${nextName}`);
            panel._saveVariableGroups(nextGroups, `Preset ${nextName || "(default)"} saved.`);
          },
          panel._loading,
        ),
        panel._button(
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
            panel._expandedPresets.delete(presetKey);
            panel._saveVariableGroups(nextGroups, `Preset ${presetDisplayName} removed.`);
          },
          panel._loading,
        ),
      );
      editor.append(btnRow);
      presetDetails.append(editor);
      presetsWrap.append(presetDetails);
    });

    const addBtn = panel._button(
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
        panel._expandedGroups.add(groupId);
        panel._expandedPresets.add(`${groupId}:${newName}`);
        panel._saveVariableGroups(nextGroups, `Preset ${newName} added.`);
      },
      panel._loading,
    );
    presetsWrap.append(addBtn);
    groupDetails.append(presetsWrap);
    card.append(groupDetails);
  });

  content.append(card);
}

export function renderDeviceTable(panel, content) {
  const card = document.createElement("section");
  card.className = "card table-wrap";
  const table = document.createElement("table");
  table.innerHTML = `
    <thead><tr>
      <th>Priority</th><th>Profile ID</th><th>Entity</th>
      <th>Power (kW)</th><th>${panel._entry.dry_run_mode ? "Simulated state" : "Live state"}</th><th>Actions</th>
    </tr></thead>`;
  const body = document.createElement("tbody");
  const enabled = new Set(panel._entry.enabled_profile_ids || []);
  const deviceStates = panel._entry.device_states || {};
  panel._entry.devices.forEach((profile, index) => {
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
    if (panel._entry.dry_run_mode || simInfo?.simulated) {
      liveState.textContent = isEnabled ? "Enabled (simulated)" : "Not enabled (simulated)";
    } else {
      liveState.textContent = isEnabled ? "Enabled" : "Not enabled";
    }
    row.append(liveState);

    const actions = document.createElement("td");
    const group = document.createElement("div");
    group.className = "actions";
    group.append(
      panel._button("Edit", () => {
        panel._stopDaySimulationPlayback();
        panel._activeTab = "devices";
        panel._edit(profile);
      }, panel._loading),
      panel._button("Up", () => {
        panel._stopDaySimulationPlayback();
        panel._activeTab = "devices";
        panel._move(index, -1);
      }, index === 0),
      panel._button(
        "Down",
        () => {
          panel._stopDaySimulationPlayback();
          panel._activeTab = "devices";
          panel._move(index, 1);
        },
        index === panel._entry.devices.length - 1,
      ),
    );
    actions.append(group);
    row.append(actions);
    body.append(row);

    if (panel._editingId === profile.profile_id && panel._draft) {
      const formRow = document.createElement("tr");
      const formCell = document.createElement("td");
      formCell.colSpan = 6;
      formCell.append(renderForm(panel));
      formRow.append(formCell);
      body.append(formRow);
    }
  });
  table.append(body);
  card.append(table);
  content.append(card);

  if (panel._draft && panel._editingId === null) {
    content.append(renderForm(panel));
  }
}

export function renderForm(panel) {
  const form = document.createElement("form");
  form.className = "card";
  form.innerHTML = `
    <label>Profile ID
      <input name="profile_id" type="text" required autocomplete="off">
    </label>
    <label class="check">
      <input name="variable_power" type="checkbox"> Variable Power
    </label>
    <label id="group-name-field" ${panel._draft.variable_power ? "" : "hidden"}>Group name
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
    ${panel._editingId !== null ? '<section class="manual-control" id="manual-control"></section>' : ""}
    <div class="form-actions">
      <button class="primary" type="submit" ${panel._loading ? "disabled" : ""}>Save profile list</button>
      <button type="button" id="cancel">Cancel</button>
      ${panel._editingId !== null ? '<button type="button" id="remove">Remove</button>' : ""}
    </div>`;
  const draft = panel._draft;
  if (panel._loading) {
    for (const field of form.querySelectorAll("input, button")) {
      field.disabled = true;
    }
  }
  const profileId = form.querySelector('[name="profile_id"]');
  profileId.value = draft.profile_id;
  profileId.readOnly = panel._editingId !== null;
  const groupName = form.querySelector('[name="device_group_id"]');
  groupName.value = draft.device_group_id || draft.profile_id;
  groupName.required = draft.variable_power;
  form.querySelector('[name="variable_power"]').checked = draft.variable_power;
  form.querySelector('[name="max_power_kw"]').value = draft.max_power_kw;
  const entityPicker = form.querySelector("#profile-entity-picker");
  entityPicker.hass = panel._hass;
  entityPicker.includeDomains = SUPPORTED_ENTITY_DOMAINS;
  entityPicker.value = draft.entity_id || "";
  entityPicker.allowCustomEntity = false;
  entityPicker.disabled = panel._loading;
  const modeValueInput = form.querySelector('[name="mode_value"]');
  modeValueInput.value =
    draft.mode_value == null ? "" : String(draft.mode_value);

  if (panel._editingId !== null) {
    const profile = panel._entry.devices.find(
      (item) => item.profile_id === panel._editingId,
    );
    if (profile) {
      renderManualControl(panel, form.querySelector("#manual-control"), profile);
    }
  }

  const updateDraft = (event) => {
    if (
      event?.target === profileId &&
      groupName.value === panel._draft.profile_id
    ) {
      groupName.value = profileId.value;
    }
    panel._draft = {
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
    const profiles = [...panel._entry.devices];
    if (panel._editingId === null) {
      profiles.push(updated);
    } else {
      const index = profiles.findIndex(
        (profile) => profile.profile_id === panel._editingId,
      );
      profiles[index] = updated;
    }
    panel._draft = updated;
    panel._save(profiles);
  });
  form.querySelector("#cancel").addEventListener("click", () => {
    panel._draft = null;
    panel._editingId = null;
    panel._render();
  });
  if (panel._editingId !== null) {
    const profile = panel._entry.devices.find(
      (item) => item.profile_id === panel._editingId,
    );
    if (profile) {
      form.querySelector("#remove").addEventListener("click", () => {
        panel._remove(profile);
      });
    }
  }
  return form;
}

export function renderManualControl(panel, container, profile) {
  const activeOverride = (panel._entry.device_overrides || []).find(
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
    panel._overrideHours[profile.device_group_id] ??
      panel._entry.settings.override_duration_hours,
  );
  duration.disabled = panel._loading;
  duration.setAttribute(
    "aria-label",
    `Override duration in hours for ${profile.device_group_id}`,
  );
  const invalidDuration = () =>
    !Number.isFinite(Number(duration.value)) || Number(duration.value) <= 0;
  const enableButton = panel._button(
    "Enable",
    () => panel._setDeviceOverride(profile, true, Number(duration.value)),
    invalidDuration(),
  );
  const disableButton = panel._button(
    "Disable",
    () => panel._setDeviceOverride(profile, false, Number(duration.value)),
    invalidDuration(),
  );
  duration.addEventListener("input", () => {
    panel._overrideHours[profile.device_group_id] = duration.value;
    enableButton.disabled = panel._loading || invalidDuration();
    disableButton.disabled = panel._loading || invalidDuration();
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
