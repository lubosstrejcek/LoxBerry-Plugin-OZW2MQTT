# OZW2MQTT – LoxBerry plugin

Reads your boiler through the **Siemens OZW672 web server** (Brötje, Siemens Albatros / LMS controllers and other boilers on the Siemens LPB/BSB bus) and publishes the values to MQTT, so the LoxBerry MQTT Gateway can pass them to the Loxone Miniserver.

- **Read-only by default.** The OZW672 JSON API is only read; nothing is written unless you switch on one of the two optional functions below, and even then only that one datapoint can be written.
- **Datapoints by menu path** (`"<menu>/<datapoint>"`), not by Id – the OZW re-numbers its pages, paths survive that. *Discover* on the plugin page lists every datapoint of your installation.
- **Optional: heating circuit mode from Loxone.** A Loxone block computes the wanted mode (3 comfort, 0 protection, 1 automatic); the plugin reads it from the Miniserver and writes it to the boiler – only after the value is stable, with a minimum gap between writes, a daily limit (the controller's memory) and a fallback to *Automatic* when Loxone cannot be read.
- **Optional: weekly legionella boost.** Raises the maximum flow temperature for a few hours once a week (for hot water charged from a buffer tank without its own heater).
- MQTT broker and Miniserver login are taken from the LoxBerry settings – no password stored twice. Runs as a systemd service as user `loxberry`; uses `python3-requests` and `python3-paho-mqtt`.

## MQTT topics (retained, base topic `heating/brotje`)

Defaults for a Brötje boiler with LMS15 and a Czech OZW menu – adjust the paths on the plugin page for your language and device.

| Topic | Value |
|---|---|
| `temps/boiler`, `temps/boiler_setpoint`, `temps/return` | boiler, set point and return temperature (°C) |
| `pressure` | water pressure (bar) |
| `fault`, `fault/text`, `maintenance`, `maintenance/text` | fault and service code (0 = none) |
| `burner/state`, `burner/state/on`, `burner/modulation` | burner state, 1 = burning, modulation (%) |
| `boiler/state`, `hc1/state`, `dhw/state` (+ `/text`) | state codes of boiler, heating circuit 1, hot water |
| `stats/burner_hours`, `stats/burner_starts`, `stats/heating_hours` | counters |
| `stats/gas_total_kwh`, `gas_heating_total_kwh`, `gas_dhw_total_kwh` | gas energy (kWh) – for a gas meter in Loxone |
| `temps/outside`, `temps/outside_damped` | outdoor and damped (building) outdoor temperature |
| `hc1/mode`, `hc1/setpoint_comfort`, `hc1/setpoint_reduced`, `hc1/curve_slope`, `hc1/flow_max` | heating circuit 1 settings |
| `control/hc1_mode/requested`, `boiler`, `source`, `writes_24h`, `last_write` | what Loxone asks for, what the boiler has, who switched it |
| `bridge/status`, `bridge/ozw` | 1 = plugin running (MQTT last will), 1 = OZW672 readable |

## Setup

1. Install the plugin ZIP in LoxBerry (System → Plugin Management).
2. On the plugin page enter the OZW672 address, user and password (the OZW web login), save. *Read all datapoints now* shows what was found.
3. Wrong language or another boiler? *Discover datapoints* lists every path – copy the ones you want into *Datapoints (JSON)*.
4. In Loxone add a *Virtual UDP Input* (port of the MQTT Gateway, default 11885) with commands like `MQTT:\iheating/brotje/temps/boiler=\i\v`.
5. Optional: switch on *Heating circuit mode from Loxone* (start with *Dry run*), fill in the UUID of your Loxone Formula block; or the *Legionella boost*.

## Notes

- The OZW672 allows only a few sessions at a time – avoid having its web page open for hours while the plugin runs.
- Writes go to the controller's non-volatile memory: keep *Max. writes per day* low (default 8). The legionella boost writes twice a week.

## Support

If the plugin saves you time, you can support its development with a coffee: [buymeacoffee.com/lubosstrejcek](https://buymeacoffee.com/lubosstrejcek).

## License

MIT – © 2026 STREYDA s.r.o., Luboš Strejček
