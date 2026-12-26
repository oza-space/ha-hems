# HEMS Architecture Diagrams

## 1. System & Layer Architecture

```mermaid
flowchart TB
    subgraph UI["Frontend Panel (custom_components/hems/www/)"]
        PANEL["panel.js (HemsPanel)"]
        TABS["devices_tab.js | priorities_tab.js | settings_tab.js | simulator_tab.js"]
        PANEL --> TABS
    end

    subgraph HA["Home Assistant Integration Layer"]
        INIT["__init__.py (Setup / Unload / Reload)"]
        CF["config_flow.py (HemsConfigFlow)"]
        WS["panel.py (WebSocket API + Static Hosting)"]
        COORD["coordinator.py (HemsCoordinator)"]
        STORE["device_storage.py (YAML Persistence & Health)"]
        SIM["simulation.py (Day Replay Simulator)"]
        CFG["device_config.py & settings.py"]
        ACT["actuator.py (HomeAssistantActuator / SimulatedActuator)"]
    end

    subgraph ADAPT["Adapter Layer"]
        API["api.py (API, SolInputData, SensorData)"]
    end

    subgraph ENGINE["Standalone Domain Engine (engine/)"]
        HE["engine.py (HemsEngine)"]
        MODELS["models.py (AlgorithmConfig, StateInput, StateOutput)"]
        STRAT["strategies.py (WeightedDebitStrategy / PIDControllerStrategy)"]
        PRED["prediction.py (ClearSkyPredictedOutput)"]
        SOLAR["solar.py (NOAA Solar Position)"]
        HE --> MODELS
        HE --> STRAT
        HE --> PRED
        HE --> SOLAR
        PRED --> SOLAR
    end

    EXT_SENS["HA Source Sensors (Grid Import/Export, Battery Power/SOC)"]
    EXT_YAML["Integration YAML File"]
    EXT_DEV["HA Controlled Device Entities"]

    PANEL <-->|"WebSocket commands & STATUS_UPDATE_EVENT"| WS
    INIT --> STORE
    INIT --> COORD
    INIT --> WS
    WS --> STORE
    WS --> SIM
    WS --> COORD
    STORE <--> EXT_YAML
    STORE --> CFG
    SIM --> API
    EXT_SENS -->|"State change events"| COORD
    COORD --> API
    COORD --> ACT
    ACT -->|"Idempotent service calls"| EXT_DEV
    API --> HE
```

## 2. Live Control Update Loop

```mermaid
sequenceDiagram
    participant S as HA Source Sensors
    participant C as HemsCoordinator
    participant A as API (Adapter)
    participant E as HemsEngine
    participant D as DebitStrategy
    participant ACT as Actuator
    participant DEV as HA Devices
    participant UI as HemsPanel

    S->>C: State change event (debounced)
    C->>C: Read and scale power (kW) and SOC (%)
    C->>A: calculateSensors(SolInputData)
    A->>E: calculate(StateInput)
    E->>E: Filter active manual overrides
    E->>E: Check solar window and clear-sky forecast
    E->>D: calculate(input, config, charging_mode)
    D-->>E: debit_kw
    E-->>A: StateOutput (debit, enabled_profile_ids, charging_mode)
    A-->>C: SensorData
    C->>ACT: apply(profiles, enabled_ids, previous_ids, variable_groups)
    alt Live mode
        ACT->>DEV: Call HA services (idempotent)
    else Dry run mode
        ACT->>ACT: Record actions in memory
    end
    C-->>UI: Fire STATUS_UPDATE_EVENT
```

## 3. Engine Decision Flow (`HemsEngine.calculate`)

```mermaid
flowchart TD
    START(["StateInput"]) --> OVR{"Active manual overrides?"}
    OVR -->|Yes| LOCK["Lock overridden groups; evaluate remaining groups"]
    OVR -->|No| SOLAR["Evaluate solar_production_time & clear-sky forecast"]
    LOCK --> SOLAR

    SOLAR --> HYST["Update battery_set_for_charging hysteresis"]
    HYST --> SHORT{"Forecast < remaining battery energy * safety?"}
    SHORT -->|Yes| FORCE["Force battery_set_for_charging = True"]
    SHORT -->|No| DEBIT["Calculate debit via Weighted or PID strategy"]
    FORCE --> DEBIT

    DEBIT --> SHORT2{"battery_charge_shortfall?"}
    SHORT2 -->|Yes| SHED1["Shed at most one lowest-priority profile/mode"]
    SHORT2 -->|No| LOW{"SOC <= threshold OR debit < 0?"}

    LOW -->|Yes| MODE_DOWN["Step down variable-power mode or shed lowest priority"]
    MODE_DOWN -.->|"PID holds on transient deficit"| OUT
    LOW -->|No| ADD["Scan profiles in priority order"]

    ADD --> FIT{"debit >= profile power?"}
    FIT -->|Yes| EN["Enable profile (one new per tick)"]
    FIT -->|No| PREEMPT{"Can lower-priority profiles be shed to fit?"}
    PREEMPT -->|Yes| SWAP["Shed lower-priority & enable higher-priority"]
    PREEMPT -->|No| ADJ["Adjust active variable-power group mode"]

    SHED1 --> OUT(["StateOutput"])
    MODE_DOWN --> OUT
    EN --> OUT
    SWAP --> OUT
    ADJ --> OUT
```
