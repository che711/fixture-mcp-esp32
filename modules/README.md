# Optional modules

Modules plug into the fixture as extra tools. A module's tools exist only when the module is listed in `modules:` of the fixture profile. The core set comes first.

| Module | Tool | State |
|---|---|---|
| `load` | `cpu_load` — compute jobs with known answers (matrix multiplication, pi, sieve, SHA-256, FFT) as a repeatable CPU load | contract and simulator done; firmware in stage 3 |
| `power` | `power_status` — 18650 cell via TP4056, battery voltage, charge, forecast, charger control | contract only |
| TinyML | voltage-sag classifier trained on run journals, delivered over OTA | not started |
