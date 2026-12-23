# Changelog

Raising `__version__` with a matching entry here publishes a release when it reaches `main`.
Each heading is `## <version> · <verified status>`.

## 4.1.3 · pilot

- **VB6-style AF ramps** in the loopback test: calibrated by peak field or uncalibrated by peak ADC voltage. Each ramp's drive is capped at 50% over what it should need.
- **The coil sets the frequency.** Choosing a coil locks the loopback to that coil's frequency.
- **Run History** reopens past runs on the signal plot, and the DAC and ADC curves switch on and off separately.
- **Relay Wiring Setup** also checks that every coil disconnects with all relays off.
- Ramps ran on the instrument on 22 and 23 December 2026. Some, on both coils, showed sudden jumps in the monitor signal. A shared part of the station's AF circuit is suspected, and the cause is not confirmed. Check each ramp's plot before relying on it.

## 4.1.2 · released

- **New app icon** in the program, window, taskbar and app header.
- Nothing else in the app changed since 4.1.1.
