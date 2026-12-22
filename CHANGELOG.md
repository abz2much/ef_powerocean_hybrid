# Changelog

## Unreleased

### Fixed

- **Cloud entities briefly unavailable**: one failed request to the EcoFlow
  cloud (timeout, network or server error) made the cloud's entities unavailable
  until the next good one. The last values now stay for up to 70 seconds while
  the cloud cannot be reached; a longer outage still makes the entities
  unavailable, and a rejected request still does so at once. From niltrip's
  powerocean (#232).

### Tests and CI

- The MQTT retry test no longer fails at random. The retry starts MQTT as a
  background task, which the test did not wait for, so it sometimes checked the
  connection before the start had finished.

## 1.3.0

### Added

- **Solar Surplus** sensor (`solar_surplus`): Solar Power minus House Power in W
  (Modbus only), whether the surplus charges the battery or is exported.
- **Device triggers** for the integration's six events on the inverter device of
  Modbus entries (not offered on battery-pack sub-devices or cloud-only entries).
- **Writable Circuit Breaker Capacity Setting** number (`breaker_capacity_control`,
  register 40540, 5 to 400 A, box mode, disabled by default). The read-only
  Circuit Breaker Capacity sensor stays visible while the number is disabled.
- **Surplus solar blueprint** (`blueprints/automation/ef_powerocean_hybrid/surplus_device.yaml`)
  and [automation examples](docs/automations.md) covering actions, device triggers
  and the blueprint.
- Names for fault codes 75 (PV1 bus slow undervoltage), 145 (Grid relay
  overcurrent alarm) and 149 (BACKUP port overload warning, grid-connected
  operation).

### Changed

- A control word that sets the battery power switch (bits 8-9) is now refused.
  The switch can stop the battery charging or discharging, and the inverter
  keeps it after Home Assistant lets go, even under the EcoFlow app. The
  integration never sets it, so nothing changes in use; this stops a future
  bug from leaving the battery stuck.
- The `set_battery_command`, `run_control_test` and `cancel_control_test` actions
  now accept an `entity_id` of the inverter as well as `device_id`, or neither
  when only one Modbus inverter is set up.
- The errors raised for a failed Modbus poll (`cannot_connect`,
  `reconnect_failed`, `read_failed`) are now translated.

### Fixed

- A grid energy total that catches up after the inverter kept it flat for hours
  is accepted at once up to what Grid Power measured since it last rose, instead
  of being held for up to 20 minutes. Unmeasured spikes are still held.
- The "Entities unavailable after a good poll" watchdog alert ignores restored
  registry entries for entities the integration no longer creates.
- On the Ocean 2 Plus Single Phase, the export cap now comes from register 40538
  and `feed_in_power_max_effective` is no longer created (register 40609 holds a
  voltage on this model, which read as about 82.8 kW). This changes control on
  that model: export-limit control (`_device_export_limit`) now uses the real
  configured cap instead of about 82.8 kW.
- Cloud backup reserve and surplus solar settings now default the charge limit
  (`sysBatChgUpLimit`) to 100 % when the system omits it, matching the EcoFlow
  app, instead of leaving those numbers unavailable.
- Cancelling a control test while it waits for the hand-back no longer writes
  the default method and setpoints again, which used to renew the control window
  and delay the hand-back.

## 1.2.3

Ported from EF-PowerOcean-TcpModbus. These only matter with Modbus Control on.

### Fixed

- A power setpoint sensor could show 65,536 times the real value, such as
  655,360,000 W for 10,000 W, when a poll fell just after a setpoint write. The
  inverter repeats a new setpoint in the order it was written for a few
  seconds. A setpoint beyond 30,000 W is now decoded the other way round, and
  dropped if it is still too big. Only the sensors were affected: the setpoint
  check already waited for the inverter to settle.

### Changed

- Leaving a power mode for automatic now writes the default method before it
  clears the old setpoint. A setpoint of 0 means "no limit" to the battery
  limits method, so the old order could leave the battery unlimited for a
  moment. Handing back to the EcoFlow app already used this order.
- A control word that sets bit 2 or any of bits 10-31, which EcoFlow has not
  published a meaning for, is now refused like the off-grid and shutdown bits.
  The integration never builds such a word; this is a further safeguard.

## 1.2.2

Nothing changes for users.

### Changed

- Battery data from the EcoFlow cloud is now read with Home Assistant's own
  JSON helpers instead of importing orjson directly. Home Assistant 2026.12.2
  replaced orjson with meteorjson, and the integration now follows whichever
  JSON library Home Assistant uses.

### Tests and CI

- The tests run on Home Assistant's own pytest-homeassistant 2026.12.0. The
  retired pytest-homeassistant-custom-component stopped at Home Assistant
  2026.10.4, so neither 2026.11 nor 2026.12 had been tested. The latest and beta
  CI jobs now really run the newest Home Assistant.
- The job for the oldest supported release, 2026.9.0, keeps the retired
  package, through a shim in `tests/conftest.py`.
- Two tests now create the area and label they assign: Home Assistant 2026.12
  refuses ones that do not exist.
- A failing test is now reported instead of hanging the run: the fake
  inverter drops connections still open when it shuts down.
- New tests: no module imports orjson, and a broken battery payload logs one
  warning while a payload that is not an object is skipped quietly.
- The hassfest action is updated to its latest version.

## 1.2.1

Fixes from the two integrations this one is built from:
EF-PowerOcean-TcpModbus 2.10.1 to 2.12.0, and niltrip/powerocean 2026.11.22 and
2026.12.3-beta.1.

### Added

- Battery Heating: a binary sensor, and a Battery heating state of Operating
  Mode. A PowerOcean Three Phase reports it while it heats its batteries in the
  cold.
- Names for fault codes 80 (PV3 hardware overcurrent), 256 (Battery temperature
  too low) and 583 (Energy storage module knob OFF).

### Changed

- The Modbus request timeout is now 10 seconds instead of 3, for inverters that
  answer slowly. A poll may take up to 25 seconds.
- If MQTT fails to start, for example because the EcoFlow cloud cannot be
  reached right after a restart, it is now tried again every 5 minutes instead
  of staying off until a reload. Only the first failure is logged as a warning.

### Fixed

- A Modbus request the connection loses, for example when the inverter closes an
  idle connection just as a poll starts, is now sent once more on a new
  connection instead of failing the poll. A refusal from the inverter is not
  sent again.
- A restart of more than a minute no longer counts as readings standing still.
  This could set off the frozen, counter stalled or telemetry stalled reading
  check right after Home Assistant was down.
- MQTT energy stream reports without power values are now ignored. Before, they
  showed 0 W everywhere until the next report.
- An MQTT energy stream report with a power value too large for 32 bits is now
  ignored, instead of logging an error.
- The firmware version is now passed to the device as it is made. Home
  Assistant 2027.12 stops accepting it set afterwards.

## 1.2.0

### Added

- Battery energy by direction, for the Energy dashboard of Home Assistant
  2026.12: Battery Charged From Grid, Battery Charged From Solar, Battery
  Discharged To House and Battery Discharged To Grid, each as a lifetime total
  and a daily sensor. They split the Modbus battery charged and discharged
  totals by the energy flows, start at 0, and exist only on a system whose
  battery totals come from Modbus. See
  [Battery energy by direction](docs/configuration.md#battery-energy-by-direction).

### Changed

- The energy flows (Grid to battery, Solar to battery, Battery to house and the
  others) now come from Modbus first, worked out from Solar, Grid and Battery
  Power, with the cloud as backup, like house power. Their `source` attribute
  says which is shown. Their entity IDs stay the same. A system with Modbus
  alone now has them too.
- On a system set up through the cloud alone, the energy flows are now shown
  in whole watts. They are unavailable until the cloud has reported once since
  start, and whenever its report is more than 120 seconds old.

### Fixed

- The energy flows (Grid to house, Battery to grid and the others) split power
  the wrong way whenever they came from the cloud heartbeat rather than the
  MQTT energy stream: in short gaps of the stream, or all the time with live
  power off. On the PowerOcean Single Phase the heartbeat's grid power is
  negative while importing, so imported power was shown as battery export. The
  Grid power (heartbeat) sensor itself keeps the cloud's sign.

## 1.1.0

### Added

- Grid Power Import and Grid Power Export: Grid Power split into two sensors that
  are never negative, in watts, so no template sensors are needed to split it by
  its sign. With the cloud, they follow Grid Power's source.

## 1.0.0

This is the first release. It combines two integrations into one, with its own domain
`ef_powerocean_hybrid`, so it can run beside both while you move over:

- [EF-PowerOcean-TcpModbus](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus)
  v2.10.0 by MaxGrmm, for Modbus reading and battery control.
- [powerocean_single_phase](https://github.com/abz2much/powerocean_single_phase)
  v1.0.1, for the EcoFlow cloud, its MQTT connection and the app's scheduled
  tasks, on the PowerOcean Single Phase.

Home Assistant 2026.9 or newer is required. The integration is in English only.

### Added to EF-PowerOcean-TcpModbus

- A PowerOcean Single Phase can use the EcoFlow cloud, set up beside Modbus or
  on its own. The cloud adds the values Modbus does not have, and each battery pack as its
  own device with its health, cycles, temperatures and firmware. A system with
  the cloud loads even when the inverter does not answer over Modbus, and
  reloads with Modbus once it answers.
- Each value that both sources report is one entity: house, battery and grid
  power, state of charge, inverter voltage and grid frequency. It shows Modbus
  while Modbus has a current reading and the cloud otherwise, and its `source`
  attribute says which. The battery energy totals keep the source the system
  was set up with.
- The new options are Extended connection (MQTT), Live power values (MQTT) and
  Max schedule power. With MQTT on, you can change the app's backup reserve,
  surplus solar energy delivery and battery save mode, and LED brightness goes
  over MQTT when Modbus has no reading. The app's scheduled tasks become
  switches, with an Active schedule sensor and the actions `add_schedule`,
  `update_schedule` and `delete_schedule`.
- A dashboard card, "EF PowerOcean schedules", shows and edits the scheduled
  tasks.
- The new Battery Mode **Schedules** runs the app's schedules while Modbus
  Control is on. A Charge schedule charges at its power; a Use battery schedule, a
  gap or a switched-off schedule runs Automatic. It is selected when Modbus
  Control is switched on with the cloud set up. Its list comes from MQTT, else
  the cloud's regular data, else a copy saved on disk. Control Status shows the
  schedule and the source.
- Reconfigure can add the cloud to a system set up with Modbus, or a Modbus
  address to a system set up through the cloud, keeping every entity's ID,
  name, labels and area.
- Diagnostics have a cloud part. Every serial number is replaced and the
  EcoFlow account is left out.

### Changed from EF-PowerOcean-TcpModbus

- Modbus Control always starts off when Home Assistant starts or the entry
  loads.
- Modbus Control cannot be switched on while EF-PowerOcean-TcpModbus, or a
  second entry of this integration, has its own Modbus Control on for the same
  address, and is switched off if that one's control comes on later.
- Switching Modbus Control off, unloading the entry or stopping Home Assistant
  releases the command first (the default method and setpoint 0), so the
  inverter does not carry on with it for up to 60 seconds.
- Every control word is checked for the off-grid and shutdown bits before it is
  written.
- The power setpoint is read back on every poll. If the inverter holds a
  different value on two polls in a row, Modbus Control is switched off and the
  log says what it held.
- Commands go out one at a time, and a clock that steps back no longer stalls
  the control timers.
- Entities and the device are keyed by the inverter's serial number.
- Single-phase inverters no longer get L2 and L3 voltage and current sensors,
  which always read 0. On the PowerOcean Single Phase, the PV string 3 sensors
  start disabled.
- The German translation and `scripts/control_feature_scan.py`, which wrote to
  the inverter outside the integration, are removed.
- The integration has its own icon.

### Changed from powerocean_single_phase

- MQTT asks for the schedules and the live power stream once its connection is
  up, and again after a reconnect. Before, the first requests could be lost.
- A command is refused while MQTT is reconnecting. Before, it was held and sent
  on reconnect, long after Home Assistant had reported it failed.
- MQTT stops when Home Assistant stops.
- The MQTT connection now logs: a dropped connection is a warning, and connects,
  commands and replies are logged at debug level. The user ID in paho's debug
  log is masked.
- The EcoFlow user ID no longer shows in the log. paho named its thread after
  the MQTT client ID, which ends in the user ID; the thread now has its own
  name.
- A schedule the system reports with a time past 23:59 is no longer shown as a
  switch. It still counts toward the 6 schedules and for overlaps, and the log
  warns about it once.
- Wi-Fi, Ethernet and 4G state show "Connected" or "Not connected" for the codes
  seen on a real system. The Heartbeat update time sensor is off by default.
