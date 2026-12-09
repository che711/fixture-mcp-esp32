# fixture-mcp-esp32

**An ESP32-S3 test fixture that an AI agent drives through MCP.**

The agent calls tools such as GPIO, relay, UART, ADC and I2C. The board runs them and returns measurements. Safety limits live in the firmware, so they hold no matter what the agent decides. Every call is logged, and any run can be replayed without the LLM.

> **Status:** early work in progress. The design is settled; code is being built in the stages listed under [Roadmap](#roadmap). Sections marked *planned* describe the target state, not what is in the repo today.

---

## Why this project

This project shows how to connect an LLM agent to real hardware safely:

- **A clear tool contract.** Every tool has a parameter schema, a timeout and value limits.
- **Protection in the firmware.** Dangerous commands are rejected by the board, not just by the PC-side code.
- **A full call log and repeatable runs.** A run can be reconstructed from its log and replayed with the same result.
- **An honest comparison.** The same tasks are given to an LLM agent and to a plain script, and success rate, time and cost are measured for both.

The board's own functions are simple. The value is the framework around them: agent, tools, safety, logging and reports. The bridge, log and reporting are designed for reuse in a HIL test bench and in an agent that orchestrates Robot Framework tests.

## Architecture

```mermaid
flowchart LR
    subgraph PC["PC / CI"]
        R["Deterministic runner<br/>(pytest / Robot Framework)"]
        A["LLM agent<br/>(cloud API or Ollama / llama.cpp)"]
        B["MCP bridge (Python)<br/>schema validation · call log"]
        S["Hardware simulator<br/>(mock tools)"]
        REP["Allure reports"]
    end
    subgraph ESP["ESP32-S3 (ESP-IDF)"]
        F["Tool firmware<br/>allowlist · limits · timeouts · state rollback"]
        OPT["Optional modules<br/>power · CPU load · TinyML"]
    end
    DUT["Device under test"]

    R --> B
    A --> B
    B --> F
    B -.->|no board| S
    B --> REP
    F --> DUT
    F --- OPT
```

| Component | Role |
| --- | --- |
| **Deterministic runner** | Fixed test steps in pytest or Robot Framework. Runs in CI without an LLM. |
| **LLM agent** | Gets a goal, picks its own steps and adapts as it goes. Uses a configurable backend: a cloud API or a local model with tool calling. |
| **MCP bridge** | Python service on the PC. Exposes the board's tools over MCP, validates schemas and writes the call log. Both the agent and the runner talk to the board only through it. |
| **Firmware** | ESP-IDF on the ESP32-S3 (16 MB flash). Runs the tools and enforces safety. Two OTA slots for updates over the air. |
| **Simulator** | Mock version of the tools, so the whole project runs without a board. |

No LLM runs on the ESP32-S3: the model runs on the PC or in the cloud.

## MCP tools

| Tool | What it does | Scope |
| --- | --- | --- |
| `gpio_set`, `gpio_read` | Sets and reads a pin level | Core |
| `relay_toggle` | Switches a relay (power to the device under test) | Core |
| `uart_send`, `uart_read` | Sends data to UART and reads the device's response or log | Core |
| `adc_sample` | Measures voltage on an ADC input | Core |
| `i2c_scan` | Scans the I2C bus and returns device addresses | Core |
| `power_status` | Returns voltage, charge %, runtime forecast and charging state | Power module |
| `cpu_load` | Runs a given computation on given cores for a given time; returns duration and answer check | Load module |

Rules every tool follows:

- **Schema.** Input and output schemas are checked on both the bridge and the firmware.
- **Timeout** on every call.
- **Idempotent.** Calling again with the same parameters does not change the result.
- **State rollback.** After a test, all pins and relays return to their initial state.

## Safety in the firmware

The safety layer runs on the board and works regardless of what the agent decides:

- **Allowlist.** The firmware rejects any command that is not on the list.
- **Limits** on current and voltage for each output.
- **Timeouts** per command and per run.
- **Low battery.** Long tests are refused when the battery is low.
- **Rollback.** After a test or a lost connection, all pins and relays return to their initial state.
- **Schema validation** in the firmware, not only in the bridge.

Each limit has its own test showing that a dangerous command from the agent is rejected.

## Agents

An agent is a loop: observe the state, choose an action, run it, check the result. What chooses the action can change without touching the firmware, because the MCP tools are the same for every option.

| Option | How it works | Where it runs |
| --- | --- | --- |
| Deterministic runner | Steps are fixed in advance (pytest or Robot Framework) | PC, CI |
| LLM agent | Gets a goal, chooses steps, adapts along the way | Cloud API or local (Ollama, llama.cpp) |
| Hybrid | LLM writes a scenario once, a human reviews it and saves it as a normal test; CI runs the script without the LLM | PC, CI |

## LLM agent vs. script

This comparison is the main result of the project. Both options get the same task, the same MCP tools, the same timeouts and the same firmware safety. The board is reset before each run. Each task is repeated a fixed number of times, chosen before measuring. The model, its version and its settings are recorded with every result.

| Task | What it tests | Hypothesis |
| --- | --- | --- |
| Turn the relay on, read the UART response, compare with the expected value | Simple known scenario | Script |
| Sample ADC voltage and compare with a threshold | Simple known scenario | Script |
| Find devices on the I2C bus and check the list | Simple known scenario | Script |
| Device does not respond: find the cause, choosing steps on its own | Unexpected situation | LLM |
| Parse a strange log and group the failures | Understanding text | LLM |
| Write a new scenario from a goal description | Test authoring | LLM |

Metrics:

| Metric | How it is calculated |
| --- | --- |
| Success rate | Successful runs / total repeats of the task |
| Time | From task start to result |
| Cost | Tokens and money per run (zero for the script) |
| Stability | Spread of results between repeats of one task |

**Results:** *pending.* The table "task × option × metrics" will be published here after the first measurement. The hypotheses above are checked by measurement, not taken on trust.

## Logging, replay, reports and CI

- **Call log.** Every tool call is logged with time, parameters, response and board measurements. Agent actions and the board's power decisions go into the log too.
- **Replay.** A log can be replayed without the LLM: the same calls in the same order.
- **Scenarios.** A scenario written by the LLM and reviewed by a human is saved as a normal pytest or Robot Framework test. Scenarios and logs on the board are stored in the flash file system.
- **Reports.** An Allure report with the call log for each run.
- **CI.** GitHub Actions or Jenkins runs the tests and publishes the Allure report.
- **Simulator.** Mock tools so the project runs without a board, plus tests for the tool layer itself.

## Quick start (simulator, no board) — *planned*

The simulator is the first thing to be built (stage 2 of the roadmap). Once it is ready, this section will hold the exact commands to:

1. Install the Python bridge and simulator.
2. Start the MCP bridge in simulator mode.
3. Run the deterministic test suite.
4. Open the Allure report.

## Repository layout — *planned*

```text
firmware/     ESP-IDF firmware: tools, safety, OTA
bridge/       MCP bridge (Python): schemas, call log
simulator/    Mock hardware tools
agents/       Deterministic runner and LLM agent
tests/        Tool-layer tests and scenarios (pytest / Robot Framework)
benchmarks/   LLM agent vs. script tasks and results
modules/      Optional modules: power, CPU load, TinyML
docs/         Tool contract, wiring diagrams
```

## Roadmap

The core is finished first; optional modules come after.

- [ ] **1. Task and contract.** Choose a real device to test and describe the MCP tool schemas. Result: contract document.
- [ ] **2. Simulator and bridge.** Mock tools and the Python MCP bridge. Result: the project runs without a board.
- [ ] **3. Firmware.** ESP-IDF tools with safety, timeouts and state rollback. Result: the same tests pass on the real board.
- [ ] **4. Log and runner.** Call log, deterministic runner, Allure report. Result: a run can be replayed from its log.
- [ ] **5. LLM agent and comparison.** Run the same tasks with the LLM agent. Result: table of success rate, time and cost.
- [ ] **6. CI.** GitHub Actions or Jenkins runs the suite and publishes the report.
- [ ] **7. Presentation.** README, diagram, demo video, quick start.
- [ ] **8. Optional modules.** 18650 power, CPU load, TinyML, one at a time.

## Optional modules

These are not required. Each one plugs into the framework as a new tool.

### 18650 battery power

- Chain: 18650 cell → TP4056 → OUT+ → ESP32-S3 power.
- Voltage divider on the ADC: 100 k resistors, 100 nF capacitor at the input, divider ground on BAT−, not on MCU ground.
- 5 V input to the TP4056 goes through a P-MOSFET or load switch with its gate driven by a GPIO, so the board turns charging on and off itself.
- TP4056 CHRG and STDBY outputs go to two GPIOs, so the board knows when charging is in progress and when it has finished.
- Logic: below 3.5 V, start charging; stop on the STDBY signal (hysteresis); below 3.2 V, save state and enter deep sleep.
- Gentle mode: stop charging at 4.0–4.1 V instead of 4.2 V. Usable capacity is about 60–70 % of full, and the cell ages more slowly.
- NTC sensor at the cell: charging does not start above 40–45 °C or below 0 °C.
- Charge current reduced from 1 A to 0.5 A with the PROG resistor.
- INA219 over I2C to measure current: cell voltage alone shows sag, not current.

### Power model

- Goal: tell a temporary voltage sag under load from real discharge, and estimate minutes left until the threshold.
- Input: the last 30–60 voltage samples and the load state (Wi-Fi, relay, computation).
- v1: threshold with hysteresis plus light tuning of two numbers (sag with Wi-Fi on, cell aging). Then linear regression, then a small network on TFLite Micro.
- Trained on the PC from board logs; a new model is checked on old data and deployed over OTA.
- The model does not replace the hard safety thresholds: they fire regardless of the model.

### CPU load

- `cpu_load(kind, seconds, cores)` produces a repeatable load to measure the "load → voltage sag" relationship.
- Computations: π by series, prime sieve, matrix multiplication, SHA-256 in a loop, FFT.
- Parameters: CPU frequency (80, 160, 240 MHz), core 0 or 1, float or double (double is done in software and is slower).
- Each computation has a known correct answer; a wrong answer or a hang signals overheating or low voltage.
- The loop calls `vTaskDelay` so the watchdog does not fire.

### Future ideas

UART sniffer with LLM analysis, USB HID with a camera, power consumption profile.

## Acceptance criteria

| Criterion | How it is checked |
| --- | --- |
| Real task | The project tests a specific device that used to be checked by hand; what is checked is documented |
| Measured effect | Time saved, number of flaky tests found, cost per run |
| LLM agent vs. script | Same tasks for both: success rate, time, token cost |
| Repeatability | A run log replays without the LLM with the same result |
| Safety | A dangerous command from the agent is rejected by the firmware; each limit has a test |
| Simulator | The project runs without a board; tool-layer tests pass |
| CI | A run in GitHub Actions or Jenkins publishes an Allure report |

## License

[Apache License 2.0](LICENSE)
