export function renderPriorities(panel, content) {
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
  for (const group of panel._entry.variable_groups || []) {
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

  if (panel._overrideExpiryTimer) {
    clearTimeout(panel._overrideExpiryTimer);
    panel._overrideExpiryTimer = null;
  }
  const now = Date.now();
  let nextExpiryMs = Infinity;
  const activeOverrides = (panel._entry.device_overrides || []).filter((item) => {
    const expiresMs = new Date(item.expires_at).getTime();
    if (expiresMs > now) {
      if (expiresMs < nextExpiryMs) {
        nextExpiryMs = expiresMs;
      }
      return true;
    }
    return false;
  });
  if (Number.isFinite(nextExpiryMs)) {
    const delay = Math.max(0, nextExpiryMs - now) + 50;
    panel._overrideExpiryTimer = setTimeout(() => {
      panel._overrideExpiryTimer = null;
      panel._render();
    }, Math.min(delay, 2147483647));
  }

  (panel._entry.devices || []).forEach((profile, index) => {
    const row = document.createElement("tr");
    const isPermEnabled = profile.enabled !== false;
    const activeOverride = activeOverrides.find((item) =>
      item.enabled
        ? item.profile_id === profile.profile_id
        : item.device_group_id === profile.device_group_id ||
          item.profile_id === profile.profile_id,
    );
    if (activeOverride) {
      row.classList.add(
        activeOverride.enabled ? "override-on-row" : "override-off-row",
      );
    } else if (!isPermEnabled) {
      row.style.opacity = "0.55";
    }

    const priorityCell = document.createElement("td");
    priorityCell.textContent = String(index + 1);
    row.append(priorityCell);

    const presetCell = document.createElement("td");
    presetCell.textContent = profile.profile_id;
    const rowWarnings = (panel._entry.entity_warnings || []).filter(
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
    const isOverrideOpen = panel._openOverrideId === profile.profile_id;
    const overrideBtn = panel._button(
      "Edit",
      () => {
        panel._openOverrideId = isOverrideOpen ? null : profile.profile_id;
        panel._render();
      },
      panel._loading,
    );
    if (isOverrideOpen) {
      overrideBtn.classList.add("active");
    }
    group.append(
      overrideBtn,
      panel._button("Up", () => panel._move(index, -1), index === 0),
      panel._button(
        "Down",
        () => panel._move(index, 1),
        index === panel._entry.devices.length - 1,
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
        { value: "1", label: "1 min" },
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
        panel._overrideDurations[profile.profile_id] ?? "30";
      durationSelect.value = currentDuration;
      durationSelect.disabled = panel._loading;
      durationSelect.addEventListener("change", () => {
        panel._overrideDurations[profile.profile_id] = durationSelect.value;
      });

      const applyOverride = (enable) => {
        const val = durationSelect.value;
        panel._overrideDurations[profile.profile_id] = val;
        panel._openOverrideId = null;
        if (val === "indefinite") {
          const nextDevices = panel._entry.devices.map((item, i) =>
            i === index ? { ...item, enabled: enable } : item,
          );
          panel._saveDevices(
            nextDevices,
            enable
              ? `${profile.profile_id} turned On and excluded from automation indefinitely.`
              : `${profile.profile_id} turned Off and excluded from automation indefinitely.`,
          );
          panel._applyDeviceAction(profile, enable);
        } else {
          const hours = Number(val) / 60;
          panel._setDeviceOverride(profile, enable, hours);
        }
      };

      const onBtn = panel._button(
        "On",
        () => applyOverride(true),
        panel._loading,
      );
      const offBtn = panel._button(
        "Off",
        () => applyOverride(false),
        panel._loading,
      );
      const toggleEnabledBtn = panel._button(
        isPermEnabled ? "Disable" : "Enable",
        () => {
          panel._openOverrideId = null;
          const nextEnabled = !isPermEnabled;
          const nextDevices = panel._entry.devices.map((item, i) =>
            i === index ? { ...item, enabled: nextEnabled } : item,
          );
          panel._saveDevices(
            nextDevices,
            nextEnabled
              ? `${profile.profile_id} enabled.`
              : `${profile.profile_id} disabled.`,
          );
        },
        panel._loading,
      );
      toggleEnabledBtn.style.marginLeft = "auto";
      const removeBtn = panel._button(
        "Remove",
        () => {
          panel._openOverrideId = null;
          const nextDevices = panel._entry.devices.filter((_, i) => i !== index);
          panel._saveDevices(
            nextDevices,
            `${profile.profile_id} removed from priorities.`,
          );
        },
        panel._loading,
      );
      menu.append(durationSelect, onBtn, offBtn, toggleEnabledBtn, removeBtn);
      subCell.append(menu);
      subRow.append(subCell);
      body.append(subRow);
    }
  });

  table.append(body);
  card.append(table);

  const usedIds = new Set((panel._entry.devices || []).map((d) => d.profile_id));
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
  addSelect.disabled = panel._loading || addablePresets.length === 0;
  const addBtn = panel._button(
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
        ...(panel._entry.devices || []),
        {
          profile_id: presetId,
          device_group_id: meta.group_id || presetId,
          max_power_kw: maxPower,
          entity_id: null,
          mode_value: null,
          enabled: true,
        },
      ];
      panel._saveDevices(nextDevices, `${presetId} added to priorities.`);
    },
    panel._loading || addablePresets.length === 0,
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
