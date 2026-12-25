# Home Energy Management System

The integration adds a **Home Energy Management System** panel to the Home Assistant
sidebar. The panel is available to administrators and provides:

- **Devices**: view, add, edit, remove, and reprioritize consumer power profiles,
  alongside each profile's live enabled status and the latest update time.
  Each profile row also provides timed manual enable/disable controls for its
  device group. Enabling pins that profile mode; disabling locks out every mode
  in the group. The default override duration is 0.5 hours.
- **Dry run**: choose a test date and time (00:00–24:00), then use sliders for
  solar production, extra load (0–15 kW), and battery state of charge to preview
  estimated grid import/export, battery charging, and the automatic device
  allocation. Extra load is added to the combined configured power of simulated
  enabled profiles to calculate total load. Allocation carries simulated profile
  IDs forward between engine executions and settles the preview without using
  controlling devices. It uses the configured profiles, active manual
  overrides, coordinates, panel tilt, and algorithm settings, including the
  selected debit strategy.
  The preview starts with the simulated battery charging and grid measurements
  and lets the same allocation engine used for live updates calculate charging
  mode, debit, and device allocation. Simulated battery charging is capped at
  4 kW, and the preview assumes no battery discharge.
- **Full-day simulation**: replay the selected local date at one-minute steps
  with clear sunny, cloudy overcast, or mid-morning cloud-cover production
  profiles.
  Playback advances one simulated minute per second. The replay uses the same
  allocation engine as live control, with simulated solar, load, battery, time,
  and profile state as inputs. Sunrise and sunset are calculated for the
  selected date and effective coordinates; the panel plots the resulting solar
  production curve. Overcast output has repeatable, rapid minute-level cloud
  fluctuations; the mid-morning profile starts clear before cloud cover
  arrives. Battery charging is capped at 4 kW. The configured battery capacity
  is used, or 10 kWh when unset; the battery discharges against load until
  empty. The extra-load slider is the
  baseline load, with an additional 1.5 kW from 07:00–09:00 and 2.5 kW from
  17:00–21:00. The replay is read-only and reports hourly power, battery state,
  grid energy totals, and profile transitions.
- **Inputs and allocation settings**: select each power and battery source
  entity with a Home Assistant entity picker, optionally override the location,
  set the panel tilt (default 32 degrees from horizontal), choose each power
  sensor's unit (auto-detected from the sensor's `unit_of_measurement`, or
  overridden to W or kW), adjust the state-of-charge unit scale, and configure
  every allocation
  threshold, hysteresis point, smoothing weight, fit tolerance, and debit
  rounding precision. Choose the weighted debit (default) or PID controller
  strategy; PID gains, trend prediction horizon, maximum upward and downward
  debit rates, and deficit hold time before shedding are configurable.
  Independent profiles are considered in configured priority order. When a
  higher-priority profile needs more power, lower-priority enabled profiles are
  switched off from lowest priority until it fits. If no independent profile
  can use the surplus, active variable-power groups select the highest mode
  supported by the selected strategy's debit output, allowing a mode switch
  within one update. Under PID control, brief imports do not shed a device; a
  device is enabled when the selected strategy's debit output covers its power
  requirement.
  The panel production cutoff defaults to a 30% direct-sun
  factor, calculated with the cosine of the angle of incidence. This is a
  geometric estimate, not a weather or power forecast. Panels are assumed to
  face toward the equator. No Sun entity is required. The location fields show
  the coordinates currently used; changing them saves a location override.
  Blank coordinate overrides use Home Assistant's configured
  location. If Home Assistant has no location, the integration uses the
  timezone database's representative coordinates for that zone (for example,
  Copenhagen for `Europe/Copenhagen`). If those coordinates are unavailable, it
  falls back to the timezone's standard-offset meridian and latitude 0; set
  coordinates for an accurate solar position. Forecast-based battery priority
  is opt-in: set both the total solar array peak output (kW) and usable battery
  capacity (kWh). The clear-sky forecast integrates projected output from the
  current time through the end of local daylight; it does not account for
  weather. When predicted energy is below the remaining battery energy needed
  to reach 100% SOC multiplied by the safety coefficient (default 2), the
  engine prioritizes charging and sheds at most one enabled profile or lower
  power mode per update, starting with the lowest priority.
  It does not shed manually overridden profiles. Weather prediction can be
  supplied later through the core's `PredictedOutput` strategy interface.
  Forecast recovery does not itself resume profiles; the existing allocator
  still requires measured surplus to add them back.
  When battery state is low or the measured power balance is negative, a
  variable-power device switches directly to the highest lower mode its
  remaining measured power can support; if none fits, that device is disabled.

Profiles are stored in the integration config entry options. Existing entries
without a saved profile list continue to use the original active profile
defaults. The profile ID is tracked internally by the integration and may be
referenced by automations or entity bindings, so it cannot be edited after
profile creation. Profiles sharing a
device group ID are treated as alternate power modes for the same appliance.
In the profile editor, enable **Variable Power** to assign a shared group name;
it defaults to the profile ID. When disabled, the profile ID is used as its
group name.

Settings are stored alongside profiles in the integration config entry options.
Existing entries without saved settings use the existing power and battery
sensor IDs, auto-detected power sensor units (falling back to W when
unrecognized), 0.5-hour manual
override duration, and allocation defaults from the standalone library.

The panel does not directly control Home Assistant entities. Existing
automations remain responsible for turning devices on and off based on the
enabled-devices sensor. Manual overrides are persisted in the integration
options and expire automatically; after expiry, the allocation algorithm
manages the group again.

The allocation engine and plain input/output models live in the standalone
[Sol Assistant Core project](../../../../SolAssistant/README.md). Docker
Compose mounts the package into Home Assistant's `custom_components` directory;
keep that project alongside the runtime directory when deploying the stack.
The engine owns the battery charging-mode hysteresis and returns the charging
decision in its output; the coordinator does not feed that decision back as an
input measurement.
