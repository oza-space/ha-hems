# Home Energy Management System

Home Assistant integration that helps manage variable and independent electrical loads using solar, grid, and battery measurements.

## Features

- Configures device profiles and priority-based power allocation.
- Supports variable-power device groups and timed manual overrides.
- Provides a Home Assistant panel for devices, settings, and full-day simulation.
- Uses solar position and battery state to estimate allocation and charging behavior.

The integration allocates priorities and calls each preset's configured Home Assistant action(s) to switch devices directly.

## Set Up a Device

1. Open the **Home Energy Management System** panel and select **Devices**.
2. Choose **Add device**, enter a device ID, and optionally select the Home Assistant entity to manage.
3. Open the device and update an existing preset, or use **Add preset** to create a device with variable power modes.
4. For each preset, set a name, its **Max power (kW)**, and the Home Assistant action(s) that turn the device on or off.
5. Open **Priorities**, add the presets to the priority list, and arrange them in order. Put the devices that should be kept running first.
6. Configure your power, battery, and solar settings in **Settings**.

Create separate device presets for independent appliances or power modes, and use separate presets for different modes of the same variable-power device.

### Example Device Configurations

![Example device configurations](docs/device-configuration.png)

### Example Preset Configuration

![Example preset configuration](docs/preset-configuration.png)

## Set Up the Solar Array

Open **Settings** in the **Home Energy Management System** panel and configure:

- Import and export grid power sensors.
- Optional **Battery installed** toggle (disabled by default). When enabled, battery charge/discharge power sensors, battery state-of-charge sensor, charging thresholds, and usable battery capacity are all required.
- The optional solar production sensor and the unit for each power sensor.
- Latitude and longitude overrides, or leave them blank to use Home Assistant's location.
- Panel tilt from horizontal and hours before sunset cutoff.
- Solar array peak output in kW if forecast-based battery charging should be used.
- The debit strategy and allocation thresholds.

Select **Save settings** after configuration.

## Simulation

The **Simulator** tab can be used to test the setup without controlling real devices. When **Battery installed** is disabled, the simulation models solar surplus and deficit directly against grid export/import without battery metrics; when enabled, it simulates battery charge/discharge using the configured usable battery capacity and starting state of charge.

![Full-day simulation replay](docs/simulation.png)

## Installation

### HACS

1. Open HACS in Home Assistant.
2. Add this repository as a custom repository with category **Integration**.
3. Search for **Home Energy Management System** and install it.
4. Restart Home Assistant.
5. Go to **Settings > Devices & services**, choose **Add integration**, and select **Home Energy Management System**.

### Manual

1. Copy the `custom_components/hems` directory into your Home Assistant `config/custom_components/` directory.
2. Restart Home Assistant.
3. Go to **Settings > Devices & services**, choose **Add integration**, and select **Home Energy Management System**.
