# Tool contract

This is the contract between whoever drives the fixture (an LLM agent, a pytest or Robot Framework run) and the fixture board. Every driver calls the same MCP tools with the same schemas.

Machine-readable copies: `schemas/<tool>.json` (input and output JSON Schema, kind, timeout) and `schemas/errors.json`.
The tables between `GENERATED` markers come from the code in `src/fixture_mcp/contract/`. After changing a model run `fixture contract export`; `fixture contract check` and the test suite fail when this file or the schemas are out of date.

## How a call is checked

1. **Allowlist.** An unknown tool, or a tool of a module that is switched off → `UNKNOWN_TOOL`.
2. **Schema.** Strict types (`"4"` is not `4`), ranges, no unknown fields → `INVALID_PARAMS`.
3. **Profile rules.** The pin, relay, port, channel or bus must be declared in `profiles/fixture.yaml`; lengths and durations stay within `limits` → `NOT_ALLOWED`, `LIMIT_EXCEEDED`.
4. **Timeout.** The board stops a call after the tool's timeout → `TIMEOUT`. The bridge waits 500 ms longer for the link. If the board stays silent even then, the bridge drops the link, the board rolls back, and the rest of the run fails with `BOARD_UNREACHABLE`.
5. **Guards.** After `relay_set` switches a guarded relay on, the board measures the guarded voltage and switches the relay off again when it is outside the window → `GUARD_TRIPPED`.

Steps 1–3 run twice on purpose: the bridge rejects early with a clear message, and the board checks again, so it protects itself whatever sends the command.

## Runs, initial state, rollback

- A run is one session on the board. The bridge opens it when an MCP client connects (or a test starts) and closes it at the end.
- Opening and closing a session both reset the board: outputs go to their `default` level, all relays switch off, UART buffers are emptied.
- The board also rolls back on its own when the link drops, when the link is silent longer than `limits.idle_timeout_s` (the bridge pings every 2 s), and when the run passes `limits.max_run_s`. After the time limit every call returns `RUN_EXPIRED`.
- The agent has no reset tool: the run boundary is the reset.

## Kinds and idempotency

- **read** — does not change the fixture; safe to repeat. Repeated `adc_sample` calls differ by noise, not by state.
- **set** — changes the fixture and is idempotent: repeating the same call leaves the same state and reports `changed: false`.
- **action** — has a side effect, so it cannot be idempotent: `uart_send` sends the bytes again, `uart_read` takes bytes out of the buffer, `cpu_load` loads the CPU.

## Results and errors

Success: the result object described below, as MCP `structuredContent` and as JSON text.

Failure: MCP `isError: true` with the text `{"error": {"code", "message", "details", "stage"}}`. `stage` is `bridge` or `board` — who rejected the call. `details` says what was allowed, measured or exceeded.

<!-- BEGIN GENERATED: errors -->
| Code | Meaning |
|---|---|
| `INVALID_PARAMS` | Parameters do not match the tool schema (type, range, unknown field). |
| `UNKNOWN_TOOL` | The tool is not in the allowlist, or its module is disabled. |
| `NOT_ALLOWED` | The pin, relay, port, channel or bus is not declared in the fixture profile. |
| `LIMIT_EXCEEDED` | The request goes beyond a limit from the profile (length, duration, run time). |
| `GUARD_TRIPPED` | A guarded measurement left its safe window; the board switched the output off. |
| `TIMEOUT` | The call did not finish within its timeout. |
| `RUN_EXPIRED` | The run time limit passed; the board rolled back to the initial state. |
| `NO_SESSION` | A tool was called before a session was opened. |
| `BUSY` | Another client already holds the board. |
| `LOW_BATTERY` | Battery is too low for this call (power module). |
| `BOARD_UNREACHABLE` | The bridge has no working link to the board. |
| `PROFILE_MISMATCH` | The bridge and the board were built for different fixture profiles. |
| `PROTOCOL_ERROR` | A malformed message arrived on the wire. |
| `INTERNAL` | Unexpected failure inside the board or the bridge. |
<!-- END GENERATED: errors -->

## Tools

<!-- BEGIN GENERATED: tools -->
| Tool | Kind | Timeout | Module |
|---|---|---|---|
| [`fixture_info`](#fixture_info) | read | 200 ms | core |
| [`gpio_set`](#gpio_set) | set | 200 ms | core |
| [`gpio_read`](#gpio_read) | read | 200 ms | core |
| [`relay_set`](#relay_set) | set | 1000 ms | core |
| [`uart_send`](#uart_send) | action | 500 ms | core |
| [`uart_read`](#uart_read) | action | timeout_ms + 500 ms | core |
| [`adc_sample`](#adc_sample) | read | 500 ms | core |
| [`i2c_scan`](#i2c_scan) | read | 1000 ms | core |
| [`power_status`](#power_status) | read | 500 ms | power |
| [`cpu_load`](#cpu_load) | action | seconds x 1000 + 3000 ms | load |

### fixture_info

Describe the fixture: GPIO pins with names and modes, relays, UART ports, ADC channels, I2C buses, limits and enabled modules. Call it first to learn what is allowed.

kind: **read** (does not change the fixture; safe to repeat) · timeout: **200 ms** · module: **core** · answered by: **bridge**

Parameters:

No fields.

Result:

| Field | Type | Meaning |
|---|---|---|
| `fixture` | string | Fixture profile name. |
| `board` | string |  |
| `firmware` | string | Firmware (or simulator) version reported by the board. |
| `protocol` | integer |  |
| `profile_hash` | string |  |
| `run_id` | string |  |
| `tools` | list of string | Tools available in this run. |
| `modules` | list of string |  |
| `gpio` | list of object (InfoGpio) |  |
| `relays` | list of object (InfoRelay) |  |
| `uart` | list of object (InfoUart) |  |
| `adc` | list of object (InfoAdc) |  |
| `i2c` | list of object (InfoI2c) |  |
| `limits` | object |  |

### gpio_set

Drive a fixture GPIO output to 0 or 1. Only pins with mode 'out' from fixture_info are allowed. Idempotent: setting the same level again changes nothing.

kind: **set** (changes the fixture; idempotent - repeating the call leaves the same state) · timeout: **200 ms** · module: **core** · answered by: **board**

Profile rule: `pin` must be a GPIO with mode `out` in the profile.

Parameters:

| Param | Type | Allowed | Default | Meaning |
|---|---|---|---|---|
| `pin` | integer | 0..48 | required | GPIO number of the fixture board. |
| `level` | integer | 0, 1 | required | Logic level: 0 = low, 1 = high. |

Result:

| Field | Type | Meaning |
|---|---|---|
| `pin` | integer |  |
| `level` | integer | Level read back after setting. |
| `changed` | boolean | False when the pin already had this level. |

### gpio_read

Read the level of a fixture GPIO listed in fixture_info. Output pins return their driven level.

kind: **read** (does not change the fixture; safe to repeat) · timeout: **200 ms** · module: **core** · answered by: **board**

Profile rule: `pin` must be a GPIO declared in the profile (mode `in` or `out`).

Parameters:

| Param | Type | Allowed | Default | Meaning |
|---|---|---|---|---|
| `pin` | integer | 0..48 | required | GPIO number of the fixture board. |

Result:

| Field | Type | Meaning |
|---|---|---|
| `pin` | integer |  |
| `level` | integer |  |

### relay_set

Switch a relay on or off; relays power the device under test. Idempotent. If the relay has a guard, the board measures the guarded voltage right after switching on and switches the relay off again with GUARD_TRIPPED when the value is outside the safe window.

kind: **set** (changes the fixture; idempotent - repeating the call leaves the same state) · timeout: **1000 ms** · module: **core** · answered by: **board**

Profile rule: `relay` must be declared in the profile.

Parameters:

| Param | Type | Allowed | Default | Meaning |
|---|---|---|---|---|
| `relay` | integer | 0..7 | required | Relay number from the fixture profile. |
| `state` | string | "on", "off" | required |  |

Result:

| Field | Type | Meaning |
|---|---|---|
| `relay` | integer |  |
| `state` | string |  |
| `changed` | boolean | False when the relay already was in this state. |
| `guard_mv` | integer or null | Guarded voltage measured right after switching on (mV), if the relay has a guard. |

### uart_send

Send text (or hex bytes) to a UART port of the device under test. Appends '\n' by default.

kind: **action** (has a side effect: bytes sent, buffer consumed or CPU loaded; not idempotent) · timeout: **500 ms** · module: **core** · answered by: **board**

Profile rule: `port` must be declared in the profile; payload bytes (with newline) <= `limits.uart_max_write`.

Parameters:

| Param | Type | Allowed | Default | Meaning |
|---|---|---|---|---|
| `port` | integer | 1, 2 | required | UART port of the fixture (UART0 is the console). |
| `data` | string | 1..512 chars | required | Text, or hex bytes like '0a1bff' when encoding='hex'. |
| `encoding` | string | "utf8", "hex" | "utf8" | How `data` is written. |
| `newline` | boolean |  | true | Append '\n' after the data. |

Result:

| Field | Type | Meaning |
|---|---|---|
| `port` | integer |  |
| `bytes_sent` | integer |  |

### uart_read

Read what the device sent on a UART port since the last read. Returns when `until` arrives, `max_bytes` are collected or `timeout_ms` passes. The board buffers UART input all the time, so boot logs are not lost between calls.

kind: **action** (has a side effect: bytes sent, buffer consumed or CPU loaded; not idempotent) · timeout: **timeout_ms + 500 ms** · module: **core** · answered by: **board**

Profile rule: `port` must be declared in the profile.

Parameters:

| Param | Type | Allowed | Default | Meaning |
|---|---|---|---|---|
| `port` | integer | 1, 2 | required | UART port of the fixture (UART0 is the console). |
| `max_bytes` | integer | 1..4096 | 1024 | Return at most this many bytes. |
| `timeout_ms` | integer | 0..10000 | 500 | How long to wait for data. 0 = return what is already buffered. |
| `until` | string or null | 1..64 chars | null | Return as soon as this text arrives (it is included in `data`; the rest stays buffered). |
| `encoding` | string | "utf8", "hex" | "utf8" | How `data` is returned. |

Result:

| Field | Type | Meaning |
|---|---|---|
| `port` | integer |  |
| `data` | string |  |
| `bytes` | integer | Number of bytes taken from the buffer. |
| `matched` | boolean | True when `until` was found. |
| `timed_out` | boolean | True when `until` was given and did not arrive in time. |

### adc_sample

Measure voltage on an ADC channel in millivolts. The divider from the profile is applied, so the value is the voltage at the measured point. Averages `samples` readings.

kind: **read** (does not change the fixture; safe to repeat) · timeout: **500 ms** · module: **core** · answered by: **board**

Profile rule: `channel` must be declared in the profile.

Parameters:

| Param | Type | Allowed | Default | Meaning |
|---|---|---|---|---|
| `channel` | integer | 0..7 | required | ADC channel number from the fixture profile. |
| `samples` | integer | 1..64 | 8 | How many readings to average. |

Result:

| Field | Type | Meaning |
|---|---|---|
| `channel` | integer |  |
| `name` | string |  |
| `mv` | integer | Average voltage at the measured point, divider applied (mV). |
| `min_mv` | integer |  |
| `max_mv` | integer |  |
| `samples` | integer |  |

### i2c_scan

Scan an I2C bus (addresses 0x08-0x77) and return the addresses that answered.

kind: **read** (does not change the fixture; safe to repeat) · timeout: **1000 ms** · module: **core** · answered by: **board**

Profile rule: `bus` must be declared in the profile.

Parameters:

| Param | Type | Allowed | Default | Meaning |
|---|---|---|---|---|
| `bus` | integer | 0, 1 | 0 | I2C bus from the fixture profile. |

Result:

| Field | Type | Meaning |
|---|---|---|
| `bus` | integer |  |
| `addresses` | list of integer | 7-bit addresses that acknowledged, ascending. |
| `addresses_hex` | list of string |  |

### power_status

Battery voltage, charge percent, minutes left and charger state.

kind: **read** (does not change the fixture; safe to repeat) · timeout: **500 ms** · module: **power** · answered by: **board**

Parameters:

No fields.

Result:

| Field | Type | Meaning |
|---|---|---|
| `battery_mv` | integer |  |
| `percent` | integer |  |
| `minutes_left` | integer or null | Forecast to the deep-sleep threshold; null when unknown. |
| `charging` | string |  |
| `charger_enabled` | boolean |  |
| `temp_c` | number or null |  |

### cpu_load

Run a compute job with a known answer on the fixture's own CPU cores for `seconds` and check every result. Gives a repeatable CPU load and a self-test of the board under load.

kind: **action** (has a side effect: bytes sent, buffer consumed or CPU loaded; not idempotent) · timeout: **seconds x 1000 + 3000 ms** · module: **load** · answered by: **board**

Profile rule: `seconds` <= `limits.cpu_load_max_s`.

Parameters:

| Param | Type | Allowed | Default | Meaning |
|---|---|---|---|---|
| `kind` | string | "pi", "sieve", "matmul", "sha256", "fft" | required | Compute job; each has a known correct answer (see CONTRACT.md). |
| `seconds` | integer | 1..60 | required | How long to keep the cores busy. |
| `cores` | list of integer | items: 0, 1, 1..2 items, unique | required | CPU cores to load. |
| `cpu_mhz` | integer | 80, 160, 240 | 240 | CPU clock during the job. |
| `precision` | string | "float", "double" | "float" | Number type for pi/matmul/fft. double runs in software and is slower. |

Result:

| Field | Type | Meaning |
|---|---|---|
| `kind` | string |  |
| `seconds` | integer |  |
| `cores` | list of integer |  |
| `cpu_mhz` | integer |  |
| `precision` | string |  |
| `iterations` | integer | Jobs completed on all cores. |
| `iterations_per_core` | list of integer |  |
| `elapsed_ms` | integer |  |
| `answer` | string | Answer of the last completed job. |
| `answer_ok` | boolean | Board's own check of every job against the known answer. |
| `errors` | integer | Jobs whose answer was wrong. |
| `reference_match` | boolean or null | Bridge's independent check of `answer` against the reference on the PC. |

<!-- END GENERATED: tools -->

## cpu_load jobs

Each job has a known answer. The board checks every job it runs (`answer_ok`, `errors`). The bridge checks the last `answer` again against the reference computed on the PC (`reference_match`), so a board with a wrong reference table is caught too. Float answers are written with 7 significant digits for `float` and 15 for `double`.

<!-- BEGIN GENERATED: jobs -->
| Kind | Job | Expected answer | Tolerance (float / double) |
|---|---|---|---|
| `pi` | Leibniz series, 200000 terms: 4 * sum((-1)^k / (2k+1)). Answer: the value. | `3.14158765358979` | 1e-05 / 1e-09 relative |
| `sieve` | Sieve of Eratosthenes, count primes below 200000. Answer: the count. | `17984` | exact |
| `matmul` | 32x32 matrices A then B filled row by row from xorshift32 (seed 1, shifts 13/17/5), value = x / 2^32 * 2 - 1. C = A x B. Answer: sum of \|C[i][j]\|. | `1582.57316197982` | 1e-05 / 1e-09 relative |
| `sha256` | SHA-256 applied 1000 times to b'fixture' (digest of digest). Answer: hex. | `7864905ca53a51e48f720ab0def142a0b35ca46acf0ff51835d57f224773c9ad` | exact |
| `fft` | 1024-point FFT of sin(2*pi*37n/N) + 0.5*sin(2*pi*101n/N). Answer: the two strongest bins in 1..N/2-1, ascending, as 'a,b'. | `37,101` | exact |
<!-- END GENERATED: jobs -->

## Modules

`power_status` (module `power`) and `cpu_load` (module `load`) exist only when their module is listed in the profile's `modules`. The default profile enables `load`. `power_status` is specified but not implemented yet: it needs the 18650 / TP4056 power hardware.
