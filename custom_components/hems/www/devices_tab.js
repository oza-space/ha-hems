export function renderDevices(panel, content) {
  const t = (key, params) => panel._t(key, params);
  if (panel._entry.enabled === false) {
    content.append(
      panel._notice(
        t("status.automation_disabled"),
        "error",
      ),
    );
  }
  if (panel._entry.sensor_warnings?.length) {
    content.append(
      panel._notice(
        `⚠️ ${panel._entry.sensor_warnings.join(" | ")}`,
        "error",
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
      ? t("devices.warnings_unmatched", {
          details: unmatchedWarnings.map((w) => w.message).join(" | "),
        })
      : "";
    content.append(
      panel._notice(
        `⚠️ ${t("devices.warnings_banner", {
          count: entityWarnings.length,
          path: panel._entry.devices_yaml_path || "hems_config.yaml",
          details,
        })}`,
        "error",
      ),
    );
  }
  renderVariableGroups(panel, content);
}

export function renderVariableGroups(panel, content) {
  const t = (key, params) => panel._t(key, params);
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
  header.textContent = t("devices.title");
  const addGroupBtn = panel._button(
    t("devices.add_device"),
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
    idLabel.textContent = t("devices.device_id");
    const idInput = document.createElement("input");
    idInput.type = "text";
    idInput.value = defaultGroupId;
    idInput.autocomplete = "off";
    idLabel.append(idInput);
    addForm.append(idLabel);

    const entityLabel = document.createElement("label");
    entityLabel.textContent = t("devices.entity_optional");
    const entityPicker = document.createElement("ha-entity-picker");
    entityPicker.hass = panel._hass;
    entityPicker.allowCustomEntity = true;
    entityLabel.append(entityPicker);
    addForm.append(entityLabel);

    const formActions = document.createElement("div");
    formActions.className = "actions";
    const createBtn = panel._button(
      t("devices.create_device"),
      () => {
        const newGroupId = idInput.value.trim();
        if (!newGroupId) {
          panel._error = t("devices.error_id_empty");
          panel._render();
          return;
        }
        if (existingIds.has(newGroupId)) {
          panel._error = t("devices.error_id_exists", { id: newGroupId });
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
        panel._saveVariableGroups(nextGroups, t("devices.added_success", { id: newGroupId }));
      },
      panel._loading,
    );
    createBtn.className = "primary";
    const cancelBtn = panel._button(
      t("common.cancel"),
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
  if (!(panel._expandedPresets instanceof Map)) {
    panel._expandedPresets = new Map();
  }
  const expandedPresets = panel._expandedPresets;
  const isPresetExpanded = (gid, pname) =>
    expandedPresets.get(gid)?.has(pname) || false;
  const setPresetExpanded = (gid, pname, expanded) => {
    if (expanded) {
      let set = expandedPresets.get(gid);
      if (!set) {
        set = new Set();
        expandedPresets.set(gid, set);
      }
      set.add(pname);
    } else {
      const set = expandedPresets.get(gid);
      if (set) {
        set.delete(pname);
        if (!set.size) {
          expandedPresets.delete(gid);
        }
      }
    }
  };

  if (!groups.length) {
    card.append(
      panel._notice(
        t("devices.empty_groups"),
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
    const presetCountLabel = t(
      presetCount === 1 ? "devices.preset_count_one" : "devices.preset_count_many",
      { count: presetCount },
    );
    groupSummary.textContent = `${groupWarnings.length ? "⚠️ " : ""}${groupId} — ${presetCountLabel}`;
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
      groupIdLabel.textContent = t("devices.device_id");
      const groupIdInput = document.createElement("input");
      groupIdInput.type = "text";
      groupIdInput.value = groupId;
      groupIdInput.setAttribute("aria-label", t("devices.device_id_aria", { id: groupId }));
      groupIdLabel.append(groupIdInput);

      const saveGroupIdBtn = panel._button(
        t("common.save"),
        () => {
          const nextGroupId = groupIdInput.value.trim();
          if (!nextGroupId) {
            panel._error = t("devices.error_id_empty");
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
            panel._error = t("devices.error_id_exists", { id: nextGroupId });
            panel._render();
            return;
          }
          const nextGroups = groups.map((g, gi) =>
            gi === groupIndex ? { ...g, deviceId: nextGroupId } : g,
          );
          panel._expandedGroups.delete(groupId);
          panel._expandedGroups.add(nextGroupId);
          if (expandedPresets.has(groupId)) {
            expandedPresets.set(nextGroupId, expandedPresets.get(groupId));
            expandedPresets.delete(groupId);
          }
          panel._editingGroupId = null;
          panel._saveVariableGroups(
            nextGroups,
            t("devices.updated_success", { oldId: groupId, newId: nextGroupId }),
          );
        },
        panel._loading,
      );
      const cancelGroupIdBtn = panel._button(
        t("common.cancel"),
        () => {
          panel._editingGroupId = null;
          panel._render();
        },
        panel._loading,
      );
      groupIdRow.append(groupIdLabel, saveGroupIdBtn, cancelGroupIdBtn);
    } else {
      const groupIdText = document.createElement("span");
      const strong = document.createElement("strong");
      strong.textContent = `${t("devices.device_id_label")} `;
      groupIdText.append(strong, document.createTextNode(groupId));
      const editGroupIdBtn = panel._button(
        t("common.edit"),
        () => {
          panel._editingGroupId = groupId;
          panel._render();
        },
        panel._loading,
      );
      const deleteGroupBtn = panel._button(
        t("devices.delete_device"),
        () => {
          if (!window.confirm(t("devices.delete_confirm", { id: groupId }))) {
            return;
          }
          const nextGroups = groups.filter((_, gi) => gi !== groupIndex);
          panel._expandedGroups.delete(groupId);
          expandedPresets.delete(groupId);
          if (panel._editingGroupId === groupId) {
            panel._editingGroupId = null;
          }
          panel._saveVariableGroups(nextGroups, t("devices.deleted_success", { id: groupId }));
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
      const presetDisplayName = preset.name === "" ? t("devices.preset_default") : preset.name;
      const presetDetails = document.createElement("details");
      presetDetails.open = isPresetExpanded(groupId, preset.name);
      presetDetails.style.marginBottom = "8px";
      presetDetails.style.border = "1px solid var(--divider-color)";
      presetDetails.style.borderRadius = "6px";
      presetDetails.style.padding = "6px 10px";
      presetDetails.addEventListener("toggle", () => {
        setPresetExpanded(groupId, preset.name, presetDetails.open);
      });

      const presetSummary = document.createElement("summary");
      presetSummary.style.cursor = "pointer";
      const powerSuffix =
        preset.max_power_kw !== undefined && preset.max_power_kw !== null
          ? ` — ${preset.max_power_kw} kW`
          : "";
      const actionCount = (preset.actions || []).length;
      const actionCountLabel = t(
        actionCount === 1 ? "devices.action_count_one" : "devices.action_count_many",
        { count: actionCount },
      );
      presetSummary.textContent = `${presetDisplayName}${powerSuffix} (${actionCountLabel})`;
      presetDetails.append(presetSummary);

      const editor = document.createElement("div");
      editor.style.marginTop = "8px";
      editor.style.display = "grid";
      editor.style.gap = "8px";

      const nameLabel = document.createElement("label");
      nameLabel.textContent = t("devices.preset_name");
      const nameInput = document.createElement("input");
      nameInput.type = "text";
      nameInput.value = preset.name ?? "";
      nameLabel.append(nameInput);
      editor.append(nameLabel);

      const powerLabel = document.createElement("label");
      powerLabel.textContent = t("devices.max_power_kw");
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
      actionsHeading.textContent = t("devices.actions_heading");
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
        entityLabel.textContent = t("devices.target_entity_id");
        const entityPicker = document.createElement("ha-entity-picker");
        entityPicker.hass = panel._hass;
        entityPicker.value = (actionObj.target && actionObj.target.entity_id) || "";
        entityPicker.allowCustomEntity = true;
        entityLabel.append(entityPicker);
        row.append(entityLabel);

        const serviceLabel = document.createElement("label");
        serviceLabel.textContent = t("devices.action_service");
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
          placeholder.textContent = domain ? t("devices.select_action") : t("devices.select_entity_first");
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
        dataLabel.textContent = t("devices.data_json");
        const dataInput = document.createElement("input");
        dataInput.type = "text";
        dataInput.placeholder = '{"value": 10}';
        dataInput.value =
          actionObj.data && Object.keys(actionObj.data).length
            ? JSON.stringify(actionObj.data)
            : "";
        const dataError = document.createElement("p");
        dataError.className = "error";
        dataError.style.margin = "0";
        dataError.style.color = "var(--error-color, #db4437)";
        dataError.style.fontSize = "0.85em";
        dataError.hidden = true;
        dataInput.addEventListener("input", () => {
          dataError.hidden = true;
          dataError.textContent = "";
        });
        dataLabel.append(dataInput);
        row.append(dataLabel, dataError);

        const rowEntry = { row, serviceSelect, entityPicker, dataInput, dataError };
        actionRows.push(rowEntry);

        const removeActionBtn = panel._button(t("devices.remove_action"), () => {
          const idx = actionRows.indexOf(rowEntry);
          if (idx !== -1) actionRows.splice(idx, 1);
          row.remove();
        });
        row.append(removeActionBtn);

        actionsContainer.append(row);
      };

      (preset.actions || []).forEach((actionObj) => renderActionRow(actionObj));
      editor.append(actionsContainer);

      const addActionBtn = panel._button(t("devices.add_action"), () => {
        renderActionRow({ action: "", target: { entity_id: "" } });
      });
      editor.append(addActionBtn);

      const btnRow = document.createElement("div");
      btnRow.className = "actions";
      btnRow.append(
        panel._button(
          t("devices.save_preset"),
          () => {
            const nextActions = [];
            for (const entry of actionRows) {
              entry.dataError.hidden = true;
              entry.dataError.textContent = "";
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
                  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
                    entry.dataError.textContent = t("devices.json_object_error", { action: actionName });
                    entry.dataError.hidden = false;
                    entry.dataInput.focus();
                    return;
                  }
                  actionObj.data = parsed;
                } catch {
                  entry.dataError.textContent = t("devices.json_invalid_error", { action: actionName });
                  entry.dataError.hidden = false;
                  entry.dataInput.focus();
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
            setPresetExpanded(groupId, preset.name, false);
            setPresetExpanded(groupId, nextName, true);
            panel._saveVariableGroups(
              nextGroups,
              t("devices.preset_saved", { name: nextName || t("devices.preset_default") }),
            );
          },
          panel._loading,
        ),
        panel._button(
          t("devices.remove_preset"),
          () => {
            const nextGroups = groups.map((g, gi) => {
              if (gi !== groupIndex) return g;
              return {
                ...g,
                deviceId: groupId,
                presets: (g.presets || []).filter((_, pi) => pi !== presetIndex),
              };
            });
            setPresetExpanded(groupId, preset.name, false);
            panel._saveVariableGroups(nextGroups, t("devices.preset_removed", { name: presetDisplayName }));
          },
          panel._loading,
        ),
      );
      editor.append(btnRow);
      presetDetails.append(editor);
      presetsWrap.append(presetDetails);
    });

    const addBtn = panel._button(
      t("devices.add_preset"),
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
        setPresetExpanded(groupId, newName, true);
        panel._saveVariableGroups(nextGroups, t("devices.preset_added", { name: newName }));
      },
      panel._loading,
    );
    presetsWrap.append(addBtn);
    groupDetails.append(presetsWrap);
    card.append(groupDetails);
  });

  content.append(card);
}
