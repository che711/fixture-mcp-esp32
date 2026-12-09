"""ESP32-S3 pin facts the fixture profile is checked against."""

from __future__ import annotations

# GPIO22..25 do not exist on the ESP32-S3.
VALID_GPIO: frozenset[int] = frozenset(range(0, 22)) | frozenset(range(26, 49))

# Pins the fixture never hands out, with the reason.
RESERVED_GPIO: dict[int, str] = {
    0: "strapping pin (boot mode)",
    3: "strapping pin (JTAG source)",
    45: "strapping pin (VDD_SPI voltage)",
    46: "strapping pin (boot mode / ROM log)",
    19: "USB D-",
    20: "USB D+",
    43: "UART0 TX (console)",
    44: "UART0 RX (console)",
    **{pin: "SPI flash" for pin in range(26, 33)},
    **{pin: "octal flash / PSRAM" for pin in range(33, 38)},
}

# ADC2 cannot be read reliably while Wi-Fi is on, and the bridge talks to the board over Wi-Fi.
ADC1_GPIO: frozenset[int] = frozenset(range(1, 11))

# Max voltage at the ADC pin with 12 dB attenuation.
ADC_PIN_MAX_MV = 3100

DRIVE_STRENGTH_MA = (5, 10, 20, 40)

I2C_SCAN_FIRST = 0x08
I2C_SCAN_LAST = 0x77

UART_PORTS = (1, 2)  # UART0 is the console
I2C_BUSES = (0, 1)
CORES = (0, 1)
CPU_MHZ = (80, 160, 240)
