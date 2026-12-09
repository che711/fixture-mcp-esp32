# Fixture

An ESP32-S3 test fixture that AI agents and ordinary test runners drive over [MCP](https://modelcontextprotocol.io).
The agent calls tools — GPIO, relay, UART, ADC, I2C, a CPU load job — and the board executes them and returns measurements.

The point is the frame around the hardware: a strict tool contract, protection that lives on the board and works whatever the agent decides, a journal of every call, and runs that repeat exactly. An LLM agent and a scripted pytest run use the same tools, so they can be compared on the same tasks.

```mermaid
flowchart LR
    A[LLM agent] -->|MCP| B
    R[pytest / Robot Framework] -->|MCP or Python API| B
    B["MCP bridge (PC)<br/>schema + profile checks<br/>timeouts, journal"] -->|JSON lines over TCP / Wi-Fi| F
    F["ESP32-S3 board<br/>tools + protection<br/>rollback, run limit"] --> D[Device under test]
    B --> J[(run journal<br/>JSONL)]
    S["Simulator<br/>same protocol, fault injection"] -.replaces the board.- F
```

**Status:** stages 1–2 are done — tool contract, MCP bridge, hardware simulator, tests. The firmware (stage 3) implements [`contract/PROTOCOL.md`](contract/PROTOCOL.md) next; the same tests then run against the real board.

## Quick start (no board needed)

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt

pytest                                   # 220+ tests, about 10 s
fixture call relay_set '{"relay": 0, "state": "on"}' \
             uart_read '{"port": 1, "until": "ready", "timeout_ms": 2000}' \
             i2c_scan \
             gpio_set '{"pin": 0, "level": 1}'
```

The last call is refused: GPIO0 is a strapping pin.

```json
{"tool": "gpio_set", "ok": false, "error": {"code": "NOT_ALLOWED", "message": "GPIO0 cannot be driven: strapping pin (boot mode)", "details": {"pin": 0, "allowed": [4, 5]}, "stage": "bridge"}}
```

Every run writes a journal to `runs/<run-id>.jsonl`.

### Connect an MCP client

`fixture serve` is an MCP server on stdio; one MCP connection is one run. Example client config in the common `mcpServers` format:

```json
{
  "mcpServers": {
    "fixture": {
      "command": "/path/to/fixture/.venv/bin/fixture",
      "args": ["--profile", "/path/to/fixture/profiles/fixture.yaml",
               "serve", "--dut", "/path/to/fixture/profiles/dut/virtual_dut.yaml",
               "--journal-dir", "/path/to/fixture/runs"]
    }
  }
}
```

Add `--fault no_boot` (or any from `fixture faults`) to give the agent a broken device to diagnose.

### The simulator as a network board

```bash
fixture sim-board --port 3333 --fault i2c_missing     # terminal 1
fixture call --board tcp://127.0.0.1:3333 i2c_scan    # terminal 2
```

This path uses the same TCP client and protocol the real board will use.

## Tools

| Tool | What it does | Kind |
|---|---|---|
| `fixture_info` | Pins, relays, ports, channels, buses and limits of this fixture, with names | read |
| `gpio_set`, `gpio_read` | Drive / read a GPIO from the profile | set / read |
| `relay_set` | Switch a relay `on`/`off`; a guarded relay is switched off again if the measured rail is outside its window | set |
| `uart_send`, `uart_read` | Talk to the device; input is buffered on the board all the time | action |
| `adc_sample` | Voltage in mV, divider applied | read |
| `i2c_scan` | Addresses that answer on a bus | read |
| `cpu_load` | Matrix multiplication (and pi, sieve, SHA-256, FFT) with known answers on the fixture's own cores | action |
| `power_status` | Battery and charger state (power module, specified, not built yet) | read |

Full contract with schemas, ranges, timeouts and error codes: [`contract/CONTRACT.md`](contract/CONTRACT.md).
**set** tools are idempotent; **read** tools change nothing; **action** tools have side effects by nature.

## Protection

Protection is on the board, so it holds whatever the caller does. The bridge runs the same checks first to give early, clear errors.

- Allowlist of tools; strict schemas (`"4"` is not `4`, unknown fields are refused).
- Fixture profile ([`profiles/fixture.yaml`](profiles/fixture.yaml)): only declared pins, relays, ports, channels and buses. The profile itself is checked against ESP32-S3 rules — strapping, USB, flash/PSRAM and console pins are refused; ADC must be on ADC1 because ADC2 does not work with Wi-Fi on.
- Limits: UART write length, `cpu_load` duration, GPIO drive strength, relay guard window.
- A timeout on every call, on the board and in the bridge.
- Rollback to the initial state when a run ends, the link drops, the link goes silent or the run passes its time limit.

`tests/sim/test_board_protection.py` sends raw wire messages past the bridge to prove each of these on the board side.

## Repository layout

```
contract/        tool contract (CONTRACT.md, generated JSON Schemas) and the board protocol (PROTOCOL.md)
profiles/        fixture wiring and limits; device descriptions for the simulator
src/fixture_mcp/
  contract/      parameter and result models - the single source of the contract
  bridge/        MCP server, dispatcher, journal, board links (in-process sim, TCP)
  sim/           simulated board, simulated device, faults, TCP server
  policy.py      profile rules shared by the bridge and the simulated board
tests/           contract, tools on every backend, board protection, faults, journal, MCP
firmware/        ESP-IDF firmware (stage 3)
modules/         optional modules: power, TinyML
```

## Tests on a real board

Tool tests run on every available backend: `sim` (in-process), `tcp` (simulator behind its TCP server) and, when `FIXTURE_BOARD` is set, the real board:

```bash
FIXTURE_BOARD=tcp://192.168.1.50:3333 pytest -m "not sim_only"
```

Tests marked `sim_only` need simulator internals (fault injection, peeking at simulated state).

## Changing the contract

Edit the models in `src/fixture_mcp/contract/`, then run `fixture contract export`. `fixture contract check` and the test suite fail when `contract/` is out of date.

## Roadmap

1. ~~Tool contract~~
2. ~~Simulator and MCP bridge~~
3. ESP-IDF firmware: the same tests pass on the board
4. Scripted runner, Allure report, replay of a run from its journal
5. LLM agent vs script on the same tasks: success rate, time, token cost
6. CI with a published Allure report
7. Documentation, demo
8. Optional modules: 18650 power, TinyML

# Firmware (stage 3)

ESP-IDF firmware for the ESP32-S3 fixture board.

What it must do is fixed by two documents:

- [`../contract/PROTOCOL.md`](../contract/PROTOCOL.md) — TCP server, message format, sessions, what the board enforces.
- [`../contract/CONTRACT.md`](../contract/CONTRACT.md) and `../contract/schemas/*.json` — tools, parameters, ranges, timeouts, error codes, `cpu_load` reference answers.

Wiring and limits come from [`../profiles/fixture.yaml`](../profiles/fixture.yaml); a header with the pin map, limits and `profile_hash` will be generated from it.

Done when the tool tests pass on the board:

```bash
FIXTURE_BOARD=tcp://<board-ip>:3333 pytest -m "not sim_only"
```


## License

MIT
