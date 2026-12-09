# Bridge ↔ board protocol

The firmware implements this protocol in stage 3. The simulator (`fixture sim-board`) already does, so the bridge and the test suite run against it unchanged.

## Transport and framing

- TCP over Wi-Fi. The board listens on port **3333**.
- One client at a time. A second client gets a `BUSY` error line and is disconnected.
- One JSON object per line, UTF-8, ending with `\n`. A line is at most **8192** bytes.
- Requests are sequential: the bridge sends the next request only after it got the answer to the previous one.

```text
request   {"v":1,"id":7,"op":"call","args":{...}}
success   {"v":1,"id":7,"ok":true,"result":{...},"t_ms":183042}
failure   {"v":1,"id":7,"ok":false,"error":{"code":"NOT_ALLOWED","message":"...","details":{...}},"t_ms":183043}
```

`id` is copied from the request. `t_ms` is board uptime in milliseconds. An error sent before a request could be read (bad JSON, `BUSY`) has `"id": null`.

## Operations

| op | args | result |
|---|---|---|
| `hello` | `{}` | `firmware`, `protocol`, `board`, `fixture`, `profile_hash`, `modules`, `tools` |
| `session.begin` | `run_id` (string), `max_run_s` (number, ≤ `limits.max_run_s`) | `run_id`, `max_run_s`; resets the board |
| `session.end` | `{}` | `rolled_back: true`; resets the board |
| `ping` | `{}` | `uptime_ms`, `run_id`, `left_ms` |
| `call` | `tool`, `params`, `timeout_ms` | the tool result from CONTRACT.md |

`fixture_info` is answered by the bridge; the board does not implement it.

## What the board must enforce

1. Unknown `op` or malformed JSON → `PROTOCOL_ERROR`; keep the connection open.
2. `call` without an open session → `NO_SESSION`; after the run time limit → `RUN_EXPIRED` until the next `session.begin`.
3. `session.begin` while a session is open → `BUSY`; `max_run_s` above the profile limit → `LIMIT_EXCEEDED`.
4. For `call`: tool allowlist (`UNKNOWN_TOOL`), schema (`INVALID_PARAMS`), profile rules (`NOT_ALLOWED`, `LIMIT_EXCEEDED`) — the same checks as the bridge.
5. Own timeout per call: the smaller of `timeout_ms` from the request and the tool timeout from the contract → `TIMEOUT`.
6. Rollback (outputs to `default`, relays off, UART buffers cleared) on: `session.begin`, `session.end`, connection closed, no message for `idle_timeout_s` while no call is running, run time limit. The time limit is checked by a timer, not only on the next call.
7. UART input of every declared port is buffered all the time (at least 4096 bytes per port; the oldest bytes are dropped first), so nothing the device prints between calls is lost.
8. `relay_set` on a guarded relay: switch on, wait `settle_ms`, measure the guard channel, switch off and answer `GUARD_TRIPPED` when the value is outside `min_mv..max_mv`.
9. `hello.profile_hash` is the first 12 hex characters of SHA-256 over the profile as canonical JSON (sorted keys, no spaces, defaults filled in). The bridge refuses a board with a different hash. The firmware gets the hash from a header generated from the same YAML.

## Example

```text
→ {"v":1,"id":1,"op":"hello","args":{}}
← {"v":1,"id":1,"ok":true,"result":{"firmware":"fw-0.1.0","protocol":1,"board":"esp32-s3 (16 MB flash)","fixture":"fixture-v1","profile_hash":"…","modules":["load"],"tools":["adc_sample","cpu_load","gpio_read","gpio_set","i2c_scan","relay_set","uart_read","uart_send"]},"t_ms":5120}
→ {"v":1,"id":2,"op":"session.begin","args":{"run_id":"20261209T083000Z-a1b2c3","max_run_s":600}}
← {"v":1,"id":2,"ok":true,"result":{"run_id":"20261209T083000Z-a1b2c3","max_run_s":600},"t_ms":5122}
→ {"v":1,"id":3,"op":"call","args":{"tool":"relay_set","params":{"relay":0,"state":"on"},"timeout_ms":1000}}
← {"v":1,"id":3,"ok":true,"result":{"relay":0,"state":"on","changed":true,"guard_mv":3301},"t_ms":5160}
→ {"v":1,"id":4,"op":"call","args":{"tool":"gpio_set","params":{"pin":0,"level":1},"timeout_ms":200}}
← {"v":1,"id":4,"ok":false,"error":{"code":"NOT_ALLOWED","message":"GPIO0 cannot be driven: strapping pin (boot mode)","details":{"pin":0,"allowed":[4,5]}},"t_ms":5161}
→ {"v":1,"id":5,"op":"session.end","args":{}}
← {"v":1,"id":5,"ok":true,"result":{"rolled_back":true},"t_ms":5170}
```

## Testing the firmware

The same test suite runs against the board: `FIXTURE_BOARD=tcp://<board-ip>:3333 pytest -m "not sim_only"`. Tests that need simulator internals (fault injection, peeking at the simulated state) are marked `sim_only` and skip on a real board.
