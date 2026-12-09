# Firmware (ESP32-S3, ESP-IDF)

The firmware runs the fixture tools and enforces safety. The PC-side MCP bridge talks to it over Wi-Fi with JSON-RPC 2.0.

Requirements: ESP-IDF v6.0 or newer and an ESP32-S3 with 16 MB flash.

## Build and flash

```bash
. ~/esp/esp-idf/export.sh
cd firmware
idf.py set-target esp32s3     # once
idf.py menuconfig             # Fixture configuration: Wi-Fi, token, pins, timeouts
idf.py build flash monitor
```

The board logs its IP address after it connects, for example `wifi: got IP 192.168.1.50`.

`sdkconfig` holds the Wi-Fi password and token, so it is git-ignored. Shared defaults live in `sdkconfig.defaults`.

## Manual check

```bash
python3 tools/fixture_cli.py 192.168.1.50 sys_info
python3 tools/fixture_cli.py 192.168.1.50 relay_toggle '{"relay":0,"state":"on"}' uart_read '{"timeout_ms":1000}'
python3 tools/fixture_cli.py 192.168.1.50 --raw describe
```

The CLI wraps the calls in `session_open` / `session_close`, so the board is rolled back when it finishes.

## Protocol

- TCP port 3333 (configurable). One JSON-RPC 2.0 request per line, one response per line.
- One client at a time. A second client gets an error and is disconnected.
- Every request needs an `id`; notifications are not supported, so every call can be logged with its answer.
- Tools that touch hardware need an open session: call `session_open` first.
- Successful results include `elapsed_us`, the time the tool took on the board.

### Methods

| Method | Params | Session |
| --- | --- | --- |
| `session_open` | `token?`, `client?` | — |
| `session_close` | — | yes |
| `ping` | — | — |
| `describe` | — | — |
| `sys_info` | — | — |
| `reset_state` | — | yes |
| `gpio_set` | `pin`, `level` (0/1) | yes |
| `gpio_read` | `pin`, `pull?` (`keep`/`none`/`up`/`down`) | yes |
| `relay_toggle` | `relay`, `state` (`on`/`off`) | yes |
| `uart_send` | `data`, `encoding?` (`text`/`hex`) | yes |
| `uart_read` | `max_bytes?`, `timeout_ms?` | yes |
| `adc_sample` | `pin`, `samples?` | yes |
| `i2c_scan` | `first?`, `last?` | yes |

`describe` returns the full parameter schemas as JSON Schema, straight from the firmware's tables. The bridge can compare them with its own contract.

`relay_toggle` takes the target state, not "flip". Calling it twice with the same state gives the same result.

### Error codes

| Code | Meaning |
| --- | --- |
| -32700 | Invalid JSON |
| -32600 | Not a JSON-RPC 2.0 request, missing `id`, line longer than 4 KB |
| -32601 | Method is not on the allowlist |
| -32602 | Params fail the schema: unknown field, wrong type, out of range, missing |
| -32603 | Internal error (out of memory) |
| -32001 | Safety limit: pin or relay not allowed |
| -32002 | Command or run timeout; the state was rolled back |
| -32003 | No session, or the fixture is busy with another client |
| -32004 | Hardware error (UART, ADC, I2C bus stuck) |
| -32005 | Invalid token |

## Safety

| Rule | Where |
| --- | --- |
| Allowlist of methods; anything else is rejected | `rpc.c` |
| Params checked against a schema on the board; unknown fields rejected | `schema.c` |
| Allowlist of pins; at boot, reserved pins (flash, PSRAM, USB, strapping, console) and pins used twice stop the firmware | `pins.c` |
| Output drive strength capped (`FIXTURE_GPIO_DRIVE_CAP`) | `tool_gpio.c` |
| Relay switches itself off after `FIXTURE_RELAY_MAX_ON_S` | `tool_relay.c` |
| ADC1 only (ADC2 does not work with Wi-Fi); a saturated reading is flagged | `pins.c`, `tool_adc.c` |
| Per-command timeout; on overrun the state is rolled back | `rpc.c` |
| Rollback on `session_open`, `session_close`, disconnect, idle timeout (30 s) and run timeout (30 min) | `rpc_server.c`, `safety.c` |
| Relays off and pins set to floating inputs before Wi-Fi starts | `app_main.c` |
| Optional session token, compared in constant time | `tool_sys.c` |

## Known limits

- **Current limits.** Current cannot be measured without an INA219, which is part of the power module. For now the only limit on outputs is the drive strength cap.
- **Command timeout** is not preemptive. Blocking tools cap their own waits by the remaining time, and the dispatcher rolls back if a tool still overruns.
- **Low battery check** comes with the power module.
- **OTA and file system.** The partition table already has two OTA slots and a LittleFS partition, but there is no OTA update command and no file system mount yet.
- **Not tested on hardware yet.** The firmware builds; the tools have not been run on a real board.

## Layout

```text
main/
  app_main.c       boot order: pins -> safe state -> Wi-Fi -> server
  pins.c           pin map from Kconfig and its checks
  safety.c         init and rollback of all tool hardware
  schema.c         parameter validation, JSON Schema export
  rpc.c            JSON-RPC dispatch, method allowlist, command timeout
  rpc_server.c     TCP server, session, idle/run timeouts
  net_wifi.c       Wi-Fi station
  tool_*.c         tools: sys, gpio, relay, uart, adc, i2c
  Kconfig.projbuild
partitions.csv     16 MB: 2 x 4 MB OTA + 8 MB LittleFS
tools/fixture_cli.py
```
