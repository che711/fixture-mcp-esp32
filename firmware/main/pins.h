#pragma once

#include <stdbool.h>
#include "esp_err.h"

#define PINS_MAX_GPIO  16
#define PINS_MAX_RELAY 8
#define PINS_MAX_ADC   10

typedef struct {
    int gpio[PINS_MAX_GPIO];
    int gpio_count;
    int relay[PINS_MAX_RELAY];
    int relay_count;
    int adc[PINS_MAX_ADC];
    int adc_count;
    int uart_tx;
    int uart_rx;
    int i2c_sda;
    int i2c_scl;
} pin_map_t;

/* Parses the pin lists from Kconfig and checks them: valid GPIO numbers,
 * no reserved pins (flash, PSRAM, USB, strapping, console), no pin used twice.
 * Returns ESP_ERR_INVALID_ARG and logs the reason if the map is unsafe. */
esp_err_t pins_init(void);

const pin_map_t *pins_get(void);

bool pins_is_gpio(int pin);
bool pins_is_adc(int pin);
